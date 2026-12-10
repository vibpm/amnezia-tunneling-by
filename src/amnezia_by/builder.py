"""Route classification, nesting filter, and hard-cap trimming."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from ipaddress import IPv4Address, IPv4Network, collapse_addresses

from amnezia_by.asn import AsnIndex
from amnezia_by.geoip import is_valid_external_network
from amnezia_by.models import (
    PRIORITY_RANK,
    BlacklistConfig,
    BuildResult,
    BuildStats,
    Priority,
    RouteItem,
    ServiceEntry,
)

logger = logging.getLogger(__name__)

_TRIM_PRIORITY_ORDER: tuple[Priority, ...] = (
    Priority.LOW,
    Priority.MEDIUM,
    Priority.HIGH,
)


def filter_contained(
    networks: Iterable[IPv4Network],
    containers: Iterable[IPv4Network],
) -> list[IPv4Network]:
    """Drop networks that are equal to or a subnet of any container CIDR."""
    container_list = list(containers)
    if not container_list:
        return list(networks)
    kept: list[IPv4Network] = []
    for net in networks:
        if any(net.subnet_of(container) for container in container_list):
            continue
        kept.append(net)
    return kept


def _host_network(ip: IPv4Address) -> IPv4Network:
    return IPv4Network((ip, 32))


def _collapsed_len(
    tier0: Sequence[IPv4Network],
    tier1: Sequence[RouteItem],
    tier2: Sequence[RouteItem],
) -> int:
    nets = [
        *tier0,
        *(item.network for item in tier1),
        *(item.network for item in tier2),
    ]
    return len(list(collapse_addresses(nets)))


def _route_sort_key(item: RouteItem) -> tuple[str, int]:
    return (item.service_id, int(item.network.network_address))


def _better_route(
    existing: tuple[int, RouteItem],
    challenger_tier: int,
    challenger: RouteItem,
) -> bool:
    """Return True if challenger should replace existing.

    Tier numbers: 1 = Tier 1 (dedicated), 2 = Tier 2 (CDN). Lower tier number wins.
    Within the same tier, higher ``PRIORITY_RANK`` wins.
    """
    existing_tier, existing_item = existing
    if challenger_tier < existing_tier:
        return True
    if challenger_tier > existing_tier:
        return False
    return PRIORITY_RANK[challenger.priority] > PRIORITY_RANK[existing_item.priority]


def _upsert_external(
    by_network: dict[IPv4Network, tuple[int, RouteItem]],
    *,
    network: IPv4Network,
    tier: int,
    priority: Priority,
    service_id: str,
) -> None:
    item = RouteItem(network=network, priority=priority, service_id=service_id)
    current = by_network.get(network)
    if current is None or _better_route(current, tier, item):
        by_network[network] = (tier, item)


def classify_externals(
    services: Sequence[ServiceEntry],
    resolved: dict[str, list[IPv4Address]],
    tier0_nets: Sequence[IPv4Network],
    asn_index: AsnIndex,
    blacklist: BlacklistConfig,
    stats: BuildStats,
) -> tuple[list[RouteItem], list[RouteItem]]:
    """Classify DNS / extra_ips / extra_cidrs into Tier 1 and Tier 2 pools."""
    blacklist_cidrs = list(blacklist.cidrs)
    # network -> (tier_number, RouteItem)
    chosen: dict[IPv4Network, tuple[int, RouteItem]] = {}

    def consider_ip(ip: IPv4Address, service: ServiceEntry) -> None:
        network = _host_network(ip)
        if not is_valid_external_network(network, blacklist_cidrs):
            return
        # filter_contained keeps networks NOT covered by Tier 0; empty → skip.
        if not filter_contained([network], tier0_nets):
            return
        info = asn_index.lookup(ip)
        if info is not None and asn_index.is_cdn_asn(info.asn):
            if not service.pin_cdn_ips:
                stats.dropped_cdn_unpinned += 1
                return
            _upsert_external(
                chosen,
                network=network,
                tier=2,
                priority=service.priority,
                service_id=service.id,
            )
            return

        if info is not None and info.country == "BY":
            stats.by_missing_geoip += 1
            logger.warning(
                "BY ASN %s for %s (%s) missing from Tier 0 GeoIP",
                info.asn,
                ip,
                service.id,
            )
        else:
            stats.external_dedicated += 1

        _upsert_external(
            chosen,
            network=network,
            tier=1,
            priority=service.priority,
            service_id=service.id,
        )

    def consider_cidr(network: IPv4Network, service: ServiceEntry) -> None:
        if not is_valid_external_network(network, blacklist_cidrs):
            return
        if not filter_contained([network], tier0_nets):
            return
        # CDN overlap already rejected at catalog validation time.
        _upsert_external(
            chosen,
            network=network,
            tier=1,
            priority=service.priority,
            service_id=service.id,
        )
        stats.external_dedicated += 1

    for service in services:
        for domain in service.domains:
            for ip in resolved.get(domain, []):
                consider_ip(ip, service)
        for ip in service.extra_ips:
            consider_ip(ip, service)
        for cidr in service.extra_cidrs:
            consider_cidr(cidr, service)

    tier1_items: list[RouteItem] = []
    tier2_items: list[RouteItem] = []
    for tier, item in chosen.values():
        if tier == 1:
            tier1_items.append(item)
        else:
            tier2_items.append(item)
    return tier1_items, tier2_items


def _trim_bucket(
    *,
    tier0: list[IPv4Network],
    tier1: list[RouteItem],
    tier2: list[RouteItem],
    pool_name: str,
    priority: Priority,
    max_routes: int,
    trimmed: list[tuple[str, str]],
) -> tuple[list[RouteItem], list[RouteItem], int]:
    """Dual-pass trim within one ``(tier, priority)`` bucket.

    Returns updated ``(tier1, tier2, collapsed_len)``.
    """
    pool = tier2 if pool_name == "tier2" else tier1

    def collapsed() -> int:
        return _collapsed_len(tier0, tier1, tier2)

    current_len = collapsed()
    if current_len <= max_routes:
        return tier1, tier2, current_len

    def candidates() -> list[RouteItem]:
        return sorted(
            [item for item in pool if item.priority == priority],
            key=_route_sort_key,
        )

    def commit_remove(item: RouteItem) -> None:
        nonlocal pool, tier1, tier2
        pool = [x for x in pool if x is not item and not (
            x.network == item.network
            and x.service_id == item.service_id
            and x.priority == item.priority
        )]
        if pool_name == "tier2":
            tier2 = pool
        else:
            tier1 = pool
        trimmed.append((item.service_id, str(item.network)))

    # Pass 1: only commit deletions that strictly reduce collapsed length.
    changed = True
    while current_len > max_routes and changed:
        changed = False
        cand = candidates()
        for item in reversed(cand):
            trial_pool = [
                x
                for x in pool
                if not (
                    x.network == item.network
                    and x.service_id == item.service_id
                    and x.priority == item.priority
                )
            ]
            if pool_name == "tier2":
                new_len = _collapsed_len(tier0, tier1, trial_pool)
            else:
                new_len = _collapsed_len(tier0, trial_pool, tier2)
            if new_len < current_len:
                commit_remove(item)
                current_len = collapsed()
                changed = True
                break

    # Pass 2: unconditional deletions from the same bucket if still over cap.
    while current_len > max_routes:
        cand = candidates()
        if not cand:
            break
        item = cand[-1]
        commit_remove(item)
        current_len = collapsed()

    return tier1, tier2, current_len


def apply_hard_cap(
    tier0_nets: list[IPv4Network],
    tier1_items: list[RouteItem],
    tier2_items: list[RouteItem],
    *,
    max_routes: int,
    strict: bool,
    stats: BuildStats,
) -> tuple[list[RouteItem], list[RouteItem]]:
    """Trim Tier 2 then Tier 1 (low → medium → high) until ``<= max_routes``."""
    collapsed_len = _collapsed_len(tier0_nets, tier1_items, tier2_items)
    if collapsed_len <= max_routes:
        return tier1_items, tier2_items

    if strict:
        raise RuntimeError(
            f"route budget exceeded under --strict: {collapsed_len} > {max_routes}"
        )

    trimmed: list[tuple[str, str]] = []
    tier1 = list(tier1_items)
    tier2 = list(tier2_items)

    for pool_name in ("tier2", "tier1"):
        for priority in _TRIM_PRIORITY_ORDER:
            tier1, tier2, collapsed_len = _trim_bucket(
                tier0=tier0_nets,
                tier1=tier1,
                tier2=tier2,
                pool_name=pool_name,
                priority=priority,
                max_routes=max_routes,
                trimmed=trimmed,
            )
            if collapsed_len <= max_routes:
                break
        if collapsed_len <= max_routes:
            break

    if collapsed_len > max_routes:
        raise RuntimeError(
            f"unable to trim routes to max_routes={max_routes}; "
            f"still have {collapsed_len} (Tier 0 alone may be too large)"
        )

    if trimmed:
        stats.truncated = True
        stats.trimmed_count = len(trimmed)
        stats.trimmed = trimmed

    return tier1, tier2


def assert_route_invariants(routes: Sequence[IPv4Network], max_routes: int) -> None:
    """Assert no nested pairs and length within budget."""
    if len(routes) > max_routes:
        raise AssertionError(
            f"final routes exceed max_routes: {len(routes)} > {max_routes}"
        )
    for i, left in enumerate(routes):
        for right in routes[i + 1 :]:
            if left != right and (left.subnet_of(right) or right.subnet_of(left)):
                raise AssertionError(
                    f"nested networks in final routes: {left} and {right}"
                )


def build_routes(
    *,
    tier0_nets: Sequence[IPv4Network],
    services: Sequence[ServiceEntry],
    resolved: dict[str, list[IPv4Address]],
    asn_index: AsnIndex,
    blacklist: BlacklistConfig,
    max_routes: int,
    strict: bool = False,
    domains: Sequence[str] | None = None,
) -> BuildResult:
    """Full Stage-4 pipeline: classify → hard-cap → final collapse/invariants."""
    stats = BuildStats(generated_at_utc=_format_utc_now())
    tier0 = list(tier0_nets)

    if len(list(collapse_addresses(tier0))) > max_routes:
        raise RuntimeError(
            f"Tier 0 alone exceeds max_routes: "
            f"{len(list(collapse_addresses(tier0)))} > {max_routes}"
        )

    tier1_items, tier2_items = classify_externals(
        services,
        resolved,
        tier0,
        asn_index,
        blacklist,
        stats,
    )

    # Explicit pre-tiering filter (classify already filters, re-assert).
    tier1_nets = filter_contained([i.network for i in tier1_items], tier0)
    tier2_nets = filter_contained([i.network for i in tier2_items], tier0)
    tier1_items = [i for i in tier1_items if i.network in set(tier1_nets)]
    tier2_items = [i for i in tier2_items if i.network in set(tier2_nets)]

    tier1_items, tier2_items = apply_hard_cap(
        tier0,
        tier1_items,
        tier2_items,
        max_routes=max_routes,
        strict=strict,
        stats=stats,
    )

    # Final filter_contained relative to Tier 0 + collapse.
    external = filter_contained(
        [*(i.network for i in tier1_items), *(i.network for i in tier2_items)],
        tier0,
    )
    final_routes = list(collapse_addresses([*tier0, *external]))
    final_routes.sort(key=lambda net: (int(net.network_address), net.prefixlen))
    assert_route_invariants(final_routes, max_routes)

    tier0_only = list(collapse_addresses(tier0))
    tier0_only.sort(key=lambda net: (int(net.network_address), net.prefixlen))

    stats.tier0_count = len(tier0_only)
    stats.tier1_count = len(tier1_items)
    stats.tier2_count = len(tier2_items)
    stats.final_routes = len(final_routes)

    domain_list = (
        sorted(set(domains))
        if domains is not None
        else sorted({d for svc in services for d in svc.domains})
    )

    return BuildResult(
        routes=final_routes,
        tier0_routes=tier0_only,
        domains=domain_list,
        stats=stats,
    )


def _format_utc_now() -> str:
    return (
        datetime.now(UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


__all__ = [
    "apply_hard_cap",
    "assert_route_invariants",
    "build_routes",
    "classify_externals",
    "filter_contained",
]
