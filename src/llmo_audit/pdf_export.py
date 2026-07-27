from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

_WINDOWS_BROWSER_CANDIDATES = (
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
)
_PATH_BROWSER_NAMES = (
    "msedge",
    "microsoft-edge",
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "chrome",
)


class PdfExportError(RuntimeError):
    pass


def find_browser(explicit: Path | None = None) -> Path:
    if explicit is not None:
        candidate = explicit.expanduser().resolve()
        if not candidate.is_file():
            raise PdfExportError(f"Browser executable was not found: {candidate}")
        return candidate

    configured = os.environ.get("LLMO_AUDIT_BROWSER")
    if configured:
        candidate = Path(configured).expanduser().resolve()
        if candidate.is_file():
            return candidate
        raise PdfExportError(
            "LLMO_AUDIT_BROWSER points to a browser executable that does not exist"
        )

    for candidate in _WINDOWS_BROWSER_CANDIDATES:
        if candidate.is_file():
            return candidate
    for name in _PATH_BROWSER_NAMES:
        if executable := shutil.which(name):
            return Path(executable).resolve()
    raise PdfExportError(
        "A Chromium-based browser was not found. Install Chrome or Edge, "
        "or pass --browser with the executable path."
    )


def export_report_pdfs(
    analysis_directory: Path,
    *,
    output: Path | None = None,
    browser: Path | None = None,
) -> tuple[Path, ...]:
    analysis_directory = analysis_directory.resolve()
    report_paths: tuple[Path, ...] = (
        analysis_directory / "report-engineer.html",
        analysis_directory / "report-sales.html",
    )
    missing = [path.name for path in report_paths if not path.is_file()]
    if missing:
        raise PdfExportError(f"Missing HTML report files: {', '.join(missing)}")
    rendered_report_paths = (
        analysis_directory / "report-render-engineer.html",
        analysis_directory / "report-render-sales.html",
    )
    rendered_present = tuple(path.is_file() for path in rendered_report_paths)
    if any(rendered_present) and not all(rendered_present):
        missing_rendered = [
            path.name
            for path, present in zip(rendered_report_paths, rendered_present, strict=True)
            if not present
        ]
        raise PdfExportError(
            f"Incomplete rendered-DOM report pair; missing: {', '.join(missing_rendered)}"
        )
    if all(rendered_present):
        report_paths += rendered_report_paths

    browser_executable = find_browser(browser)
    output_directory = output.resolve() if output is not None else analysis_directory / "pdf"
    output_directory.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []
    with tempfile.TemporaryDirectory(
        prefix="llmo-audit-pdf-",
        ignore_cleanup_errors=True,
    ) as profile:
        for report_path in report_paths:
            destination = output_directory / f"{report_path.stem}.pdf"
            temporary_destination = Path(profile) / destination.name
            command = [
                str(browser_executable),
                "--headless=new",
                "--disable-gpu",
                "--disable-extensions",
                "--disable-background-networking",
                "--no-pdf-header-footer",
                "--run-all-compositor-stages-before-draw",
                f"--user-data-dir={profile}",
                f"--print-to-pdf={temporary_destination}",
                report_path.as_uri(),
            ]
            try:
                result = subprocess.run(
                    command,
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise PdfExportError(
                    f"Browser PDF export failed for {report_path.name}: {exc}"
                ) from exc
            if result.returncode != 0:
                detail = (result.stderr or result.stdout).strip()
                raise PdfExportError(f"Browser PDF export failed for {report_path.name}: {detail}")
            deadline = time.monotonic() + 15
            previous_size = -1
            stable_checks = 0
            while time.monotonic() < deadline:
                current_size = (
                    temporary_destination.stat().st_size if temporary_destination.is_file() else 0
                )
                if current_size > 0 and current_size == previous_size:
                    stable_checks += 1
                    if stable_checks >= 2:
                        break
                else:
                    stable_checks = 0
                previous_size = current_size
                time.sleep(0.1)
            if not temporary_destination.is_file() or temporary_destination.stat().st_size == 0:
                raise PdfExportError(
                    f"Browser reported success but did not create {destination.name}"
                )
            temporary_destination.replace(destination)
            written.append(destination)
    return tuple(written)
