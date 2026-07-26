from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from .models import (
    AnalysisManifest,
    ExtractedPage,
    Finding,
    PageSnapshot,
    SiteContext,
    SiteSummary,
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
