"""Code sent from the browser as a ZIP: for projects that are on no Git host, or on one this server cannot reach."""

import os
import shutil
import stat
import time
import uuid
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import AsyncIterator, List, Optional, Tuple

from app.coding.workspace import MAX_FILES, MAX_TOTAL, WorkspaceError, is_secret
from app.config import get_settings

MAX_UPLOAD = 100 * 1024 * 1024
KEEP, KEEP_SECONDS = 5, 86_400  # uploads nobody started a session with, per person
_SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", "__MACOSX", ".DS_Store"}


def _folder(user_id: str = "") -> Path:
    return Path(get_settings().data_dir).expanduser().resolve() / "uploads" / user_id


def find(user_id: str, upload_id: str) -> Optional[Path]:
    """The stored file, if this user uploaded it."""
    path = _folder(user_id) / f"{upload_id}.zip"
    return path if upload_id.isalnum() and path.is_file() else None


async def save(user_id: str, chunks: AsyncIterator[bytes]) -> dict:
    folder, upload_id = _folder(user_id), uuid.uuid4().hex
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path, size = folder / f"{upload_id}.zip", 0
    try:
        with path.open("wb") as f:
            async for chunk in chunks:
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise WorkspaceError(f"That is over {MAX_UPLOAD >> 20} MB. Leave out datasets and build output, and try again.")
                f.write(chunk)
        files, secrets = _members(path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    for old in sorted(folder.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)[KEEP:]:
        old.unlink(missing_ok=True)
    return {"id": upload_id, "files": len(files), "left_out": secrets[:20]}


def clear_old() -> None:
    base, limit = _folder(), time.time() - KEEP_SECONDS
    for path in base.glob("*/*.zip") if base.is_dir() else ():
        if path.stat().st_mtime < limit:
            path.unlink(missing_ok=True)


def _members(path: Path) -> Tuple[List[Tuple[zipfile.ZipInfo, PurePosixPath]], List[str]]:
    """What to unpack and where, without the folder that wraps everything, and the names of files that hold keys."""
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
    except (zipfile.BadZipFile, ValueError) as e:
        raise WorkspaceError("That is not a ZIP file") from e
    found, secrets = [], []
    for info in infos:
        name = PurePosixPath(info.filename.replace("\\", "/"))
        if info.is_dir() or stat.S_ISLNK(info.external_attr >> 16) or _SKIP & set(name.parts):
            continue
        if name.is_absolute() or ".." in name.parts or not name.parts or ":" in name.parts[0]:
            raise WorkspaceError(f"The ZIP has an unsafe path: {info.filename[:100]}")
        if info.flag_bits & 1:
            raise WorkspaceError("The ZIP has a password. Upload one without.")
        if is_secret(name.name):
            secrets.append(name.as_posix())
        else:
            found.append((info, name))
    if not found:
        raise WorkspaceError("There are no files to work on in there")
    if len(found) > MAX_FILES or sum(i.file_size for i, _ in found) > MAX_TOTAL:
        raise WorkspaceError(f"That is too much to work on: at most {MAX_FILES:,} files and {MAX_TOTAL // 1_000_000} MB unpacked.")
    if len({n.parts[0] for _, n in found}) == 1 and all(len(n.parts) > 1 for _, n in found):
        found = [(i, PurePosixPath(*n.parts[1:])) for i, n in found]
    return found, secrets


def unpack(path: Path, target: Path) -> None:
    members, _ = _members(path)
    left = MAX_TOTAL  # counted while writing: the sizes in the file are only a claim
    try:
        with zipfile.ZipFile(path) as archive:
            for info, name in members:
                out = target / name
                out.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as src, out.open("xb") as dst:
                    while chunk := src.read(1 << 20):
                        left -= len(chunk)
                        if left < 0:
                            raise WorkspaceError("The ZIP unpacks to more than it says")
                        dst.write(chunk)
                if info.external_attr >> 16 & 0o100:
                    os.chmod(out, 0o755)
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, OSError) as e:
        shutil.rmtree(target, ignore_errors=True)
        raise WorkspaceError("The ZIP is damaged or uses an unusual format. Create it again and retry.") from e
    except WorkspaceError:
        shutil.rmtree(target, ignore_errors=True)
        raise
