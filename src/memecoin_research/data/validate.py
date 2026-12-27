"""Archive integrity helpers for immutable raw historical data."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

_CHUNK_SIZE = 1024 * 1024
_BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_BASE58_INDEX = {char: index for index, char in enumerate(_BASE58_ALPHABET)}


class ArchiveIntegrityError(ValueError):
    """Raised when a raw archive does not match its expected identity."""


def decode_base58(value: str) -> bytes:
    """Decode a Base58 string without depending on a Solana SDK."""
    if not isinstance(value, str) or not value:
        raise ValueError("base58 value must be a non-empty string")
    number = 0
    for char in value:
        digit = _BASE58_INDEX.get(char)
        if digit is None:
            raise ValueError(f"invalid base58 character: {char!r}")
        number = number * 58 + digit
    raw = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    leading_zeros = len(value) - len(value.lstrip("1"))
    return b"\x00" * leading_zeros + raw


def valid_base58_bytes(value: object, nbytes: int) -> bool:
    """Return whether a value is Base58 that decodes to exactly ``nbytes`` bytes."""
    if not isinstance(value, str) or not value:
        return False
    try:
        return len(decode_base58(value)) == nbytes
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class ArchiveDigest:
    """Computed identity of a local raw archive."""

    path: Path
    size_bytes: int
    sha256: str


def digest_archive(path: str | Path) -> ArchiveDigest:
    """Compute the SHA-256 digest and byte size of an archive without modifying it."""
    archive_path = Path(path)
    digest = sha256()
    size_bytes = 0

    with archive_path.open("rb") as handle:
        while chunk := handle.read(_CHUNK_SIZE):
            digest.update(chunk)
            size_bytes += len(chunk)

    return ArchiveDigest(path=archive_path, size_bytes=size_bytes, sha256=digest.hexdigest())


def verify_archive(
    path: str | Path,
    *,
    expected_sha256: str,
    expected_size_bytes: int | None = None,
) -> ArchiveDigest:
    """Verify an archive and return its digest, failing closed on any mismatch."""
    result = digest_archive(path)
    expected_digest = expected_sha256.strip().lower()

    if len(expected_digest) != 64 or any(c not in "0123456789abcdef" for c in expected_digest):
        raise ArchiveIntegrityError("expected_sha256 must be a 64-character hexadecimal digest")
    if result.sha256 != expected_digest:
        raise ArchiveIntegrityError(
            f"SHA-256 mismatch for {result.path}: expected {expected_digest}, got {result.sha256}"
        )
    if expected_size_bytes is not None and result.size_bytes != expected_size_bytes:
        raise ArchiveIntegrityError(
            f"size mismatch for {result.path}: expected {expected_size_bytes} bytes, "
            f"got {result.size_bytes}"
        )

    return result
