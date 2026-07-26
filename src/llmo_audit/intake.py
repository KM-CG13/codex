from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from lxml import etree, html

from .extractor import decode_html
from .models import FrozenModel, PageSnapshot, SiteContext
from .storage import OutputStore

INTAKE_SCHEMA_VERSION = "1.0"
INTAKE_SCANNER_VERSION = "2026.07"

_EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)
_PHONE_RE = re.compile(r"(?<!\d)(?:\+81[- ]?|0)\d{1,4}[- ]\d{1,4}[- ]\d{3,4}(?!\d)")
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----",
    re.IGNORECASE,
)
_AWS_ACCESS_KEY_RE = re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])")
_JWT_RE = re.compile(
    r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\."
    r"[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])"
)
_GENERIC_SECRET_RE = re.compile(
    r"""(?ix)
    (?:api[_-]?key|client[_-]?secret|access[_-]?token|auth[_-]?token|password)
    \s*[:=]\s*
    ["']?([A-Za-z0-9_./+=-]{12,})
    """
)
_SENSITIVE_FIELD_RE = re.compile(
    r"(?:e-?mail|phone|tel|address|postal|zip|birth|birthday|"
    r"first.?name|last.?name|full.?name|氏名|住所|電話|生年月日)",
    re.IGNORECASE,
)
_SENSITIVE_QUERY_KEYS = {
    "access_token",
    "api_key",
    "apikey",
    "auth",
    "code",
    "email",
    "key",
    "password",
    "session",
    "sessionid",
    "sig",
    "signature",
    "token",
}


class IntakeSeverity(StrEnum):
    WARNING = "warning"
    BLOCKER = "blocker"


class IntakeStatus(StrEnum):
    CLEAR = "clear"
    REVIEW_REQUIRED = "review_required"
    BLOCKED = "blocked"


class IntakeFinding(FrozenModel):
    code: str
    severity: IntakeSeverity
    url: str
    occurrences: int


class IntakeReport(FrozenModel):
    schema_version: str = INTAKE_SCHEMA_VERSION
    scanner_version: str = INTAKE_SCANNER_VERSION
    start_url: str
    scanned_pages: int
    status: IntakeStatus
    blocker_count: int
    warning_count: int
    findings: tuple[IntakeFinding, ...]


@dataclass
class _FindingAccumulator:
    occurrences: int


class _Collector:
    def __init__(self) -> None:
        self._items: dict[tuple[str, IntakeSeverity, str], _FindingAccumulator] = defaultdict(
            lambda: _FindingAccumulator(occurrences=0)
        )

    def add(
        self,
        *,
        code: str,
        severity: IntakeSeverity,
        url: str,
        values: tuple[str, ...],
    ) -> None:
        if not values:
            return
        item = self._items[(code, severity, _safe_url(url))]
        item.occurrences += len(values)

    def findings(self) -> tuple[IntakeFinding, ...]:
        return tuple(
            IntakeFinding(
                code=code,
                severity=severity,
                url=url,
                occurrences=item.occurrences,
            )
            for (code, severity, url), item in sorted(
                self._items.items(),
                key=lambda entry: (
                    0 if entry[0][1] == IntakeSeverity.BLOCKER else 1,
                    entry[0][0],
                    entry[0][2],
                ),
            )
        )


def _safe_url(value: str) -> str:
    try:
        parts = urlsplit(value)
    except ValueError:
        return "(invalid URL)"
    hostname = parts.hostname or ""
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    netloc = hostname
    try:
        port = parts.port
    except ValueError:
        return "(invalid URL)"
    if port is not None:
        netloc = f"{netloc}:{port}"
    query = "<redacted>" if parts.query else ""
    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))


def _matches(pattern: re.Pattern[str], text: str, *, group: int = 0) -> tuple[str, ...]:
    return tuple(match.group(group) for match in pattern.finditer(text))


def _is_payment_card(candidate: str) -> bool:
    digits = "".join(character for character in candidate if character.isdigit())
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    total = 0
    parity = len(digits) % 2
    for index, character in enumerate(digits):
        value = int(character)
        if index % 2 == parity:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _scan_url(url: str, collector: _Collector) -> None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return
    if parts.username or parts.password:
        collector.add(
            code="url_userinfo",
            severity=IntakeSeverity.BLOCKER,
            url=url,
            values=(f"{parts.username or ''}:{parts.password or ''}",),
        )
    values = tuple(
        value
        for key, value in parse_qsl(parts.query, keep_blank_values=False)
        if key.lower() in _SENSITIVE_QUERY_KEYS and value
    )
    collector.add(
        code="sensitive_url_parameter",
        severity=IntakeSeverity.BLOCKER,
        url=url,
        values=values,
    )


def _scan_forms(source: str, url: str, collector: _Collector) -> None:
    try:
        tree = html.fromstring(
            source,
            base_url=url,
            parser=html.HTMLParser(recover=True, no_network=True),
        )
    except (etree.ParserError, ValueError):
        return
    password_fields: list[str] = []
    password_values: list[str] = []
    personal_fields: list[str] = []
    personal_values: list[str] = []
    hidden_tokens: list[str] = []
    for index, element in enumerate(tree.xpath("//input|//textarea|//select")):
        field_type = (element.get("type") or "").lower()
        field_name = " ".join(
            filter(
                None,
                (
                    element.get("name"),
                    element.get("id"),
                    element.get("autocomplete"),
                    field_type,
                ),
            )
        )
        value = element.get("value") or ""
        identity = f"{element.tag}:{index}:{field_name}"
        if field_type == "password" or "password" in field_name.lower():
            password_fields.append(identity)
            if value:
                password_values.append(value)
        if _SENSITIVE_FIELD_RE.search(field_name):
            personal_fields.append(identity)
            if value:
                personal_values.append(value)
        if (
            field_type == "hidden"
            and value
            and any(
                token in field_name.lower()
                for token in ("csrf", "xsrf", "token", "nonce", "signature")
            )
        ):
            hidden_tokens.append(value)
    for element in tree.xpath("//meta[@content]"):
        name = " ".join(filter(None, (element.get("name"), element.get("property")))).lower()
        if any(
            token in name for token in ("csrf", "xsrf", "api-key", "auth-token", "access-token")
        ):
            hidden_tokens.append(element.get("content") or "")
    collector.add(
        code="password_form_field",
        severity=IntakeSeverity.WARNING,
        url=url,
        values=tuple(password_fields),
    )
    collector.add(
        code="prefilled_password",
        severity=IntakeSeverity.BLOCKER,
        url=url,
        values=tuple(password_values),
    )
    collector.add(
        code="personal_data_form_field",
        severity=IntakeSeverity.WARNING,
        url=url,
        values=tuple(personal_fields),
    )
    collector.add(
        code="prefilled_personal_data",
        severity=IntakeSeverity.BLOCKER,
        url=url,
        values=tuple(personal_values),
    )
    collector.add(
        code="embedded_request_token",
        severity=IntakeSeverity.BLOCKER,
        url=url,
        values=tuple(value for value in hidden_tokens if value),
    )


def _scan_page(
    snapshot: PageSnapshot,
    body: bytes,
    collector: _Collector,
) -> None:
    url = snapshot.final_url
    _scan_url(snapshot.requested_url, collector)
    _scan_url(snapshot.final_url, collector)
    for header, value in snapshot.headers.items():
        normalized_header = header.lower()
        if normalized_header == "set-cookie" and value:
            collector.add(
                code="set_cookie_header",
                severity=IntakeSeverity.BLOCKER,
                url=url,
                values=(value,),
            )
        if (
            normalized_header
            in {
                "authorization",
                "proxy-authorization",
                "x-api-key",
                "x-auth-token",
            }
            and value
        ):
            collector.add(
                code="authentication_header",
                severity=IntakeSeverity.BLOCKER,
                url=url,
                values=(value,),
            )
        if normalized_header == "location":
            _scan_url(value, collector)

    source, _warning = decode_html(body, snapshot.headers.get("content-type"))
    collector.add(
        code="private_key",
        severity=IntakeSeverity.BLOCKER,
        url=url,
        values=_matches(_PRIVATE_KEY_RE, source),
    )
    collector.add(
        code="aws_access_key",
        severity=IntakeSeverity.BLOCKER,
        url=url,
        values=_matches(_AWS_ACCESS_KEY_RE, source),
    )
    collector.add(
        code="jwt",
        severity=IntakeSeverity.BLOCKER,
        url=url,
        values=_matches(_JWT_RE, source),
    )
    collector.add(
        code="generic_secret",
        severity=IntakeSeverity.BLOCKER,
        url=url,
        values=_matches(_GENERIC_SECRET_RE, source, group=1),
    )
    collector.add(
        code="email_address",
        severity=IntakeSeverity.WARNING,
        url=url,
        values=_matches(_EMAIL_RE, source),
    )
    collector.add(
        code="phone_number",
        severity=IntakeSeverity.WARNING,
        url=url,
        values=_matches(_PHONE_RE, source),
    )
    collector.add(
        code="payment_card_number",
        severity=IntakeSeverity.BLOCKER,
        url=url,
        values=tuple(
            candidate
            for candidate in _matches(_CARD_CANDIDATE_RE, source)
            if _is_payment_card(candidate)
        ),
    )
    _scan_forms(source, url, collector)


def scan_intake_directory(directory: Path) -> IntakeReport:
    directory = directory.resolve()
    context_path = directory / "site-context.json"
    snapshots_path = directory / "snapshots.jsonl"
    for required in (context_path, snapshots_path):
        if not required.exists():
            raise ValueError(f"Missing required intake file: {required}")
    context = SiteContext.model_validate_json(context_path.read_text(encoding="utf-8"))
    snapshots = tuple(
        PageSnapshot.model_validate_json(line)
        for line in snapshots_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    store = OutputStore(directory)
    collector = _Collector()
    for snapshot in sorted(
        snapshots,
        key=lambda item: (item.final_url, item.requested_url, item.body_sha256),
    ):
        body = store.load_snapshot(snapshot.snapshot_path)
        observed_hash = hashlib.sha256(body).hexdigest()
        if observed_hash != snapshot.body_sha256:
            raise ValueError(f"Snapshot hash mismatch during intake: {snapshot.snapshot_path}")
        if len(body) != snapshot.body_size:
            raise ValueError(f"Snapshot size mismatch during intake: {snapshot.snapshot_path}")
        _scan_page(snapshot, body, collector)
    findings = collector.findings()
    blocker_count = sum(
        finding.occurrences for finding in findings if finding.severity == IntakeSeverity.BLOCKER
    )
    warning_count = sum(
        finding.occurrences for finding in findings if finding.severity == IntakeSeverity.WARNING
    )
    status = (
        IntakeStatus.BLOCKED
        if blocker_count
        else IntakeStatus.REVIEW_REQUIRED
        if warning_count
        else IntakeStatus.CLEAR
    )
    return IntakeReport(
        start_url=_safe_url(context.start_url),
        scanned_pages=len(snapshots),
        status=status,
        blocker_count=blocker_count,
        warning_count=warning_count,
        findings=findings,
    )


def intake_report_json(report: IntakeReport) -> str:
    return (
        json.dumps(
            report.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
        + "\n"
    )


def render_intake_markdown(report: IntakeReport) -> str:
    status_labels = {
        IntakeStatus.CLEAR: "問題なし",
        IntakeStatus.REVIEW_REQUIRED: "要レビュー",
        IntakeStatus.BLOCKED: "公開不可",
    }
    lines = [
        "# ゴールデンケース受け入れ検査",
        "",
        f"- 判定: {status_labels[report.status]}",
        f"- 対象: `{report.start_url}`",
        f"- 検査ページ: {report.scanned_pages}",
        f"- blocker: {report.blocker_count}",
        f"- warning: {report.warning_count}",
        "",
        "| 重要度 | コード | URL | 件数 |",
        "|---|---|---|---:|",
    ]
    lines.extend(
        f"| {finding.severity.value} | {finding.code} | `{finding.url}` | {finding.occurrences} |"
        for finding in report.findings
    )
    if not report.findings:
        lines.append("| - | 検出なし | - | 0 |")
    lines.extend(
        [
            "",
            "検出値および検出値から生成したhashは出力していません。",
        ]
    )
    return "\n".join(lines) + "\n"
