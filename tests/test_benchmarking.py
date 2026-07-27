from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from llmo_audit.benchmarking import (
    BenchmarkPolicy,
    load_benchmark_policy,
    run_local_benchmark,
)
from llmo_audit.cli import app


def test_small_benchmark_is_deterministic_and_reports_resources() -> None:
    report = run_local_benchmark(
        BenchmarkPolicy(
            page_count=3,
            repeats=2,
            max_median_seconds=60,
            max_peak_memory_mb=512,
            max_artifact_mb=32,
        )
    )

    assert report.passed
    assert report.deterministic
    assert report.page_count == 3
    assert len(report.runs) == 2
    assert report.runs[0].findings_sha256 == report.runs[1].findings_sha256
    assert report.runs[0].summary_sha256 == report.runs[1].summary_sha256
    assert report.median_seconds > 0
    assert report.median_peak_memory_mb > 0
    assert report.median_artifact_mb > 0
    assert report.runs[0].finding_count == report.runs[1].finding_count


def test_benchmark_cli_uses_policy_and_writes_json(tmp_path: Path) -> None:
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "page_count": 3,
                "repeats": 2,
                "max_median_seconds": 60,
                "max_peak_memory_mb": 512,
                "max_artifact_mb": 32,
                "require_deterministic": True,
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "benchmark.json"

    result = CliRunner().invoke(
        app,
        [
            "benchmark-local",
            "--policy",
            str(policy),
            "--output",
            str(output),
        ],
    )

    assert result.exit_code == 0, result.output
    assert "ローカルベンチマーク: 成功" in result.output
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["page_count"] == 3
    assert report["deterministic"] is True
    assert report["violations"] == []


def test_benchmark_policy_rejects_unknown_schema(tmp_path: Path) -> None:
    path = tmp_path / "policy.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "9.0",
                "page_count": 3,
                "repeats": 2,
            }
        ),
        encoding="utf-8",
    )

    try:
        load_benchmark_policy(path)
    except ValueError as exc:
        assert "Unsupported benchmark schema_version" in str(exc)
    else:
        raise AssertionError("Unsupported policy version was accepted")
