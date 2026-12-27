from __future__ import annotations

import hashlib

import pytest

from memecoin_research.data.fetch import (
    download_archive,
    load_manifest,
    preserve_local_archive,
    record_archive,
)
from memecoin_research.data.validate import (
    ArchiveIntegrityError,
    digest_archive,
    verify_archive,
)


def test_digest_archive_reports_size_and_sha256(tmp_path):
    payload = b"shrine-archive-bytes\x00\x01"
    archive = tmp_path / "archive.bin"
    archive.write_bytes(payload)

    result = digest_archive(archive)

    assert result.path == archive
    assert result.size_bytes == len(payload)
    assert result.sha256 == hashlib.sha256(payload).hexdigest()


def test_verify_archive_accepts_matching_digest_and_size(tmp_path):
    payload = b"verified"
    archive = tmp_path / "archive.bin"
    archive.write_bytes(payload)
    expected = hashlib.sha256(payload).hexdigest().upper()

    result = verify_archive(archive, expected_sha256=expected, expected_size_bytes=len(payload))

    assert result.sha256 == expected.lower()


def test_verify_archive_rejects_hash_mismatch(tmp_path):
    archive = tmp_path / "archive.bin"
    archive.write_bytes(b"original")

    with pytest.raises(ArchiveIntegrityError, match="SHA-256 mismatch"):
        verify_archive(archive, expected_sha256="0" * 64)


def test_verify_archive_rejects_size_mismatch(tmp_path):
    payload = b"original"
    archive = tmp_path / "archive.bin"
    archive.write_bytes(payload)

    with pytest.raises(ArchiveIntegrityError, match="size mismatch"):
        verify_archive(
            archive,
            expected_sha256=hashlib.sha256(payload).hexdigest(),
            expected_size_bytes=len(payload) + 1,
        )


def test_verify_archive_rejects_malformed_expected_digest(tmp_path):
    archive = tmp_path / "archive.bin"
    archive.write_bytes(b"original")

    with pytest.raises(ArchiveIntegrityError, match="64-character hexadecimal"):
        verify_archive(archive, expected_sha256="not-a-sha256")


def test_existing_raw_archive_is_never_overwritten_with_different_bytes(tmp_path):
    destination = tmp_path / "raw" / "hour.jsonl.zst"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"preserved-original")
    source = tmp_path / "new-source.jsonl.zst"
    source.write_bytes(b"different-bytes")

    with pytest.raises(ArchiveIntegrityError, match="SHA-256 mismatch"):
        preserve_local_archive(source, destination)
    assert destination.read_bytes() == b"preserved-original"

    with pytest.raises(ArchiveIntegrityError, match="SHA-256 mismatch"):
        download_archive(
            "https://invalid.invalid/should-not-be-requested",
            destination,
            expected_sha256=hashlib.sha256(b"different-bytes").hexdigest(),
        )
    assert destination.read_bytes() == b"preserved-original"


def test_preserve_local_archive_verifies_and_copies_once(tmp_path):
    source = tmp_path / "source.jsonl.zst"
    payload = b"verified-archive-payload"
    source.write_bytes(payload)
    destination = tmp_path / "raw" / "hour.jsonl.zst"
    expected_sha = hashlib.sha256(payload).hexdigest()

    result = preserve_local_archive(
        source,
        destination,
        expected_sha256=expected_sha,
        expected_size_bytes=len(payload),
    )
    assert result["status"] == "copied"
    assert result["digest"].sha256 == expected_sha
    assert destination.read_bytes() == payload
    assert source.read_bytes() == payload

    second = preserve_local_archive(source, destination)
    assert second["status"] == "already_present"
    assert destination.read_bytes() == payload


def test_manifest_recording_is_idempotent_and_rejects_conflicting_hash(tmp_path):
    manifest_path = tmp_path / "manifest.json"
    first_path = tmp_path / "first.bin"
    first_path.write_bytes(b"first")
    first_digest = digest_archive(first_path)
    entry = record_archive(
        manifest_path,
        provider="shrine_replay",
        hour="2026-12-05_12",
        url="https://example.invalid/2026/12/05/12.jsonl.zst",
        path=str(first_path),
        digest=first_digest,
        source="test",
    )
    assert entry["sha256"] == first_digest.sha256
    before = manifest_path.read_bytes()
    same = record_archive(
        manifest_path,
        provider="shrine_replay",
        hour="2026-12-05_12",
        url="https://example.invalid/2026/12/05/12.jsonl.zst",
        path=str(first_path),
        digest=first_digest,
        source="test",
    )
    assert same == entry
    assert manifest_path.read_bytes() == before

    other_path = tmp_path / "other.bin"
    other_path.write_bytes(b"different")
    with pytest.raises(ArchiveIntegrityError, match="manifest conflict"):
        record_archive(
            manifest_path,
            provider="shrine_replay",
            hour="2026-12-05_12",
            url="https://example.invalid/2026/12/05/12.jsonl.zst",
            path=str(other_path),
            digest=digest_archive(other_path),
            source="test",
        )
    manifest = load_manifest(manifest_path)
    assert len(manifest["archives"]) == 1
    assert manifest["archives"][0]["sha256"] == first_digest.sha256
