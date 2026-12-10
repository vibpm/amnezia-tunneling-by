"""Deterministic export of BuildResult into dist/ artifacts."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from ipaddress import IPv4Network
from pathlib import Path
from typing import Any

from amnezia_by.models import BuildResult, BuildStats

DESKTOP_JSON = "amnezia-by-desktop.json"
IOS_JSON = "amnezia-by-ios.json"
CIDR_ONLY_JSON = "amnezia-by-cidr-only.json"
EXTRA_CIDR_TXT = "extra/by-cidr.txt"
EXTRA_DOMAINS_TXT = "extra/by-domains.txt"
STATS_JSON = "stats.json"

# SHA-256 is recorded for these five artifacts (not for stats.json itself).
HASHED_ARTIFACTS: tuple[str, ...] = (
    DESKTOP_JSON,
    IOS_JSON,
    CIDR_ONLY_JSON,
    EXTRA_CIDR_TXT,
    EXTRA_DOMAINS_TXT,
)


def format_json_ip(network: IPv4Network) -> str:
    """JSON IP/CIDR string: bare IPv4 for /32, CIDR mask otherwise."""
    if network.prefixlen == 32:
        return str(network.network_address)
    return str(network)


def format_cidr_line(network: IPv4Network) -> str:
    """Always include the mask (``/32`` and ``/XX``)."""
    return str(network)


def sort_networks(networks: Sequence[IPv4Network]) -> list[IPv4Network]:
    return sorted(networks, key=lambda net: (int(net.network_address), net.prefixlen))


def _desktop_entries(networks: Sequence[IPv4Network]) -> list[dict[str, str]]:
    return [{"hostname": format_json_ip(net), "ip": ""} for net in sort_networks(networks)]


def _ios_entries(networks: Sequence[IPv4Network]) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for idx, net in enumerate(sort_networks(networks), start=1):
        entries.append(
            {
                "hostname": f"by-{idx:04d}.invalid",
                "ip": format_json_ip(net),
            }
        )
    return entries


def _dumps_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _write_text(path: Path, content: str) -> str:
    """Write UTF-8 text and return lowercase hex SHA-256 of the exact bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8")
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def export_build_result(result: BuildResult, output_dir: Path | str) -> BuildStats:
    """Serialize ``result`` into canonical dist artifacts under ``output_dir``.

    Does **not** create ``amnezia-by-domains.json``.
    Updates ``result.stats.artifact_sha256`` and writes ``stats.json``.
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "extra").mkdir(parents=True, exist_ok=True)

    desktop_body = _dumps_json(_desktop_entries(result.routes))
    ios_body = _dumps_json(_ios_entries(result.routes))
    cidr_only_body = _dumps_json(_desktop_entries(result.tier0_routes))

    cidr_lines = [format_cidr_line(net) for net in sort_networks(result.routes)]
    cidr_txt = "\n".join(cidr_lines) + ("\n" if cidr_lines else "")

    domains = sorted(set(result.domains))
    domains_txt = "\n".join(domains) + ("\n" if domains else "")

    sha256: dict[str, str] = {
        DESKTOP_JSON: _write_text(out / DESKTOP_JSON, desktop_body),
        IOS_JSON: _write_text(out / IOS_JSON, ios_body),
        CIDR_ONLY_JSON: _write_text(out / CIDR_ONLY_JSON, cidr_only_body),
        EXTRA_CIDR_TXT: _write_text(out / EXTRA_CIDR_TXT, cidr_txt),
        EXTRA_DOMAINS_TXT: _write_text(out / EXTRA_DOMAINS_TXT, domains_txt),
    }

    stats = result.stats
    stats.artifact_sha256 = dict(sha256)
    stats_body = _dumps_json(stats.to_dict())
    _write_text(out / STATS_JSON, stats_body)

    # Guardrail: never emit the forbidden domains JSON artifact.
    forbidden = out / "amnezia-by-domains.json"
    if forbidden.exists():
        forbidden.unlink()

    return stats


__all__ = [
    "CIDR_ONLY_JSON",
    "DESKTOP_JSON",
    "EXTRA_CIDR_TXT",
    "EXTRA_DOMAINS_TXT",
    "HASHED_ARTIFACTS",
    "IOS_JSON",
    "STATS_JSON",
    "export_build_result",
    "format_cidr_line",
    "format_json_ip",
    "sort_networks",
]
