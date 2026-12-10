"""Pydantic v2 models and internal dataclasses for amnezia-by."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from ipaddress import IPv4Address, IPv4Network
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

_ID_RE = re.compile(r"^[a-z0-9_-]+$")
_SCHEME_RE = re.compile(r"^https?://", re.IGNORECASE)


class Priority(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Category(StrEnum):
    BANKS = "banks"
    GOV = "gov"
    MARKETPLACES = "marketplaces"
    TELECOM = "telecom"
    TRANSPORT = "transport"
    MEDIA = "media"
    OTHER = "other"


def normalize_domain(raw: str) -> str:
    """Lowercase, strip scheme/path/slash, convert IDN (.бел) to Punycode."""
    value = raw.strip().lower()
    value = _SCHEME_RE.sub("", value)
    value = value.split("/", 1)[0]
    value = value.rstrip(".")
    if not value:
        raise ValueError("domain must not be empty")
    try:
        return value.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError(f"invalid IDN domain: {raw!r}") from exc


# ---------------------------------------------------------------------------
# Settings (config/settings.yaml)
# ---------------------------------------------------------------------------


class SourcesSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_by_primary: str
    base_by_fallback: str
    min_base_prefixes: int = Field(ge=1)
    iptoasn_v4_u32_url: str
    http_timeout_sec: float = Field(gt=0)


class CacheSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dir: str
    dns_cache_file: str
    iptoasn_file: str
    iptoasn_ttl_hours: int = Field(ge=1)


class DnsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolvers: list[str] = Field(min_length=1)
    query_timeout_sec: float = Field(gt=0)
    concurrency: int = Field(ge=1)
    cache_ttl_days_dedicated: int = Field(ge=0)
    cache_ttl_days_cdn: int = Field(ge=0, le=1)
    max_ips_per_domain: int = Field(ge=1)

    @field_validator("resolvers")
    @classmethod
    def _validate_resolvers(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            ip = str(IPv4Address(item.strip()))
            cleaned.append(ip)
        return cleaned


class LimitsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_routes: int = Field(ge=1)
    strict_limit: bool = False


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: SourcesSettings
    cache: CacheSettings
    dns: DnsSettings
    limits: LimitsSettings


# ---------------------------------------------------------------------------
# CDN ASN + blacklist configs
# ---------------------------------------------------------------------------


class CdnAsnConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shared_cloud_or_cdn: dict[int, str] = Field(min_length=1)

    @field_validator("shared_cloud_or_cdn", mode="before")
    @classmethod
    def _coerce_asn_keys(cls, value: Any) -> dict[int, str]:
        if not isinstance(value, dict):
            raise TypeError("shared_cloud_or_cdn must be a mapping")
        result: dict[int, str] = {}
        for key, name in value.items():
            asn = int(key)
            if asn <= 0:
                raise ValueError(f"ASN must be positive, got {asn}")
            label = str(name).strip()
            if not label:
                raise ValueError(f"ASN {asn} name must not be empty")
            result[asn] = label
        return result

    def contains(self, asn: int) -> bool:
        return asn in self.shared_cloud_or_cdn


class BlacklistConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domains: list[str] = Field(default_factory=list)
    cidrs: list[IPv4Network] = Field(default_factory=list)

    @field_validator("domains", mode="before")
    @classmethod
    def _normalize_domains(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise TypeError("domains must be a list")
        return [normalize_domain(str(item)) for item in value]

    @field_validator("cidrs", mode="before")
    @classmethod
    def _parse_cidrs(cls, value: Any) -> list[IPv4Network]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise TypeError("cidrs must be a list")
        networks: list[IPv4Network] = []
        for item in value:
            if isinstance(item, IPv4Network):
                networks.append(item)
            else:
                networks.append(IPv4Network(str(item).strip(), strict=False))
        return networks


# ---------------------------------------------------------------------------
# Service catalog entry
# ---------------------------------------------------------------------------


class ServiceEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str
    name: str
    category: Category
    priority: Priority = Priority.MEDIUM
    pin_cdn_ips: bool = True
    domains: Annotated[list[str], Field(min_length=1)]
    extra_cidrs: list[IPv4Network] = Field(default_factory=list)
    extra_ips: list[IPv4Address] = Field(default_factory=list)
    notes: str | None = None

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _ID_RE.fullmatch(cleaned):
            raise ValueError(
                f"id must match [a-z0-9_-]+, got {value!r}"
            )
        return cleaned

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name must not be empty")
        return cleaned

    @field_validator("domains", mode="before")
    @classmethod
    def _normalize_domains(cls, value: Any) -> list[str]:
        if not isinstance(value, list) or not value:
            raise ValueError("domains must contain at least one domain")
        normalized = [normalize_domain(str(item)) for item in value]
        # Preserve order, drop intra-entry duplicates after Punycode normalize.
        seen: set[str] = set()
        unique: list[str] = []
        for domain in normalized:
            if domain not in seen:
                seen.add(domain)
                unique.append(domain)
        return unique

    @field_validator("extra_cidrs", mode="before")
    @classmethod
    def _parse_extra_cidrs(cls, value: Any) -> list[IPv4Network]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise TypeError("extra_cidrs must be a list")
        return [
            item
            if isinstance(item, IPv4Network)
            else IPv4Network(str(item).strip(), strict=False)
            for item in value
        ]

    @field_validator("extra_cidrs")
    @classmethod
    def _require_global_extra_cidrs(cls, value: list[IPv4Network]) -> list[IPv4Network]:
        for net in value:
            if net.version != 4:
                raise ValueError(f"extra_cidrs must be IPv4, got {net}")
            if not net.is_global:
                raise ValueError(f"extra_cidrs entry must be a global IPv4 network: {net}")
        return value

    @field_validator("extra_ips", mode="before")
    @classmethod
    def _parse_extra_ips(cls, value: Any) -> list[IPv4Address]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise TypeError("extra_ips must be a list")
        return [
            item if isinstance(item, IPv4Address) else IPv4Address(str(item).strip())
            for item in value
        ]

    @field_validator("extra_ips")
    @classmethod
    def _require_global_extra_ips(cls, value: list[IPv4Address]) -> list[IPv4Address]:
        for ip in value:
            if ip.version != 4:
                raise ValueError(f"extra_ips must be IPv4, got {ip}")
            if not ip.is_global:
                raise ValueError(f"extra_ips entry must be a global IPv4 address: {ip}")
        return value


# ---------------------------------------------------------------------------
# Internal build models
# ---------------------------------------------------------------------------

PRIORITY_RANK: dict[Priority, int] = {
    Priority.LOW: 0,
    Priority.MEDIUM: 1,
    Priority.HIGH: 2,
}


@dataclass(frozen=True, slots=True)
class AsnInfo:
    asn: int
    country: str
    as_description: str


@dataclass(frozen=True, slots=True)
class RouteItem:
    network: IPv4Network
    priority: Priority
    service_id: str


@dataclass(frozen=True, slots=True)
class DnsIpObservation:
    """Single A-record observation with last-seen timestamp (UTC ISO-8601)."""

    ip: IPv4Address
    last_seen_utc: str


@dataclass(slots=True)
class BuildStats:
    generated_at_utc: str = ""
    tier0_count: int = 0
    tier1_count: int = 0
    tier2_count: int = 0
    final_routes: int = 0
    by_missing_geoip: int = 0
    external_dedicated: int = 0
    dropped_cdn_unpinned: int = 0
    truncated: bool = False
    trimmed_count: int = 0
    trimmed: list[tuple[str, str]] = field(default_factory=list)
    artifact_sha256: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at_utc": self.generated_at_utc,
            "tier0_count": self.tier0_count,
            "tier1_count": self.tier1_count,
            "tier2_count": self.tier2_count,
            "final_routes": self.final_routes,
            "by_missing_geoip": self.by_missing_geoip,
            "external_dedicated": self.external_dedicated,
            "dropped_cdn_unpinned": self.dropped_cdn_unpinned,
            "truncated": self.truncated,
            "trimmed_count": self.trimmed_count,
            "trimmed": [{"service_id": sid, "cidr": cidr} for sid, cidr in self.trimmed],
            "artifact_sha256": dict(self.artifact_sha256),
        }


@dataclass(slots=True)
class BuildResult:
    """Unified build output before platform-specific export."""

    routes: list[IPv4Network]
    tier0_routes: list[IPv4Network]
    domains: list[str]
    stats: BuildStats
