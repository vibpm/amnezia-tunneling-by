"""Offline tests for DNS resolver cache policy (CDN TTL=0)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address
from pathlib import Path

from amnezia_by.models import DnsSettings
from amnezia_by.resolver import load_dns_cache, resolve_domains, save_dns_cache


def _settings(**overrides: object) -> DnsSettings:
    base: dict[str, object] = dict(
        resolvers=["1.1.1.1"],
        query_timeout_sec=1.0,
        concurrency=2,
        cache_ttl_days_dedicated=7,
        cache_ttl_days_cdn=0,
        max_ips_per_domain=4,
    )
    base.update(overrides)
    return DnsSettings.model_validate(base)


def test_cdn_ttl_zero_neither_reads_nor_writes_cdn_ips(tmp_path: Path) -> None:
    cache_path = tmp_path / "dns_cache.json"
    cdn_ip = "104.16.1.1"
    dedicated_ip = "5.255.0.10"
    now = datetime(2026, 1, 10, tzinfo=UTC)

    save_dns_cache(
        cache_path,
        {
            "site.by": {
                cdn_ip: (now - timedelta(days=1)).isoformat().replace("+00:00", "Z"),
                dedicated_ip: (now - timedelta(days=1))
                .isoformat()
                .replace("+00:00", "Z"),
            }
        },
    )

    def is_cdn(ip: IPv4Address) -> bool:
        return str(ip) == cdn_ip

    def resolve_fn(domain: str) -> set[IPv4Address]:
        assert domain == "site.by"
        return {IPv4Address(cdn_ip)}

    result = resolve_domains(
        ["site.by"],
        _settings(),
        cache_path,
        is_cdn,
        resolve_fn=resolve_fn,
        now=now,
    )

    assert set(result["site.by"]) == {
        IPv4Address(cdn_ip),
        IPv4Address(dedicated_ip),
    }

    stored = load_dns_cache(cache_path)
    assert cdn_ip not in stored.get("site.by", {})
    assert dedicated_ip in stored["site.by"]

    raw = cache_path.read_text(encoding="utf-8")
    assert cdn_ip not in raw


def test_cdn_cache_entry_ignored_when_ttl_zero(tmp_path: Path) -> None:
    cache_path = tmp_path / "dns_cache.json"
    cdn_ip = "104.16.2.2"
    now = datetime(2026, 1, 10, tzinfo=UTC)
    save_dns_cache(
        cache_path,
        {
            "cdn.by": {
                cdn_ip: now.isoformat().replace("+00:00", "Z"),
            }
        },
    )

    def is_cdn(ip: IPv4Address) -> bool:
        return True

    def resolve_fn(_domain: str) -> set[IPv4Address]:
        return set()

    result = resolve_domains(
        ["cdn.by"],
        _settings(),
        cache_path,
        is_cdn,
        resolve_fn=resolve_fn,
        now=now,
    )
    assert result["cdn.by"] == []
    assert cdn_ip not in json.loads(cache_path.read_text(encoding="utf-8")).get(
        "cdn.by", {}
    )


def test_dedicated_ttl_respected(tmp_path: Path) -> None:
    cache_path = tmp_path / "dns_cache.json"
    fresh_ip = "5.255.0.1"
    stale_ip = "5.255.0.2"
    now = datetime(2026, 1, 10, tzinfo=UTC)
    save_dns_cache(
        cache_path,
        {
            "host.by": {
                fresh_ip: (now - timedelta(days=2)).isoformat().replace("+00:00", "Z"),
                stale_ip: (now - timedelta(days=10)).isoformat().replace("+00:00", "Z"),
            }
        },
    )

    def is_cdn(_ip: IPv4Address) -> bool:
        return False

    def resolve_fn(_domain: str) -> set[IPv4Address]:
        return set()

    result = resolve_domains(
        ["host.by"],
        _settings(cache_ttl_days_dedicated=7),
        cache_path,
        is_cdn,
        resolve_fn=resolve_fn,
        now=now,
    )
    assert result["host.by"] == [IPv4Address(fresh_ip)]


def test_max_ips_per_domain_deterministic(tmp_path: Path) -> None:
    cache_path = tmp_path / "dns_cache.json"
    now = datetime(2026, 1, 10, tzinfo=UTC)

    def is_cdn(_ip: IPv4Address) -> bool:
        return False

    def resolve_fn(_domain: str) -> set[IPv4Address]:
        return {
            IPv4Address("5.255.0.5"),
            IPv4Address("5.255.0.1"),
            IPv4Address("5.255.0.9"),
            IPv4Address("5.255.0.3"),
            IPv4Address("5.255.0.7"),
        }

    result = resolve_domains(
        ["many.by"],
        _settings(max_ips_per_domain=3),
        cache_path,
        is_cdn,
        resolve_fn=resolve_fn,
        now=now,
    )
    assert result["many.by"] == [
        IPv4Address("5.255.0.1"),
        IPv4Address("5.255.0.3"),
        IPv4Address("5.255.0.5"),
    ]


def test_no_cache_skips_disk(tmp_path: Path) -> None:
    cache_path = tmp_path / "dns_cache.json"
    cache_path.write_text("{}", encoding="utf-8")

    def is_cdn(_ip: IPv4Address) -> bool:
        return False

    def resolve_fn(_domain: str) -> set[IPv4Address]:
        return {IPv4Address("5.255.0.50")}

    result = resolve_domains(
        ["x.by"],
        _settings(),
        cache_path,
        is_cdn,
        no_cache=True,
        resolve_fn=resolve_fn,
        now=datetime(2026, 1, 10, tzinfo=UTC),
    )
    assert result["x.by"] == [IPv4Address("5.255.0.50")]
    assert cache_path.read_text(encoding="utf-8") == "{}"
