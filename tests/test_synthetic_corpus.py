from __future__ import annotations

from pathlib import Path

from llmo_audit.golden import (
    GoldenCaseManifest,
    GoldenSourceKind,
    build_coverage_report,
    check_golden_corpus,
    load_coverage_policy,
)
from scripts.generate_synthetic_corpus import CASES, generate

REPOSITORY = Path(__file__).resolve().parents[1]
CORPUS = REPOSITORY / "golden" / "cases"


def _files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_committed_synthetic_corpus_is_valid_and_safe() -> None:
    result = check_golden_corpus(CORPUS)

    assert len(result.cases) == len(CASES) == 12
    assert result.passed
    assert {case.case_id for case in result.cases} == {definition.case_id for definition in CASES}
    for case in result.cases:
        manifest = GoldenCaseManifest.model_validate_json(
            (case.case_directory / "case.json").read_text(encoding="utf-8")
        )
        assert manifest.source_kind == GoldenSourceKind.SYNTHETIC
        assert manifest.permission_reference is None
        intake = (case.case_directory / "intake.json").read_text(encoding="utf-8")
        assert '"blocker_count": 0' in intake


def test_synthetic_corpus_generation_is_byte_reproducible(tmp_path: Path) -> None:
    regenerated = tmp_path / "cases"

    generate(regenerated)

    assert _files(regenerated) == _files(CORPUS)


def test_synthetic_corpus_meets_the_current_coverage_policy() -> None:
    policy = load_coverage_policy(REPOSITORY / "golden" / "corpus-policy.json")
    report = build_coverage_report(REPOSITORY / "golden", policy)

    assert report.total_cases == 12
    assert report.target_case_count == 12
    assert report.case_gap == 0
    assert report.meets_policy
    assert report.classification_gaps == {}
