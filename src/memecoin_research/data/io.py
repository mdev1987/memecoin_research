"""Streaming helpers for zstd-compressed JSON Lines research artifacts."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import orjson
import zstandard


def iter_zstd_lines(path: Path) -> Iterator[bytes]:
    """Yield decompressed byte lines without loading the archive into memory."""
    with Path(path).open("rb") as handle:
        reader = zstandard.ZstdDecompressor().stream_reader(handle, read_across_frames=True)
        buffer = b""
        try:
            while True:
                chunk = reader.read(1 << 20)
                if not chunk:
                    break
                buffer += chunk
                lines = buffer.split(b"\n")
                buffer = lines.pop()
                yield from lines
        finally:
            reader.close()
        if buffer:
            yield buffer


def iter_zstd_json(path: Path) -> Iterator[tuple[int, Any]]:
    """Yield ``(line_number, parsed_json)`` from a normalized JSONL.zst file."""
    for line_no, raw in enumerate(iter_zstd_lines(path), 1):
        stripped = raw.strip()
        if stripped:
            yield line_no, orjson.loads(stripped)


class ZstdJsonlWriter:
    """Context manager writing one compact JSON object per zstd line."""

    def __init__(self, path: Path, *, level: int = 3) -> None:
        self.path = Path(path)
        self.level = level
        self._handle: Any = None
        self._writer: Any = None

    def __enter__(self) -> ZstdJsonlWriter:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("wb")
        compressor = zstandard.ZstdCompressor(level=self.level)
        self._writer = compressor.stream_writer(self._handle, closefd=False)
        return self

    def write(self, payload: Any) -> None:
        self._writer.write(orjson.dumps(payload, option=orjson.OPT_APPEND_NEWLINE))

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        if self._writer is not None:
            self._writer.close()
        if self._handle is not None:
            self._handle.close()
