"""iptoasn database loader, O(log N) lookup, and CDN ASN helpers."""

from __future__ import annotations

import gzip
import logging
import time
from bisect import bisect_right
from collections.abc import Callable, Iterable
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

import httpx

from amnezia_by.models import AsnInfo, CacheSettings, CdnAsnConfig, SourcesSettings

logger = logging.getLogger(__name__)

FetchBytesFn = Callable[[str], bytes]


class AsnIndex:
    """Sorted IP-range index for ``bisect_right`` ASN lookups."""

    __slots__ = ("_starts", "_ends", "_infos", "_cdn_asns")

    def __init__(
        self,
        rows: Iterable[tuple[int, int, AsnInfo]],
        cdn: CdnAsnConfig | None = None,
    ) -> None:
        sorted_rows = sorted(rows, key=lambda item: item[0])
        self._starts: list[int] = [start for start, _end, _info in sorted_rows]
        self._ends: list[int] = [end for _start, end, _info in sorted_rows]
        self._infos: list[AsnInfo] = [info for _start, _end, info in sorted_rows]
        self._cdn_asns: set[int] = (
            set(cdn.shared_cloud_or_cdn) if cdn is not None else set()
        )

    def __len__(self) -> int:
        return len(self._starts)

    def lookup(self, ip: IPv4Address) -> AsnInfo | None:
        key = int(ip)
        idx = bisect_right(self._starts, key) - 1
        if idx < 0:
            return None
        if self._starts[idx] <= key <= self._ends[idx]:
            return self._infos[idx]
        return None

    def is_cdn_asn(self, asn: int) -> bool:
        return asn in self._cdn_asns

    def is_cdn_ip(self, ip: IPv4Address) -> bool:
        info = self.lookup(ip)
        return info is not None and self.is_cdn_asn(info.asn)

    def extra_cidr_hits_cdn(self, network: IPv4Network) -> AsnInfo | None:
        """Return first CDN ASN overlapping ``network``, else ``None``."""
        if not self._cdn_asns or not self._starts:
            return None
        cidr_start = int(network.network_address)
        cidr_end = int(network.broadcast_address)
        # First range whose start is <= cidr_end; walk while ranges may overlap.
        idx = bisect_right(self._starts, cidr_end) - 1
        if idx < 0:
            idx = 0
        # Walk left to the first possible overlapping row, then scan forward.
        while idx > 0 and self._ends[idx - 1] >= cidr_start:
            idx -= 1
        n = len(self._starts)
        while idx < n and self._starts[idx] <= cidr_end:
            if self._ends[idx] >= cidr_start and self.is_cdn_asn(self._infos[idx].asn):
                return self._infos[idx]
            idx += 1
        return None


def parse_ip2asn_tsv(data: bytes, *, gzipped: bool = True) -> list[tuple[int, int, AsnInfo]]:
    """Parse ``ip2asn-v4-u32.tsv[.gz]`` into ``(start_u32, end_u32, AsnInfo)`` rows."""
    raw = gzip.decompress(data) if gzipped else data
    text = raw.decode("utf-8", errors="replace")
    rows: list[tuple[int, int, AsnInfo]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        try:
            start = int(parts[0])
            end = int(parts[1])
            asn = int(parts[2])
        except ValueError:
            continue
        if start < 0 or end < start:
            continue
        country = parts[3].strip().upper()
        description = parts[4].strip()
        rows.append((start, end, AsnInfo(asn=asn, country=country, as_description=description)))
    return rows


def _default_fetch_bytes(url: str, *, timeout: float, retries: int = 3) -> bytes:
    last_exc: BaseException | None = None
    for attempt in range(1, retries + 1):
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                response = client.get(url)
                response.raise_for_status()
                return response.content
        except (httpx.HTTPError, OSError) as exc:
            last_exc = exc
            logger.warning(
                "iptoasn fetch attempt %s/%s failed for %s: %s",
                attempt,
                retries,
                url,
                exc,
            )
    assert last_exc is not None
    raise RuntimeError(f"failed to fetch iptoasn database {url}: {last_exc}") from last_exc


def _cache_is_fresh(path: Path, ttl_hours: int) -> bool:
    if not path.is_file():
        return False
    age_sec = time.time() - path.stat().st_mtime
    return age_sec <= ttl_hours * 3600


def load_asn_index(
    sources: SourcesSettings,
    cache: CacheSettings,
    cdn: CdnAsnConfig,
    *,
    no_cache: bool = False,
    fetch_bytes: FetchBytesFn | None = None,
    gzipped: bool = True,
) -> AsnIndex:
    """Load (and optionally cache) the iptoasn DB, then build ``AsnIndex``."""
    cache_path = Path(cache.iptoasn_file)
    cache_path.parent.mkdir(parents=True, exist_ok=True)

    data: bytes | None = None
    if not no_cache and _cache_is_fresh(cache_path, cache.iptoasn_ttl_hours):
        logger.info("using cached iptoasn database at %s", cache_path)
        data = cache_path.read_bytes()
    else:
        logger.info("downloading iptoasn database from %s", sources.iptoasn_v4_u32_url)
        if fetch_bytes is not None:
            data = fetch_bytes(sources.iptoasn_v4_u32_url)
        else:
            data = _default_fetch_bytes(
                sources.iptoasn_v4_u32_url,
                timeout=sources.http_timeout_sec,
            )
        if not no_cache:
            cache_path.write_bytes(data)

    rows = parse_ip2asn_tsv(data, gzipped=gzipped)
    if not rows:
        raise RuntimeError("iptoasn database parsed to zero rows")
    return AsnIndex(rows, cdn=cdn)


def validate_extra_cidrs_not_cdn(
    networks: Iterable[IPv4Network],
    index: AsnIndex,
) -> None:
    """Fail if any ``extra_cidrs`` network overlaps a CDN/cloud ASN."""
    for network in networks:
        hit = index.extra_cidr_hits_cdn(network)
        if hit is not None:
            raise ValueError(
                f"extra_cidrs {network} overlaps CDN/cloud ASN "
                f"{hit.asn} ({hit.as_description})"
            )


def is_cdn_asn(asn: int, cdn: CdnAsnConfig) -> bool:
    return cdn.contains(asn)


def is_cdn_ip(ip: IPv4Address, index: AsnIndex) -> bool:
    return index.is_cdn_ip(ip)


__all__ = [
    "AsnIndex",
    "FetchBytesFn",
    "is_cdn_asn",
    "is_cdn_ip",
    "load_asn_index",
    "parse_ip2asn_tsv",
    "validate_extra_cidrs_not_cdn",
]
