"""Tier 0 (Base BY GeoIP) loader with blacklist overlap handling."""

from __future__ import annotations

import logging
from collections.abc import Callable
from ipaddress import IPv4Network, collapse_addresses

import httpx

from amnezia_by.models import BlacklistConfig, SourcesSettings

logger = logging.getLogger(__name__)

FetchFn = Callable[[str], str]


def parse_ipv4_prefix_list(text: str) -> list[IPv4Network]:
    """Parse line-oriented prefix lists into global unicast IPv4 networks."""
    networks: list[IPv4Network] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        # ipdeny / ipverse may use bare tokens; ignore junk after whitespace.
        token = line.split()[0]
        try:
            net = IPv4Network(token, strict=False)
        except ValueError:
            logger.debug("skipping non-IPv4 prefix line: %r", line)
            continue
        if net.version != 4:
            continue
        if not net.is_global:
            logger.debug("skipping non-global IPv4 prefix: %s", net)
            continue
        networks.append(net)
    return networks


def apply_blacklist_to_tier0(
    by_networks: list[IPv4Network],
    blacklist_cidrs: list[IPv4Network],
) -> list[IPv4Network]:
    """Apply blacklist CIDRs to Tier 0 with explicit overlap branch handling.

    For each overlapping pair ``(by_net, bl_net)``:
    * ``by_net == bl_net`` or ``by_net.subnet_of(bl_net)`` → drop ``by_net``;
    * ``bl_net.subnet_of(by_net)`` → ``list(by_net.address_exclude(bl_net))``;
    * any other partial overlap → ``raise ValueError``.
    """
    if not blacklist_cidrs:
        return list(by_networks)

    result: list[IPv4Network] = []
    for by_net in by_networks:
        fragments: list[IPv4Network] = [by_net]
        for bl_net in blacklist_cidrs:
            next_fragments: list[IPv4Network] = []
            for frag in fragments:
                if not frag.overlaps(bl_net):
                    next_fragments.append(frag)
                    continue
                if frag == bl_net or frag.subnet_of(bl_net):
                    # Fully covered by blacklist → drop.
                    continue
                if bl_net.subnet_of(frag):
                    next_fragments.extend(frag.address_exclude(bl_net))
                    continue
                raise ValueError(
                    "non-hierarchical IPv4 overlap between Tier 0 "
                    f"{frag} and blacklist {bl_net}"
                )
            fragments = next_fragments
            if not fragments:
                break
        result.extend(fragments)
    return result


def _default_fetch(url: str, *, timeout: float, retries: int = 3) -> str:
    last_exc: BaseException | None = None
    for attempt in range(1, retries + 1):
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                response = client.get(url)
                response.raise_for_status()
                return response.text
        except (httpx.HTTPError, OSError) as exc:
            last_exc = exc
            logger.warning(
                "GeoIP fetch attempt %s/%s failed for %s: %s",
                attempt,
                retries,
                url,
                exc,
            )
    assert last_exc is not None
    raise RuntimeError(f"failed to fetch GeoIP source {url}: {last_exc}") from last_exc


def _fetch_source(
    url: str,
    *,
    timeout: float,
    fetch: FetchFn | None,
) -> str:
    if fetch is not None:
        return fetch(url)
    return _default_fetch(url, timeout=timeout)


def load_tier0(
    sources: SourcesSettings,
    blacklist: BlacklistConfig,
    *,
    max_routes: int,
    fetch: FetchFn | None = None,
) -> list[IPv4Network]:
    """Load Base BY prefixes, apply blacklist, collapse, enforce ``max_routes``.

    Uses ``base_by_primary``; falls back to ``base_by_fallback`` on fetch error
    or when the number of parsed prefixes is ``< min_base_prefixes``.
    """
    timeout = sources.http_timeout_sec
    text: str | None = None
    used_fallback = False

    try:
        text = _fetch_source(sources.base_by_primary, timeout=timeout, fetch=fetch)
        primary_nets = parse_ipv4_prefix_list(text)
        if len(primary_nets) < sources.min_base_prefixes:
            logger.warning(
                "primary GeoIP returned %s prefixes (< %s); trying fallback",
                len(primary_nets),
                sources.min_base_prefixes,
            )
            text = None
    except Exception as exc:
        logger.warning("primary GeoIP source failed: %s; trying fallback", exc)
        text = None

    if text is None:
        used_fallback = True
        text = _fetch_source(sources.base_by_fallback, timeout=timeout, fetch=fetch)
        networks = parse_ipv4_prefix_list(text)
        if len(networks) < sources.min_base_prefixes:
            raise RuntimeError(
                "fallback GeoIP source returned "
                f"{len(networks)} prefixes (< {sources.min_base_prefixes})"
            )
    else:
        networks = primary_nets

    logger.info(
        "loaded %s raw BY prefixes (fallback=%s)",
        len(networks),
        used_fallback,
    )

    filtered = apply_blacklist_to_tier0(networks, list(blacklist.cidrs))
    collapsed = list(collapse_addresses(filtered))

    if len(collapsed) > max_routes:
        raise RuntimeError(
            f"Tier 0 exceeds max_routes after blacklist/collapse: "
            f"{len(collapsed)} > {max_routes}"
        )

    return collapsed


def overlaps_any(network: IPv4Network, others: list[IPv4Network]) -> bool:
    """Return True if ``network`` overlaps any CIDR in ``others``."""
    return any(network.overlaps(other) for other in others)


def is_valid_external_network(
    network: IPv4Network,
    blacklist_cidrs: list[IPv4Network],
) -> bool:
    """Global IPv4 network that does not overlap blacklist CIDRs."""
    if network.version != 4 or not network.is_global:
        return False
    return not overlaps_any(network, blacklist_cidrs)


__all__ = [
    "FetchFn",
    "apply_blacklist_to_tier0",
    "is_valid_external_network",
    "load_tier0",
    "overlaps_any",
    "parse_ipv4_prefix_list",
]
