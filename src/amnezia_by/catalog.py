"""Service catalog loader and cross-file uniqueness validation."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from amnezia_by.asn import AsnIndex, validate_extra_cidrs_not_cdn
from amnezia_by.models import BlacklistConfig, Category, ServiceEntry

logger = logging.getLogger(__name__)

ALLOWED_SERVICE_FILES: dict[str, Category] = {
    "banks.yaml": Category.BANKS,
    "gov.yaml": Category.GOV,
    "marketplaces.yaml": Category.MARKETPLACES,
    "telecom.yaml": Category.TELECOM,
    "transport.yaml": Category.TRANSPORT,
    "media.yaml": Category.MEDIA,
    "other.yaml": Category.OTHER,
}

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SERVICES_DIR = ROOT / "data" / "services"


def _load_yaml_list(path: Path) -> list[Any]:
    if not path.is_file():
        raise FileNotFoundError(f"service catalog file not found: {path}")
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if data is None:
        return []
    if not isinstance(data, list):
        raise ValueError(f"service catalog must be a YAML list: {path}")
    return data


def load_catalog(
    services_dir: Path | None = None,
    *,
    blacklist: BlacklistConfig | None = None,
    asn_index: AsnIndex | None = None,
) -> list[ServiceEntry]:
    """Load all ``data/services/*.yaml`` entries with global uniqueness checks.

    * ``category`` must match the filename stem.
    * ``id`` and Punycode-normalized domains must be globally unique.
    * Domains present in ``blacklist.domains`` are stripped.
    * When ``asn_index`` is provided, ``extra_cidrs`` must not hit CDN ASNs.
    """
    base = services_dir or DEFAULT_SERVICES_DIR
    if not base.is_dir():
        raise FileNotFoundError(f"services directory not found: {base}")

    blocked_domains = set(blacklist.domains) if blacklist is not None else set()
    entries: list[ServiceEntry] = []
    seen_ids: dict[str, Path] = {}
    seen_domains: dict[str, tuple[str, Path]] = {}

    for filename, expected_category in sorted(ALLOWED_SERVICE_FILES.items()):
        path = base / filename
        if not path.exists():
            logger.warning("optional catalog file missing: %s", path)
            continue
        raw_items = _load_yaml_list(path)
        for idx, raw in enumerate(raw_items):
            try:
                entry = ServiceEntry.model_validate(raw)
            except ValidationError as exc:
                raise ValueError(
                    f"invalid service entry in {path} at index {idx}: {exc}"
                ) from exc

            if entry.category != expected_category:
                raise ValueError(
                    f"category mismatch in {path}: entry {entry.id!r} has "
                    f"category={entry.category.value!r}, expected "
                    f"{expected_category.value!r}"
                )

            if entry.id in seen_ids:
                raise ValueError(
                    f"duplicate service id {entry.id!r}: "
                    f"{seen_ids[entry.id]} and {path}"
                )
            seen_ids[entry.id] = path

            kept_domains: list[str] = []
            for domain in entry.domains:
                if domain in blocked_domains:
                    logger.info(
                        "dropping blacklisted domain %s from service %s",
                        domain,
                        entry.id,
                    )
                    continue
                if domain in seen_domains:
                    other_id, other_path = seen_domains[domain]
                    raise ValueError(
                        f"duplicate domain {domain!r} in services "
                        f"{other_id!r} ({other_path}) and {entry.id!r} ({path})"
                    )
                seen_domains[domain] = (entry.id, path)
                kept_domains.append(domain)

            if not kept_domains:
                logger.warning(
                    "service %s has no domains left after blacklist filter; skipping",
                    entry.id,
                )
                continue

            if asn_index is not None and entry.extra_cidrs:
                validate_extra_cidrs_not_cdn(entry.extra_cidrs, asn_index)

            # Rebuild with filtered domains (preserve other validated fields).
            filtered = entry.model_copy(update={"domains": kept_domains})
            entries.append(filtered)

    return entries


def collect_domains(entries: list[ServiceEntry]) -> list[str]:
    """Deterministic sorted unique domain list (already Punycode-normalized)."""
    domains = {domain for entry in entries for domain in entry.domains}
    return sorted(domains)


__all__ = [
    "ALLOWED_SERVICE_FILES",
    "DEFAULT_SERVICES_DIR",
    "collect_domains",
    "load_catalog",
]
