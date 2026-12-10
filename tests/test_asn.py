"""Offline tests for AsnIndex and CDN extra_cidrs validation."""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

import pytest

from amnezia_by.asn import (
    AsnIndex,
    load_asn_index,
    parse_ip2asn_tsv,
    validate_extra_cidrs_not_cdn,
)
from amnezia_by.models import AsnInfo, CacheSettings, CdnAsnConfig, SourcesSettings
from tests.helpers import make_ip2asn_bytes


def test_bisect_lookup(asn_index: AsnIndex) -> None:
    info = asn_index.lookup(IPv4Address("104.16.10.20"))
    assert info is not None
    assert info.asn == 13335
    assert asn_index.lookup(IPv4Address("8.8.8.8")) is None


def test_is_cdn_helpers(asn_index: AsnIndex) -> None:
    assert asn_index.is_cdn_asn(13335) is True
    assert asn_index.is_cdn_asn(6697) is False
    assert asn_index.is_cdn_ip(IPv4Address("104.16.1.1")) is True
    assert asn_index.is_cdn_ip(IPv4Address("5.255.0.10")) is False


def test_extra_cidrs_overlapping_cdn_asn_fails(asn_index: AsnIndex) -> None:
    with pytest.raises(ValueError, match="overlaps CDN"):
        validate_extra_cidrs_not_cdn([IPv4Network("104.16.0.0/24")], asn_index)


def test_extra_cidrs_dedicated_ok(asn_index: AsnIndex) -> None:
    validate_extra_cidrs_not_cdn([IPv4Network("5.255.0.0/28")], asn_index)


def test_load_asn_index_caches_and_respects_no_cache(
    tmp_path: Path,
    cdn_config: CdnAsnConfig,
) -> None:
    payload = make_ip2asn_bytes(
        [
            (
                int(IPv4Address("104.16.0.0")),
                int(IPv4Address("104.16.255.255")),
                13335,
                "US",
                "CLOUDFLARENET",
            )
        ]
    )
    cache_file = tmp_path / "ip2asn.tsv.gz"
    sources = SourcesSettings(
        base_by_primary="https://example.test/p",
        base_by_fallback="https://example.test/f",
        min_base_prefixes=1,
        iptoasn_v4_u32_url="https://example.test/asn",
        http_timeout_sec=1.0,
    )
    cache = CacheSettings(
        dir=str(tmp_path),
        dns_cache_file=str(tmp_path / "dns.json"),
        iptoasn_file=str(cache_file),
        iptoasn_ttl_hours=24,
    )
    fetches = {"n": 0}

    def fetch_bytes(_url: str) -> bytes:
        fetches["n"] += 1
        return payload

    index1 = load_asn_index(sources, cache, cdn_config, fetch_bytes=fetch_bytes)
    assert fetches["n"] == 1
    assert cache_file.is_file()
    assert index1.is_cdn_ip(IPv4Address("104.16.0.1"))

    index2 = load_asn_index(sources, cache, cdn_config, fetch_bytes=fetch_bytes)
    assert fetches["n"] == 1
    assert len(index2) == len(index1)

    load_asn_index(
        sources,
        cache,
        cdn_config,
        no_cache=True,
        fetch_bytes=fetch_bytes,
    )
    assert fetches["n"] == 2


def test_parse_ip2asn_tsv_roundtrip() -> None:
    raw = make_ip2asn_bytes(
        [
            (16777216, 16777471, 13335, "US", "CLOUDFLARENET"),
        ]
    )
    rows = parse_ip2asn_tsv(raw, gzipped=True)
    assert rows == [
        (16777216, 16777471, AsnInfo(13335, "US", "CLOUDFLARENET")),
    ]
