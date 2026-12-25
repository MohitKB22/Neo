"""Files the user gave Neo: uploaded from the app or dropped on it.

Neo keeps its own copy at ``<data dir>/uploads/<id>/<name>``, readable by the
file tools (as a read-only root of the path guard) and by nothing else. The
copy is the only thing deleted when the user deletes it: the original on their
computer is never touched. Deleting also drops what the tools read from the
file, while the conversations keep their messages.
"""

from __future__ import annotations

import contextlib
import hashlib
import mimetypes
import os
import shutil
from pathlib import Path
from typing import Any

from privia_security.paths import sanitize_filename
from privia_shared.errors import BadRequestError, NotFoundError, PayloadTooLargeError
from privia_shared.ids import new_id
from privia_storage.repositories import UploadRepository

#: The most files one request may carry.
MAX_FILES_PER_REQUEST = 20


class UploadStore:
    def __init__(self, repository: UploadRepository, directory: Path, *, max_bytes: int) -> None:
        self.repository = repository
        self.directory = directory
        self.max_bytes = max_bytes

    def ensure_directory(self) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):  # filesystems without permissions
            os.chmod(self.directory, 0o700)
        return self.directory

    # -- reading --------------------------------------------------------------

    def public(self, row: dict[str, Any]) -> dict[str, Any]:
        path = Path(row["stored_path"])
        return {
            "id": row["id"],
            "name": row["name"],
            "path": str(path),
            "size_bytes": int(row["size_bytes"]),
            "media_type": row["media_type"],
            "created_at": row["created_at"],
            "conversations": self.repository.conversations_using(str(path)),
            "missing": not path.is_file(),
        }

    def list(self) -> list[dict[str, Any]]:
        return [self.public(row) for row in self.repository.list()]

    def get(self, upload_id: str) -> dict[str, Any]:
        row = self.repository.get(upload_id)
        if row is None:
            raise NotFoundError("That file is no longer in Neo.", details={"id": upload_id})
        return row

    def path(self, upload_id: str) -> Path:
        path = Path(self.get(upload_id)["stored_path"])
        if not path.is_file():
            raise NotFoundError("Neo's copy of that file is missing.", details={"id": upload_id})
        return path

    # -- adding ---------------------------------------------------------------

    def add(self, name: str, data: bytes, media_type: str = "") -> dict[str, Any]:
        if len(data) > self.max_bytes:
            raise PayloadTooLargeError(
                f"'{name}' is {len(data):,} bytes, above the {self.max_bytes:,} byte limit."
            )
        clean = sanitize_filename(Path(name or "").name, fallback="file")
        if not clean:
            raise BadRequestError("That file has no usable name.")
        upload_id = new_id("upl")
        folder = self.ensure_directory() / upload_id
        folder.mkdir(mode=0o700)
        target = folder / clean
        with open(target, "xb") as handle:  # never overwrite
            handle.write(data)
        with contextlib.suppress(OSError):
            os.chmod(target, 0o600)
        kind = media_type or mimetypes.guess_type(clean)[0] or "application/octet-stream"
        row = self.repository.create(
            upload_id=upload_id,
            name=clean,
            stored_path=str(target),
            size_bytes=len(data),
            media_type=kind[:120],
            sha256=hashlib.sha256(data).hexdigest(),
        )
        return self.public(row)

    # -- deleting -------------------------------------------------------------

    def delete(self, upload_id: str) -> dict[str, Any]:
        row = self.get(upload_id)
        path = Path(row["stored_path"])
        conversations = self.repository.conversations_using(str(path))
        reads = self.repository.forget_reads(str(path))
        self._remove_copy(path)
        self.repository.delete(upload_id)
        return {
            "id": upload_id,
            "name": row["name"],
            "conversations": conversations,
            "reads_forgotten": reads,
        }

    def delete_all(self) -> int:
        rows = self.repository.list()
        for row in rows:
            self.delete(row["id"])
        # Anything left in the folder that no row knows about is Neo's too.
        if self.directory.is_dir():
            for child in self.directory.iterdir():
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child, ignore_errors=True)
        return len(rows)

    def _remove_copy(self, path: Path) -> None:
        """Delete Neo's copy and its folder, and nothing outside the uploads folder."""
        folder = path.parent
        root = self.directory.resolve()
        resolved = folder.resolve()
        if resolved.parent != root:
            raise BadRequestError("That copy is not inside Neo's uploads folder.")
        if path.is_file() and not path.is_symlink():
            path.unlink()
        if folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)
