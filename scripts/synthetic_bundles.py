from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path


def _document(
    title: str,
    canonical: str,
    body: str,
    *,
    links: str = "",
    jsonld: dict[str, object] | None = None,
    malformed_jsonld: bool = False,
) -> str:
    structured = ""
    if jsonld is not None:
        structured = (
            "<script type='application/ld+json'>"
            f"{json.dumps(jsonld, ensure_ascii=False, sort_keys=True)}"
            "</script>"
        )
    elif malformed_jsonld:
        structured = (
            '<script type=\'application/ld+json\'>{"@context":"https://schema.org",broken}</script>'
        )
    return (
        "<!doctype html><html lang='ja'><head><meta charset='utf-8'>"
        f"<title>{title}</title>"
        f"<meta name='description' content='{title}の目的、内容、利用条件を説明します。'>"
        f"<link rel='canonical' href='{canonical}'>{structured}</head>"
        f"<body><main><h1>{title}</h1><p>{body}</p>{links}</main></body></html>"
    )


def _write_bundle(
    root: Path,
    manifest: dict[str, object],
    text_files: dict[str, str],
    byte_files: dict[str, bytes] | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for relative, value in text_files.items():
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(value, encoding="utf-8", newline="\n")
    for relative, value in (byte_files or {}).items():
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(value)
    path = root / "bundle.json"
    path.write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return path


def _article_jsonld(title: str, *, complete: bool) -> dict[str, object]:
    result: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": title,
    }
    if complete:
        result["author"] = {"@type": "Organization", "name": "合成編集部"}
        result["datePublished"] = "2026年7月"
    return result


def build_site_signals(root: Path) -> Path:
    base = "https://signals.example.invalid"
    repeated = (
        "この本文は意図的に二つのURLへ配置し、重複本文のサイト横断診断を確認します。"
        "代表URLを判断できるよう、統合または差別化が必要な状態です。"
    )
    files = {
        "home.html": _document(
            "サイト診断ホーム",
            f"{base}/",
            "保存済みサイトの主要ページ、既知のエラー、案内経路を一覧します。",
            links="<a href='/final'>最終ページ</a><a href='/broken'>壊れたリンク</a>",
        ),
        "final.html": _document(
            "重複する案内ページ",
            f"{base}/final",
            repeated,
        ),
        "orphan.html": _document(
            "重複する案内ページ",
            f"{base}/orphan",
            repeated,
        ),
        "broken.html": _document(
            "利用できないページ",
            f"{base}/broken",
            "このURLはエラーステータスを返す想定の合成ページです。",
        ),
        "robots.txt": ("User-agent: OAI-SearchBot\nDisallow: /orphan\nUser-agent: *\nAllow: /\n"),
    }
    manifest = {
        "schema_version": "1.0",
        "start_url": f"{base}/",
        "robots_url": f"{base}/robots.txt",
        "robots_file": "robots.txt",
        "sitemap_urls": [f"{base}/", f"{base}/final", f"{base}/broken"],
        "pages": [
            {"file": "home.html", "requested_url": f"{base}/"},
            {
                "file": "final.html",
                "requested_url": f"{base}/old",
                "final_url": f"{base}/final",
                "redirect_history": [
                    {
                        "url": f"{base}/old",
                        "status_code": 301,
                        "location": f"{base}/middle",
                    },
                    {
                        "url": f"{base}/middle",
                        "status_code": 302,
                        "location": f"{base}/final",
                    },
                ],
            },
            {"file": "orphan.html", "requested_url": f"{base}/orphan"},
            {
                "file": "broken.html",
                "requested_url": f"{base}/broken",
                "status_code": 404,
            },
        ],
    }
    return _write_bundle(root, manifest, files)


def build_media_authority(root: Path) -> Path:
    base = "https://news.example.invalid"
    files = {
        "index.html": _document(
            "合成ニュース一覧",
            f"{base}/",
            "検証用の記事を分類し、公開日と責任主体を確認できる一覧です。",
            links="<a href='/article-one'>記事一</a>",
            jsonld={
                "@context": "https://schema.org",
                "@type": "CollectionPage",
                "name": "合成ニュース一覧",
            },
        ),
        "one.html": _document(
            "運用改善の記事",
            f"{base}/article-one",
            "運用手順を観察し、担当者と検証条件を明確にする方法を説明します。",
            jsonld=_article_jsonld("運用改善の記事", complete=False),
        ),
        "two.html": _document(
            "更新計画の記事",
            f"{base}/article-two",
            "変更範囲を小さく分け、確認結果を記録しながら更新する方法を説明します。",
            jsonld=_article_jsonld("更新計画の記事", complete=True),
        ),
    }
    manifest = {
        "schema_version": "1.0",
        "start_url": f"{base}/",
        "sitemap_urls": [f"{base}/", f"{base}/article-one"],
        "pages": [
            {"file": "index.html", "requested_url": f"{base}/"},
            {"file": "one.html", "requested_url": f"{base}/article-one"},
            {"file": "two.html", "requested_url": f"{base}/article-two"},
        ],
    }
    return _write_bundle(root, manifest, files)


def build_encoding_redirect(root: Path) -> Path:
    base = "https://legacy.example.invalid"
    encoded = _document(
        "旧システム移行案内",
        f"{base}/",
        "Shift_JISで保存された日本語本文を現在の抽出器で復元する検証ページです。",
        links="<a href='/final'>移行後ページ</a>",
        jsonld={
            "@context": "https://schema.org",
            "@type": "WebPage",
            "name": "旧システム移行案内",
        },
    ).replace("charset='utf-8'", "charset='Shift_JIS'")
    files = {
        "final.html": _document(
            "移行後の案内",
            f"{base}/final",
            "複数段のredirect後に到達する最終文書を表します。",
            jsonld={
                "@context": "https://schema.org",
                "@type": "WebPage",
                "name": "移行後の案内",
            },
        ),
        "robots.txt": "User-agent: *\nAllow: /\n",
    }
    manifest = {
        "schema_version": "1.0",
        "start_url": f"{base}/",
        "robots_url": f"{base}/robots.txt",
        "robots_file": "robots.txt",
        "sitemap_urls": [f"{base}/", f"{base}/final"],
        "pages": [
            {
                "file": "index.html",
                "requested_url": f"{base}/",
                "headers": {"content-type": "text/html; charset=Shift_JIS"},
            },
            {
                "file": "final.html",
                "requested_url": f"{base}/before",
                "final_url": f"{base}/final",
                "redirect_history": [
                    {
                        "url": f"{base}/before",
                        "status_code": 301,
                        "location": f"{base}/middle",
                    },
                    {
                        "url": f"{base}/middle",
                        "status_code": 302,
                        "location": f"{base}/final",
                    },
                ],
            },
        ],
    }
    return _write_bundle(
        root,
        manifest,
        files,
        {"index.html": encoded.encode("cp932")},
    )


def build_topic_cluster(root: Path) -> Path:
    base = "https://cluster.example.invalid"
    topic_urls = [f"{base}/topic-{index:02d}" for index in range(1, 21)]
    files = {
        "index.html": _document(
            "トピッククラスタ一覧",
            f"{base}/",
            "二十件の解説ページを一つの主題にまとめた中規模の合成サイトです。",
            links="".join(
                f"<a href='/topic-{index:02d}'>項目{index}</a>" for index in range(1, 20)
            ),
            jsonld={
                "@context": "https://schema.org",
                "@type": "CollectionPage",
                "name": "トピッククラスタ一覧",
            },
        )
    }
    pages: list[dict[str, object]] = [{"file": "index.html", "requested_url": f"{base}/"}]
    for index, url in enumerate(topic_urls, start=1):
        duplicate = index in {19, 20}
        title = "重複するトピック" if duplicate else f"トピック項目{index:02d}"
        body = (
            "この二つのページは同じ本文を持ち、重複診断を確認します。"
            if duplicate
            else f"項目{index}の前提、実施手順、確認条件、更新方法を説明します。"
        )
        filename = f"topic-{index:02d}.html"
        files[filename] = _document(
            title,
            url,
            body,
            jsonld={
                "@context": "https://schema.org",
                "@type": "WebPage",
                "name": title,
            },
        )
        pages.append({"file": filename, "requested_url": url})
    manifest = {
        "schema_version": "1.0",
        "start_url": f"{base}/",
        "sitemap_urls": [f"{base}/", *topic_urls[:-1]],
        "pages": pages,
    }
    return _write_bundle(root, manifest, files)


def build_article_network(root: Path) -> Path:
    base = "https://articles.example.invalid"
    article_urls = [f"{base}/article-{index:02d}" for index in range(1, 21)]
    files = {
        "index.html": _document(
            "記事ネットワーク一覧",
            f"{base}/",
            "文字コードと記事メタデータを含む二十記事の合成ネットワークです。",
            links="<a href='/article-01'>最初の記事</a>",
            jsonld={
                "@context": "https://schema.org",
                "@type": "CollectionPage",
                "name": "記事ネットワーク一覧",
            },
        ),
        "robots.txt": (
            "User-agent: OAI-SearchBot\nDisallow: /article-20\nUser-agent: *\nAllow: /\n"
        ),
    }
    byte_files: dict[str, bytes] = {}
    pages: list[dict[str, object]] = [{"file": "index.html", "requested_url": f"{base}/"}]
    for index, url in enumerate(article_urls, start=1):
        filename = f"article-{index:02d}.html"
        document = _document(
            f"検証記事{index:02d}",
            url,
            f"記事{index}の背景、判断根拠、実施内容、確認結果を説明する合成本文です。",
            links=(f"<a href='/article-{index + 1:02d}'>次の記事</a>" if index < 20 else ""),
            jsonld=(
                None
                if index == 20
                else _article_jsonld(f"検証記事{index:02d}", complete=index % 2 == 0)
            ),
            malformed_jsonld=index == 20,
        )
        definition: dict[str, object] = {
            "file": filename,
            "requested_url": url,
        }
        if index == 5:
            document = document.replace("charset='utf-8'", "charset='Shift_JIS'")
            byte_files[filename] = document.encode("cp932")
            definition["headers"] = {"content-type": "text/html; charset=Shift_JIS"}
        else:
            files[filename] = document
        if index == 10:
            definition.update(
                {
                    "requested_url": f"{base}/old-article-10",
                    "final_url": url,
                    "redirect_history": [
                        {
                            "url": f"{base}/old-article-10",
                            "status_code": 301,
                            "location": f"{base}/middle-article-10",
                        },
                        {
                            "url": f"{base}/middle-article-10",
                            "status_code": 302,
                            "location": url,
                        },
                    ],
                }
            )
        pages.append(definition)
    manifest = {
        "schema_version": "1.0",
        "start_url": f"{base}/",
        "robots_url": f"{base}/robots.txt",
        "robots_file": "robots.txt",
        "sitemap_urls": [f"{base}/", *article_urls[:-1]],
        "pages": pages,
    }
    return _write_bundle(root, manifest, files, byte_files)


BUNDLE_BUILDERS: dict[str, Callable[[Path], Path]] = {
    "site_signals": build_site_signals,
    "media_authority": build_media_authority,
    "encoding_redirect": build_encoding_redirect,
    "topic_cluster": build_topic_cluster,
    "article_network": build_article_network,
}
