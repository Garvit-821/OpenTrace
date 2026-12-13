"""Local filesystem ArtifactStore with atomic writes, symlink rejection, and SHA-256 verification."""

from __future__ import annotations

import contextlib
import hashlib
import os
import stat
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import BinaryIO

from opentrace_server.storage.protocol import (
    ArtifactNotFoundError,
    PayloadTooLargeError,
    StoredObject,
    UnsafeStorageKeyError,
    validate_storage_key,
)


class LocalArtifactStore:
    backend = "local"

    def __init__(self, root: Path) -> None:
        self._raw_root = root.absolute()
        self.root = root.resolve()

    def _assert_safe_ancestors(self, target: Path, *, check_leaf: bool) -> None:
        """Verify that neither root nor any path component under root is a symlink (even dangling)."""
        if self._raw_root.is_symlink():
            raise UnsafeStorageKeyError("Storage root cannot be a symlink.")
        rel_parts = target.relative_to(self.root).parts
        limit = len(rel_parts) if check_leaf else len(rel_parts) - 1
        cur = self.root
        for part in rel_parts[:limit]:
            cur = cur / part
            if cur.is_symlink():
                raise UnsafeStorageKeyError("Symlinks are forbidden inside artifact storage.")

    def _resolve(self, key: str, *, check_leaf: bool = True) -> Path:
        validate_storage_key(key)
        candidate = self.root.joinpath(*key.split("/"))
        # Resolve without following a missing leaf, then ensure containment within root.
        resolved_parent = candidate.parent.resolve()
        if not resolved_parent.is_relative_to(self.root):
            raise UnsafeStorageKeyError("Storage key escapes storage root.")
        resolved = resolved_parent / candidate.name
        if not resolved.is_relative_to(self.root):
            raise UnsafeStorageKeyError("Storage key escapes storage root.")
        self._assert_safe_ancestors(candidate, check_leaf=check_leaf)
        return candidate

    def put(self, key: str, data: bytes) -> StoredObject:
        return self.put_stream(key, (data,))

    def put_stream(self, key: str, chunks: Iterable[bytes], *, max_bytes: int | None = None) -> StoredObject:
        dest = self._resolve(key, check_leaf=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Re-check ancestors and containment after mkdir to reject intra-root symlink races.
        self._assert_safe_ancestors(dest, check_leaf=True)
        if not dest.parent.resolve().is_relative_to(self.root):
            raise UnsafeStorageKeyError("Storage directory escaped root.")

        hasher = hashlib.sha256()
        total = 0
        fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as fh:
                for chunk in chunks:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if max_bytes is not None and total > max_bytes:
                        raise PayloadTooLargeError("Artifact exceeds maximum upload size.")
                    hasher.update(chunk)
                    fh.write(chunk)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, dest)
            with contextlib.suppress(OSError):
                dir_fd = os.open(str(dest.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise
        return StoredObject(storage_key=key, byte_size=total, sha256=f"sha256:{hasher.hexdigest()}")

    def open(self, key: str) -> BinaryIO:
        path = self._resolve(key, check_leaf=True)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(str(path), flags)
        except FileNotFoundError:
            raise ArtifactNotFoundError(key) from None
        except OSError as exc:
            # ELOOP when O_NOFOLLOW rejects a symlink
            if path.is_symlink():
                raise UnsafeStorageKeyError("Artifact target cannot be a symlink.") from exc
            raise
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ArtifactNotFoundError(key)
            return os.fdopen(fd, "rb")
        except BaseException:
            with contextlib.suppress(OSError):
                os.close(fd)
            raise

    def get(self, key: str) -> bytes:
        with self.open(key) as fh:
            return fh.read()

    def delete(self, key: str) -> bool:
        path = self._resolve(key, check_leaf=True)
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False

    def exists(self, key: str) -> bool:
        path = self._resolve(key, check_leaf=True)
        return path.is_file() and not path.is_symlink()
