from __future__ import annotations

import gzip
import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", exclude_none=True)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


class OutputStore:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.snapshots_dir = self.root / "snapshots"
        self.root.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)

    def _save_content_addressed(
        self,
        body: bytes,
        *,
        directory_name: str,
    ) -> tuple[str, str]:
        digest = hashlib.sha256(body).hexdigest()
        directory = self.root / directory_name
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / f"{digest}.html.gz"
        if not destination.exists():
            destination.write_bytes(gzip.compress(body, compresslevel=9, mtime=0))
        relative = destination.relative_to(self.root).as_posix()
        return digest, relative

    def save_snapshot(self, body: bytes) -> tuple[str, str]:
        return self._save_content_addressed(body, directory_name="snapshots")

    def save_rendered_snapshot(self, body: bytes) -> tuple[str, str]:
        return self._save_content_addressed(body, directory_name="rendered-snapshots")

    def load_snapshot(self, relative_path: str) -> bytes:
        path = (self.root / relative_path).resolve()
        if self.root not in path.parents:
            raise ValueError("Snapshot path escapes the output directory")
        return gzip.decompress(path.read_bytes())

    def write_json(self, name: str, value: BaseModel | Any) -> Path:
        path = self.root / name
        data = _jsonable(value)
        serialized = json.dumps(
            data,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
        path.write_text(f"{serialized}\n", encoding="utf-8", newline="\n")
        return path

    def write_jsonl(self, name: str, values: Iterable[BaseModel | Any]) -> Path:
        path = self.root / name
        lines: list[str] = []
        for value in values:
            data = _jsonable(value)
            lines.append(
                json.dumps(
                    data,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
        path.write_text(
            "\n".join(lines) + ("\n" if lines else ""),
            encoding="utf-8",
            newline="\n",
        )
        return path

    def write_text(self, name: str, value: str) -> Path:
        path = self.root / name
        path.write_text(value, encoding="utf-8", newline="\n")
        return path
