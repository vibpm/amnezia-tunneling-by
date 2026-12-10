"""Shared test helpers (importable without relying on conftest)."""

from __future__ import annotations

import gzip
from ipaddress import IPv4Address

from amnezia_by.models import Priority, ServiceEntry


def make_ip2asn_bytes(rows: list[tuple[int, int, int, str, str]]) -> bytes:
    """Build gzipped ip2asn-v4-u32 TSV from ``(start, end, asn, cc, desc)``."""
    lines = [f"{start}\t{end}\t{asn}\t{cc}\t{desc}" for start, end, asn, cc, desc in rows]
    return gzip.compress("\n".join(lines).encode("utf-8") + b"\n")


def u32(ip: str) -> int:
    return int(IPv4Address(ip))


def make_service(
    *,
    service_id: str = "svc",
    name: str = "Service",
    category: str = "other",
    priority: Priority = Priority.MEDIUM,
    pin_cdn_ips: bool = True,
    domains: list[str] | None = None,
    extra_cidrs: list[str] | None = None,
    extra_ips: list[str] | None = None,
) -> ServiceEntry:
    return ServiceEntry(
        id=service_id,
        name=name,
        category=category,  # type: ignore[arg-type]
        priority=priority,
        pin_cdn_ips=pin_cdn_ips,
        domains=domains or [f"{service_id}.by"],
        extra_cidrs=extra_cidrs or [],
        extra_ips=extra_ips or [],
    )
