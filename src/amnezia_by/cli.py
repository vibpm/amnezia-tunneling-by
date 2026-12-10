"""Typer CLI: validate, build, stats."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Annotated, Any

import typer

from amnezia_by import __version__
from amnezia_by.asn import load_asn_index
from amnezia_by.builder import build_routes
from amnezia_by.catalog import collect_domains, load_catalog
from amnezia_by.config import DEFAULT_CONFIG_DIR, load_all_configs
from amnezia_by.exporter import STATS_JSON, export_build_result
from amnezia_by.geoip import load_tier0
from amnezia_by.models import DnsSettings
from amnezia_by.resolver import resolve_domains

app = typer.Typer(
    name="amnezia-by",
    help="Belarus split-tunnel route generator for AmneziaVPN.",
    no_args_is_help=True,
)

ROOT = Path(__file__).resolve().parents[2]


def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )


def _resolve_path(path: Path) -> Path:
    return path if path.is_absolute() else (ROOT / path)


def _print_ok(message: str) -> None:
    typer.echo(message)


def _fail(message: str, code: int = 1) -> None:
    typer.secho(message, fg=typer.colors.RED, err=True)
    raise typer.Exit(code)


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option("--version", help="Show version and exit."),
    ] = False,
) -> None:
    """amnezia-by CLI."""
    if version:
        typer.echo(__version__)
        raise typer.Exit(0)


@app.command("validate")
def validate_cmd(
    skip_asn: Annotated[
        bool,
        typer.Option(
            "--skip-asn",
            help="Skip iptoasn download; validate YAML/catalog only (offline).",
        ),
    ] = False,
    config_dir: Annotated[
        Path,
        typer.Option("--config-dir", help="Directory with settings/cdn_asn/blacklist."),
    ] = DEFAULT_CONFIG_DIR,
    services_dir: Annotated[
        Path | None,
        typer.Option("--services-dir", help="Override data/services directory."),
    ] = None,
    verbose: Annotated[
        bool,
        typer.Option("--verbose", "-v", help="Debug logging."),
    ] = False,
) -> None:
    """Validate configs and the service catalog."""
    _setup_logging(verbose)
    cfg_dir = _resolve_path(config_dir)
    try:
        settings, cdn, blacklist = load_all_configs(cfg_dir)
    except (OSError, ValueError) as exc:
        _fail(f"config validation failed: {exc}")

    asn_index = None
    if not skip_asn:
        try:
            asn_index = load_asn_index(settings.sources, settings.cache, cdn)
        except Exception as exc:
            _fail(f"ASN index load failed: {exc}")

    svc_dir = _resolve_path(services_dir) if services_dir else None
    try:
        entries = load_catalog(svc_dir, blacklist=blacklist, asn_index=asn_index)
    except (OSError, ValueError) as exc:
        _fail(f"catalog validation failed: {exc}")

    domains = collect_domains(entries)
    mode = "YAML-only (--skip-asn)" if skip_asn else "full (including extra_cidrs ASN check)"
    _print_ok(
        f"OK: {len(entries)} services, {len(domains)} domains ({mode})."
    )


@app.command("build")
def build_cmd(
    strict: Annotated[
        bool,
        typer.Option(
            "--strict",
            help="Fail instead of trimming when route count exceeds max_routes.",
        ),
    ] = False,
    resolvers: Annotated[
        list[str] | None,
        typer.Option(
            "--resolvers",
            help="Override DNS resolver IPs (repeatable).",
        ),
    ] = None,
    no_cache: Annotated[
        bool,
        typer.Option("--no-cache", help="Ignore and do not update .cache files."),
    ] = False,
    output_dir: Annotated[
        Path,
        typer.Option("--output-dir", help="Artifact output directory."),
    ] = Path("dist"),
    config_dir: Annotated[
        Path,
        typer.Option("--config-dir", help="Directory with settings/cdn_asn/blacklist."),
    ] = DEFAULT_CONFIG_DIR,
    services_dir: Annotated[
        Path | None,
        typer.Option("--services-dir", help="Override data/services directory."),
    ] = None,
    verbose: Annotated[
        bool,
        typer.Option("--verbose", "-v", help="Debug logging."),
    ] = False,
) -> None:
    """Build split-tunnel artifacts into --output-dir (default: dist/)."""
    _setup_logging(verbose)
    cfg_dir = _resolve_path(config_dir)
    out_dir = _resolve_path(output_dir)

    try:
        settings, cdn, blacklist = load_all_configs(cfg_dir)
    except (OSError, ValueError) as exc:
        _fail(f"config load failed: {exc}")

    dns_settings = _maybe_override_resolvers(settings.dns, resolvers)
    use_strict = strict or settings.limits.strict_limit

    try:
        asn_index = load_asn_index(
            settings.sources,
            settings.cache,
            cdn,
            no_cache=no_cache,
        )
    except Exception as exc:
        _fail(f"ASN index load failed: {exc}")

    svc_dir = _resolve_path(services_dir) if services_dir else None
    try:
        services = load_catalog(svc_dir, blacklist=blacklist, asn_index=asn_index)
    except (OSError, ValueError) as exc:
        _fail(f"catalog load failed: {exc}")

    domains = collect_domains(services)

    try:
        tier0 = load_tier0(
            settings.sources,
            blacklist,
            max_routes=settings.limits.max_routes,
        )
    except Exception as exc:
        _fail(f"Tier 0 load failed: {exc}")

    try:
        resolved = resolve_domains(
            domains,
            dns_settings,
            Path(settings.cache.dns_cache_file),
            is_cdn_ip=asn_index.is_cdn_ip,
            no_cache=no_cache,
        )
    except Exception as exc:
        _fail(f"DNS resolve failed: {exc}")

    try:
        result = build_routes(
            tier0_nets=tier0,
            services=services,
            resolved=resolved,
            asn_index=asn_index,
            blacklist=blacklist,
            max_routes=settings.limits.max_routes,
            strict=use_strict,
            domains=domains,
        )
        stats = export_build_result(result, out_dir)
    except Exception as exc:
        _fail(f"build failed: {exc}")

    _print_build_summary(stats, out_dir)


@app.command("stats")
def stats_cmd(
    stats_file: Annotated[
        Path,
        typer.Option("--stats-file", help="Path to stats.json."),
    ] = Path("dist") / STATS_JSON,
) -> None:
    """Print a human-readable summary from dist/stats.json."""
    path = _resolve_path(stats_file)
    if not path.is_file():
        _fail(f"stats file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _fail(f"failed to read stats: {exc}")
    if not isinstance(data, dict):
        _fail("stats.json must contain a JSON object")
    _print_stats_summary(data)


def _maybe_override_resolvers(
    dns: DnsSettings,
    resolvers: list[str] | None,
) -> DnsSettings:
    if not resolvers:
        return dns
    return dns.model_copy(update={"resolvers": list(resolvers)})


def _print_build_summary(stats: Any, out_dir: Path) -> None:
    typer.echo("")
    typer.echo("Build complete")
    typer.echo(f"  output:              {out_dir}")
    typer.echo(f"  generated_at_utc:    {stats.generated_at_utc}")
    typer.echo(f"  Tier 0 (BY GeoIP):   {stats.tier0_count}")
    typer.echo(f"  Tier 1 (dedicated):  {stats.tier1_count}")
    typer.echo(f"  Tier 2 (CDN):        {stats.tier2_count}")
    typer.echo(f"  final routes:        {stats.final_routes}")
    typer.echo(f"  by_missing_geoip:    {stats.by_missing_geoip}")
    typer.echo(f"  dropped_cdn_unpinned:{stats.dropped_cdn_unpinned}")
    typer.echo(f"  truncated:           {stats.truncated}")
    if stats.truncated:
        typer.echo(f"  trimmed_count:       {stats.trimmed_count}")
    typer.echo("")


def _print_stats_summary(data: dict[str, Any]) -> None:
    typer.echo("amnezia-by stats")
    typer.echo(f"  generated_at_utc:     {data.get('generated_at_utc', '?')}")
    typer.echo(f"  Tier 0:               {data.get('tier0_count', '?')}")
    typer.echo(f"  Tier 1:               {data.get('tier1_count', '?')}")
    typer.echo(f"  Tier 2:               {data.get('tier2_count', '?')}")
    typer.echo(f"  final_routes:         {data.get('final_routes', '?')}")
    typer.echo(f"  by_missing_geoip:     {data.get('by_missing_geoip', '?')}")
    typer.echo(f"  external_dedicated:   {data.get('external_dedicated', '?')}")
    typer.echo(f"  dropped_cdn_unpinned: {data.get('dropped_cdn_unpinned', '?')}")
    typer.echo(f"  truncated:            {data.get('truncated', '?')}")
    typer.echo(f"  trimmed_count:        {data.get('trimmed_count', '?')}")
    trimmed = data.get("trimmed") or []
    if trimmed:
        typer.echo(f"  trimmed services:     {len(trimmed)}")
        for item in trimmed[:10]:
            if isinstance(item, dict):
                typer.echo(
                    f"    - {item.get('service_id', '?')}: {item.get('cidr', '?')}"
                )
        if len(trimmed) > 10:
            typer.echo(f"    ... and {len(trimmed) - 10} more")
    sha = data.get("artifact_sha256") or {}
    if isinstance(sha, dict) and sha:
        typer.echo("  artifact_sha256:")
        for name, digest in sorted(sha.items()):
            typer.echo(f"    {name}: {digest}")


# Re-export Settings for type checkers / tests that may patch config.
__all__ = ["app", "build_cmd", "stats_cmd", "validate_cmd"]


if __name__ == "__main__":
    app()
