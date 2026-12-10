"""Offline tests for Tier 0 GeoIP loading and blacklist handling."""

from __future__ import annotations

from ipaddress import IPv4Network, collapse_addresses

import pytest

from amnezia_by.geoip import (
    apply_blacklist_to_tier0,
    load_tier0,
    parse_ipv4_prefix_list,
)
from amnezia_by.models import BlacklistConfig, SourcesSettings


def test_parse_skips_non_global_and_comments() -> None:
    text = """
    # comment
    178.172.0.0/16
    10.0.0.0/8
    127.0.0.0/8
    5.255.0.0/24
    """
    nets = parse_ipv4_prefix_list(text)
    assert nets == [
        IPv4Network("178.172.0.0/16"),
        IPv4Network("5.255.0.0/24"),
    ]


def test_blacklist_address_exclude_punches_hole() -> None:
    by_nets = [IPv4Network("178.172.0.0/16")]
    blacklist = [IPv4Network("178.172.10.0/24")]
    result = apply_blacklist_to_tier0(by_nets, blacklist)
    collapsed = list(collapse_addresses(result))
    assert IPv4Network("178.172.10.0/24") not in collapsed
    # Hole must exist: parent fragments + hole reassemble to the original /16.
    covered = list(collapse_addresses([*collapsed, IPv4Network("178.172.10.0/24")]))
    assert covered == [IPv4Network("178.172.0.0/16")]
    blocked = IPv4Network("178.172.10.5/32")
    assert all(not blocked.subnet_of(frag) for frag in result)


def test_blacklist_drop_when_by_subnet_of_blacklist() -> None:
    by_nets = [IPv4Network("5.255.0.0/24")]
    blacklist = [IPv4Network("5.255.0.0/16")]
    assert apply_blacklist_to_tier0(by_nets, blacklist) == []


def test_blacklist_drop_exact_match() -> None:
    net = IPv4Network("5.255.0.0/24")
    assert apply_blacklist_to_tier0([net], [net]) == []


def test_blacklist_non_hierarchical_overlap_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    # Real CIDRs cannot partially overlap without containment; force the defensive branch.
    by_net = IPv4Network("5.255.0.0/24")
    bl_net = IPv4Network("91.149.100.0/24")
    original_overlaps = IPv4Network.overlaps

    def fake_overlaps(self: IPv4Network, other: IPv4Network) -> bool:
        if self == by_net and other == bl_net:
            return True
        return original_overlaps(self, other)

    monkeypatch.setattr(IPv4Network, "overlaps", fake_overlaps)
    with pytest.raises(ValueError, match="non-hierarchical"):
        apply_blacklist_to_tier0([by_net], [bl_net])


def test_load_tier0_fallback_on_primary_error() -> None:
    sources = SourcesSettings(
        base_by_primary="https://example.test/primary",
        base_by_fallback="https://example.test/fallback",
        min_base_prefixes=2,
        iptoasn_v4_u32_url="https://example.test/asn",
        http_timeout_sec=1.0,
    )

    def fetch(url: str) -> str:
        if "primary" in url:
            raise RuntimeError("primary down")
        return "5.255.0.0/24\n91.149.100.0/24\n"

    result = load_tier0(
        sources,
        BlacklistConfig(),
        max_routes=480,
        fetch=fetch,
    )
    assert result == [
        IPv4Network("5.255.0.0/24"),
        IPv4Network("91.149.100.0/24"),
    ]


def test_load_tier0_fallback_on_too_few_prefixes() -> None:
    sources = SourcesSettings(
        base_by_primary="https://example.test/primary",
        base_by_fallback="https://example.test/fallback",
        min_base_prefixes=3,
        iptoasn_v4_u32_url="https://example.test/asn",
        http_timeout_sec=1.0,
    )
    calls: list[str] = []

    def fetch(url: str) -> str:
        calls.append(url)
        if "primary" in url:
            return "5.255.0.0/24\n"  # only 1 < min 3
        return "5.255.0.0/24\n91.149.100.0/24\n178.172.0.0/16\n"

    result = load_tier0(sources, BlacklistConfig(), max_routes=480, fetch=fetch)
    assert len(calls) == 2
    assert len(result) == 3


def test_tier0_over_max_routes_fails() -> None:
    sources = SourcesSettings(
        base_by_primary="https://example.test/primary",
        base_by_fallback="https://example.test/fallback",
        min_base_prefixes=1,
        iptoasn_v4_u32_url="https://example.test/asn",
        http_timeout_sec=1.0,
    )
    # Sparse /32s that do not aggregate under collapse_addresses().
    lines = "\n".join(f"5.255.{i}.0/32" for i in range(10))

    def fetch(_url: str) -> str:
        return lines

    with pytest.raises(RuntimeError, match="Tier 0 exceeds max_routes"):
        load_tier0(sources, BlacklistConfig(), max_routes=5, fetch=fetch)
