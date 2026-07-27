from __future__ import annotations

from collections import Counter
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import ReportLocale
from .i18n import normalize_locale
from .rendering import (
    DomDifference,
    DomVisibility,
    RenderSelection,
)

_TEXT = {
    "en": {
        "html.language": "en",
        "engineer.title": "Rendered DOM engineer report · LLMO Audit",
        "engineer.eyebrow": "LLMO AUDIT · OPTIONAL BROWSER DIAGNOSTIC",
        "engineer.heading": "Raw HTML vs rendered DOM",
        "sales.title": "Rendered DOM stakeholder report · LLMO Audit",
        "sales.eyebrow": "LLMO AUDIT · OPTIONAL BROWSER OBSERVATION",
        "sales.heading": "Browser-rendering impact overview",
        "selected_pages": "{count} selected pages",
        "captured_pages": "{count} captured pages",
        "method": "Selection method",
        "selection_heading": "Why these pages were selected",
        "selection_note": (
            "Selection priority is an execution-order heuristic, not a quality score."
        ),
        "difference_heading": "Page-level DOM differences",
        "no_difference": "No material extracted-fact difference was observed.",
        "outcome": "Capture outcome",
        "visibility": "Observed difference",
        "raw_chars": "Raw main text",
        "rendered_chars": "Rendered main text",
        "delta_chars": "Difference",
        "characters": "{count} characters",
        "title_changed": "Title changed",
        "headings_changed": "Heading structure changed",
        "structured_changed": "Structured data changed",
        "links_added": "Links added after rendering",
        "links_removed": "Links removed after rendering",
        "uncertainty": "Why this result is unknown",
        "error_code": "Error code",
        "yes": "yes",
        "no": "no",
        "equivalent_count": "Equivalent",
        "changed_count": "Changed after rendering",
        "unknown_count": "Unknown or error",
        "business_interpretation": "Interpretation",
        "business_note": (
            "A browser difference is an observation, not proof that a specific search or AI "
            "crawler sees the same content."
        ),
        "priority_heading": "Pages requiring follow-up",
        "priority_empty": "No browser-dependent or uncertain page was observed in this sample.",
        "next_action": "Recommended next action",
        "action.changed": (
            "Confirm that essential text, links, and structured facts are also available in "
            "the initial HTML response."
        ),
        "action.unknown": (
            "Review consent and loading behavior manually before drawing a conclusion."
        ),
        "footer": (
            "Engine {engine} · Ruleset {ruleset} · Browser observations are separate from "
            "static findings and scores."
        ),
    },
    "ja": {
        "html.language": "ja",
        "engineer.title": "レンダリング診断・技術者向けレポート · LLMO Audit",
        "engineer.eyebrow": "LLMO AUDIT · 任意ブラウザ診断",
        "engineer.heading": "生HTMLとレンダリング後DOMの比較",
        "sales.title": "レンダリング診断・営業向けレポート · LLMO Audit",
        "sales.eyebrow": "LLMO AUDIT · 任意ブラウザ観測",
        "sales.heading": "ブラウザ描画による影響の概要",
        "selected_pages": "選定 {count}ページ",
        "captured_pages": "取得 {count}ページ",
        "method": "選定方式",
        "selection_heading": "このページを選定した理由",
        "selection_note": "選定優先度は実行順のための値であり、品質スコアではありません。",
        "difference_heading": "ページ別DOM差分",
        "no_difference": "抽出結果に重要な差分は観測されませんでした。",
        "outcome": "取得状態",
        "visibility": "観測した差分",
        "raw_chars": "生HTMLの主要本文",
        "rendered_chars": "描画後の主要本文",
        "delta_chars": "文字数差",
        "characters": "{count}文字",
        "title_changed": "タイトル変更",
        "headings_changed": "見出し構造変更",
        "structured_changed": "構造化データ変更",
        "links_added": "描画後に追加されたリンク",
        "links_removed": "描画後に消えたリンク",
        "uncertainty": "判定保留の理由",
        "error_code": "エラーコード",
        "yes": "はい",
        "no": "いいえ",
        "equivalent_count": "差分なし",
        "changed_count": "描画後に変化",
        "unknown_count": "判定保留・エラー",
        "business_interpretation": "結果の読み方",
        "business_note": (
            "ブラウザ差分は観測結果であり、特定の検索・AIクローラーが同じ内容を"
            "取得することを証明するものではありません。"
        ),
        "priority_heading": "追加確認が必要なページ",
        "priority_empty": "今回の標本では、ブラウザ依存または判定保留のページはありませんでした。",
        "next_action": "推奨する次の対応",
        "action.changed": (
            "重要な本文・リンク・構造化情報を、初期HTMLでも取得できる状態か確認してください。"
        ),
        "action.unknown": "同意画面や読み込み挙動を手動確認してから判断してください。",
        "footer": (
            "エンジン {engine} · ルールセット {ruleset} · ブラウザ観測は"
            "静的Findingおよびスコアと分離されています。"
        ),
    },
}

_LABELS = {
    "en": {
        "captured": "captured",
        "unknown": "unknown",
        "error": "error",
        "equivalent": "equivalent",
        "rendered_more": "more content after rendering",
        "rendered_less": "less content after rendering",
        "changed": "other extracted facts changed",
        "main_content_missing": "main content missing or uncertain",
        "extraction_uncertain": "static extraction warning",
        "title_missing": "title missing",
        "h1_missing": "H1 missing",
        "main_content_short": "main content is short",
        "structured_data_broken": "structured data is malformed",
        "structured_data_missing": "structured data missing",
        "start_page_baseline": "start-page baseline",
        "template_representative": "template representative",
        "consent_wall": "consent wall detected",
        "pending_lazy_content": "loading placeholder remains",
        "infinite_scroll": "infinite-scroll signal detected",
        "request_budget_exceeded": "browser request budget exceeded",
        "unsafe_subrequest_blocked": "unsafe subrequest blocked",
    },
    "ja": {
        "captured": "取得完了",
        "unknown": "判定保留",
        "error": "取得エラー",
        "equivalent": "重要な差分なし",
        "rendered_more": "描画後に本文が増加",
        "rendered_less": "描画後に本文が減少",
        "changed": "その他の抽出情報が変化",
        "main_content_missing": "主要本文が未取得または不確実",
        "extraction_uncertain": "静的抽出に警告あり",
        "title_missing": "タイトルなし",
        "h1_missing": "H1なし",
        "main_content_short": "主要本文が短い",
        "structured_data_broken": "構造化データが不正",
        "structured_data_missing": "構造化データなし",
        "start_page_baseline": "開始ページの基準観測",
        "template_representative": "テンプレート代表",
        "consent_wall": "同意画面を検出",
        "pending_lazy_content": "読み込み中の要素が残存",
        "infinite_scroll": "無限スクロールsignalを検出",
        "request_budget_exceeded": "ブラウザrequest上限超過",
        "unsafe_subrequest_blocked": "安全でないsubrequestを遮断",
    },
}


def _environment(locale: ReportLocale | str) -> Environment:
    selected = normalize_locale(locale).value
    environment = Environment(
        loader=FileSystemLoader(Path(__file__).parent / "templates"),
        autoescape=select_autoescape(("html", "xml")),
        trim_blocks=True,
        lstrip_blocks=True,
    )

    def translate(key: str, **values: object) -> str:
        text = _TEXT[selected].get(key, _TEXT["en"].get(key, key))
        return text.format(**values)

    environment.globals["t"] = translate
    environment.filters["render_label"] = lambda value: _LABELS[selected].get(
        getattr(value, "value", value),
        str(value),
    )
    environment.filters["yes_no"] = lambda value: translate("yes" if value else "no")
    return environment


def _summary(differences: tuple[DomDifference, ...]) -> dict[str, int]:
    counts = Counter(item.visibility for item in differences)
    equivalent = counts[DomVisibility.EQUIVALENT]
    unknown = counts[DomVisibility.UNKNOWN] + counts[DomVisibility.ERROR]
    return {
        "captured": len(differences) - counts[DomVisibility.ERROR],
        "changed": len(differences) - equivalent - unknown,
        "equivalent": equivalent,
        "unknown": unknown,
    }


def _priorities(differences: tuple[DomDifference, ...]) -> tuple[DomDifference, ...]:
    priority = {
        DomVisibility.ERROR: 0,
        DomVisibility.UNKNOWN: 1,
        DomVisibility.RENDERED_LESS: 2,
        DomVisibility.RENDERED_MORE: 3,
        DomVisibility.CHANGED: 4,
        DomVisibility.EQUIVALENT: 5,
    }
    return tuple(
        sorted(
            (item for item in differences if item.visibility != DomVisibility.EQUIVALENT),
            key=lambda item: (priority[item.visibility], item.url),
        )
    )


def render_dom_engineer_report(
    *,
    start_url: str,
    selection: RenderSelection,
    differences: tuple[DomDifference, ...],
    browser_name: str,
    browser_version: str,
    engine_version: str,
    ruleset_version: str,
    locale: ReportLocale | str,
) -> str:
    return (
        _environment(locale)
        .get_template("render-engineer.html.j2")
        .render(
            locale=normalize_locale(locale).value,
            start_url=start_url,
            selection=selection,
            differences=differences,
            summary=_summary(differences),
            browser_name=browser_name,
            browser_version=browser_version,
            engine_version=engine_version,
            ruleset_version=ruleset_version,
        )
    )


def render_dom_stakeholder_report(
    *,
    start_url: str,
    selection: RenderSelection,
    differences: tuple[DomDifference, ...],
    browser_name: str,
    browser_version: str,
    engine_version: str,
    ruleset_version: str,
    locale: ReportLocale | str,
) -> str:
    return (
        _environment(locale)
        .get_template("render-stakeholder.html.j2")
        .render(
            locale=normalize_locale(locale).value,
            start_url=start_url,
            selection=selection,
            priorities=_priorities(differences),
            summary=_summary(differences),
            browser_name=browser_name,
            browser_version=browser_version,
            engine_version=engine_version,
            ruleset_version=ruleset_version,
        )
    )
