"""Offline tests for service catalog loading and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from amnezia_by.asn import AsnIndex
from amnezia_by.catalog import collect_domains, load_catalog
from amnezia_by.models import AsnInfo, BlacklistConfig, CdnAsnConfig, normalize_domain
from tests.helpers import u32


def test_normalize_bel_idn_to_punycode() -> None:
    assert normalize_domain("пример.бел") == "xn--e1afmkfd.xn--90ais"
    assert normalize_domain("HTTPS://Example.BY/path") == "example.by"


def test_category_must_match_filename(write_services) -> None:
    services = write_services(
        {
            "banks.yaml": """
- id: wrongcat
  name: Wrong
  category: gov
  domains: [wrong.by]
""",
            "gov.yaml": "[]",
            "marketplaces.yaml": "[]",
            "telecom.yaml": "[]",
            "transport.yaml": "[]",
            "media.yaml": "[]",
            "other.yaml": "[]",
        }
    )
    with pytest.raises(ValueError, match="category mismatch"):
        load_catalog(services)


def test_duplicate_id_fails(write_services) -> None:
    services = write_services(
        {
            "banks.yaml": """
- id: same-id
  name: A
  category: banks
  domains: [a.by]
""",
            "gov.yaml": """
- id: same-id
  name: B
  category: gov
  domains: [b.by]
""",
            "marketplaces.yaml": "[]",
            "telecom.yaml": "[]",
            "transport.yaml": "[]",
            "media.yaml": "[]",
            "other.yaml": "[]",
        }
    )
    with pytest.raises(ValueError, match="duplicate service id"):
        load_catalog(services)


def test_punycode_unicode_domain_duplicate_fails(write_services) -> None:
    # Unicode .бел and its Punycode form must collide after normalization.
    services = write_services(
        {
            "other.yaml": """
- id: unicode-bel
  name: Unicode
  category: other
  domains:
    - пример.бел
- id: puny-bel
  name: Puny
  category: other
  domains:
    - xn--e1afmkfd.xn--90ais
""",
            "banks.yaml": "[]",
            "gov.yaml": "[]",
            "marketplaces.yaml": "[]",
            "telecom.yaml": "[]",
            "transport.yaml": "[]",
            "media.yaml": "[]",
        }
    )
    with pytest.raises(ValueError, match="duplicate domain"):
        load_catalog(services)


def test_blacklist_domains_excluded(write_services) -> None:
    services = write_services(
        {
            "other.yaml": """
- id: keep
  name: Keep
  category: other
  domains:
    - keep.by
    - drop.by
""",
            "banks.yaml": "[]",
            "gov.yaml": "[]",
            "marketplaces.yaml": "[]",
            "telecom.yaml": "[]",
            "transport.yaml": "[]",
            "media.yaml": "[]",
        }
    )
    blacklist = BlacklistConfig(domains=["drop.by"], cidrs=[])
    entries = load_catalog(services, blacklist=blacklist)
    assert len(entries) == 1
    assert entries[0].domains == ["keep.by"]
    assert collect_domains(entries) == ["keep.by"]


def test_extra_cidrs_on_cdn_asn_fails_validate(write_services) -> None:
    services = write_services(
        {
            "other.yaml": """
- id: cdn-cidr
  name: CDN
  category: other
  domains: [cdn.by]
  extra_cidrs: ["104.16.0.0/24"]
""",
            "banks.yaml": "[]",
            "gov.yaml": "[]",
            "marketplaces.yaml": "[]",
            "telecom.yaml": "[]",
            "transport.yaml": "[]",
            "media.yaml": "[]",
        }
    )
    index = AsnIndex(
        [
            (
                u32("104.16.0.0"),
                u32("104.16.255.255"),
                AsnInfo(13335, "US", "CLOUDFLARENET"),
            )
        ],
        cdn=CdnAsnConfig(shared_cloud_or_cdn={13335: "Cloudflare"}),
    )
    with pytest.raises(ValueError, match="overlaps CDN"):
        load_catalog(services, asn_index=index)


def test_load_real_seed_catalog_unique_ids(tmp_path: Path) -> None:
    """Sanity: repository seed data/services loads without uniqueness errors."""
    root = Path(__file__).resolve().parents[1]
    services_dir = root / "data" / "services"
    if not services_dir.is_dir():
        pytest.skip("seed catalog missing")
    entries = load_catalog(services_dir)
    assert len(entries) >= 50
    ids = [e.id for e in entries]
    assert len(ids) == len(set(ids))
