"""Shared fixtures for offline amnezia-by tests."""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

import pytest

from amnezia_by.asn import AsnIndex
from amnezia_by.models import (
    AsnInfo,
    BlacklistConfig,
    CacheSettings,
    CdnAsnConfig,
    DnsSettings,
    LimitsSettings,
    Settings,
    SourcesSettings,
)
from tests.helpers import make_ip2asn_bytes, make_service

__all__ = ["make_ip2asn_bytes", "make_service"]


@pytest.fixture
def cdn_config() -> CdnAsnConfig:
    return CdnAsnConfig(
        shared_cloud_or_cdn={
            13335: "Cloudflare",
            16509: "Amazon AWS",
        }
    )


@pytest.fixture
def blacklist_empty() -> BlacklistConfig:
    return BlacklistConfig(domains=[], cidrs=[])


@pytest.fixture
def bogon_blacklist() -> BlacklistConfig:
    return BlacklistConfig(
        domains=[],
        cidrs=[
            IPv4Network("10.0.0.0/8"),
            IPv4Network("192.168.0.0/16"),
            IPv4Network("127.0.0.0/8"),
        ],
    )


@pytest.fixture
def sample_asn_rows() -> list[tuple[int, int, AsnInfo]]:
    # Use globally routable ranges (avoid TEST-NET / RFC1918 — is_global=False).
    return [
        (
            int(IPv4Address("178.172.0.0")),
            int(IPv4Address("178.172.255.255")),
            AsnInfo(6697, "BY", "BELPAK"),
        ),
        (
            int(IPv4Address("104.16.0.0")),
            int(IPv4Address("104.16.255.255")),
            AsnInfo(13335, "US", "CLOUDFLARENET"),
        ),
        (
            int(IPv4Address("5.255.0.0")),
            int(IPv4Address("5.255.0.255")),
            AsnInfo(64500, "US", "DEDICATED-HOST"),
        ),
        (
            int(IPv4Address("91.149.100.0")),
            int(IPv4Address("91.149.100.255")),
            AsnInfo(64501, "BY", "BY-MISSING"),
        ),
        (
            int(IPv4Address("1.0.0.0")),
            int(IPv4Address("1.0.0.255")),
            AsnInfo(13335, "AU", "CLOUDFLARE-1"),
        ),
    ]


@pytest.fixture
def asn_index(
    sample_asn_rows: list[tuple[int, int, AsnInfo]],
    cdn_config: CdnAsnConfig,
) -> AsnIndex:
    return AsnIndex(sample_asn_rows, cdn=cdn_config)


@pytest.fixture
def dns_settings() -> DnsSettings:
    return DnsSettings(
        resolvers=["1.1.1.1", "8.8.8.8"],
        query_timeout_sec=1.0,
        concurrency=4,
        cache_ttl_days_dedicated=7,
        cache_ttl_days_cdn=0,
        max_ips_per_domain=4,
    )


@pytest.fixture
def settings(tmp_path: Path, dns_settings: DnsSettings) -> Settings:
    cache_dir = tmp_path / ".cache"
    return Settings(
        sources=SourcesSettings(
            base_by_primary="https://example.test/primary.txt",
            base_by_fallback="https://example.test/fallback.txt",
            min_base_prefixes=2,
            iptoasn_v4_u32_url="https://example.test/ip2asn.tsv.gz",
            http_timeout_sec=5.0,
        ),
        cache=CacheSettings(
            dir=str(cache_dir),
            dns_cache_file=str(cache_dir / "dns_cache.json"),
            iptoasn_file=str(cache_dir / "ip2asn-v4-u32.tsv.gz"),
            iptoasn_ttl_hours=24,
        ),
        dns=dns_settings,
        limits=LimitsSettings(max_routes=480, strict_limit=False),
    )


@pytest.fixture
def write_services(tmp_path: Path):
    def _write(files: dict[str, str]) -> Path:
        services = tmp_path / "services"
        services.mkdir(parents=True, exist_ok=True)
        for name, body in files.items():
            (services / name).write_text(body, encoding="utf-8")
        return services

    return _write
