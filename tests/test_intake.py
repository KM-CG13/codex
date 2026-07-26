from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from llmo_audit.cli import app
from llmo_audit.intake import (
    IntakeFinding,
    IntakeReport,
    IntakeSeverity,
    IntakeStatus,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _analyze_source(tmp_path: Path, body: str, *, url: str) -> Path:
    source = tmp_path / "source.html"
    source.write_text(body, encoding="utf-8")
    output = tmp_path / "analysis"
    result = CliRunner().invoke(
        app,
        [
            "analyze-html",
            str(source),
            "--url",
            url,
            "--output",
            str(output),
        ],
    )
    assert result.exit_code == 0, result.output
    return output


def test_intake_reports_warning_without_exposing_detected_value(tmp_path: Path) -> None:
    email = "person@example.org"
    analysis = _analyze_source(
        tmp_path,
        f"<html lang='ja'><body><p>連絡先: {email}</p></body></html>",
        url="https://example.com/contact",
    )
    markdown = tmp_path / "intake.md"
    json_output = tmp_path / "intake.json"

    result = CliRunner().invoke(
        app,
        [
            "golden-intake",
            str(analysis),
            "--output",
            str(markdown),
            "--json-output",
            str(json_output),
            "--fail-on-warning",
        ],
    )

    assert result.exit_code == 1
    report_text = json_output.read_text(encoding="utf-8")
    report = json.loads(report_text)
    assert report["status"] == "review_required"
    assert report["warning_count"] == 1
    assert report["findings"][0]["code"] == "email_address"
    assert email not in report_text
    assert email not in markdown.read_text(encoding="utf-8")
    assert "fingerprints" not in report["findings"][0]


def test_public_case_is_blocked_but_private_case_preserves_safe_intake_report(
    tmp_path: Path,
) -> None:
    secret = "super-secret-value-123456"
    analysis = _analyze_source(
        tmp_path,
        f"<html><body><script>api_key = '{secret}'</script></body></html>",
        url="https://example.com/internal",
    )
    runner = CliRunner()
    public_case = tmp_path / "golden" / "public"

    blocked = runner.invoke(
        app,
        [
            "golden-create",
            str(analysis),
            str(public_case),
            "--case-id",
            "public-secret",
            "--title",
            "Must be blocked",
            "--source-kind",
            "synthetic",
        ],
    )

    assert blocked.exit_code != 0
    assert "cannot contain intake" in blocked.output
    assert "blockers. Detected: generic_secret" in blocked.output
    assert secret not in blocked.output
    assert not public_case.exists()

    private_case = tmp_path / "golden" / "private"
    allowed = runner.invoke(
        app,
        [
            "golden-create",
            str(analysis),
            str(private_case),
            "--case-id",
            "private-secret",
            "--title",
            "Restricted regression case",
            "--source-kind",
            "private",
        ],
    )

    assert allowed.exit_code == 0, allowed.output
    intake_text = (private_case / "intake.json").read_text(encoding="utf-8")
    intake = json.loads(intake_text)
    manifest = json.loads((private_case / "case.json").read_text(encoding="utf-8"))
    assert intake["status"] == "blocked"
    assert intake["blocker_count"] == 1
    assert secret not in intake_text
    assert len(manifest["intake_report_sha256"]) == 64


def test_permitted_case_requires_permission_reference(tmp_path: Path) -> None:
    runner = CliRunner()
    analysis = tmp_path / "analysis"
    analyzed = runner.invoke(
        app,
        [
            "analyze-html",
            str(FIXTURES / "healthy.html"),
            "--url",
            "https://example.com/guide",
            "--output",
            str(analysis),
        ],
    )
    assert analyzed.exit_code == 0, analyzed.output

    missing = runner.invoke(
        app,
        [
            "golden-create",
            str(analysis),
            str(tmp_path / "missing-reference"),
            "--case-id",
            "permitted-guide",
            "--title",
            "Permitted guide",
            "--source-kind",
            "permitted",
        ],
    )
    assert missing.exit_code != 0
    assert "permission reference is required" in missing.output

    case = tmp_path / "permitted"
    created = runner.invoke(
        app,
        [
            "golden-create",
            str(analysis),
            str(case),
            "--case-id",
            "permitted-guide",
            "--title",
            "Permitted guide",
            "--source-kind",
            "permitted",
            "--permission-reference",
            "LEGAL-2026-0042",
        ],
    )
    assert created.exit_code == 0, created.output
    manifest = json.loads((case / "case.json").read_text(encoding="utf-8"))
    assert manifest["permission_reference"] == "LEGAL-2026-0042"


def test_sensitive_query_value_is_redacted_from_intake_output(tmp_path: Path) -> None:
    token = "do-not-print-this-token"
    analysis = _analyze_source(
        tmp_path,
        "<html><body>Public text</body></html>",
        url=f"https://example.com/callback?token={token}",
    )

    result = CliRunner().invoke(app, ["golden-intake", str(analysis)])

    assert result.exit_code == 1
    assert "sensitive_url_parameter" in result.output
    assert token not in result.output
    assert "<redacted>" in result.output


def test_changed_intake_rules_require_separate_explicit_approval(
    tmp_path: Path,
    monkeypatch,
) -> None:
    runner = CliRunner()
    analysis = tmp_path / "analysis"
    analyzed = runner.invoke(
        app,
        [
            "analyze-html",
            str(FIXTURES / "healthy.html"),
            "--url",
            "https://example.com/guide",
            "--output",
            str(analysis),
        ],
    )
    assert analyzed.exit_code == 0, analyzed.output
    case = tmp_path / "case"
    created = runner.invoke(
        app,
        [
            "golden-create",
            str(analysis),
            str(case),
            "--case-id",
            "scanner-change",
            "--title",
            "Scanner change",
            "--source-kind",
            "synthetic",
        ],
    )
    assert created.exit_code == 0, created.output
    original = IntakeReport.model_validate_json((case / "intake.json").read_text(encoding="utf-8"))
    changed = original.model_copy(
        update={
            "status": IntakeStatus.REVIEW_REQUIRED,
            "warning_count": 1,
            "findings": (
                IntakeFinding(
                    code="new_scanner_signal",
                    severity=IntakeSeverity.WARNING,
                    url="https://example.com/guide",
                    occurrences=1,
                ),
            ),
        }
    )
    monkeypatch.setattr(
        "llmo_audit.golden.scan_intake_directory",
        lambda _directory: changed,
    )

    stale = runner.invoke(app, ["golden-check", str(case)])
    assert stale.exit_code == 1
    assert "actual/intake.json" in stale.output
    assert "new_scanner_signal" in stale.output

    approved = runner.invoke(app, ["golden-intake-approve", str(case)])
    assert approved.exit_code == 0, approved.output
    checked = runner.invoke(app, ["golden-check", str(case)])
    assert checked.exit_code == 0, checked.output
