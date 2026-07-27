from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from .benchmarking import BenchmarkPolicy, BenchmarkReport
from .local_bundle import LocalBundleManifest
from .models import (
    AnalysisManifest,
    ExtractedPage,
    Finding,
    PageSnapshot,
    SiteContext,
    SiteSummary,
)
from .rendering import (
    DomDifference,
    RenderedSnapshot,
    RenderManifest,
    RenderSelection,
)
from .semantic import (
    SemanticOverrides,
    SemanticRequest,
    SemanticResponse,
    SemanticResult,
)
from .version import ENGINE_VERSION, OUTPUT_SCHEMA_VERSION

_SCHEMA_BASE = "https://schemas.example.invalid/llmo-audit"


def _schema_for(model: type[Any] | Any, *, name: str) -> dict[str, Any]:
    schema = TypeAdapter(model).json_schema()
    schema["$id"] = f"{_SCHEMA_BASE}/{OUTPUT_SCHEMA_VERSION}/{name}"
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    return schema


def schema_documents() -> dict[str, dict[str, Any]]:
    return {
        "manifest.schema.json": _schema_for(
            AnalysisManifest,
            name="manifest.schema.json",
        ),
        "site-context.schema.json": _schema_for(
            SiteContext,
            name="site-context.schema.json",
        ),
        "snapshot-record.schema.json": _schema_for(
            PageSnapshot,
            name="snapshot-record.schema.json",
        ),
        "page-record.schema.json": _schema_for(
            ExtractedPage,
            name="page-record.schema.json",
        ),
        "findings.schema.json": _schema_for(
            list[Finding],
            name="findings.schema.json",
        ),
        "site-summary.schema.json": _schema_for(
            SiteSummary,
            name="site-summary.schema.json",
        ),
        "local-bundle.schema.json": _schema_for(
            LocalBundleManifest,
            name="local-bundle.schema.json",
        ),
        "benchmark-policy.schema.json": _schema_for(
            BenchmarkPolicy,
            name="benchmark-policy.schema.json",
        ),
        "benchmark-report.schema.json": _schema_for(
            BenchmarkReport,
            name="benchmark-report.schema.json",
        ),
        "render-manifest.schema.json": _schema_for(
            RenderManifest,
            name="render-manifest.schema.json",
        ),
        "rendered-snapshot-record.schema.json": _schema_for(
            RenderedSnapshot,
            name="rendered-snapshot-record.schema.json",
        ),
        "render-differences.schema.json": _schema_for(
            list[DomDifference],
            name="render-differences.schema.json",
        ),
        "render-selection.schema.json": _schema_for(
            RenderSelection,
            name="render-selection.schema.json",
        ),
        "semantic-request.schema.json": _schema_for(
            SemanticRequest,
            name="semantic-request.schema.json",
        ),
        "semantic-response.schema.json": _schema_for(
            SemanticResponse,
            name="semantic-response.schema.json",
        ),
        "semantic-overrides.schema.json": _schema_for(
            SemanticOverrides,
            name="semantic-overrides.schema.json",
        ),
        "semantic-result.schema.json": _schema_for(
            SemanticResult,
            name="semantic-result.schema.json",
        ),
    }


def schema_index() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "LLMO Audit output schema index",
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "generated_by_engine": ENGINE_VERSION,
        "artifacts": {
            "manifest.json": {
                "format": "json",
                "schema": "manifest.schema.json",
            },
            "site-context.json": {
                "format": "json",
                "schema": "site-context.schema.json",
            },
            "snapshots.jsonl": {
                "format": "jsonl",
                "record_schema": "snapshot-record.schema.json",
            },
            "pages.jsonl": {
                "format": "jsonl",
                "record_schema": "page-record.schema.json",
            },
            "findings.json": {
                "format": "json",
                "schema": "findings.schema.json",
            },
            "site-summary.json": {
                "format": "json",
                "schema": "site-summary.schema.json",
            },
        },
        "inputs": {
            "local bundle manifest": {
                "format": "json",
                "schema": "local-bundle.schema.json",
            },
            "benchmark policy": {
                "format": "json",
                "schema": "benchmark-policy.schema.json",
            },
            "semantic provider response": {
                "format": "json",
                "schema": "semantic-response.schema.json",
            },
            "semantic manual overrides": {
                "format": "json",
                "schema": "semantic-overrides.schema.json",
            },
        },
        "standalone_outputs": {
            "benchmark report": {
                "format": "json",
                "schema": "benchmark-report.schema.json",
            },
        },
        "optional_artifacts": {
            "render-manifest.json": {
                "format": "json",
                "schema": "render-manifest.schema.json",
            },
            "rendered-snapshots.jsonl": {
                "format": "jsonl",
                "record_schema": "rendered-snapshot-record.schema.json",
            },
            "rendered-pages.jsonl": {
                "format": "jsonl",
                "record_schema": "page-record.schema.json",
            },
            "render-differences.json": {
                "format": "json",
                "schema": "render-differences.schema.json",
            },
            "render-selection.json": {
                "format": "json",
                "schema": "render-selection.schema.json",
            },
            "report-render-engineer.html": {
                "format": "html",
                "audience": "engineer",
            },
            "report-render-sales.html": {
                "format": "html",
                "audience": "sales/stakeholder",
            },
            "semantic-request.json": {
                "format": "json",
                "schema": "semantic-request.schema.json",
            },
            "semantic-result.json": {
                "format": "json",
                "schema": "semantic-result.schema.json",
            },
        },
    }


def export_schemas(output: Path) -> tuple[Path, ...]:
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    documents = {"schema-index.json": schema_index(), **schema_documents()}
    written: list[Path] = []
    for filename, document in sorted(documents.items()):
        destination = output / filename
        serialized = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2)
        destination.write_text(f"{serialized}\n", encoding="utf-8", newline="\n")
        written.append(destination)
    return tuple(written)
