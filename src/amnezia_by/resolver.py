"""Parallel DNS A-record resolution with CDN-aware disk cache."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address
from pathlib import Path

import dns.exception
import dns.resolver

from amnezia_by.models import DnsIpObservation, DnsSettings

logger = logging.getLogger(__name__)

IsCdnIpFn = Callable[[IPv4Address], bool]
ResolveDomainFn = Callable[[str], set[IPv4Address]]

# domain -> ip_str -> last_seen_utc ISO string
DnsCacheStore = dict[str, dict[str, str]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _parse_utc(value: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_dns_cache(path: Path) -> DnsCacheStore:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("failed to read DNS cache %s: %s", path, exc)
        return {}
    if not isinstance(raw, dict):
        return {}
    store: DnsCacheStore = {}
    for domain, payload in raw.items():
        if not isinstance(domain, str) or not isinstance(payload, dict):
            continue
        ip_map: dict[str, str] = {}
        for ip_str, meta in payload.items():
            if isinstance(meta, str):
                ip_map[ip_str] = meta
            elif isinstance(meta, dict) and isinstance(meta.get("last_seen_utc"), str):
                ip_map[ip_str] = meta["last_seen_utc"]
        if ip_map:
            store[domain] = ip_map
    return store


def save_dns_cache(path: Path, store: DnsCacheStore) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Stable key order for deterministic diffs when inspected manually.
    ordered: dict[str, dict[str, str]] = {
        domain: dict(sorted(ips.items())) for domain, ips in sorted(store.items())
    }
    path.write_text(
        json.dumps(ordered, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _resolve_domain_dnspython(
    domain: str,
    resolvers: list[str],
    timeout: float,
) -> set[IPv4Address]:
    ips: set[IPv4Address] = set()
    for nameserver in resolvers:
        resolver = dns.resolver.Resolver(configure=False)
        resolver.nameservers = [nameserver]
        resolver.lifetime = timeout
        resolver.timeout = timeout
        try:
            answer = resolver.resolve(domain, "A")
        except (
            dns.exception.DNSException,
            TimeoutError,
            OSError,
        ):
            continue
        for rdata in answer:
            try:
                ips.add(IPv4Address(str(rdata.address)))
            except ValueError:
                continue
    return ips


def _select_ips(
    observations: list[DnsIpObservation],
    *,
    max_ips: int,
) -> list[IPv4Address]:
    """Keep up to ``max_ips`` by last_seen DESC, then IP ASC."""

    def sort_key(obs: DnsIpObservation) -> tuple[float, int]:
        parsed = _parse_utc(obs.last_seen_utc)
        ts = parsed.timestamp() if parsed is not None else 0.0
        return (-ts, int(obs.ip))

    ordered = sorted(observations, key=sort_key)
    return [obs.ip for obs in ordered[:max_ips]]


def resolve_domains(
    domains: list[str],
    dns_settings: DnsSettings,
    cache_path: Path,
    is_cdn_ip: IsCdnIpFn,
    *,
    no_cache: bool = False,
    resolve_fn: ResolveDomainFn | None = None,
    now: datetime | None = None,
) -> dict[str, list[IPv4Address]]:
    """Resolve A records for ``domains`` with CDN-aware cache policy.

    When ``cache_ttl_days_cdn == 0``, IPs for which ``is_cdn_ip(ip)`` is true
    are never read from or written to ``cache_path``. Non-CDN IPs use
    ``cache_ttl_days_dedicated``.
    """
    now_dt = now or _utc_now()
    now_str = _format_utc(now_dt)
    dedicated_ttl = timedelta(days=dns_settings.cache_ttl_days_dedicated)
    cdn_ttl_days = dns_settings.cache_ttl_days_cdn
    cdn_ttl = timedelta(days=cdn_ttl_days)
    ban_cdn_cache = cdn_ttl_days == 0

    cache_store: DnsCacheStore = {}
    if not no_cache:
        cache_store = load_dns_cache(cache_path)

    unique_domains = list(dict.fromkeys(domains))
    live_results: dict[str, set[IPv4Address]] = {d: set() for d in unique_domains}

    def _query(domain: str) -> tuple[str, set[IPv4Address]]:
        if resolve_fn is not None:
            return domain, resolve_fn(domain)
        return domain, _resolve_domain_dnspython(
            domain,
            dns_settings.resolvers,
            dns_settings.query_timeout_sec,
        )

    if unique_domains:
        workers = min(dns_settings.concurrency, len(unique_domains))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_query, domain) for domain in unique_domains]
            for fut in as_completed(futures):
                domain, ips = fut.result()
                live_results[domain] = ips

    out: dict[str, list[IPv4Address]] = {}
    new_cache: DnsCacheStore = {}

    for domain in unique_domains:
        observations: dict[IPv4Address, str] = {}

        # Merge live answers.
        for ip in live_results.get(domain, set()):
            if not ip.is_global:
                continue
            is_cdn = is_cdn_ip(ip)
            if ban_cdn_cache and is_cdn:
                # Fresh-only CDN path: keep in memory, never touch cache.
                observations[ip] = now_str
                continue
            observations[ip] = now_str

        # Merge eligible cache entries.
        if not no_cache:
            for ip_str, last_seen in cache_store.get(domain, {}).items():
                try:
                    ip = IPv4Address(ip_str)
                except ValueError:
                    continue
                if not ip.is_global:
                    continue
                is_cdn = is_cdn_ip(ip)
                if ban_cdn_cache and is_cdn:
                    continue
                parsed = _parse_utc(last_seen)
                if parsed is None:
                    continue
                age = now_dt - parsed
                ttl = cdn_ttl if is_cdn else dedicated_ttl
                if age > ttl:
                    continue
                # Prefer fresher live timestamp if already present.
                observations.setdefault(ip, last_seen)

        obs_list = [
            DnsIpObservation(ip=ip, last_seen_utc=ts) for ip, ts in observations.items()
        ]
        selected = _select_ips(obs_list, max_ips=dns_settings.max_ips_per_domain)
        out[domain] = selected

        # Persist only cache-eligible IPs.
        persist: dict[str, str] = {}
        for ip, ts in observations.items():
            is_cdn = is_cdn_ip(ip)
            if ban_cdn_cache and is_cdn:
                continue
            persist[str(ip)] = ts
        if persist:
            new_cache[domain] = persist

    if not no_cache:
        # Preserve unrelated cached domains (not in this resolve batch).
        for domain, ip_map in cache_store.items():
            if domain in new_cache:
                continue
            kept: dict[str, str] = {}
            for ip_str, last_seen in ip_map.items():
                try:
                    ip = IPv4Address(ip_str)
                except ValueError:
                    continue
                if ban_cdn_cache and is_cdn_ip(ip):
                    continue
                parsed = _parse_utc(last_seen)
                if parsed is None:
                    continue
                is_cdn = is_cdn_ip(ip)
                ttl = cdn_ttl if is_cdn else dedicated_ttl
                if now_dt - parsed <= ttl:
                    kept[ip_str] = last_seen
            if kept:
                new_cache[domain] = kept
        save_dns_cache(cache_path, new_cache)

    return out


__all__ = [
    "IsCdnIpFn",
    "ResolveDomainFn",
    "load_dns_cache",
    "resolve_domains",
    "save_dns_cache",
]
