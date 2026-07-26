from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from llmo_audit.cli import app

FIXTURES = Path(__file__).parent / "fixtures"


def _analysis(tmp_path: Path) -> Path:
    output = tmp_path / "analysis"
    result = CliRunner().invoke(
        app,
        [
            "analyze-html",
            str(FIXTURES / "healthy.html"),
            "--url",
            "https://example.com/guide",
            "--output",
            str(output),
        ],
    )
    assert result.exit_code == 0, result.output
    return output


def _create_case(tmp_path: Path) -> tuple[CliRunner, Path]:
    runner = CliRunner()
    analysis = _analysis(tmp_path)
    case = tmp_path / "golden" / "cases" / "healthy-guide"
    result = runner.invoke(
        app,
        [
            "golden-create",
            str(analysis),
            str(case),
            "--case-id",
            "healthy-guide",
            "--title",
            "Healthy guide",
            "--source-kind",
            "synthetic",
            "--site-type",
            "saas",
            "--rendering",
            "static",
            "--regression-targets",
            "metadata,structured_data",
        ],
    )
    assert result.exit_code == 0, result.output
    return runner, case


def test_golden_case_replays_extraction_and_passes(tmp_path: Path) -> None:
    runner, case = _create_case(tmp_path)

    result = runner.invoke(app, ["golden-check", str(case.parent.parent)])

    assert result.exit_code == 0, result.output
    assert "1/1件成功" in result.output
    manifest = json.loads((case / "case.json").read_text(encoding="utf-8"))
    assert manifest["source_kind"] == "synthetic"
    assert manifest["expected_findings_sha256"] != "0" * 64
    assert manifest["coverage"] == {
        "capture_size": "single_page",
        "languages": ["ja"],
        "regression_targets": ["metadata", "structured_data"],
        "rendering_mode": "static",
        "site_type": "saas",
        "structured_data_state": "mixed",
    }
    assert len(tuple((case / "input" / "snapshots").glob("*.html.gz"))) == 1


def test_golden_check_detects_tampering_and_explicit_approve_repairs(
    tmp_path: Path,
) -> None:
    runner, case = _create_case(tmp_path)
    expected = case / "expected" / "site-summary.json"
    summary = json.loads(expected.read_text(encoding="utf-8"))
    summary["page_count"] = 999
    expected.write_text(
        json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    diff_path = tmp_path / "golden.diff"

    failed = runner.invoke(
        app,
        ["golden-check", str(case), "--diff-output", str(diff_path)],
    )

    assert failed.exit_code == 1
    assert "0/1件成功" in failed.output
    diff = diff_path.read_text(encoding="utf-8")
    assert "artifact integrity mismatch" in diff
    assert '-  "page_count": 999' in diff

    approved = runner.invoke(app, ["golden-approve", str(case)])
    assert approved.exit_code == 0, approved.output
    assert "期待値を承認・更新しました" in approved.output

    repaired = runner.invoke(app, ["golden-check", str(case)])
    assert repaired.exit_code == 0, repaired.output


def test_golden_check_fails_when_corpus_has_no_cases(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    result = CliRunner().invoke(app, ["golden-check", str(empty)])

    assert result.exit_code == 1
    assert "見つかりませんでした" in result.output


def test_golden_report_writes_machine_readable_gaps(tmp_path: Path) -> None:
    runner, case = _create_case(tmp_path)
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "target_case_count": 2,
                "minimum_site_types": {"saas": 1},
                "minimum_rendering_modes": {"static": 1, "csr": 1},
                "minimum_capture_sizes": {"single_page": 1},
                "minimum_languages": {"ja": 1},
                "minimum_structured_data_states": {"mixed": 1},
                "minimum_regression_targets": {"metadata": 1, "robots": 1},
            }
        ),
        encoding="utf-8",
    )
    markdown = tmp_path / "coverage.md"
    json_output = tmp_path / "coverage.json"

    result = runner.invoke(
        app,
        [
            "golden-report",
            str(case.parent.parent),
            "--policy",
            str(policy),
            "--output",
            str(markdown),
            "--json-output",
            str(json_output),
            "--fail-on-gap",
        ],
    )

    assert result.exit_code == 1
    assert "カバレッジ判定: 未達" in result.output
    assert "| rendering_mode | csr | 0 | 1 | 1 |" in markdown.read_text(encoding="utf-8")
    report = json.loads(json_output.read_text(encoding="utf-8"))
    assert report["total_cases"] == 1
    assert report["case_gap"] == 1
    assert report["observed_counts"]["source_kind"] == {"synthetic": 1}
    robots = next(
        item
        for item in report["requirements"]
        if item["dimension"] == "regression_target" and item["value"] == "robots"
    )
    assert robots["gap"] == 1
    assert report["classification_gaps"] == {}


def test_old_golden_manifest_without_coverage_remains_valid(tmp_path: Path) -> None:
    runner, case = _create_case(tmp_path)
    manifest_path = case / "case.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest["coverage"]
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )

    checked = runner.invoke(app, ["golden-check", str(case)])
    report = runner.invoke(app, ["golden-report", str(case)])

    assert checked.exit_code == 0, checked.output
    assert report.exit_code == 0, report.output
    assert "`healthy-guide`: site_type, rendering_mode, languages, regression_targets" in (
        report.output
    )
