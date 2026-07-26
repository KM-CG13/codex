from __future__ import annotations

import difflib
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import Field, NonNegativeInt, field_validator, model_validator

from .aggregate import aggregate_site
from .config import AuditConfig
from .extractor import extract_page
from .intake import (
    IntakeReport,
    IntakeSeverity,
    IntakeStatus,
    intake_report_json,
    scan_intake_directory,
)
from .models import (
    AnalysisManifest,
    ExtractedPage,
    Finding,
    FrozenModel,
    PageSnapshot,
    SiteContext,
    SiteSummary,
)
from .rules import evaluate_all
from .storage import OutputStore
from .version import ENGINE_VERSION, RULESET_VERSION

GOLDEN_SCHEMA_VERSION = "1.1"
GOLDEN_COVERAGE_SCHEMA_VERSION = "1.0"
_CASE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")
_LANGUAGE_RE = re.compile(r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$|^und$")


class GoldenSourceKind(StrEnum):
    """How the captured input may be stored and shared."""

    SYNTHETIC = "synthetic"
    PERMITTED = "permitted"
    PRIVATE = "private"


class GoldenSiteType(StrEnum):
    CORPORATE = "corporate"
    ECOMMERCE = "ecommerce"
    MEDIA = "media"
    FAQ = "faq"
    LOCAL_BUSINESS = "local_business"
    SAAS = "saas"
    OTHER = "other"


class GoldenRenderingMode(StrEnum):
    STATIC = "static"
    SSR = "ssr"
    CSR = "csr"
    HYBRID = "hybrid"
    UNKNOWN = "unknown"


class GoldenCaptureSize(StrEnum):
    SINGLE_PAGE = "single_page"
    SMALL = "small_2_20"
    MEDIUM = "medium_21_100"
    LARGE = "large_101_plus"


class GoldenStructuredDataState(StrEnum):
    JSON_LD = "json_ld"
    EMBEDDED = "embedded"
    MIXED = "mixed"
    BROKEN = "broken"
    NONE = "none"


class GoldenRegressionTarget(StrEnum):
    AUTHORITY = "authority"
    METADATA = "metadata"
    CANONICAL = "canonical"
    ROBOTS = "robots"
    HEADINGS = "headings"
    EXTRACTABILITY = "extractability"
    LINKS = "links"
    STRUCTURED_DATA = "structured_data"
    DUPLICATES = "duplicates"
    REDIRECTS = "redirects"
    ENCODING = "encoding"
    SITEMAP = "sitemap"


class GoldenCaseCoverage(FrozenModel):
    site_type: GoldenSiteType = GoldenSiteType.OTHER
    rendering_mode: GoldenRenderingMode = GoldenRenderingMode.UNKNOWN
    capture_size: GoldenCaptureSize = GoldenCaptureSize.SINGLE_PAGE
    languages: tuple[str, ...] = ("und",)
    structured_data_state: GoldenStructuredDataState = GoldenStructuredDataState.NONE
    regression_targets: tuple[GoldenRegressionTarget, ...] = ()

    @field_validator("languages")
    @classmethod
    def validate_languages(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized = _validated_languages(values)
        return normalized or ("und",)

    @field_validator("regression_targets")
    @classmethod
    def normalize_regression_targets(
        cls,
        values: tuple[GoldenRegressionTarget, ...],
    ) -> tuple[GoldenRegressionTarget, ...]:
        return tuple(sorted(set(values), key=lambda target: target.value))


class GoldenCaseManifest(FrozenModel):
    schema_version: str = GOLDEN_SCHEMA_VERSION
    case_id: str
    title: str
    source_kind: GoldenSourceKind
    source_url: str
    captured_at: datetime
    settings: dict[str, Any]
    approved_engine_version: str
    approved_ruleset_version: str
    expected_findings_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_summary_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    permission_reference: str | None = None
    intake_report_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
    )
    coverage: GoldenCaseCoverage = Field(default_factory=GoldenCaseCoverage)
    notes: str | None = None


class GoldenCoveragePolicy(FrozenModel):
    schema_version: str = GOLDEN_COVERAGE_SCHEMA_VERSION
    target_case_count: int = Field(default=12, ge=1, le=10_000)
    minimum_site_types: dict[GoldenSiteType, NonNegativeInt] = Field(default_factory=dict)
    minimum_rendering_modes: dict[GoldenRenderingMode, NonNegativeInt] = Field(default_factory=dict)
    minimum_capture_sizes: dict[GoldenCaptureSize, NonNegativeInt] = Field(default_factory=dict)
    minimum_languages: dict[str, NonNegativeInt] = Field(default_factory=dict)
    minimum_structured_data_states: dict[GoldenStructuredDataState, NonNegativeInt] = Field(
        default_factory=dict
    )
    minimum_regression_targets: dict[GoldenRegressionTarget, NonNegativeInt] = Field(
        default_factory=dict
    )

    @model_validator(mode="after")
    def validate_language_keys(self) -> GoldenCoveragePolicy:
        invalid = sorted(
            language for language in self.minimum_languages if not _LANGUAGE_RE.fullmatch(language)
        )
        if invalid:
            raise ValueError(f"Invalid BCP 47 language tags: {', '.join(invalid)}")
        return self


class GoldenCoverageRequirement(FrozenModel):
    dimension: str
    value: str
    current: int
    minimum: int
    gap: int


class GoldenCoverageReport(FrozenModel):
    schema_version: str = GOLDEN_COVERAGE_SCHEMA_VERSION
    total_cases: int
    target_case_count: int
    case_gap: int
    requirements: tuple[GoldenCoverageRequirement, ...]
    observed_counts: dict[str, dict[str, int]]
    classification_gaps: dict[str, tuple[str, ...]]

    @property
    def meets_policy(self) -> bool:
        return self.case_gap == 0 and all(item.gap == 0 for item in self.requirements)


@dataclass(frozen=True)
class GoldenCaseResult:
    case_id: str
    case_directory: Path
    passed: bool
    differences: tuple[str, ...] = ()


@dataclass(frozen=True)
class GoldenCorpusResult:
    cases: tuple[GoldenCaseResult, ...]

    @property
    def passed(self) -> bool:
        return bool(self.cases) and all(case.passed for case in self.cases)

    @property
    def passed_count(self) -> int:
        return sum(case.passed for case in self.cases)


def _serialize(value: Any) -> bytes:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json", exclude_none=True)
    elif isinstance(value, tuple):
        value = [
            item.model_dump(mode="json", exclude_none=True) if hasattr(item, "model_dump") else item
            for item in value
        ]
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
        + "\n"
    ).encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def recommended_coverage_policy() -> GoldenCoveragePolicy:
    return GoldenCoveragePolicy(
        target_case_count=12,
        minimum_site_types={
            GoldenSiteType.CORPORATE: 2,
            GoldenSiteType.ECOMMERCE: 2,
            GoldenSiteType.MEDIA: 2,
            GoldenSiteType.FAQ: 1,
            GoldenSiteType.LOCAL_BUSINESS: 1,
            GoldenSiteType.SAAS: 1,
        },
        minimum_rendering_modes={
            GoldenRenderingMode.STATIC: 2,
            GoldenRenderingMode.SSR: 2,
            GoldenRenderingMode.CSR: 2,
            GoldenRenderingMode.HYBRID: 1,
        },
        minimum_capture_sizes={
            GoldenCaptureSize.SINGLE_PAGE: 2,
            GoldenCaptureSize.SMALL: 3,
            GoldenCaptureSize.MEDIUM: 3,
            GoldenCaptureSize.LARGE: 1,
        },
        minimum_languages={"ja": 6, "en": 2},
        minimum_structured_data_states={
            GoldenStructuredDataState.JSON_LD: 4,
            GoldenStructuredDataState.EMBEDDED: 1,
            GoldenStructuredDataState.MIXED: 1,
            GoldenStructuredDataState.BROKEN: 2,
            GoldenStructuredDataState.NONE: 2,
        },
        minimum_regression_targets={target: 2 for target in GoldenRegressionTarget},
    )


def _infer_capture_size(page_count: int) -> GoldenCaptureSize:
    if page_count <= 1:
        return GoldenCaptureSize.SINGLE_PAGE
    if page_count <= 20:
        return GoldenCaptureSize.SMALL
    if page_count <= 100:
        return GoldenCaptureSize.MEDIUM
    return GoldenCaptureSize.LARGE


def _infer_languages(context: SiteContext) -> tuple[str, ...]:
    languages = {
        page.language.strip().lower()
        for page in context.pages
        if page.language and _LANGUAGE_RE.fullmatch(page.language.strip())
    }
    return tuple(sorted(languages)) or ("und",)


def _infer_structured_data_state(
    context: SiteContext,
) -> GoldenStructuredDataState:
    blocks = tuple(block for page in context.pages for block in page.structured_data)
    if any(block.parse_error for block in blocks):
        return GoldenStructuredDataState.BROKEN
    syntaxes = {block.syntax for block in blocks if block.data is not None}
    has_json_ld = "json-ld" in syntaxes
    has_embedded = bool(syntaxes - {"json-ld"})
    if has_json_ld and has_embedded:
        return GoldenStructuredDataState.MIXED
    if has_json_ld:
        return GoldenStructuredDataState.JSON_LD
    if has_embedded:
        return GoldenStructuredDataState.EMBEDDED
    return GoldenStructuredDataState.NONE


def _validated_languages(values: tuple[str, ...] | None) -> tuple[str, ...] | None:
    if values is None:
        return None
    normalized = tuple(sorted({value.strip().lower() for value in values if value.strip()}))
    invalid = tuple(value for value in normalized if not _LANGUAGE_RE.fullmatch(value))
    if invalid:
        raise ValueError(f"Invalid BCP 47 language tags: {', '.join(invalid)}")
    return normalized or ("und",)


def _read_snapshots(case_directory: Path) -> tuple[PageSnapshot, ...]:
    path = case_directory / "input" / "snapshots.jsonl"
    if not path.exists():
        raise ValueError(f"Missing golden input file: {path}")
    return tuple(
        PageSnapshot.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )


def _evaluate_case(
    case_directory: Path,
    manifest: GoldenCaseManifest,
) -> tuple[tuple[Finding, ...], SiteSummary]:
    input_directory = case_directory / "input"
    context_path = input_directory / "site-context.json"
    if not context_path.exists():
        raise ValueError(f"Missing golden input file: {context_path}")
    original = SiteContext.model_validate_json(context_path.read_text(encoding="utf-8"))
    snapshots = _read_snapshots(case_directory)
    store = OutputStore(input_directory)
    config = AuditConfig.model_validate(manifest.settings)
    pages: list[ExtractedPage] = []
    for snapshot in snapshots:
        body = store.load_snapshot(snapshot.snapshot_path)
        if _sha256(body) != snapshot.body_sha256:
            raise ValueError(f"Golden snapshot hash mismatch: {snapshot.snapshot_path}")
        if len(body) != snapshot.body_size:
            raise ValueError(f"Golden snapshot size mismatch: {snapshot.snapshot_path}")
        pages.append(
            extract_page(
                snapshot,
                body,
                start_url=original.start_url,
                include_subdomains=config.include_subdomains,
            )
        )
    site = original.model_copy(update={"pages": tuple(pages)})
    findings = evaluate_all(site, config)
    return findings, aggregate_site(site, findings)


def _write_expected(
    case_directory: Path,
    findings: tuple[Finding, ...],
    summary: SiteSummary,
) -> tuple[str, str]:
    expected = case_directory / "expected"
    expected.mkdir(parents=True, exist_ok=True)
    findings_bytes = _serialize(findings)
    summary_bytes = _serialize(summary)
    (expected / "findings.json").write_bytes(findings_bytes)
    (expected / "site-summary.json").write_bytes(summary_bytes)
    return _sha256(findings_bytes), _sha256(summary_bytes)


def _intake_blocker_codes(report: IntakeReport) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                finding.code
                for finding in report.findings
                if finding.severity == IntakeSeverity.BLOCKER
            }
        )
    )


def approve_golden_intake(case_directory: Path) -> GoldenCaseManifest:
    """Approve a current, value-free intake scan after review."""
    case_directory = case_directory.resolve()
    manifest_path = case_directory / "case.json"
    if not manifest_path.exists():
        raise ValueError(f"Missing golden case manifest: {manifest_path}")
    manifest = GoldenCaseManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    report = scan_intake_directory(case_directory / "input")
    if manifest.source_kind != GoldenSourceKind.PRIVATE and report.status == IntakeStatus.BLOCKED:
        raise ValueError(
            "Publicly shareable golden cases cannot contain intake blockers. "
            f"Detected: {', '.join(_intake_blocker_codes(report))}"
        )
    intake_bytes = intake_report_json(report).encode("utf-8")
    (case_directory / "intake.json").write_bytes(intake_bytes)
    approved = manifest.model_copy(update={"intake_report_sha256": _sha256(intake_bytes)})
    manifest_path.write_bytes(_serialize(approved))
    return approved


def approve_golden_case(case_directory: Path) -> GoldenCaseManifest:
    """Replace a single case's reviewed expectations with current deterministic output."""
    case_directory = case_directory.resolve()
    manifest_path = case_directory / "case.json"
    if not manifest_path.exists():
        raise ValueError(f"Missing golden case manifest: {manifest_path}")
    manifest = GoldenCaseManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    findings, summary = _evaluate_case(case_directory, manifest)
    findings_hash, summary_hash = _write_expected(case_directory, findings, summary)
    approved = manifest.model_copy(
        update={
            "approved_engine_version": ENGINE_VERSION,
            "approved_ruleset_version": RULESET_VERSION,
            "expected_findings_sha256": findings_hash,
            "expected_summary_sha256": summary_hash,
        }
    )
    manifest_path.write_bytes(_serialize(approved))
    return approved


def create_golden_case(
    analysis_directory: Path,
    case_directory: Path,
    *,
    case_id: str,
    title: str,
    source_kind: GoldenSourceKind,
    site_type: GoldenSiteType = GoldenSiteType.OTHER,
    rendering_mode: GoldenRenderingMode = GoldenRenderingMode.UNKNOWN,
    capture_size: GoldenCaptureSize | None = None,
    languages: tuple[str, ...] | None = None,
    structured_data_state: GoldenStructuredDataState | None = None,
    regression_targets: tuple[GoldenRegressionTarget, ...] = (),
    permission_reference: str | None = None,
    notes: str | None = None,
) -> GoldenCaseManifest:
    """Create a replayable golden case from a complete analysis directory."""
    if not _CASE_ID_RE.fullmatch(case_id):
        raise ValueError(
            "case_id must be 1-100 lowercase ASCII letters, digits, dots, dashes, or underscores"
        )
    permission_reference = (permission_reference or "").strip() or None
    if source_kind == GoldenSourceKind.PERMITTED and not permission_reference:
        raise ValueError("A permission reference is required when source_kind is permitted")
    analysis_directory = analysis_directory.resolve()
    case_directory = case_directory.resolve()
    if case_directory.exists() and any(case_directory.iterdir()):
        raise ValueError(f"Golden case directory is not empty: {case_directory}")

    manifest_path = analysis_directory / "manifest.json"
    context_path = analysis_directory / "site-context.json"
    snapshots_path = analysis_directory / "snapshots.jsonl"
    for required in (manifest_path, context_path, snapshots_path):
        if not required.exists():
            raise ValueError(f"Missing required analysis file: {required}")

    analysis_manifest = AnalysisManifest.model_validate_json(
        manifest_path.read_text(encoding="utf-8")
    )
    context = SiteContext.model_validate_json(context_path.read_text(encoding="utf-8"))
    snapshots = tuple(
        PageSnapshot.model_validate_json(line)
        for line in snapshots_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    if not snapshots:
        raise ValueError("The analysis contains no page snapshots")
    intake_report = scan_intake_directory(analysis_directory)
    if source_kind != GoldenSourceKind.PRIVATE and intake_report.blocker_count > 0:
        raise ValueError(
            "Publicly shareable golden cases cannot contain intake blockers. "
            f"Detected: {', '.join(_intake_blocker_codes(intake_report))}"
        )
    validated_languages = _validated_languages(languages)
    coverage = GoldenCaseCoverage(
        site_type=site_type,
        rendering_mode=rendering_mode,
        capture_size=capture_size or _infer_capture_size(len(snapshots)),
        languages=validated_languages or _infer_languages(context),
        structured_data_state=structured_data_state or _infer_structured_data_state(context),
        regression_targets=tuple(sorted(set(regression_targets), key=lambda target: target.value)),
    )

    input_directory = case_directory / "input"
    source_store = OutputStore(analysis_directory)
    case_store = OutputStore(input_directory)
    copied_snapshots: list[PageSnapshot] = []
    for snapshot in snapshots:
        body = source_store.load_snapshot(snapshot.snapshot_path)
        body_hash, relative_path = case_store.save_snapshot(body)
        if body_hash != snapshot.body_sha256:
            raise ValueError(f"Snapshot hash mismatch: {snapshot.snapshot_path}")
        copied_snapshots.append(snapshot.model_copy(update={"snapshot_path": relative_path}))
    case_store.write_json("site-context.json", context)
    case_store.write_jsonl("snapshots.jsonl", copied_snapshots)
    intake_bytes = intake_report_json(intake_report).encode("utf-8")
    (case_directory / "intake.json").write_bytes(intake_bytes)

    placeholder_hash = "0" * 64
    golden_manifest = GoldenCaseManifest(
        case_id=case_id,
        title=title,
        source_kind=source_kind,
        source_url=context.start_url,
        captured_at=analysis_manifest.completed_at,
        settings=analysis_manifest.settings,
        approved_engine_version=ENGINE_VERSION,
        approved_ruleset_version=RULESET_VERSION,
        expected_findings_sha256=placeholder_hash,
        expected_summary_sha256=placeholder_hash,
        permission_reference=permission_reference,
        intake_report_sha256=_sha256(intake_bytes),
        coverage=coverage,
        notes=notes,
    )
    case_directory.mkdir(parents=True, exist_ok=True)
    (case_directory / "case.json").write_bytes(_serialize(golden_manifest))
    return approve_golden_case(case_directory)


def _unified_diff(expected: bytes, actual: bytes, label: str) -> str:
    return "".join(
        difflib.unified_diff(
            expected.decode("utf-8").splitlines(keepends=True),
            actual.decode("utf-8").splitlines(keepends=True),
            fromfile=f"expected/{label}",
            tofile=f"actual/{label}",
        )
    )


def check_golden_case(case_directory: Path) -> GoldenCaseResult:
    case_directory = case_directory.resolve()
    manifest_path = case_directory / "case.json"
    try:
        manifest = GoldenCaseManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
        findings, summary = _evaluate_case(case_directory, manifest)
    except (OSError, ValueError) as exc:
        return GoldenCaseResult(
            case_id=case_directory.name,
            case_directory=case_directory,
            passed=False,
            differences=(str(exc),),
        )

    differences: list[str] = []
    actual_by_name = {
        "findings.json": _serialize(findings),
        "site-summary.json": _serialize(summary),
    }
    expected_hashes = {
        "findings.json": manifest.expected_findings_sha256,
        "site-summary.json": manifest.expected_summary_sha256,
    }
    if manifest.intake_report_sha256 is not None:
        intake_path = case_directory / "intake.json"
        try:
            intake_bytes = intake_path.read_bytes()
        except OSError as exc:
            differences.append(str(exc))
        else:
            observed_hash = _sha256(intake_bytes)
            if observed_hash != manifest.intake_report_sha256:
                differences.append(
                    "intake.json: artifact integrity mismatch "
                    f"(case.json={manifest.intake_report_sha256}, "
                    f"file={observed_hash})"
                )
            try:
                current_intake = intake_report_json(
                    scan_intake_directory(case_directory / "input")
                ).encode("utf-8")
            except (OSError, ValueError) as exc:
                differences.append(str(exc))
            else:
                if current_intake != intake_bytes:
                    differences.append(
                        _unified_diff(
                            intake_bytes,
                            current_intake,
                            "intake.json",
                        )
                    )
    for name, actual in actual_by_name.items():
        expected_path = case_directory / "expected" / name
        try:
            expected = expected_path.read_bytes()
        except OSError as exc:
            differences.append(str(exc))
            continue
        recorded_hash = expected_hashes[name]
        observed_hash = _sha256(expected)
        if observed_hash != recorded_hash:
            differences.append(
                f"{name}: expected artifact integrity mismatch "
                f"(case.json={recorded_hash}, file={observed_hash})"
            )
        if expected != actual:
            differences.append(_unified_diff(expected, actual, name))

    return GoldenCaseResult(
        case_id=manifest.case_id,
        case_directory=case_directory,
        passed=not differences,
        differences=tuple(differences),
    )


def discover_golden_cases(corpus_directory: Path) -> tuple[Path, ...]:
    corpus_directory = corpus_directory.resolve()
    if (corpus_directory / "case.json").exists():
        return (corpus_directory,)
    return tuple(
        sorted(
            (path.parent for path in corpus_directory.rglob("case.json")),
            key=lambda path: path.as_posix(),
        )
    )


def check_golden_corpus(corpus_directory: Path) -> GoldenCorpusResult:
    return GoldenCorpusResult(
        cases=tuple(
            check_golden_case(directory) for directory in discover_golden_cases(corpus_directory)
        )
    )


def render_golden_differences(result: GoldenCorpusResult) -> str:
    lines: list[str] = []
    for case in result.cases:
        if case.passed:
            continue
        lines.append(f"FAIL {case.case_id} ({case.case_directory})")
        lines.extend(case.differences)
        if lines and lines[-1] and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
    return "\n".join(lines)


def load_coverage_policy(path: Path | None) -> GoldenCoveragePolicy:
    if path is None:
        return recommended_coverage_policy()
    try:
        return GoldenCoveragePolicy.model_validate_json(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"Unable to read coverage policy: {path}") from exc


def build_coverage_report(
    corpus_directory: Path,
    policy: GoldenCoveragePolicy,
) -> GoldenCoverageReport:
    case_directories = discover_golden_cases(corpus_directory)
    manifests: list[GoldenCaseManifest] = []
    for directory in case_directories:
        path = directory / "case.json"
        try:
            manifests.append(
                GoldenCaseManifest.model_validate_json(path.read_text(encoding="utf-8"))
            )
        except (OSError, ValueError) as exc:
            raise ValueError(f"Invalid golden case manifest: {path}: {exc}") from exc

    counters: dict[str, Counter[str]] = {
        "source_kind": Counter(),
        "site_type": Counter(),
        "rendering_mode": Counter(),
        "capture_size": Counter(),
        "language": Counter(),
        "structured_data_state": Counter(),
        "regression_target": Counter(),
    }
    classification_gaps: dict[str, tuple[str, ...]] = {}
    for manifest in manifests:
        coverage = manifest.coverage
        counters["source_kind"][manifest.source_kind.value] += 1
        counters["site_type"][coverage.site_type.value] += 1
        counters["rendering_mode"][coverage.rendering_mode.value] += 1
        counters["capture_size"][coverage.capture_size.value] += 1
        counters["structured_data_state"][coverage.structured_data_state.value] += 1
        counters["language"].update(coverage.languages)
        counters["regression_target"].update(target.value for target in coverage.regression_targets)
        gaps: list[str] = []
        if coverage.site_type == GoldenSiteType.OTHER:
            gaps.append("site_type")
        if coverage.rendering_mode == GoldenRenderingMode.UNKNOWN:
            gaps.append("rendering_mode")
        if coverage.languages == ("und",):
            gaps.append("languages")
        if not coverage.regression_targets:
            gaps.append("regression_targets")
        if gaps:
            classification_gaps[manifest.case_id] = tuple(gaps)

    policy_dimensions: tuple[tuple[str, dict[Any, int]], ...] = (
        ("site_type", policy.minimum_site_types),
        ("rendering_mode", policy.minimum_rendering_modes),
        ("capture_size", policy.minimum_capture_sizes),
        ("language", policy.minimum_languages),
        ("structured_data_state", policy.minimum_structured_data_states),
        ("regression_target", policy.minimum_regression_targets),
    )
    requirements: list[GoldenCoverageRequirement] = []
    for dimension, minimums in policy_dimensions:
        for raw_value, minimum in minimums.items():
            value = raw_value.value if isinstance(raw_value, StrEnum) else str(raw_value)
            current = counters[dimension][value]
            requirements.append(
                GoldenCoverageRequirement(
                    dimension=dimension,
                    value=value,
                    current=current,
                    minimum=minimum,
                    gap=max(0, minimum - current),
                )
            )
    requirements.sort(key=lambda item: (item.dimension, item.value))
    observed_counts = {
        dimension: dict(sorted(counter.items())) for dimension, counter in sorted(counters.items())
    }
    return GoldenCoverageReport(
        total_cases=len(manifests),
        target_case_count=policy.target_case_count,
        case_gap=max(0, policy.target_case_count - len(manifests)),
        requirements=tuple(requirements),
        observed_counts=observed_counts,
        classification_gaps=dict(sorted(classification_gaps.items())),
    )


def coverage_report_json(report: GoldenCoverageReport) -> str:
    return _serialize(report).decode("utf-8")


def render_coverage_markdown(report: GoldenCoverageReport) -> str:
    status = "達成" if report.meets_policy else "未達"
    lines = [
        "# ゴールデンデータセット カバレッジ",
        "",
        f"- 判定: {status}",
        f"- ケース数: {report.total_cases} / {report.target_case_count}",
        f"- ケース数の不足: {report.case_gap}",
        "",
        "## 最低カバレッジ",
        "",
        "| 分類 | 値 | 現在 | 最低 | 不足 |",
        "|---|---:|---:|---:|---:|",
    ]
    lines.extend(
        f"| {item.dimension} | {item.value} | {item.current} | {item.minimum} | {item.gap} |"
        for item in report.requirements
    )
    lines.extend(["", "## 分類情報の不足", ""])
    if report.classification_gaps:
        lines.extend(
            f"- `{case_id}`: {', '.join(gaps)}"
            for case_id, gaps in report.classification_gaps.items()
        )
    else:
        lines.append("- なし")
    lines.extend(["", "## 観測内訳", ""])
    for dimension, counts in report.observed_counts.items():
        rendered = ", ".join(f"{value}={count}" for value, count in counts.items())
        lines.append(f"- `{dimension}`: {rendered or 'なし'}")
    return "\n".join(lines) + "\n"
