from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .config import ReportLocale
from .models import Finding, FindingStatus, IssueGroup

_UI: dict[str, dict[str, str]] = {
    "en": {
        "html.language": "en",
        "report.engineer.title": "Engineer report · LLMO Audit",
        "report.engineer.eyebrow": "LLMO AUDIT · ENGINEER REPORT",
        "report.engineer.heading": "Technical audit",
        "report.sales.title": "Sales and stakeholder report · LLMO Audit",
        "report.sales.eyebrow": "LLMO AUDIT · SALES / STAKEHOLDER REPORT",
        "report.sales.heading": "AI-readiness overview",
        "pages": "{count} pages",
        "pages_reviewed": "{count} pages reviewed",
        "critical_blockers_count": "{count} critical blockers",
        "critical_blockers": "Critical blockers",
        "critical_blockers.help": (
            "These issues can prevent discovery or indexing and should be reviewed first."
        ),
        "grouped_opportunities": "Grouped opportunities",
        "grouped_opportunities.help": (
            "Repeated page-level findings are consolidated into actionable themes."
        ),
        "immediate_priorities": "Immediate priorities",
        "category_profile": "Category profile",
        "readiness_profile": "Readiness profile",
        "score_disclaimer": (
            "Scores describe technical readiness, not a guaranteed probability of AI citation."
        ),
        "actionable_findings": "Actionable findings",
        "prioritized_opportunities": "Prioritized opportunities",
        "no_findings": "No warnings or failures were produced.",
        "no_groups": "No warning or failure groups were produced.",
        "technical_impact": "Technical impact:",
        "business_impact": "Business impact:",
        "recommended_action": "Recommended action:",
        "next_action": "Next action:",
        "owner": "Owner",
        "effort": "Effort",
        "source": "Source",
        "selector": "Selector",
        "actual": "Actual",
        "expected": "Expected",
        "note": "Note",
        "finding_id": "Finding ID",
        "confidence": "Confidence",
        "evidence_reference": "Evidence reference",
        "affected_pages": "{count} affected pages",
        "evidence_rule": "Evidence rule",
        "benchmark_status": "Benchmark status",
        "benchmark_note": (
            "No industry benchmark is shown in v0.1. A cohort median should only be "
            "displayed after a sufficiently large, comparable dataset exists."
        ),
        "footer": (
            "Engine {engine} · Ruleset {ruleset} · Findings and scores are generated "
            "from the same structured analysis output."
        ),
        "radar.aria": "Category score radar chart",
        "radar.insufficient": "Radar chart requires at least three applicable categories.",
    },
    "ja": {
        "html.language": "ja",
        "report.engineer.title": "技術者向けレポート · LLMO Audit",
        "report.engineer.eyebrow": "LLMO AUDIT · 技術者向けレポート",
        "report.engineer.heading": "技術診断",
        "report.sales.title": "営業・意思決定者向けレポート · LLMO Audit",
        "report.sales.eyebrow": "LLMO AUDIT · 営業・意思決定者向けレポート",
        "report.sales.heading": "AI対応度の概要",
        "pages": "{count}ページ",
        "pages_reviewed": "{count}ページを診断",
        "critical_blockers_count": "重大ブロッカー {count}件",
        "critical_blockers": "重大ブロッカー",
        "critical_blockers.help": (
            "検出・インデックス登録を妨げる可能性があるため、最初に確認すべき問題です。"
        ),
        "grouped_opportunities": "改善テーマ",
        "grouped_opportunities.help": (
            "複数ページで繰り返し検出された指摘を、実行可能なテーマにまとめています。"
        ),
        "immediate_priorities": "最優先の対応",
        "category_profile": "カテゴリ別評価",
        "readiness_profile": "対応度プロファイル",
        "score_disclaimer": (
            "このスコアは技術的な対応度を示すもので、AIに引用される確率を保証するものではありません。"
        ),
        "actionable_findings": "対応が必要な指摘",
        "prioritized_opportunities": "優先度の高い改善項目",
        "no_findings": "警告または不合格となる指摘はありませんでした。",
        "no_groups": "警告または不合格となる改善テーマはありませんでした。",
        "technical_impact": "技術的な影響：",
        "business_impact": "事業上の影響：",
        "recommended_action": "推奨対応：",
        "next_action": "次の対応：",
        "owner": "担当",
        "effort": "工数",
        "source": "確認元",
        "selector": "セレクター",
        "actual": "実際の値",
        "expected": "期待する値",
        "note": "注記",
        "finding_id": "Finding ID",
        "confidence": "確信度",
        "evidence_reference": "根拠ID",
        "affected_pages": "{count}ページに影響",
        "evidence_rule": "判定ルール",
        "benchmark_status": "ベンチマーク",
        "benchmark_note": (
            "v0.1では業界ベンチマークを表示していません。十分な件数の比較可能なデータが"
            "蓄積された後に、同種サイトの中央値などを表示します。"
        ),
        "footer": (
            "エンジン {engine} · ルールセット {ruleset} · 指摘とスコアは、"
            "同一の構造化解析データから生成されています。"
        ),
        "radar.aria": "カテゴリ別スコアのレーダーチャート",
        "radar.insufficient": "レーダーチャートには、適用可能なカテゴリが3つ以上必要です。",
    },
}

_CATEGORY_LABELS: dict[str, dict[str, str]] = {
    "en": {
        "crawlability": "Crawlability",
        "indexability": "Indexability",
        "metadata": "Metadata",
        "extractability": "Extractability",
        "structured_data": "Structured data",
        "authority": "Authority",
        "links": "Internal links",
        "consistency": "Consistency",
    },
    "ja": {
        "crawlability": "クロール可能性",
        "indexability": "登録可能性",
        "metadata": "メタデータ",
        "extractability": "抽出可能性",
        "structured_data": "構造化データ",
        "authority": "信頼性・出典",
        "links": "内部リンク",
        "consistency": "一貫性",
    },
}

_ENUM_LABELS: dict[str, dict[str, str]] = {
    "en": {
        "pass": "pass",
        "warning": "warning",
        "fail": "fail",
        "unknown": "unknown",
        "not_applicable": "not applicable",
        "error": "error",
        "info": "info",
        "low": "low",
        "medium": "medium",
        "high": "high",
        "critical": "critical",
        "engineer": "engineer",
        "content": "content",
        "marketing": "marketing",
        "mixed": "mixed",
    },
    "ja": {
        "pass": "合格",
        "warning": "警告",
        "fail": "不合格",
        "unknown": "判定不能",
        "not_applicable": "対象外",
        "error": "解析エラー",
        "info": "情報",
        "low": "低",
        "medium": "中",
        "high": "高",
        "critical": "重大",
        "engineer": "エンジニア",
        "content": "コンテンツ",
        "marketing": "マーケティング",
        "mixed": "共同",
    },
}

_RULE_TEXTS_JA: dict[str, dict[str, str]] = {
    "http.status": {
        "message": "最終的なHTTPステータスが成功を示していません",
        "technical": "クローラーが意図した文書を取得できない可能性があります。",
        "business": "取得できないページは、検索結果やAI回答に安定して利用されません。",
        "remediation": "正規URLが安定して2xxレスポンスを返すようにしてください。",
    },
    "http.redirect_chain": {
        "message": "リダイレクトの経路が長くなっています",
        "technical": "複数回のリダイレクトは遅延を増やし、最終的な正規URLを不明瞭にします。",
        "business": "ページの発見や参照トラフィックが遅く、不安定になる可能性があります。",
        "remediation": "最終URLへ直接リダイレクトしてください。",
    },
    "http.content_type": {
        "message": "レスポンスがHTMLとして識別されていません",
        "message.unknown": "Content-Typeヘッダーを確認できません",
        "technical": "このレスポンスにはHTML抽出を安定して適用できません。",
        "business": (
            "検索・AIシステムがリソースを誤認したり、処理対象から外したりする可能性があります。"
        ),
        "remediation": "該当ページのテンプレートまたはレスポンスメタデータを修正してください。",
    },
    "index.noindex": {
        "message": "ページにnoindexが指定されています",
        "technical": "検索インデックスから除外するよう、ページ自身が明示しています。",
        "business": "検索可能な結果やAI回答の出典として表示される可能性が低くなります。",
        "remediation": "公開対象のページである場合に限り、noindexを削除してください。",
    },
    "canonical.present": {
        "message": "canonical URLが指定されていません",
        "technical": "優先すべきURLが明示されていません。",
        "business": "重複URLやパラメーター付きURLに評価シグナルが分散する可能性があります。",
        "remediation": "該当ページのテンプレートまたはレスポンスメタデータを修正してください。",
    },
    "canonical.single": {
        "message": "複数のcanonical URLが指定されています",
        "technical": "canonical指定が競合し、優先URLが曖昧になっています。",
        "business": "検索・AIシステムが意図しない版のページを選択する可能性があります。",
        "remediation": "canonical URLを1つに統一してください。",
    },
    "canonical.same_host": {
        "message": "canonical URLが別のホストを指しています",
        "technical": "別ホストのURLに評価が移される指定になっています。",
        "business": "診断対象ドメインが、このコンテンツの可視性評価を得られない可能性があります。",
        "remediation": (
            "意図した指定かを確認し、必要に応じて同一ホストのcanonical URLへ修正してください。"
        ),
    },
    "metadata.language": {
        "message": "文書の言語が指定されていません",
        "technical": "自動処理システムが本文から言語を推測する必要があります。",
        "business": "言語・地域ターゲティングの精度が下がる可能性があります。",
        "remediation": "html要素に有効なlang属性を設定してください。",
    },
    "metadata.title": {
        "message": "ページタイトルがありません",
        "technical": "機械判読可能な簡潔なタイトルがありません。",
        "business": "ページの識別や明確な引用が難しくなる可能性があります。",
        "remediation": "ページ内容を表すtitle要素を追加してください。",
    },
    "metadata.title_length": {
        "message": "タイトルの長さが設定した目安の範囲外です",
        "technical": (
            "タイトルが短すぎて区別しづらいか、長すぎて適切に表示できない可能性があります。"
        ),
        "business": "利用者や自動処理システムに伝わるページ名が不明瞭になる可能性があります。",
        "remediation": "ページを識別できる簡潔なタイトルに修正してください。",
    },
    "metadata.description": {
        "message": "meta descriptionがありません",
        "technical": "メタデータに簡潔なページ要約がありません。",
        "business": "検索スニペットや自動要約が利用できる明示的な文脈が少なくなります。",
        "remediation": "ページ内容を正確に要約するmeta descriptionを追加してください。",
    },
    "metadata.description_length": {
        "message": "meta descriptionが長すぎます",
        "technical": "descriptionが途中で切られたり、再利用しづらくなったりする可能性があります。",
        "business": "ページ要約の表示が不安定になる可能性があります。",
        "remediation": "要点を保ちながらmeta descriptionを短くしてください。",
    },
    "structure.h1_present": {
        "message": "H1見出しがありません",
        "technical": "主要な表示トピックが最上位見出しとしてマークアップされていません。",
        "business": "ページの主題を識別・要約しづらくなる可能性があります。",
        "remediation": "ページの主題を示すH1見出しを追加してください。",
    },
    "structure.h1_single": {
        "message": "H1見出しが複数あります",
        "technical": "主要見出しが複数あるため、ページ階層が曖昧になる可能性があります。",
        "business": "自動要約がページの主題を一貫して識別しづらくなる可能性があります。",
        "remediation": "主要なH1を1つに整理してください。",
    },
    "content.main_text": {
        "message": "主要コンテンツを抽出できません",
        "message.unknown": "本文は存在しますが、主要コンテンツを分離できません",
        "technical": "解析器が意味のある主要テキストを分離できませんでした。",
        "business": "検索・AIシステムが再利用できる文章が不足する可能性があります。",
        "remediation": (
            "初期HTMLレスポンス内に、主要コンテンツをセマンティックHTMLとして出力してください。"
        ),
    },
    "content.main_text_depth": {
        "message": "抽出された主要テキストが短くなっています",
        "technical": "設定した目安に対して、抽出可能な主要テキストが少ない状態です。",
        "business": "追加の文脈がないと、詳細な質問へ回答できない可能性があります。",
        "remediation": "ページの目的に必要な説明や根拠を追加してください。",
    },
    "extractor.warnings": {
        "message": "一部のページ情報を十分な確信度で抽出できません",
        "technical": "抽出処理の一部で不確実な結果が発生しました。",
        "business": "このページの診断値は確信度が低い可能性があります。",
    },
    "structured_data.parseable": {
        "message": "構造化データに解析エラーがあります",
        "technical": "機械判読可能なメタデータの一部が壊れています。",
        "business": "自動処理システムが構造化された情報を無視または誤読する可能性があります。",
        "remediation": "不正な構造化データを修正してください。",
    },
    "structured_data.present": {
        "message": "構造化メタデータを検出できません",
        "technical": "JSON-LD、Microdata、RDFa、Open Graphのいずれも確認できません。",
        "business": (
            "自動処理システムが、すべての事実を非構造化テキストから推定する必要があります。"
        ),
        "remediation": "表示内容を正確に表す場合に限り、適切な構造化データを追加してください。",
    },
    "authority.article_author": {
        "message": "記事の著者を特定できません",
        "technical": "記事に明確な著者情報がありません。",
        "business": "読者やAIシステムがコンテンツの出典を判断しづらくなります。",
        "remediation": "責任を持つ著者または組織を明示してください。",
    },
    "authority.article_date": {
        "message": "記事の公開日を特定できません",
        "technical": "機械判読可能な公開日がありません。",
        "business": "情報の鮮度や時間的な関連性を評価しづらくなります。",
        "remediation": "正確な公開日を、表示内容と構造化データの両方で示してください。",
    },
    "robots.available": {
        "message": "robots.txtを評価できません",
        "technical": "クローラー別のアクセスルールを確認できませんでした。",
        "business": "AIクローラーがアクセスできるか判定できません。",
    },
    "robots.oai_searchbot": {
        "message": "robots.txtによりOAI-SearchBotがブロックされています",
        "technical": "このURLへのOAI-SearchBotのアクセスをrobots.txtがブロックしています。",
        "business": "ChatGPT検索の要約にコンテンツが利用されない可能性があります。",
        "remediation": "OAI-SearchBotに影響するrobots.txtのルールを確認してください。",
    },
    "robots.googlebot": {
        "message": "robots.txtによりGooglebotがブロックされています",
        "technical": "このURLへのGooglebotのアクセスをrobots.txtがブロックしています。",
        "business": "Google検索やAI検索機能のためにページがクロールされない可能性があります。",
        "remediation": "Googlebotに影響するrobots.txtのルールを確認してください。",
    },
    "sitemap.membership": {
        "message": "発見したサイトマップ内にページが見つかりません",
        "technical": "サイトマップは、クローラーによる正規URLの発見を助けます。",
        "business": "未掲載ページは、発見や再クロールが安定しない可能性があります。",
        "remediation": "適切なXMLサイトマップにcanonical URLを追加してください。",
    },
    "consistency.duplicate_title": {
        "message": "複数ページで同じタイトルが使用されています",
        "technical": "重複したシグナルにより、代表URLが曖昧になります。",
        "business": "検索・AIシステムが意図しないページを選択する可能性があります。",
        "remediation": "ページの目的に合わせて差別化、統合、またはcanonical指定を行ってください。",
    },
    "consistency.duplicate_description": {
        "message": "複数ページで同じmeta descriptionが使用されています",
        "technical": "重複したシグナルにより、代表URLが曖昧になります。",
        "business": "検索・AIシステムが意図しないページを選択する可能性があります。",
        "remediation": "ページの目的に合わせて差別化、統合、またはcanonical指定を行ってください。",
    },
    "consistency.duplicate_content": {
        "message": "複数URLに同じ主要コンテンツがあります",
        "technical": "重複したシグナルにより、代表URLが曖昧になります。",
        "business": "検索・AIシステムが意図しないページを選択する可能性があります。",
        "remediation": "ページの目的に合わせて差別化、統合、またはcanonical指定を行ってください。",
    },
    "links.broken_internal": {
        "message": "リンク先がエラーとなる内部リンクがあります",
        "technical": "内部リンクの遷移先がエラーレスポンスを返しています。",
        "business": "利用者とクローラーが意図したコンテンツ経路をたどれません。",
        "remediation": "壊れた内部リンクを修正または削除してください。",
    },
    "links.incoming": {
        "message": "内部リンクから到達できない孤立ページの可能性があります",
        "technical": "被リンクとなる内部リンクは、ページの発見とサイト階層の理解を助けます。",
        "business": "孤立ページは、発見や引用が安定しない可能性があります。",
        "remediation": "関連する一覧ページまたはトピックページからリンクしてください。",
    },
}

_EXPECTED_JA = {
    "readable robots.txt": "読み取り可能なrobots.txt",
    "one canonical URL": "1つのcanonical URL",
    "exactly one canonical URL": "canonical URLが1つだけ",
    "BCP 47 language tag": "BCP 47形式の言語タグ",
    "non-empty title": "空ではないtitle",
    "non-empty description": "空ではないdescription",
    "at least one H1": "1つ以上のH1",
    "one primary H1": "主要H1が1つ",
    "more than 0 characters": "1文字以上",
    "no extraction warnings": "抽出警告なし",
    "parseable structured data": "解析可能な構造化データ",
    "at least one structured metadata block": "1つ以上の構造化メタデータ",
    "identified author": "特定可能な著者",
    "machine-readable publication date": "機械判読可能な公開日",
    "unique value for pages with distinct intent": "異なる目的のページには固有の値",
    "no internal target with status 400 or higher": "ステータス400以上の内部リンク先がない",
    "at least one incoming internal link": "1つ以上の被内部リンク",
}


def normalize_locale(locale: ReportLocale | str) -> ReportLocale:
    return locale if isinstance(locale, ReportLocale) else ReportLocale(locale)


def translator(locale: ReportLocale | str):
    selected = normalize_locale(locale).value

    def translate(key: str, **values: object) -> str:
        text = _UI[selected].get(key, _UI["en"].get(key, key))
        return text.format(**values)

    return translate


def category_label(value: str, locale: ReportLocale | str) -> str:
    selected = normalize_locale(locale).value
    return _CATEGORY_LABELS[selected].get(value, value.replace("_", " ").title())


def enum_label(value: str, locale: ReportLocale | str) -> str:
    selected = normalize_locale(locale).value
    return _ENUM_LABELS[selected].get(value, value)


def localize_finding(finding: Finding, locale: ReportLocale | str) -> Finding:
    if normalize_locale(locale) == ReportLocale.EN:
        return finding
    texts = _RULE_TEXTS_JA.get(finding.rule_id)
    if texts is None:
        if finding.status == FindingStatus.ERROR:
            return finding.model_copy(
                update={"message": f"ルール評価中にエラーが発生しました: {finding.rule_id}"}
            )
        return finding

    status_key = f"message.{finding.status.value}"
    message = texts.get(status_key, texts["message"])
    remediation = finding.remediation
    if remediation is not None and "remediation" in texts:
        remediation = remediation.model_copy(update={"summary": texts["remediation"]})
    return finding.model_copy(
        update={
            "message": message,
            "technical_impact": texts.get("technical", finding.technical_impact),
            "business_impact": texts.get("business", finding.business_impact),
            "remediation": remediation,
        }
    )


def localize_issue_group(group: IssueGroup, locale: ReportLocale | str) -> IssueGroup:
    if normalize_locale(locale) == ReportLocale.EN:
        return group
    texts = _RULE_TEXTS_JA.get(group.rule_id)
    if texts is None:
        return group
    return group.model_copy(update={"message": texts["message"]})


def localize_value(value: Any, locale: ReportLocale | str) -> Any:
    if normalize_locale(locale) == ReportLocale.EN:
        return value
    if value is None:
        return "未取得"
    if isinstance(value, bool):
        return "はい" if value else "いいえ"
    if isinstance(value, Mapping):
        return {key: localize_value(item, locale) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [localize_value(item, locale) for item in value]
    if not isinstance(value, str):
        return value
    if value in _EXPECTED_JA:
        return _EXPECTED_JA[value]
    dynamic_patterns = (
        (r"^same host as (.+)$", r"\1と同じホスト"),
        (r"^(\d+)-(\d+) characters$", r"\1〜\2文字"),
        (r"^at most (\d+) characters$", r"\1文字以下"),
        (r"^at least (\d+) characters$", r"\1文字以上"),
    )
    for pattern, replacement in dynamic_patterns:
        if re.match(pattern, value):
            return re.sub(pattern, replacement, value)
    return value


def cli_message(
    key: str,
    locale: ReportLocale | str,
    *,
    count: int,
    output: object,
) -> str:
    if normalize_locale(locale) == ReportLocale.JA:
        prefix = "再解析しました" if key == "reanalyzed" else "解析しました"
        subject = f"保存済みの{count}ページを" if key == "reanalyzed" else f"{count}ページを"
        return f"{subject}{prefix}。出力先: {output}"
    if key == "reanalyzed":
        return f"Reanalyzed {count} preserved pages. Output: {output}"
    return f"Analyzed {count} pages. Output: {output}"
