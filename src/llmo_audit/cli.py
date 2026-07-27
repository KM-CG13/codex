from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from .benchmarking import (
    BenchmarkPolicy,
    benchmark_report_json,
    load_benchmark_policy,
    run_local_benchmark,
)
from .config import AuditConfig, ReportLocale
from .crawler import SiteCrawler, load_local_html, load_previous_analysis
from .golden import (
    GoldenCaptureSize,
    GoldenRegressionTarget,
    GoldenRenderingMode,
    GoldenSiteType,
    GoldenSourceKind,
    GoldenStructuredDataState,
    approve_golden_case,
    approve_golden_intake,
    build_coverage_report,
    check_golden_corpus,
    coverage_report_json,
    create_golden_case,
    load_coverage_policy,
    render_coverage_markdown,
    render_golden_differences,
)
from .i18n import cli_message
from .intake import (
    IntakeStatus,
    intake_report_json,
    render_intake_markdown,
    scan_intake_directory,
)
from .local_bundle import load_local_bundle, load_local_directory
from .models import AnalysisManifest, PageSnapshot, SiteContext
from .pdf_export import PdfExportError, export_report_pdfs
from .rendering import RenderingUnavailableError, render_analysis
from .schemas import export_schemas
from .semantic import (
    SemanticSource,
    apply_semantic_result,
    export_semantic_request,
)
from .service import analyze_and_write
from .storage import OutputStore
from .urls import normalize_url

app = typer.Typer(
    no_args_is_help=True,
    help="Deterministic LLM-readiness website auditing.",
)


@app.command("semantic-export")
def semantic_export(
    analysis_directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="Existing static LLMO Audit output directory.",
        ),
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Semantic request JSON destination."),
    ] = None,
    max_pages: Annotated[
        int,
        typer.Option("--max-pages", min=1, max=10_000),
    ] = 100,
    max_text_characters: Annotated[
        int,
        typer.Option("--max-text-characters", min=200, max=100_000),
    ] = 4_000,
) -> None:
    """Export a deterministic, provider-neutral semantic classification request."""
    try:
        request, destination = export_semantic_request(
            analysis_directory,
            output=output,
            max_pages=max_pages,
            max_text_characters=max_text_characters,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        f"セマンティック要求を{len(request.pages)}ページ分出力しました。"
        f"request hash: {request.request_sha256}"
    )
    typer.echo(f"出力先: {destination}")


@app.command("semantic-apply")
def semantic_apply(
    analysis_directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="Existing static LLMO Audit output directory.",
        ),
    ],
    request: Annotated[
        Path | None,
        typer.Option(
            "--request",
            exists=True,
            dir_okay=False,
            readable=True,
            help="Semantic request JSON. Defaults to the analysis directory.",
        ),
    ] = None,
    response: Annotated[
        Path | None,
        typer.Option(
            "--response",
            exists=True,
            dir_okay=False,
            readable=True,
            help="Optional provider response JSON.",
        ),
    ] = None,
    overrides: Annotated[
        Path | None,
        typer.Option(
            "--overrides",
            exists=True,
            dir_okay=False,
            readable=True,
            help="Optional reviewed manual override JSON.",
        ),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Merged semantic result JSON destination."),
    ] = None,
) -> None:
    """Validate and merge AI suggestions with higher-priority manual values."""
    try:
        result, destination = apply_semantic_result(
            analysis_directory,
            request_path=request,
            response_path=response,
            overrides_path=overrides,
            output=output,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    ai_pages = sum(
        page.source in {SemanticSource.AI, SemanticSource.AI_WITH_MANUAL} for page in result.pages
    )
    manual_pages = sum(
        page.source in {SemanticSource.MANUAL, SemanticSource.AI_WITH_MANUAL}
        for page in result.pages
    )
    fallback_pages = sum(page.source == SemanticSource.FALLBACK for page in result.pages)
    typer.echo(
        f"セマンティック結果: AI候補 {ai_pages}ページ、"
        f"手動値 {manual_pages}ページ、fallback {fallback_pages}ページ"
    )
    typer.echo("静的Findingおよびスコアは変更していません。")
    typer.echo(f"出力先: {destination}")


@app.command("render-analysis")
def render_analysis_command(
    analysis_directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="Existing static LLMO Audit output directory.",
        ),
    ],
    max_pages: Annotated[
        int,
        typer.Option(
            "--max-pages",
            min=1,
            max=100,
            help="Maximum pages rendered by the optional browser layer.",
        ),
    ] = 10,
    timeout_seconds: Annotated[
        float,
        typer.Option("--timeout-seconds", min=1, max=120),
    ] = 30.0,
    settle_milliseconds: Annotated[
        int,
        typer.Option(
            "--settle-milliseconds",
            min=0,
            max=10_000,
            help="Fixed wait after DOMContentLoaded before DOM capture.",
        ),
    ] = 1_000,
    max_requests: Annotated[
        int,
        typer.Option(
            "--max-requests",
            min=1,
            max=100_000,
            help="Total browser subrequest budget for this rendering run.",
        ),
    ] = 1_000,
    max_dom_bytes: Annotated[
        int,
        typer.Option(
            "--max-dom-bytes",
            min=10_000,
            max=50_000_000,
        ),
    ] = 5_000_000,
    include_subdomains: Annotated[
        bool,
        typer.Option("--include-subdomains"),
    ] = False,
    locale: Annotated[
        ReportLocale,
        typer.Option("--locale", help="Rendered-DOM report language: ja or en."),
    ] = ReportLocale.JA,
) -> None:
    """Capture JavaScript-rendered DOMs separately and compare them with raw HTML."""
    try:
        manifest, _differences = asyncio.run(
            render_analysis(
                analysis_directory,
                max_pages=max_pages,
                timeout_seconds=timeout_seconds,
                settle_milliseconds=settle_milliseconds,
                max_requests=max_requests,
                max_dom_bytes=max_dom_bytes,
                include_subdomains=include_subdomains,
                locale=locale,
            )
        )
    except (RenderingUnavailableError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    if locale == ReportLocale.JA:
        typer.echo(
            f"レンダリング診断: 対象 {manifest.requested_page_count}ページ、"
            f"確定 {manifest.captured_page_count}ページ、"
            f"判定保留 {manifest.unknown_page_count}ページ、"
            f"エラー {manifest.error_page_count}ページ"
        )
        typer.echo(f"出力先: {analysis_directory.resolve()}")
    else:
        typer.echo(
            f"Rendered DOM diagnostic: {manifest.requested_page_count} selected, "
            f"{manifest.captured_page_count} captured, "
            f"{manifest.unknown_page_count} unknown, "
            f"{manifest.error_page_count} errors"
        )
        typer.echo(f"Output: {analysis_directory.resolve()}")


@app.command("benchmark-local")
def benchmark_local(
    policy_path: Annotated[
        Path | None,
        typer.Option(
            "--policy",
            exists=True,
            dir_okay=False,
            readable=True,
            help="Benchmark policy JSON. Other threshold options are ignored.",
        ),
    ] = None,
    pages: Annotated[
        int,
        typer.Option("--pages", min=2, max=10_000),
    ] = 101,
    repeats: Annotated[
        int,
        typer.Option("--repeats", min=2, max=10),
    ] = 2,
    max_median_seconds: Annotated[
        float,
        typer.Option("--max-median-seconds", min=0.001),
    ] = 120.0,
    max_peak_memory_mb: Annotated[
        float,
        typer.Option("--max-peak-memory-mb", min=1),
    ] = 1_024.0,
    max_artifact_mb: Annotated[
        float,
        typer.Option("--max-artifact-mb", min=1),
    ] = 256.0,
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Benchmark JSON report destination."),
    ] = Path("benchmark-report.json"),
) -> None:
    """Measure deterministic local-site analysis time, memory, and artifact size."""
    try:
        policy = (
            load_benchmark_policy(policy_path)
            if policy_path is not None
            else BenchmarkPolicy(
                page_count=pages,
                repeats=repeats,
                max_median_seconds=max_median_seconds,
                max_peak_memory_mb=max_peak_memory_mb,
                max_artifact_mb=max_artifact_mb,
            )
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    report = run_local_benchmark(policy)
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        benchmark_report_json(report),
        encoding="utf-8",
        newline="\n",
    )
    status = "成功" if report.passed else "失敗"
    typer.echo(
        f"ローカルベンチマーク: {status}、{report.page_count}ページ x "
        f"{report.repeats}回、中央値 {report.median_seconds:.3f}秒、"
        f"peak memory中央値 {report.median_peak_memory_mb:.3f}MB、"
        f"成果物中央値 {report.median_artifact_mb:.3f}MB"
    )
    typer.echo(f"出力先: {output}")
    if report.violations:
        for violation in report.violations:
            typer.echo(f"- {violation}", err=True)
        raise typer.Exit(code=1)


@app.command("golden-create")
def golden_create(
    analysis_directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="Complete LLMO Audit output directory to capture.",
        ),
    ],
    case_directory: Annotated[
        Path,
        typer.Argument(help="New golden case directory."),
    ],
    case_id: Annotated[
        str,
        typer.Option("--case-id", help="Stable lowercase identifier for the case."),
    ],
    title: Annotated[
        str,
        typer.Option("--title", help="Human-readable case title."),
    ],
    source_kind: Annotated[
        GoldenSourceKind,
        typer.Option(
            "--source-kind",
            help="Input sharing status: synthetic, permitted, or private.",
        ),
    ] = GoldenSourceKind.PRIVATE,
    site_type: Annotated[
        GoldenSiteType,
        typer.Option("--site-type", help="Site/business type used for corpus coverage."),
    ] = GoldenSiteType.OTHER,
    rendering_mode: Annotated[
        GoldenRenderingMode,
        typer.Option("--rendering", help="Primary rendering mode."),
    ] = GoldenRenderingMode.UNKNOWN,
    capture_size: Annotated[
        GoldenCaptureSize | None,
        typer.Option(
            "--capture-size",
            help="Captured page-count band. Inferred when omitted.",
        ),
    ] = None,
    structured_data_state: Annotated[
        GoldenStructuredDataState | None,
        typer.Option(
            "--structured-data",
            help="Structured-data state. Inferred when omitted.",
        ),
    ] = None,
    languages: Annotated[
        str | None,
        typer.Option(
            "--languages",
            help="Comma-separated BCP 47 tags. Inferred when omitted.",
        ),
    ] = None,
    regression_targets: Annotated[
        str | None,
        typer.Option(
            "--regression-targets",
            help="Comma-separated diagnostic areas covered by this case.",
        ),
    ] = None,
    permission_reference: Annotated[
        str | None,
        typer.Option(
            "--permission-reference",
            help="Ticket, contract, or approval reference for permitted input.",
        ),
    ] = None,
    notes: Annotated[
        str | None,
        typer.Option("--notes", help="Review or provenance notes."),
    ] = None,
) -> None:
    """Capture a replayable golden case and approve its initial expectations."""
    parsed_languages = tuple(item.strip() for item in languages.split(",")) if languages else None
    try:
        parsed_targets = (
            tuple(
                GoldenRegressionTarget(item.strip())
                for item in regression_targets.split(",")
                if item.strip()
            )
            if regression_targets
            else ()
        )
    except ValueError as exc:
        allowed = ", ".join(target.value for target in GoldenRegressionTarget)
        raise typer.BadParameter(
            f"Unknown regression target. Allowed values: {allowed}",
            param_hint="--regression-targets",
        ) from exc
    try:
        manifest = create_golden_case(
            analysis_directory,
            case_directory,
            case_id=case_id,
            title=title,
            source_kind=source_kind,
            site_type=site_type,
            rendering_mode=rendering_mode,
            capture_size=capture_size,
            languages=parsed_languages,
            structured_data_state=structured_data_state,
            regression_targets=parsed_targets,
            permission_reference=permission_reference,
            notes=notes,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"ゴールデンケースを作成しました: {manifest.case_id} ({case_directory.resolve()})")


@app.command("golden-intake")
def golden_intake(
    analysis_directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="Analysis directory or golden case input directory.",
        ),
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Markdown report destination."),
    ] = None,
    json_output: Annotated[
        Path | None,
        typer.Option("--json-output", help="Machine-readable JSON report destination."),
    ] = None,
    fail_on_warning: Annotated[
        bool,
        typer.Option(
            "--fail-on-warning",
            help="Also exit with code 1 when review warnings are found.",
        ),
    ] = False,
) -> None:
    """Detect secrets and personal-data signals before storing a golden case."""
    try:
        report = scan_intake_directory(analysis_directory)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    markdown = render_intake_markdown(report)
    if output is not None:
        output = output.resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(markdown, encoding="utf-8", newline="\n")
    else:
        typer.echo(markdown, nl=False)
    if json_output is not None:
        json_output = json_output.resolve()
        json_output.parent.mkdir(parents=True, exist_ok=True)
        json_output.write_text(
            intake_report_json(report),
            encoding="utf-8",
            newline="\n",
        )
    if report.status == IntakeStatus.BLOCKED or (fail_on_warning and report.warning_count):
        raise typer.Exit(code=1)


@app.command("golden-intake-approve")
def golden_intake_approve(
    case_directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="One reviewed golden case directory.",
        ),
    ],
) -> None:
    """Approve a changed intake report after reviewing its value-free diff."""
    try:
        manifest = approve_golden_intake(case_directory)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        f"受け入れ検査を承認・更新しました: {manifest.case_id} "
        f"({case_directory.resolve() / 'intake.json'})"
    )


@app.command("golden-report")
def golden_report(
    corpus_directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="Golden corpus directory or one case directory.",
        ),
    ],
    policy_path: Annotated[
        Path | None,
        typer.Option(
            "--policy",
            exists=True,
            dir_okay=False,
            readable=True,
            help="Coverage policy JSON. Uses the recommended policy when omitted.",
        ),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Markdown report destination."),
    ] = None,
    json_output: Annotated[
        Path | None,
        typer.Option("--json-output", help="Machine-readable JSON report destination."),
    ] = None,
    fail_on_gap: Annotated[
        bool,
        typer.Option("--fail-on-gap", help="Exit with code 1 when policy is not met."),
    ] = False,
) -> None:
    """Summarize corpus coverage and identify selection gaps."""
    try:
        policy = load_coverage_policy(policy_path)
        report = build_coverage_report(corpus_directory, policy)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    markdown = render_coverage_markdown(report)
    if output is not None:
        output = output.resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(markdown, encoding="utf-8", newline="\n")
    else:
        typer.echo(markdown, nl=False)
    if json_output is not None:
        json_output = json_output.resolve()
        json_output.parent.mkdir(parents=True, exist_ok=True)
        json_output.write_text(
            coverage_report_json(report),
            encoding="utf-8",
            newline="\n",
        )
    status = "達成" if report.meets_policy else "未達"
    typer.echo(f"カバレッジ判定: {status} ({report.total_cases}/{report.target_case_count}ケース)")
    if fail_on_gap and not report.meets_policy:
        raise typer.Exit(code=1)


@app.command("golden-check")
def golden_check(
    corpus_directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="Golden corpus directory or one case directory.",
        ),
    ],
    diff_output: Annotated[
        Path | None,
        typer.Option("--diff-output", help="Optional file for complete unified diffs."),
    ] = None,
) -> None:
    """Replay golden cases and compare byte-identical findings and summaries."""
    result = check_golden_corpus(corpus_directory)
    if not result.cases:
        typer.echo("ゴールデンケースが見つかりませんでした。", err=True)
        raise typer.Exit(code=1)

    differences = render_golden_differences(result)
    if diff_output is not None:
        diff_output = diff_output.resolve()
        diff_output.parent.mkdir(parents=True, exist_ok=True)
        diff_output.write_text(differences, encoding="utf-8", newline="\n")
    typer.echo(f"ゴールデン検証: {result.passed_count}/{len(result.cases)}件成功")
    if not result.passed:
        if diff_output is not None:
            typer.echo(f"差分: {diff_output}", err=True)
        else:
            typer.echo(differences, err=True)
        raise typer.Exit(code=1)


@app.command("golden-approve")
def golden_approve(
    case_directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="One reviewed golden case directory.",
        ),
    ],
) -> None:
    """Explicitly replace one case's expectations with current output."""
    try:
        manifest = approve_golden_case(case_directory)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(
        f"期待値を承認・更新しました: {manifest.case_id} "
        f"(engine {manifest.approved_engine_version}, "
        f"ruleset {manifest.approved_ruleset_version})"
    )


@app.command("export-schema")
def export_schema(
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Directory for JSON Schema files."),
    ] = Path("schemas"),
) -> None:
    """Export the versioned JSON Schema contract for analysis artifacts."""
    written = export_schemas(output)
    typer.echo(f"{len(written)}件のスキーマファイルを出力しました。出力先: {output.resolve()}")


@app.command("export-pdf")
def export_pdf(
    analysis_directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="Existing LLMO Audit output directory.",
        ),
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="PDF output directory."),
    ] = None,
    browser: Annotated[
        Path | None,
        typer.Option("--browser", help="Chrome or Edge executable path."),
    ] = None,
) -> None:
    """Convert the engineer and sales HTML reports to print-ready PDFs."""
    try:
        written = export_report_pdfs(
            analysis_directory,
            output=output,
            browser=browser,
        )
    except PdfExportError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"{len(written)}件のPDFを出力しました。出力先: {written[0].parent}")


@app.command("scan")
def scan(
    url: Annotated[str, typer.Argument(help="Public site URL to scan.")],
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Output directory."),
    ] = Path("output"),
    max_pages: Annotated[
        int,
        typer.Option("--max-pages", min=1, max=10_000),
    ] = 100,
    crawl_delay: Annotated[
        float,
        typer.Option("--crawl-delay", min=0, max=60),
    ] = 0.25,
    concurrency: Annotated[
        int,
        typer.Option(
            "--concurrency",
            min=1,
            max=16,
            help="Maximum concurrent page requests. The default is intentionally one.",
        ),
    ] = 1,
    retry_attempts: Annotated[
        int,
        typer.Option("--retry-attempts", min=0, max=5),
    ] = 2,
    request_budget: Annotated[
        int,
        typer.Option(
            "--request-budget",
            min=1,
            max=100_000,
            help="Maximum HTTP requests per host, including retries and redirects.",
        ),
    ] = 400,
    include_subdomains: Annotated[
        bool,
        typer.Option("--include-subdomains"),
    ] = False,
    previous: Annotated[
        Path | None,
        typer.Option(
            "--previous",
            exists=True,
            file_okay=False,
            readable=True,
            help="Previous analysis directory used for conditional requests and reuse.",
        ),
    ] = None,
    locale: Annotated[
        ReportLocale,
        typer.Option("--locale", help="Report language: ja or en."),
    ] = ReportLocale.JA,
) -> None:
    """Crawl a public site and generate deterministic audit findings."""
    started_at = datetime.now(UTC)
    config = AuditConfig(
        max_pages=max_pages,
        crawl_delay_seconds=crawl_delay,
        max_concurrency=concurrency,
        retry_attempts=retry_attempts,
        max_requests_per_host=request_budget,
        include_subdomains=include_subdomains,
        report_locale=locale,
    )
    store = OutputStore(output)
    previous_analysis = None
    if previous is not None:
        try:
            previous_analysis = load_previous_analysis(previous)
        except ValueError as exc:
            raise typer.BadParameter(str(exc), param_hint="--previous") from exc
        if normalize_url(previous_analysis.context.start_url) != normalize_url(url):
            raise typer.BadParameter(
                "The previous analysis start URL does not match the requested URL.",
                param_hint="--previous",
            )
    crawler = SiteCrawler(config, store, previous=previous_analysis)
    site, snapshots = asyncio.run(crawler.crawl(url))
    analyze_and_write(
        site=site,
        snapshots=snapshots,
        config=config,
        output=store,
        started_at=started_at,
    )
    typer.echo(cli_message("analyzed", locale, count=len(site.pages), output=store.root))
    if previous_analysis is not None:
        stats = crawler.last_stats
        if locale == ReportLocale.JA:
            typer.echo(
                f"差分クロール: 再利用 {stats.reused_pages}ページ、"
                f"再抽出 {stats.changed_pages}ページ、"
                f"304応答 {stats.not_modified_pages}ページ、"
                f"HTTPリクエスト {stats.network_requests}件"
            )
        else:
            typer.echo(
                f"Incremental crawl: {stats.reused_pages} pages reused, "
                f"{stats.changed_pages} pages re-extracted, "
                f"{stats.not_modified_pages} not modified, "
                f"{stats.network_requests} HTTP requests"
            )


@app.command("analyze-html")
def analyze_html(
    path: Annotated[
        Path,
        typer.Argument(exists=True, dir_okay=False, readable=True, help="Saved HTML file."),
    ],
    url: Annotated[
        str,
        typer.Option("--url", help="Public URL represented by the saved HTML."),
    ],
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Output directory."),
    ] = Path("output"),
    locale: Annotated[
        ReportLocale,
        typer.Option("--locale", help="Report language: ja or en."),
    ] = ReportLocale.JA,
) -> None:
    """Analyze a saved HTML document without network access."""
    started_at = datetime.now(UTC)
    config = AuditConfig(max_pages=1, report_locale=locale)
    store = OutputStore(output)
    site, snapshots = load_local_html(path, url=url, output=store)
    analyze_and_write(
        site=site,
        snapshots=snapshots,
        config=config,
        output=store,
        started_at=started_at,
    )
    typer.echo(cli_message("analyzed", locale, count=len(site.pages), output=store.root))


@app.command("analyze-directory")
def analyze_directory(
    path: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="Directory containing index.html and other local HTML files.",
        ),
    ],
    base_url: Annotated[
        str,
        typer.Option(
            "--base-url",
            help="Public root URL represented by the directory.",
        ),
    ],
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Output directory."),
    ] = Path("output"),
    max_pages: Annotated[
        int,
        typer.Option("--max-pages", min=1, max=10_000),
    ] = 1_000,
    locale: Annotated[
        ReportLocale,
        typer.Option("--locale", help="Report language: ja or en."),
    ] = ReportLocale.JA,
) -> None:
    """Analyze a recursively discovered local HTML directory without network access."""
    started_at = datetime.now(UTC)
    config = AuditConfig(max_pages=max_pages, report_locale=locale)
    store = OutputStore(output)
    try:
        site, snapshots = load_local_directory(
            path,
            base_url=base_url,
            output=store,
            config=config,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    analyze_and_write(
        site=site,
        snapshots=snapshots,
        config=config,
        output=store,
        started_at=started_at,
    )
    typer.echo(cli_message("analyzed", locale, count=len(site.pages), output=store.root))


@app.command("analyze-bundle")
def analyze_bundle(
    manifest: Annotated[
        Path,
        typer.Argument(
            exists=True,
            dir_okay=False,
            readable=True,
            help="Local bundle JSON manifest.",
        ),
    ],
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Output directory."),
    ] = Path("output"),
    max_pages: Annotated[
        int,
        typer.Option("--max-pages", min=1, max=10_000),
    ] = 1_000,
    include_subdomains: Annotated[
        bool,
        typer.Option("--include-subdomains"),
    ] = False,
    locale: Annotated[
        ReportLocale,
        typer.Option("--locale", help="Report language: ja or en."),
    ] = ReportLocale.JA,
) -> None:
    """Analyze a local multi-page scenario with statuses and crawler metadata."""
    started_at = datetime.now(UTC)
    config = AuditConfig(
        max_pages=max_pages,
        include_subdomains=include_subdomains,
        report_locale=locale,
    )
    store = OutputStore(output)
    try:
        site, snapshots = load_local_bundle(
            manifest,
            output=store,
            config=config,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    analyze_and_write(
        site=site,
        snapshots=snapshots,
        config=config,
        output=store,
        started_at=started_at,
    )
    typer.echo(cli_message("analyzed", locale, count=len(site.pages), output=store.root))


@app.command("reanalyze")
def reanalyze(
    analysis_directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            help="Existing LLMO Audit output directory.",
        ),
    ],
    locale: Annotated[
        ReportLocale | None,
        typer.Option("--locale", help="Override report language: ja or en."),
    ] = None,
) -> None:
    """Re-run current rules against preserved extracted facts without crawling."""
    context_path = analysis_directory / "site-context.json"
    snapshots_path = analysis_directory / "snapshots.jsonl"
    manifest_path = analysis_directory / "manifest.json"
    for required in (context_path, snapshots_path, manifest_path):
        if not required.exists():
            raise typer.BadParameter(f"Missing required analysis file: {required.name}")

    site = SiteContext.model_validate_json(context_path.read_text(encoding="utf-8"))
    snapshots = tuple(
        PageSnapshot.model_validate_json(line)
        for line in snapshots_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    previous_manifest = AnalysisManifest.model_validate_json(
        manifest_path.read_text(encoding="utf-8")
    )
    config = AuditConfig.model_validate(previous_manifest.settings)
    if locale is not None:
        config = config.model_copy(update={"report_locale": locale})
    store = OutputStore(analysis_directory)
    analyze_and_write(
        site=site,
        snapshots=snapshots,
        config=config,
        output=store,
        started_at=datetime.now(UTC),
    )
    typer.echo(
        cli_message(
            "reanalyzed",
            config.report_locale,
            count=len(site.pages),
            output=store.root,
        )
    )


if __name__ == "__main__":
    app()
