from __future__ import annotations

import json
from pathlib import Path

from llmo_audit.schemas import export_schemas
from llmo_audit.version import OUTPUT_SCHEMA_VERSION


def test_schema_export_is_complete_and_repeatable(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"

    first_files = export_schemas(first)
    second_files = export_schemas(second)

    assert [path.name for path in first_files] == [path.name for path in second_files]
    assert len(first_files) == 18
    for first_path, second_path in zip(first_files, second_files, strict=True):
        assert first_path.read_bytes() == second_path.read_bytes()

    index = json.loads((first / "schema-index.json").read_text(encoding="utf-8"))
    assert index["schema_version"] == OUTPUT_SCHEMA_VERSION
    assert index["artifacts"]["findings.json"]["schema"] == "findings.schema.json"
    assert index["inputs"]["local bundle manifest"]["schema"] == "local-bundle.schema.json"
    assert index["inputs"]["benchmark policy"]["schema"] == "benchmark-policy.schema.json"
    assert (
        index["standalone_outputs"]["benchmark report"]["schema"] == "benchmark-report.schema.json"
    )
    assert (
        index["optional_artifacts"]["render-differences.json"]["schema"]
        == "render-differences.schema.json"
    )
    assert (
        index["optional_artifacts"]["render-selection.json"]["schema"]
        == "render-selection.schema.json"
    )
    assert (
        index["optional_artifacts"]["semantic-result.json"]["schema"]
        == "semantic-result.schema.json"
    )
    assert (
        index["inputs"]["semantic provider response"]["schema"] == "semantic-response.schema.json"
    )
    findings_schema = json.loads((first / "findings.schema.json").read_text(encoding="utf-8"))
    assert findings_schema["type"] == "array"
    assert "Finding" in findings_schema["$defs"]
