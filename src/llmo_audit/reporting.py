from __future__ import annotations

import html
import math
from collections.abc import Iterable
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from .config import ReportLocale
from .i18n import (
    category_label,
    enum_label,
    localize_finding,
    localize_issue_group,
    localize_value,
    normalize_locale,
    translator,
)
from .models import Finding, FindingStatus, SiteSummary

_CATEGORY_ORDER = (
    "crawlability",
    "indexability",
    "metadata",
    "extractability",
    "structured_data",
    "authority",
    "links",
    "consistency",
)


def _point(center: float, radius: float, angle: float) -> tuple[float, float]:
    return (
        center + radius * math.cos(angle),
        center + radius * math.sin(angle),
    )


def radar_svg(values: dict[str, float], *, locale: ReportLocale | str) -> Markup:
    t = translator(locale)
    items = [(key, values[key]) for key in _CATEGORY_ORDER if key in values]
    if len(items) < 3:
        message = t("radar.insufficient")
        return Markup(f'<p class="muted">{message}</p>')
    size = 460
    center = size / 2
    radius = 132
    count = len(items)
    angles = [-math.pi / 2 + index * 2 * math.pi / count for index in range(count)]

    grid_parts: list[str] = []
    for ratio in (0.25, 0.5, 0.75, 1):
        points = " ".join(
            f"{x:.1f},{y:.1f}"
            for x, y in (_point(center, radius * ratio, angle) for angle in angles)
        )
        grid_parts.append(
            f'<polygon points="{points}" fill="none" stroke="#d9e2ec" stroke-width="1"/>'
        )
    axis_parts: list[str] = []
    label_parts: list[str] = []
    for (key, _value), angle in zip(items, angles, strict=True):
        x, y = _point(center, radius, angle)
        label_x, label_y = _point(center, radius + 22, angle)
        anchor = "middle"
        if label_x < center - 10:
            anchor = "end"
        elif label_x > center + 10:
            anchor = "start"
        axis_parts.append(
            f'<line x1="{center:.1f}" y1="{center:.1f}" '
            f'x2="{x:.1f}" y2="{y:.1f}" stroke="#d9e2ec"/>'
        )
        label_parts.append(
            f'<text x="{label_x:.1f}" y="{label_y:.1f}" text-anchor="{anchor}" '
            f'class="radar-label">{html.escape(category_label(key, locale))}</text>'
        )
    score_points = " ".join(
        f"{x:.1f},{y:.1f}"
        for (key, value), angle in zip(items, angles, strict=True)
        for x, y in [_point(center, radius * max(0, min(100, value)) / 100, angle)]
    )
    svg = (
        f'<svg viewBox="0 0 {size} {size}" role="img" '
        f'aria-label="{html.escape(t("radar.aria"))}">'
        + "".join(grid_parts)
        + "".join(axis_parts)
        + f'<polygon points="{score_points}" fill="#2864dc" fill-opacity=".22" '
        'stroke="#2864dc" stroke-width="3"/>' + "".join(label_parts) + "</svg>"
    )
    return Markup(svg)


def _environment(locale: ReportLocale | str) -> Environment:
    selected = normalize_locale(locale)
    template_dir = Path(__file__).parent / "templates"
    environment = Environment(
        loader=FileSystemLoader(template_dir),
        autoescape=select_autoescape(("html", "xml")),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    environment.globals["t"] = translator(selected)
    environment.filters["category_label"] = lambda value: category_label(value, selected)
    environment.filters["enum_label"] = lambda value: enum_label(value, selected)
    environment.filters["localized_value"] = lambda value: localize_value(value, selected)
    return environment


def render_engineer_report(
    *,
    start_url: str,
    summary: SiteSummary,
    findings: Iterable[Finding],
    engine_version: str,
    ruleset_version: str,
    locale: ReportLocale | str = ReportLocale.JA,
) -> str:
    selected = normalize_locale(locale)
    issues = [
        localize_finding(finding, selected)
        for finding in findings
        if finding.status != FindingStatus.PASS and finding.status != FindingStatus.NOT_APPLICABLE
    ]
    template = _environment(selected).get_template("engineer.html.j2")
    return template.render(
        audience="Engineer",
        locale=selected.value,
        start_url=start_url,
        summary=summary,
        findings=issues,
        radar=radar_svg(summary.radar, locale=selected),
        engine_version=engine_version,
        ruleset_version=ruleset_version,
    )


def render_stakeholder_report(
    *,
    start_url: str,
    summary: SiteSummary,
    findings: Iterable[Finding],
    engine_version: str,
    ruleset_version: str,
    locale: ReportLocale | str = ReportLocale.JA,
) -> str:
    selected = normalize_locale(locale)
    localized_findings = tuple(localize_finding(finding, selected) for finding in findings)
    finding_by_id = {finding.finding_id: finding for finding in localized_findings}
    blockers = [
        finding_by_id[finding_id]
        for finding_id in summary.critical_blocker_ids
        if finding_id in finding_by_id
    ]
    localized_summary = summary.model_copy(
        update={
            "issue_groups": tuple(
                localize_issue_group(group, selected) for group in summary.issue_groups
            )
        }
    )
    template = _environment(selected).get_template("stakeholder.html.j2")
    return template.render(
        audience="Stakeholder",
        locale=selected.value,
        start_url=start_url,
        summary=localized_summary,
        blockers=blockers,
        radar=radar_svg(summary.radar, locale=selected),
        engine_version=engine_version,
        ruleset_version=ruleset_version,
    )
