from __future__ import annotations

import gc
import hashlib
import json
import platform
import statistics
import sys
import time
import tracemalloc
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import Field

from .config import AuditConfig, ReportLocale
from .local_bundle import load_local_directory
from .models import FrozenModel
from .service import analyze_and_write
from .storage import OutputStore
from .version import ENGINE_VERSION, RULESET_VERSION

BENCHMARK_SCHEMA_VERSION = "1.0"
_MEBIBYTE = 1024 * 1024


class BenchmarkPolicy(FrozenModel):
    schema_version: str = BENCHMARK_SCHEMA_VERSION
    page_count: int = Field(default=101, ge=2, le=10_000)
    repeats: int = Field(default=2, ge=2, le=10)
    max_median_seconds: float = Field(default=120.0, gt=0)
    max_peak_memory_mb: float = Field(default=1_024.0, gt=0)
    max_artifact_mb: float = Field(default=256.0, gt=0)
    require_deterministic: bool = True


class BenchmarkRun(FrozenModel):
    run_number: int
    elapsed_seconds: float
    peak_memory_mb: float
    artifact_mb: float
    finding_count: int
    findings_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    summary_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class BenchmarkReport(FrozenModel):
    schema_version: str = BENCHMARK_SCHEMA_VERSION
    engine_version: str
    ruleset_version: str
    python_version: str
    platform: str
    page_count: int
    repeats: int
    deterministic: bool
    median_seconds: float
    median_peak_memory_mb: float
    median_artifact_mb: float
    runs: tuple[BenchmarkRun, ...]
    policy: BenchmarkPolicy
    violations: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.violations


def _benchmark_document(
    *,
    title: str,
    canonical: str,
    body: str,
    links: str = "",
) -> str:
    return (
        "<!doctype html><html lang='ja'><head><meta charset='utf-8'>"
        f"<title>{title}</title>"
        f"<meta name='description' content='{title}の概要と確認条件を説明します。'>"
        f"<link rel='canonical' href='{canonical}'>"
        "</head><body><main>"
        f"<h1>{title}</h1>"
        f"<p>{body}</p>{links}"
        "</main></body></html>"
    )


def _generate_site(directory: Path, page_count: int) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    base_url = "https://benchmark.example.invalid"
    links = "".join(
        f"<a href='/pages/page-{index:04d}'>ページ{index}</a>" for index in range(1, page_count)
    )
    (directory / "index.html").write_text(
        _benchmark_document(
            title="大規模ローカル解析ベンチマーク",
            canonical=f"{base_url}/",
            body=(
                "保存済みHTMLを外部アクセスなしで一括解析し、時間、memory、"
                "成果物サイズ、診断再現性を測定するための合成サイトです。"
            ),
            links=links,
        ),
        encoding="utf-8",
        newline="\n",
    )
    pages = directory / "pages"
    pages.mkdir()
    for index in range(1, page_count):
        duplicate = index % 25 in {23, 24}
        title = f"重複検証ページ{index // 25:03d}" if duplicate else f"性能検証ページ{index:04d}"
        body = (
            "この本文は隣接するURLと同一で、重複集計の性能を測定します。"
            if duplicate
            else (
                f"ページ{index}の目的、入力条件、処理内容、確認結果を記録した"
                "決定論的な合成本文です。"
            )
        )
        next_link = (
            f"<a href='/pages/page-{index + 1:04d}'>次へ</a>"
            if index + 1 < page_count
            else "<a href='/'>一覧へ戻る</a>"
        )
        (pages / f"page-{index:04d}.html").write_text(
            _benchmark_document(
                title=title,
                canonical=f"{base_url}/pages/page-{index:04d}",
                body=body,
                links=next_link,
            ),
            encoding="utf-8",
            newline="\n",
        )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _artifact_size(directory: Path) -> int:
    return sum(path.stat().st_size for path in directory.rglob("*") if path.is_file())


def _run_once(
    *,
    source: Path,
    output: Path,
    page_count: int,
    run_number: int,
) -> BenchmarkRun:
    config = AuditConfig(
        max_pages=page_count,
        report_locale=ReportLocale.JA,
    )
    gc.collect()
    tracemalloc.start()
    started = time.perf_counter()
    store = OutputStore(output)
    site, snapshots = load_local_directory(
        source,
        base_url="https://benchmark.example.invalid/",
        output=store,
        config=config,
    )
    analyze_and_write(
        site=site,
        snapshots=snapshots,
        config=config,
        output=store,
        started_at=datetime.now(UTC),
    )
    elapsed = time.perf_counter() - started
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    findings_path = output / "findings.json"
    summary_path = output / "site-summary.json"
    finding_count = len(json.loads(findings_path.read_text(encoding="utf-8")))
    return BenchmarkRun(
        run_number=run_number,
        elapsed_seconds=round(elapsed, 6),
        peak_memory_mb=round(peak / _MEBIBYTE, 3),
        artifact_mb=round(_artifact_size(output) / _MEBIBYTE, 3),
        finding_count=finding_count,
        findings_sha256=_sha256(findings_path),
        summary_sha256=_sha256(summary_path),
    )


def run_local_benchmark(policy: BenchmarkPolicy) -> BenchmarkReport:
    with TemporaryDirectory(prefix="llmo-audit-benchmark-") as temporary:
        root = Path(temporary)
        source = root / "source"
        _generate_site(source, policy.page_count)
        runs = tuple(
            _run_once(
                source=source,
                output=root / f"run-{run_number}",
                page_count=policy.page_count,
                run_number=run_number,
            )
            for run_number in range(1, policy.repeats + 1)
        )
    deterministic = (
        len({run.findings_sha256 for run in runs}) == 1
        and len({run.summary_sha256 for run in runs}) == 1
    )
    median_seconds = round(
        statistics.median(run.elapsed_seconds for run in runs),
        6,
    )
    median_peak_memory_mb = round(
        statistics.median(run.peak_memory_mb for run in runs),
        3,
    )
    median_artifact_mb = round(
        statistics.median(run.artifact_mb for run in runs),
        3,
    )
    violations: list[str] = []
    if policy.require_deterministic and not deterministic:
        violations.append("findings.json or site-summary.json changed between runs")
    if median_seconds > policy.max_median_seconds:
        violations.append(f"median_seconds {median_seconds} exceeds {policy.max_median_seconds}")
    if max(run.peak_memory_mb for run in runs) > policy.max_peak_memory_mb:
        violations.append(f"peak memory exceeds {policy.max_peak_memory_mb} MB")
    if max(run.artifact_mb for run in runs) > policy.max_artifact_mb:
        violations.append(f"artifact size exceeds {policy.max_artifact_mb} MB")
    return BenchmarkReport(
        engine_version=ENGINE_VERSION,
        ruleset_version=RULESET_VERSION,
        python_version=sys.version.split()[0],
        platform=platform.platform(),
        page_count=policy.page_count,
        repeats=policy.repeats,
        deterministic=deterministic,
        median_seconds=median_seconds,
        median_peak_memory_mb=median_peak_memory_mb,
        median_artifact_mb=median_artifact_mb,
        runs=runs,
        policy=policy,
        violations=tuple(violations),
    )


def load_benchmark_policy(path: Path) -> BenchmarkPolicy:
    try:
        policy = BenchmarkPolicy.model_validate_json(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"Unable to read benchmark policy: {path}") from exc
    if policy.schema_version != BENCHMARK_SCHEMA_VERSION:
        raise ValueError(f"Unsupported benchmark schema_version: {policy.schema_version}")
    return policy


def benchmark_report_json(report: BenchmarkReport) -> str:
    return (
        json.dumps(
            report.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
        + "\n"
    )
