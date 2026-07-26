from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def _run(*arguments: str, repository: Path) -> None:
    subprocess.run(
        [sys.executable, *arguments],
        cwd=repository,
        check=True,
    )


def main() -> None:
    repository = Path(__file__).resolve().parents[1]
    _run("-m", "ruff", "check", ".", repository=repository)
    _run("-m", "ruff", "format", "--check", ".", repository=repository)
    _run("-m", "pytest", repository=repository)
    _run(
        "-m",
        "llmo_audit",
        "golden-check",
        "golden/cases",
        repository=repository,
    )
    _run(
        "-m",
        "llmo_audit",
        "golden-report",
        "golden",
        "--policy",
        "golden/corpus-policy.json",
        repository=repository,
    )


if __name__ == "__main__":
    main()
