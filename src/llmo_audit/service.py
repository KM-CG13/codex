from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from .aggregate import aggregate_site
from .config import AuditConfig
from .models import AnalysisManifest, PageSnapshot, SiteContext
from .reporting import render_engineer_report, render_stakeholder_report
from .rules import evaluate_all
from .storage import OutputStore
from .version import ENGINE_VERSION, OUTPUT_SCHEMA_VERSION, RULESET_VERSION


def _dependency_lock_hash(search_from: Path) -> str | None:
    for parent in (search_from, *search_from.parents):
        lockfile = parent / "uv.lock"
        if lockfile.exists():
            return hashlib.sha256(lockfile.read_bytes()).hexdigest()
        if (parent / ".git").exists():
            break
    return None


def analyze_and_write(
    *,
    site: SiteContext,
    snapshots: tuple[PageSnapshot, ...],
    config: AuditConfig,
    output: OutputStore,
    started_at: datetime,
) -> AnalysisManifest:
    findings = evaluate_all(site, config)
    summary = aggregate_site(site, findings)

    output.write_json("site-context.json", site)
    output.write_jsonl("snapshots.jsonl", snapshots)
    output.write_jsonl("pages.jsonl", site.pages)
    output.write_json("findings.json", list(findings))
    output.write_json("site-summary.json", summary)
    output.write_text(
        "report-engineer.html",
        render_engineer_report(
            start_url=site.start_url,
            summary=summary,
            findings=findings,
            engine_version=ENGINE_VERSION,
            ruleset_version=RULESET_VERSION,
            locale=config.report_locale,
        ),
    )
    output.write_text(
        "report-sales.html",
        render_stakeholder_report(
            start_url=site.start_url,
            summary=summary,
            findings=findings,
            engine_version=ENGINE_VERSION,
            ruleset_version=RULESET_VERSION,
            locale=config.report_locale,
        ),
    )

    manifest = AnalysisManifest(
        schema_version=OUTPUT_SCHEMA_VERSION,
        engine_version=ENGINE_VERSION,
        ruleset_version=RULESET_VERSION,
        dependency_lock_sha256=_dependency_lock_hash(output.root),
        started_at=started_at,
        completed_at=datetime.now(UTC),
        start_url=site.start_url,
        settings=config.model_dump(mode="json"),
        snapshot_hashes=tuple(sorted(snapshot.body_sha256 for snapshot in snapshots)),
    )
    output.write_json("manifest.json", manifest)
    return manifest
