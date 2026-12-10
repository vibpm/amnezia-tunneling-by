"""Offline tests for classification, nesting filter, and hard-cap trimming."""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network, collapse_addresses

import pytest

from amnezia_by.asn import AsnIndex
from amnezia_by.builder import (
    apply_hard_cap,
    assert_route_invariants,
    build_routes,
    filter_contained,
)
from amnezia_by.models import (
    AsnInfo,
    BlacklistConfig,
    BuildStats,
    CdnAsnConfig,
    Priority,
    RouteItem,
)
from tests.helpers import make_service, u32


@pytest.fixture
def index() -> AsnIndex:
    return AsnIndex(
        [
            (u32("104.16.0.0"), u32("104.16.255.255"), AsnInfo(13335, "US", "CF")),
            (u32("5.255.0.0"), u32("5.255.0.255"), AsnInfo(64500, "US", "DED")),
            (u32("91.149.100.0"), u32("91.149.100.255"), AsnInfo(64501, "BY", "BYMISS")),
            (u32("1.0.0.0"), u32("1.0.0.255"), AsnInfo(13335, "AU", "CF1")),
        ],
        cdn=CdnAsnConfig(shared_cloud_or_cdn={13335: "Cloudflare"}),
    )


def test_filter_contained_and_collapse_no_nested() -> None:
    containers = [IPv4Network("178.172.0.0/16")]
    candidates = [
        IPv4Network("178.172.10.1/32"),
        IPv4Network("5.255.0.1/32"),
        IPv4Network("5.255.0.0/24"),
    ]
    kept = filter_contained(candidates, containers)
    assert IPv4Network("178.172.10.1/32") not in kept
    final = list(collapse_addresses(kept))
    assert_route_invariants(final, max_routes=480)
    for i, left in enumerate(final):
        for right in final[i + 1 :]:
            assert not (left != right and left.subnet_of(right))


def test_pin_cdn_ips_false_drops_cdn_keeps_dedicated(index: AsnIndex) -> None:
    services = [
        make_service(
            service_id="heavy",
            pin_cdn_ips=False,
            domains=["heavy.by"],
        )
    ]
    resolved = {
        "heavy.by": [
            IPv4Address("104.16.10.10"),
            IPv4Address("5.255.0.20"),
        ]
    }
    result = build_routes(
        tier0_nets=[IPv4Network("178.172.0.0/16")],
        services=services,
        resolved=resolved,
        asn_index=index,
        blacklist=BlacklistConfig(),
        max_routes=480,
        domains=["heavy.by"],
    )
    assert IPv4Network("104.16.10.10/32") not in result.routes
    assert IPv4Network("5.255.0.20/32") in result.routes
    assert result.stats.dropped_cdn_unpinned == 1
    assert "heavy.by" in result.domains


def test_by_missing_geoip_warning_and_counter(
    index: AsnIndex, caplog: pytest.LogCaptureFixture
) -> None:
    services = [make_service(service_id="miss", domains=["miss.by"])]
    resolved = {"miss.by": [IPv4Address("91.149.100.5")]}
    with caplog.at_level("WARNING"):
        result = build_routes(
            tier0_nets=[IPv4Network("178.172.0.0/16")],
            services=services,
            resolved=resolved,
            asn_index=index,
            blacklist=BlacklistConfig(),
            max_routes=480,
        )
    assert result.stats.by_missing_geoip == 1
    assert any("missing from Tier 0" in rec.message for rec in caplog.records)


def test_adjacent_tier1_tier2_trim_drops_only_tier2(index: AsnIndex) -> None:
    """Adjacent /32 Tier1+Tier2 form a /31; overflow must drop Tier2 first."""
    # Sparse /24s (different second octet) — do not supernet together.
    tier0 = [IPv4Network(f"45.{i}.0.0/24") for i in range(8)]
    tier1 = [
        RouteItem(IPv4Network("5.255.0.0/32"), Priority.HIGH, "ded"),
        *[
            RouteItem(IPv4Network(f"5.255.{i}.0/32"), Priority.HIGH, f"pad{i}")
            for i in range(10, 14)
        ],
    ]
    tier2 = [
        RouteItem(IPv4Network("5.255.0.1/32"), Priority.LOW, "cdn"),
    ]
    # 8 + collapse(0.0+0.1→/31) + 4 sparse pads = 13
    assert _collapsed(tier0, tier1, tier2) == 13

    stats = BuildStats()
    new_t1, new_t2 = apply_hard_cap(
        tier0,
        tier1,
        tier2,
        max_routes=12,
        strict=False,
        stats=stats,
    )
    assert new_t2 == []
    assert any(i.network == IPv4Network("5.255.0.0/32") for i in new_t1)
    assert stats.truncated is True
    assert ("cdn", "5.255.0.1/32") in stats.trimmed
    # Must not trim the adjacent Tier1 host before exhausting Tier2.
    assert not any(sid == "ded" for sid, _ in stats.trimmed)
    # After dropping only Tier2, collapsed length is exactly max_routes.
    assert _collapsed(tier0, new_t1, new_t2) == 12


def test_unconditional_second_pass_when_len_grows(index: AsnIndex) -> None:
    """Glue Tier2 /32: removing it can grow collapsed len; pass-2 still commits."""
    tier0 = [IPv4Network("45.1.0.0/24")]
    tier1 = [
        RouteItem(IPv4Network("5.255.0.0/32"), Priority.HIGH, "a"),
        RouteItem(IPv4Network("5.255.0.2/32"), Priority.HIGH, "b"),
        RouteItem(IPv4Network("5.255.0.3/32"), Priority.HIGH, "c"),
        RouteItem(IPv4Network("91.149.100.1/32"), Priority.LOW, "pad"),
    ]
    tier2 = [
        RouteItem(IPv4Network("5.255.0.1/32"), Priority.LOW, "glue"),
    ]
    assert _collapsed(tier0, tier1, tier2) == 3

    stats = BuildStats()
    new_t1, new_t2 = apply_hard_cap(
        tier0,
        tier1,
        tier2,
        max_routes=2,
        strict=False,
        stats=stats,
    )
    assert new_t2 == []
    assert stats.truncated is True
    assert any(sid == "glue" for sid, _ in stats.trimmed)
    assert _collapsed(tier0, new_t1, new_t2) <= 2


def test_strict_overflow_fails(index: AsnIndex) -> None:
    tier0 = [IPv4Network("45.2.0.0/24")]
    tier1 = [
        RouteItem(IPv4Network(f"5.255.{i}.0/32"), Priority.LOW, f"s{i}")
        for i in range(5)
    ]
    with pytest.raises(RuntimeError, match="--strict"):
        apply_hard_cap(
            tier0,
            tier1,
            [],
            max_routes=3,
            strict=True,
            stats=BuildStats(),
        )


def test_tier0_alone_over_budget_fails_build(index: AsnIndex) -> None:
    tier0 = [IPv4Network(f"45.{i}.0.0/24") for i in range(5)]
    with pytest.raises(RuntimeError, match="Tier 0 alone exceeds"):
        build_routes(
            tier0_nets=tier0,
            services=[],
            resolved={},
            asn_index=index,
            blacklist=BlacklistConfig(),
            max_routes=3,
        )


def test_external_inside_tier0_filtered(index: AsnIndex) -> None:
    services = [make_service(service_id="local", domains=["local.by"])]
    tier0 = [IPv4Network("5.255.0.0/24")]
    resolved = {"local.by": [IPv4Address("5.255.0.50")]}
    result = build_routes(
        tier0_nets=tier0,
        services=services,
        resolved=resolved,
        asn_index=index,
        blacklist=BlacklistConfig(),
        max_routes=480,
    )
    assert result.routes == [IPv4Network("5.255.0.0/24")]
    assert result.stats.tier1_count == 0
    assert result.stats.tier2_count == 0


def test_priority_collision_prefers_higher_tier_and_priority(index: AsnIndex) -> None:
    services = [
        make_service(
            service_id="cdn-svc",
            priority=Priority.HIGH,
            domains=["cdn.by"],
            pin_cdn_ips=True,
        ),
        make_service(
            service_id="ded-svc",
            priority=Priority.LOW,
            domains=["ded.by"],
        ),
    ]
    ip = IPv4Address("5.255.0.77")
    resolved = {"cdn.by": [ip], "ded.by": [ip]}
    result = build_routes(
        tier0_nets=[IPv4Network("178.172.0.0/16")],
        services=services,
        resolved=resolved,
        asn_index=index,
        blacklist=BlacklistConfig(),
        max_routes=480,
    )
    assert IPv4Network("5.255.0.77/32") in result.routes
    assert result.stats.tier1_count == 1
    assert result.stats.tier2_count == 0


def test_build_overflow_trims_low_before_high(index: AsnIndex) -> None:
    tier0 = [IPv4Network("45.4.0.0/24")]
    services = [
        make_service(
            service_id="low-svc",
            priority=Priority.LOW,
            domains=["low.by"],
            extra_ips=["5.255.0.1"],
        ),
        make_service(
            service_id="high-svc",
            priority=Priority.HIGH,
            domains=["high.by"],
            extra_ips=["5.255.10.2"],
        ),
    ]
    result = build_routes(
        tier0_nets=tier0,
        services=services,
        resolved={},
        asn_index=index,
        blacklist=BlacklistConfig(),
        max_routes=2,
        strict=False,
    )
    assert result.stats.truncated is True
    assert IPv4Network("5.255.10.2/32") in result.routes
    assert IPv4Network("5.255.0.1/32") not in result.routes


def _collapsed(
    tier0: list[IPv4Network],
    tier1: list[RouteItem],
    tier2: list[RouteItem],
) -> int:
    return len(
        list(
            collapse_addresses(
                [
                    *tier0,
                    *(i.network for i in tier1),
                    *(i.network for i in tier2),
                ]
            )
        )
    )
