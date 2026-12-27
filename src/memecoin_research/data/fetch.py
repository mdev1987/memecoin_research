"""Reproducible remote archive fetching and local manifest preservation.

Raw archives are downloaded to temporary files first, hashed while streaming,
verified against expected identity when supplied, and only then atomically
moved into place. Existing archives are never overwritten with different bytes.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from .validate import ArchiveDigest, ArchiveIntegrityError, digest_archive

DEFAULT_SHRINE_BASE = "https://replay.shrine.trade/pump"
DEFAULT_PUMPAPI_BASE = "https://replay.pumpapi.io"
USER_AGENT = "memecoin-research-stage1/0.1"
DEFAULT_HEADERS = {"User-Agent": USER_AGENT}
_HOUR_RE = re.compile(r"^(\d{4})[-/](\d{2})[-/](\d{2})[-_/](\d{2})$")


@dataclass(frozen=True, slots=True)
class HourSpec:
    """Normalized UTC archive-hour identifiers."""

    label: str
    key: str
    start_epoch: int


def parse_hour_label(value: str) -> HourSpec:
    """Parse ``YYYY-MM-DD_HH`` or ``YYYY/MM/DD/HH`` into archive identifiers."""
    match = _HOUR_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"invalid hour label {value!r}; expected YYYY-MM-DD_HH")
    year, month, day, hour = (int(part) for part in match.groups())
    dt = datetime(year, month, day, hour, tzinfo=UTC)
    return HourSpec(
        label=f"{year:04d}-{month:02d}-{day:02d}_{hour:02d}",
        key=f"{year:04d}/{month:02d}/{day:02d}/{hour:02d}",
        start_epoch=int(dt.timestamp()),
    )


def shrine_index_url(base_url: str = DEFAULT_SHRINE_BASE) -> str:
    return f"{base_url.rstrip('/')}/index.json"


def shrine_hour_url(hour: str, base_url: str = DEFAULT_SHRINE_BASE) -> str:
    return f"{base_url.rstrip('/')}/{parse_hour_label(hour).key}.jsonl.zst"


def pumpapi_hour_url(hour: str, base_url: str = DEFAULT_PUMPAPI_BASE) -> str:
    return f"{base_url.rstrip('/')}/{parse_hour_label(hour).key}.jsonl.zst"


def head_url(url: str, *, timeout: float = 20.0, retries: int = 1) -> dict[str, Any]:
    """Perform a HEAD request and return compact availability metadata."""
    last_error = ""
    for attempt in range(retries + 1):
        request = urllib.request.Request(url, method="HEAD", headers=DEFAULT_HEADERS)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                content_length = response.headers.get("Content-Length")
                return {
                    "status": int(response.status),
                    "bytes": int(content_length) if content_length else None,
                    "etag": response.headers.get("ETag"),
                    "last_modified": response.headers.get("Last-Modified"),
                    "content_type": response.headers.get("Content-Type"),
                }
        except urllib.error.HTTPError as exc:
            if exc.code != 404 and attempt < retries:
                time.sleep(0.2 * (attempt + 1))
                continue
            return {"status": int(exc.code), "error": f"HTTP {exc.code}"}
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
            if attempt < retries:
                time.sleep(0.2 * (attempt + 1))
                continue
    return {"status": None, "error": last_error or "request failed"}


def fetch_json(url: str, *, timeout: float = 60.0, retries: int = 2) -> Any:
    """Fetch and parse one JSON document with simple retries."""
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        request = urllib.request.Request(url, headers=DEFAULT_HEADERS)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(0.25 * (attempt + 1))
    raise RuntimeError(f"failed to fetch JSON {url}: {last_error}")


def save_json_atomic(path: Path, payload: Any) -> None:
    """Write deterministic pretty JSON atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temp, path)


def _download_once(
    url: str,
    part_path: Path,
    *,
    timeout: float,
) -> tuple[ArchiveDigest, dict[str, str | None]]:
    digest = sha256()
    size_bytes = 0
    request = urllib.request.Request(url, headers=DEFAULT_HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response, part_path.open("wb") as out:
        headers = {
            "etag": response.headers.get("ETag"),
            "last_modified": response.headers.get("Last-Modified"),
            "content_type": response.headers.get("Content-Type"),
        }
        while chunk := response.read(1024 * 1024):
            out.write(chunk)
            digest.update(chunk)
            size_bytes += len(chunk)
    return ArchiveDigest(path=part_path, size_bytes=size_bytes, sha256=digest.hexdigest()), headers


def download_archive(
    url: str,
    destination: Path,
    *,
    expected_sha256: str | None = None,
    expected_size_bytes: int | None = None,
    max_retries: int = 2,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Download, verify, and atomically preserve one raw archive.

    If the destination already exists it is verified and reused. A mismatch
    raises ``ArchiveIntegrityError`` and never overwrites the existing file.
    """
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    expected_digest = expected_sha256.strip().lower() if expected_sha256 else None

    if destination.exists():
        if expected_digest or expected_size_bytes is not None:
            if expected_digest is None:
                existing = digest_archive(destination)
                if existing.size_bytes != expected_size_bytes:
                    raise ArchiveIntegrityError(
                        f"existing archive {destination} size {existing.size_bytes} != "
                        f"expected {expected_size_bytes}"
                    )
                return {"status": "already_present", "digest": existing, "headers": {}}
            result = _verify_existing(destination, expected_digest, expected_size_bytes)
        else:
            result = digest_archive(destination)
        return {"status": "already_present", "digest": result, "headers": {}}

    part = destination.with_name(f".{destination.name}.part")
    last_error: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            partial_digest, headers = _download_once(url, part, timeout=timeout)
            if expected_digest and partial_digest.sha256 != expected_digest:
                raise ArchiveIntegrityError(
                    f"SHA-256 mismatch for {url}: expected {expected_digest}, "
                    f"got {partial_digest.sha256}"
                )
            if expected_size_bytes is not None and partial_digest.size_bytes != expected_size_bytes:
                raise ArchiveIntegrityError(
                    f"size mismatch for {url}: expected {expected_size_bytes} bytes, "
                    f"got {partial_digest.size_bytes}"
                )
            os.replace(part, destination)
            final = ArchiveDigest(
                path=destination,
                size_bytes=partial_digest.size_bytes,
                sha256=partial_digest.sha256,
            )
            return {"status": "downloaded", "digest": final, "headers": headers}
        except ArchiveIntegrityError:
            part.unlink(missing_ok=True)
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            part.unlink(missing_ok=True)
            if attempt < max_retries:
                time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"failed to download {url}: {last_error}")


def preserve_local_archive(
    source: Path,
    destination: Path,
    *,
    expected_sha256: str | None = None,
    expected_size_bytes: int | None = None,
) -> dict[str, Any]:
    """Preserve an already-downloaded verified archive without overwriting.

    The source is verified (or hashed) before copying. The destination is
    written through a temporary file and atomically moved into place. If the
    destination already exists it must verify to the same content or an
    ``ArchiveIntegrityError`` is raised.
    """
    source = Path(source)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if expected_sha256 is not None:
        from .validate import verify_archive

        source_digest = verify_archive(
            source,
            expected_sha256=expected_sha256.lower(),
            expected_size_bytes=expected_size_bytes,
        )
    else:
        source_digest = digest_archive(source)
    if expected_size_bytes is not None and source_digest.size_bytes != expected_size_bytes:
        raise ArchiveIntegrityError(
            f"source size {source_digest.size_bytes} != expected {expected_size_bytes}"
        )

    if destination.exists():
        _verify_existing(destination, source_digest.sha256, source_digest.size_bytes)
        return {"status": "already_present", "digest": source_digest, "headers": {}}

    part = destination.with_name(f".{destination.name}.part")
    part.unlink(missing_ok=True)
    try:
        shutil.copyfile(source, part)
        copied = verify_archive(
            part,
            expected_sha256=source_digest.sha256,
            expected_size_bytes=source_digest.size_bytes,
        )
        os.replace(part, destination)
    except Exception:
        part.unlink(missing_ok=True)
        raise
    final = ArchiveDigest(
        path=destination,
        size_bytes=copied.size_bytes,
        sha256=copied.sha256,
    )
    return {"status": "copied", "digest": final, "headers": {}}


def _verify_existing(
    destination: Path,
    expected_sha256: str,
    expected_size_bytes: int | None,
) -> ArchiveDigest:
    from .validate import verify_archive

    return verify_archive(
        destination,
        expected_sha256=expected_sha256,
        expected_size_bytes=expected_size_bytes,
    )


def load_manifest(path: Path) -> dict[str, Any]:
    """Load the local archive manifest, creating an empty structure if absent."""
    if not path.exists():
        return {"version": 1, "archives": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("archives"), list):
        raise ValueError(f"invalid archive manifest: {path}")
    return data


def record_archive(
    manifest_path: Path,
    *,
    provider: str,
    hour: str,
    url: str,
    path: str,
    digest: ArchiveDigest,
    source: str,
    headers: dict[str, Any] | None = None,
    retrieved_at_utc: str | None = None,
    notes: str | None = None,
    status: str = "verified",
) -> dict[str, Any]:
    """Insert or verify one archive record in the immutable local manifest.

    Re-recording the same verified provider/hour/digest is idempotent and keeps
    the original provenance record unchanged.
    """
    manifest = load_manifest(manifest_path)
    hour_label = parse_hour_label(hour).label
    entry = {
        "provider": provider,
        "hour": hour_label,
        "url": url,
        "path": path,
        "size_bytes": digest.size_bytes,
        "sha256": digest.sha256,
        "source": source,
        "status": status,
        "etag": (headers or {}).get("etag"),
        "last_modified": (headers or {}).get("last_modified"),
        "retrieved_at_utc": retrieved_at_utc or datetime.now(UTC).isoformat(),
        "verified_at_utc": datetime.now(UTC).isoformat(),
    }
    if notes is not None:
        entry["notes"] = notes
    for existing in manifest["archives"]:
        if existing.get("provider") == provider and existing.get("hour") == hour_label:
            if (
                existing.get("sha256") != digest.sha256
                or existing.get("size_bytes") != digest.size_bytes
            ):
                raise ArchiveIntegrityError(
                    f"manifest conflict for {provider} {hour_label}: existing hash differs"
                )
            return existing
    manifest["archives"].append(entry)
    manifest["archives"].sort(key=lambda item: (item["provider"], item["hour"]))
    save_json_atomic(manifest_path, manifest)
    return entry
