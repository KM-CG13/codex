from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from llmo_audit.cli import app
from llmo_audit.config import AuditConfig
from llmo_audit.crawler import load_local_html
from llmo_audit.semantic import (
    SemanticEntity,
    SemanticManualPage,
    SemanticOverrides,
    SemanticPageResponse,
    SemanticResponse,
    SemanticSource,
    apply_semantic_result,
    export_semantic_request,
)
from llmo_audit.service import analyze_and_write
from llmo_audit.storage import OutputStore

FIXTURES = Path(__file__).parent / "fixtures"
GENERATED_AT = datetime(2026, 7, 27, tzinfo=UTC)


def _analysis(output: Path) -> bytes:
    store = OutputStore(output)
    site, snapshots = load_local_html(
        FIXTURES / "healthy.html",
        url="https://example.com/guide",
        output=store,
    )
    analyze_and_write(
        site=site,
        snapshots=snapshots,
        config=AuditConfig(max_pages=1),
        output=store,
        started_at=GENERATED_AT,
    )
    return (output / "findings.json").read_bytes()


def _write_model(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(
            value.model_dump(mode="json", exclude_none=True),
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )


def test_semantic_request_is_repeatable_and_content_bounded(tmp_path: Path) -> None:
    analysis = tmp_path / "analysis"
    _analysis(analysis)
    first_path = tmp_path / "first.json"
    second_path = tmp_path / "second.json"

    first, _destination = export_semantic_request(
        analysis,
        output=first_path,
        max_pages=1,
        max_text_characters=200,
    )
    second, _destination = export_semantic_request(
        analysis,
        output=second_path,
        max_pages=1,
        max_text_characters=200,
    )

    assert first_path.read_bytes() == second_path.read_bytes()
    assert first.request_sha256 == second.request_sha256
    assert len(first.pages) == 1
    assert len(first.pages[0].payload.main_text) <= 200
    assert "do not produce or modify audit findings or scores" in first.instructions


def test_manual_topics_override_ai_while_other_ai_candidates_remain(
    tmp_path: Path,
) -> None:
    analysis = tmp_path / "analysis"
    original_findings = _analysis(analysis)
    request, _destination = export_semantic_request(analysis)
    request_page = request.pages[0]
    response = SemanticResponse(
        request_sha256=request.request_sha256,
        provider="example-provider",
        model="example-model-1",
        prompt_version=request.prompt_contract_version,
        temperature=0,
        generated_at=GENERATED_AT,
        provider_request_id="request-123",
        pages=(
            SemanticPageResponse(
                url=request_page.payload.url,
                input_sha256=request_page.input_sha256,
                topics=("AI topic",),
                search_intents=("Learn about the product",),
                entities=(
                    SemanticEntity(
                        name="Example Product",
                        entity_type="Product",
                        confidence=0.9,
                    ),
                ),
            ),
        ),
    )
    overrides = SemanticOverrides(
        revision="review-1",
        pages=(
            SemanticManualPage(
                url=request_page.payload.url,
                topics=("Reviewed topic",),
                note="Approved by content owner",
            ),
        ),
    )
    response_path = tmp_path / "response.json"
    overrides_path = tmp_path / "overrides.json"
    _write_model(response_path, response)
    _write_model(overrides_path, overrides)

    result, destination = apply_semantic_result(
        analysis,
        response_path=response_path,
        overrides_path=overrides_path,
    )

    assert destination == analysis / "semantic-result.json"
    assert result.provider == "example-provider"
    assert result.model == "example-model-1"
    assert result.temperature == 0
    assert result.provider_request_id == "request-123"
    assert result.overrides_sha256 is not None
    assert result.override_revision == "review-1"
    assert result.static_scoring_affected is False
    assert result.pages[0].source == SemanticSource.AI_WITH_MANUAL
    assert result.pages[0].topics == ("Reviewed topic",)
    assert result.pages[0].search_intents == ("Learn about the product",)
    assert result.pages[0].entities[0].name == "Example Product"
    assert result.pages[0].manual_fields == ("topics",)
    assert (analysis / "findings.json").read_bytes() == original_findings


def test_semantic_apply_without_api_creates_explicit_fallback(
    tmp_path: Path,
) -> None:
    analysis = tmp_path / "analysis"
    _analysis(analysis)
    export_semantic_request(analysis)

    result, _destination = apply_semantic_result(analysis)

    assert result.provider is None
    assert result.response_sha256 is None
    assert all(page.source == SemanticSource.FALLBACK for page in result.pages)
    assert all(page.topics == () for page in result.pages)


def test_semantic_response_with_wrong_request_hash_is_rejected(
    tmp_path: Path,
) -> None:
    analysis = tmp_path / "analysis"
    _analysis(analysis)
    request, _destination = export_semantic_request(analysis)
    response = SemanticResponse(
        request_sha256="0" * 64,
        provider="example-provider",
        model="example-model-1",
        prompt_version=request.prompt_contract_version,
        temperature=0,
        generated_at=GENERATED_AT,
        pages=(),
    )
    response_path = tmp_path / "response.json"
    _write_model(response_path, response)

    with pytest.raises(ValueError, match="request_sha256 does not match"):
        apply_semantic_result(analysis, response_path=response_path)


def test_semantic_request_tampering_is_rejected(tmp_path: Path) -> None:
    analysis = tmp_path / "analysis"
    _analysis(analysis)
    request, request_path = export_semantic_request(analysis)
    data = json.loads(request_path.read_text(encoding="utf-8"))
    data["pages"][0]["payload"]["title"] = "Tampered"
    request_path.write_text(
        json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    with pytest.raises(ValueError, match="request_sha256 does not match"):
        apply_semantic_result(analysis)
    assert request.request_sha256 == data["request_sha256"]


def test_semantic_cli_exports_and_applies_fallback_in_japanese(
    tmp_path: Path,
) -> None:
    analysis = tmp_path / "analysis"
    _analysis(analysis)
    runner = CliRunner()

    exported = runner.invoke(
        app,
        ["semantic-export", str(analysis), "--max-pages", "1"],
    )
    applied = runner.invoke(app, ["semantic-apply", str(analysis)])

    assert exported.exit_code == 0, exported.output
    assert "セマンティック要求を1ページ分出力しました" in exported.output
    assert applied.exit_code == 0, applied.output
    assert "fallback 1ページ" in applied.output
    assert "静的Findingおよびスコアは変更していません" in applied.output
