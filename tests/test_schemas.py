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
    assert len(first_files) == 7
    for first_path, second_path in zip(first_files, second_files, strict=True):
        assert first_path.read_bytes() == second_path.read_bytes()

    index = json.loads((first / "schema-index.json").read_text(encoding="utf-8"))
    assert index["schema_version"] == OUTPUT_SCHEMA_VERSION
    assert index["artifacts"]["findings.json"]["schema"] == "findings.schema.json"
    findings_schema = json.loads((first / "findings.schema.json").read_text(encoding="utf-8"))
    assert findings_schema["type"] == "array"
    assert "Finding" in findings_schema["$defs"]
