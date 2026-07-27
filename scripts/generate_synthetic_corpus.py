from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from llmo_audit.config import AuditConfig
from llmo_audit.crawler import load_local_html
from llmo_audit.golden import (
    GoldenRegressionTarget,
    GoldenRenderingMode,
    GoldenSiteType,
    GoldenSourceKind,
    create_golden_case,
)
from llmo_audit.local_bundle import load_local_bundle
from llmo_audit.models import AnalysisManifest, PageSnapshot, SiteContext
from llmo_audit.storage import OutputStore
from llmo_audit.version import ENGINE_VERSION, OUTPUT_SCHEMA_VERSION, RULESET_VERSION

try:
    from scripts.synthetic_bundles import BUNDLE_BUILDERS
except ModuleNotFoundError:
    from synthetic_bundles import BUNDLE_BUILDERS

_CAPTURED_AT = datetime(2026, 7, 26, tzinfo=UTC)


@dataclass(frozen=True)
class SyntheticCase:
    case_id: str
    title: str
    fixture: str | None
    url: str
    site_type: GoldenSiteType
    rendering_mode: GoldenRenderingMode
    regression_targets: tuple[GoldenRegressionTarget, ...]
    notes: str
    bundle_builder: str | None = None


CASES = (
    SyntheticCase(
        case_id="healthy-ja-saas",
        title="正常な日本語SaaSガイド",
        fixture="healthy.html",
        url="https://example.com/guide",
        site_type=GoldenSiteType.SAAS,
        rendering_mode=GoldenRenderingMode.STATIC,
        regression_targets=(
            GoldenRegressionTarget.CANONICAL,
            GoldenRegressionTarget.EXTRACTABILITY,
            GoldenRegressionTarget.HEADINGS,
            GoldenRegressionTarget.METADATA,
            GoldenRegressionTarget.STRUCTURED_DATA,
        ),
        notes="正常系の日本語Article、Open Graph、JSON-LD、canonicalを保護する。",
    ),
    SyntheticCase(
        case_id="noindex-broken-jsonld",
        title="noindexと壊れたJSON-LD",
        fixture="problem.html",
        url="https://example.com/problem",
        site_type=GoldenSiteType.CORPORATE,
        rendering_mode=GoldenRenderingMode.CSR,
        regression_targets=(
            GoldenRegressionTarget.EXTRACTABILITY,
            GoldenRegressionTarget.METADATA,
            GoldenRegressionTarget.ROBOTS,
            GoldenRegressionTarget.STRUCTURED_DATA,
        ),
        notes="noindex、本文なし、titleなし、壊れたJSON-LDの重大診断を保護する。",
    ),
    SyntheticCase(
        case_id="csr-storefront-shell",
        title="英語CSRストアフロントshell",
        fixture="csr_shell.html",
        url="https://shop.example.invalid/",
        site_type=GoldenSiteType.ECOMMERCE,
        rendering_mode=GoldenRenderingMode.CSR,
        regression_targets=(
            GoldenRegressionTarget.EXTRACTABILITY,
            GoldenRegressionTarget.HEADINGS,
            GoldenRegressionTarget.METADATA,
            GoldenRegressionTarget.STRUCTURED_DATA,
        ),
        notes="初期HTMLに商品本文がないCSR shellの抽出不能診断を保護する。",
    ),
    SyntheticCase(
        case_id="faq-jsonld-en",
        title="英語FAQPage JSON-LD",
        fixture="faq_jsonld.html",
        url="https://support.example.invalid/questions",
        site_type=GoldenSiteType.FAQ,
        rendering_mode=GoldenRenderingMode.SSR,
        regression_targets=(
            GoldenRegressionTarget.EXTRACTABILITY,
            GoldenRegressionTarget.HEADINGS,
            GoldenRegressionTarget.METADATA,
            GoldenRegressionTarget.STRUCTURED_DATA,
        ),
        notes="FAQ本文とFAQPage JSON-LDの正常抽出を保護する。",
    ),
    SyntheticCase(
        case_id="product-microdata-ja",
        title="日本語Product microdata",
        fixture="product_microdata.html",
        url="https://store.example.invalid/products/light-chair",
        site_type=GoldenSiteType.ECOMMERCE,
        rendering_mode=GoldenRenderingMode.SSR,
        regression_targets=(
            GoldenRegressionTarget.EXTRACTABILITY,
            GoldenRegressionTarget.HEADINGS,
            GoldenRegressionTarget.METADATA,
            GoldenRegressionTarget.STRUCTURED_DATA,
        ),
        notes="ProductとOfferのmicrodata抽出を保護する。",
    ),
    SyntheticCase(
        case_id="canonical-conflict-ja",
        title="複数canonicalと複数H1",
        fixture="canonical_conflict.html",
        url="https://local.example.invalid/facility",
        site_type=GoldenSiteType.LOCAL_BUSINESS,
        rendering_mode=GoldenRenderingMode.STATIC,
        regression_targets=(
            GoldenRegressionTarget.CANONICAL,
            GoldenRegressionTarget.HEADINGS,
            GoldenRegressionTarget.METADATA,
        ),
        notes="複数canonical、別host canonical、複数H1の競合診断を保護する。",
    ),
    SyntheticCase(
        case_id="article-missing-author-en",
        title="著者・公開日がない英語Article",
        fixture="article_missing_author.html",
        url="https://media.example.invalid/guides/migration",
        site_type=GoldenSiteType.MEDIA,
        rendering_mode=GoldenRenderingMode.HYBRID,
        regression_targets=(
            GoldenRegressionTarget.AUTHORITY,
            GoldenRegressionTarget.EXTRACTABILITY,
            GoldenRegressionTarget.METADATA,
            GoldenRegressionTarget.STRUCTURED_DATA,
        ),
        notes="Article判定時の著者・公開日不足warningを保護する。",
    ),
    SyntheticCase(
        case_id="site-signals-small-ja",
        title="小規模サイト横断診断",
        fixture=None,
        url="https://signals.example.invalid/",
        site_type=GoldenSiteType.CORPORATE,
        rendering_mode=GoldenRenderingMode.STATIC,
        regression_targets=(
            GoldenRegressionTarget.DUPLICATES,
            GoldenRegressionTarget.LINKS,
            GoldenRegressionTarget.REDIRECTS,
            GoldenRegressionTarget.ROBOTS,
            GoldenRegressionTarget.SITEMAP,
        ),
        notes="重複、broken link、孤立、redirect、robots、sitemap診断を保護する。",
        bundle_builder="site_signals",
    ),
    SyntheticCase(
        case_id="media-authority-small-ja",
        title="小規模メディア権威性診断",
        fixture=None,
        url="https://news.example.invalid/",
        site_type=GoldenSiteType.MEDIA,
        rendering_mode=GoldenRenderingMode.SSR,
        regression_targets=(
            GoldenRegressionTarget.AUTHORITY,
            GoldenRegressionTarget.DUPLICATES,
            GoldenRegressionTarget.LINKS,
            GoldenRegressionTarget.SITEMAP,
            GoldenRegressionTarget.STRUCTURED_DATA,
        ),
        notes="複数記事の著者・公開日、孤立、重複、sitemap診断を保護する。",
        bundle_builder="media_authority",
    ),
    SyntheticCase(
        case_id="encoding-redirect-small-ja",
        title="Shift_JISとredirect chain",
        fixture=None,
        url="https://legacy.example.invalid/",
        site_type=GoldenSiteType.CORPORATE,
        rendering_mode=GoldenRenderingMode.HYBRID,
        regression_targets=(
            GoldenRegressionTarget.ENCODING,
            GoldenRegressionTarget.REDIRECTS,
            GoldenRegressionTarget.ROBOTS,
            GoldenRegressionTarget.STRUCTURED_DATA,
        ),
        notes="Shift_JIS本文、複数redirect、robots、JSON-LD抽出を保護する。",
        bundle_builder="encoding_redirect",
    ),
    SyntheticCase(
        case_id="topic-cluster-medium-ja",
        title="中規模トピッククラスタ",
        fixture=None,
        url="https://cluster.example.invalid/",
        site_type=GoldenSiteType.SAAS,
        rendering_mode=GoldenRenderingMode.STATIC,
        regression_targets=(
            GoldenRegressionTarget.DUPLICATES,
            GoldenRegressionTarget.LINKS,
            GoldenRegressionTarget.SITEMAP,
            GoldenRegressionTarget.STRUCTURED_DATA,
        ),
        notes="21ページのリンクグラフ、重複、孤立、sitemap、JSON-LDを保護する。",
        bundle_builder="topic_cluster",
    ),
    SyntheticCase(
        case_id="article-network-medium-ja",
        title="中規模記事ネットワーク",
        fixture=None,
        url="https://articles.example.invalid/",
        site_type=GoldenSiteType.MEDIA,
        rendering_mode=GoldenRenderingMode.SSR,
        regression_targets=(
            GoldenRegressionTarget.AUTHORITY,
            GoldenRegressionTarget.ENCODING,
            GoldenRegressionTarget.REDIRECTS,
            GoldenRegressionTarget.ROBOTS,
            GoldenRegressionTarget.SITEMAP,
            GoldenRegressionTarget.STRUCTURED_DATA,
        ),
        notes="21記事の権威性、文字コード、redirect、robots、壊れたJSON-LDを保護する。",
        bundle_builder="article_network",
    ),
)


def _write_analysis_artifacts(
    destination: Path,
    *,
    site: SiteContext,
    snapshots: tuple[PageSnapshot, ...],
    config: AuditConfig,
) -> None:
    store = OutputStore(destination)
    store.write_json("site-context.json", site)
    store.write_jsonl("snapshots.jsonl", snapshots)
    store.write_json(
        "manifest.json",
        AnalysisManifest(
            schema_version=OUTPUT_SCHEMA_VERSION,
            engine_version=ENGINE_VERSION,
            ruleset_version=RULESET_VERSION,
            dependency_lock_sha256=None,
            started_at=_CAPTURED_AT,
            completed_at=_CAPTURED_AT,
            start_url=site.start_url,
            settings=config.model_dump(mode="json"),
            snapshot_hashes=tuple(sorted(snapshot.body_sha256 for snapshot in snapshots)),
        ),
    )


def _write_analysis(case: SyntheticCase, fixture: Path, destination: Path) -> None:
    store = OutputStore(destination)
    site, snapshots = load_local_html(fixture, url=case.url, output=store)
    snapshots = tuple(
        snapshot.model_copy(update={"fetched_at": _CAPTURED_AT}) for snapshot in snapshots
    )
    _write_analysis_artifacts(
        destination,
        site=site,
        snapshots=snapshots,
        config=AuditConfig(max_pages=1),
    )


def _write_bundle_analysis(
    case: SyntheticCase,
    source: Path,
    destination: Path,
) -> None:
    if case.bundle_builder is None:
        raise ValueError(f"Missing bundle builder for {case.case_id}")
    manifest = BUNDLE_BUILDERS[case.bundle_builder](source)
    config = AuditConfig(max_pages=1_000)
    output = OutputStore(destination)
    site, snapshots = load_local_bundle(
        manifest,
        output=output,
        config=config,
        captured_at=_CAPTURED_AT,
    )
    _write_analysis_artifacts(
        destination,
        site=site,
        snapshots=snapshots,
        config=config,
    )


def generate(output: Path) -> None:
    output = output.resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"Output directory must be empty: {output}")
    repository = Path(__file__).resolve().parents[1]
    fixtures = repository / "tests" / "fixtures"
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="llmo-audit-synthetic-") as temporary:
        temporary_root = Path(temporary)
        for case in CASES:
            analysis = temporary_root / case.case_id
            if case.fixture is not None:
                _write_analysis(case, fixtures / case.fixture, analysis)
            else:
                _write_bundle_analysis(
                    case,
                    temporary_root / f"{case.case_id}-source",
                    analysis,
                )
            create_golden_case(
                analysis,
                output / case.case_id,
                case_id=case.case_id,
                title=case.title,
                source_kind=GoldenSourceKind.SYNTHETIC,
                site_type=case.site_type,
                rendering_mode=case.rendering_mode,
                regression_targets=case.regression_targets,
                notes=case.notes,
            )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate the deterministic synthetic golden corpus."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("golden/cases"),
        help="An absent or empty output directory.",
    )
    arguments = parser.parse_args()
    generate(arguments.output)
    print(f"Generated {len(CASES)} synthetic cases in {arguments.output.resolve()}")


if __name__ == "__main__":
    main()
