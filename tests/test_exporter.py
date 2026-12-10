"""Offline tests for exporter formatting, hashes, and CLI smoke."""

from __future__ import annotations

import hashlib
import json
from ipaddress import IPv4Network
from pathlib import Path

from typer.testing import CliRunner

from amnezia_by.cli import app
from amnezia_by.exporter import (
    CIDR_ONLY_JSON,
    DESKTOP_JSON,
    EXTRA_CIDR_TXT,
    EXTRA_DOMAINS_TXT,
    HASHED_ARTIFACTS,
    IOS_JSON,
    STATS_JSON,
    export_build_result,
    format_cidr_line,
    format_json_ip,
)
from amnezia_by.models import BuildResult, BuildStats


def _sample_result() -> BuildResult:
    routes = [
        IPv4Network("178.124.128.0/17"),
        IPv4Network("104.21.45.12/32"),
        IPv4Network("91.149.100.1/32"),
    ]
    tier0 = [IPv4Network("178.124.128.0/17")]
    domains = [
        "example.by",
        "xn--90ais",  # .бел
        "bank.by",
    ]
    stats = BuildStats(
        generated_at_utc="2026-01-15T12:00:00Z",
        tier0_count=1,
        tier1_count=1,
        tier2_count=1,
        final_routes=3,
        by_missing_geoip=0,
        dropped_cdn_unpinned=0,
        truncated=False,
        trimmed_count=0,
    )
    return BuildResult(
        routes=routes,
        tier0_routes=tier0,
        domains=domains,
        stats=stats,
    )


def test_format_json_ip_bare_vs_cidr() -> None:
    assert format_json_ip(IPv4Network("104.21.45.12/32")) == "104.21.45.12"
    assert format_json_ip(IPv4Network("178.124.128.0/17")) == "178.124.128.0/17"
    assert format_cidr_line(IPv4Network("104.21.45.12/32")) == "104.21.45.12/32"


def test_export_json_bare_ip_vs_cidr_txt(tmp_path: Path) -> None:
    result = _sample_result()
    export_build_result(result, tmp_path)

    desktop = json.loads((tmp_path / DESKTOP_JSON).read_text(encoding="utf-8"))
    hostnames = [row["hostname"] for row in desktop]
    assert "104.21.45.12" in hostnames
    assert "91.149.100.1" in hostnames
    assert "178.124.128.0/17" in hostnames
    assert all("/32" not in row["hostname"] for row in desktop)
    assert all(row["ip"] == "" for row in desktop)

    # Sorted by (network_address, prefixlen).
    assert hostnames == sorted(
        hostnames,
        key=lambda h: (
            int(IPv4Network(h if "/" in h else f"{h}/32").network_address),
            IPv4Network(h if "/" in h else f"{h}/32").prefixlen,
        ),
    )

    cidr_lines = (tmp_path / EXTRA_CIDR_TXT).read_text(encoding="utf-8").splitlines()
    assert "104.21.45.12/32" in cidr_lines
    assert "91.149.100.1/32" in cidr_lines
    assert "178.124.128.0/17" in cidr_lines


def test_export_ios_format(tmp_path: Path) -> None:
    export_build_result(_sample_result(), tmp_path)
    ios = json.loads((tmp_path / IOS_JSON).read_text(encoding="utf-8"))
    assert ios[0]["hostname"] == "by-0001.invalid"
    assert ios[1]["hostname"] == "by-0002.invalid"
    assert ios[2]["hostname"] == "by-0003.invalid"
    assert all("ip" in row and row["ip"] for row in ios)
    assert all(row["hostname"].endswith(".invalid") for row in ios)
    # /32 bare in "ip" field.
    ips = [row["ip"] for row in ios]
    assert "104.21.45.12" in ips
    assert "178.124.128.0/17" in ips
    assert all("/32" not in ip for ip in ips)


def test_export_cidr_only_is_tier0(tmp_path: Path) -> None:
    export_build_result(_sample_result(), tmp_path)
    only = json.loads((tmp_path / CIDR_ONLY_JSON).read_text(encoding="utf-8"))
    assert only == [{"hostname": "178.124.128.0/17", "ip": ""}]


def test_export_domains_punycode_sorted_unique(tmp_path: Path) -> None:
    result = _sample_result()
    # Include Unicode .бел form in domains list to ensure Punycode already expected;
    # BuildResult domains should already be normalized — duplicate mixed case.
    result.domains = ["Банк.бел", "bank.by", "example.by", "bank.by"]
    # normalize via encode like catalog would — exporter sorts unique as-is;
    # simulate catalog output: Punycode for .бел
    from amnezia_by.models import normalize_domain

    result.domains = [normalize_domain(d) for d in result.domains]
    export_build_result(result, tmp_path)

    lines = (tmp_path / EXTRA_DOMAINS_TXT).read_text(encoding="utf-8").splitlines()
    assert lines == sorted(set(lines))
    assert "xn--80abvyz.xn--90ais" in lines or any(line.endswith(".xn--90ais") for line in lines)
    assert "bank.by" in lines
    assert "example.by" in lines
    # No raw Cyrillic TLD left.
    assert not any("бел" in line for line in lines)


def test_export_domains_bel_tld(tmp_path: Path) -> None:
    from amnezia_by.models import normalize_domain

    bel = normalize_domain("тест.бел")
    result = _sample_result()
    result.domains = [bel, "a.by"]
    export_build_result(result, tmp_path)
    text = (tmp_path / EXTRA_DOMAINS_TXT).read_text(encoding="utf-8")
    assert "xn--90ais" in text
    assert "бел" not in text


def test_stats_sha256_matches_files(tmp_path: Path) -> None:
    stats = export_build_result(_sample_result(), tmp_path)
    payload = json.loads((tmp_path / STATS_JSON).read_text(encoding="utf-8"))
    assert set(payload["artifact_sha256"]) == set(HASHED_ARTIFACTS)
    assert stats.artifact_sha256 == payload["artifact_sha256"]

    for rel, digest in payload["artifact_sha256"].items():
        raw = (tmp_path / rel).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == digest

    assert "generated_at_utc" in payload
    assert payload["tier0_count"] == 1
    assert payload["final_routes"] == 3
    assert (tmp_path / "amnezia-by-domains.json").exists() is False


def test_export_byte_deterministic(tmp_path: Path) -> None:
    result = _sample_result()
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    export_build_result(result, dir_a)
    export_build_result(result, dir_b)

    for rel in HASHED_ARTIFACTS:
        assert (dir_a / rel).read_bytes() == (dir_b / rel).read_bytes()
    # Same BuildResult → identical stats.json as well (timestamp frozen in fixture).
    assert (dir_a / STATS_JSON).read_bytes() == (dir_b / STATS_JSON).read_bytes()


def test_cli_validate_skip_asn() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["validate", "--skip-asn"])
    assert result.exit_code == 0, result.output
    assert "OK:" in result.output
    assert "skip-asn" in result.output.lower() or "YAML-only" in result.output


def test_cli_stats_reads_file(tmp_path: Path) -> None:
    export_build_result(_sample_result(), tmp_path)
    runner = CliRunner()
    result = runner.invoke(app, ["stats", "--stats-file", str(tmp_path / STATS_JSON)])
    assert result.exit_code == 0, result.output
    assert "final_routes" in result.output
    assert "Tier 0" in result.output
    assert "artifact_sha256" in result.output


def test_cli_stats_missing_file(tmp_path: Path) -> None:
    runner = CliRunner()
    missing = tmp_path / "nope.json"
    result = runner.invoke(app, ["stats", "--stats-file", str(missing)])
    assert result.exit_code != 0
