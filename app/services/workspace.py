"""The agent's working copy: the repository plus the changes made so far."""

import shutil
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.schemas.pipeline import ResolvedFile
from app.services.repo_context import RepoSnapshot


class Workspace(RepoSnapshot):
    """A temporary copy. The snapshot it came from is never written to."""

    def __init__(self, base: Optional[RepoSnapshot], files: List[ResolvedFile]):
        self._folder = tempfile.TemporaryDirectory(prefix="sdlc-work-", ignore_cleanup_errors=True)
        root = Path(self._folder.name).resolve()
        if base:
            shutil.copytree(base.root, root, dirs_exist_ok=True, symlinks=True)
        super().__init__(root)
        self.base = base
        self.files = {f.filepath: f for f in files}
        self.edited: Dict[str, None] = {}  # paths touched by tools, in order
        for file in files:
            self._put(file.filepath, file.content)
        self.version = 0

    def close(self) -> None:
        self._folder.cleanup()

    def __enter__(self) -> "Workspace":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _put(self, path: str, content: Optional[str]) -> None:
        target = self.root / path
        if content is None:
            target.unlink(missing_ok=True)
            self.paths = [p for p in self.paths if p != path]
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
        if path not in self.paths:
            self.paths.append(path)

    def write(self, path: str, content: Optional[str]) -> None:
        """Change a file, or delete it when `content` is None."""
        try:
            self._put(path, content)
        except (NotADirectoryError, IsADirectoryError, FileExistsError) as exc:
            raise ValueError(f"{path} cannot be written: a file and a folder have the same name") from exc
        self.edited[path] = None
        self.version += 1

    def original(self, path: str) -> Optional[str]:
        """The file as it is in the repository, before any change of this run."""
        return self.base.read(path) if self.base else None

    def step_start(self, path: str) -> Optional[str]:
        """The file as this step found it."""
        return self.files[path].content if path in self.files else self.original(path)

    def tool_changes(self) -> List[str]:
        """Files the tools really changed in this step."""
        return [p for p in self.edited if (self.read(p) if self.exists(p) else None) != self.step_start(p)]

    def changed_texts(self) -> Dict[str, Tuple[Optional[str], str]]:
        """`path -> (repository version, current version)` of every changed file that still exists."""
        result = {}
        for path in dict.fromkeys([*self.files, *self.edited]):
            text = self.read(path) if self.exists(path) else None
            if text is not None and text != self.original(path):
                result[path] = (self.original(path), text)
        return result
