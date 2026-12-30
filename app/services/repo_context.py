"""A repository on disk, and the choice of whole files for models that cannot use tools.

The repository is downloaded once. Files are ranked against the ticket with BM25 and
packed into a character budget.
"""

import math
import os
import re
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

IGNORED_DIRS = {
    ".git",
    "node_modules",
    "vendor",
    "dist",
    "build",
    "venv",
    ".venv",
    "__pycache__",
    "target",
    ".next",
    "coverage",
}
MANIFESTS = {
    "pyproject.toml",
    "requirements.txt",
    "setup.py",
    "setup.cfg",
    "package.json",
    "go.mod",
    "cargo.toml",
    "pom.xml",
    "build.gradle",
    "gemfile",
    "composer.json",
    "tsconfig.json",
    "pytest.ini",
    "readme.md",
}
NOISE = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "cargo.lock", "go.sum"}
SECRET = re.compile(
    r"(^\.env($|\.(?!example|sample|template))|\.(pem|key|p12|pfx|keystore)$|^id_(rsa|ed25519|ecdsa)$)", re.I
)
MAX_FILE_BYTES = 200_000
MAX_FILE_CHARS = 12_000
MAX_LISTED = 400
STOP_WORDS = set(
    "a an and are as be by for from in is it of on or should that the then they this to user when with".split()
)


def tokenize(text: str) -> List[str]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [w for w in re.findall(r"[a-z][a-z0-9]+", text.lower()) if w not in STOP_WORDS]


def is_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    if "__tests__/" in path and re.search(r"\.[cm]?[jt]sx?$", name):
        return True
    return bool(re.search(r"(^test_|_test\.|\.test\.|\.spec\.|Tests?\.\w+$)", name))


class Inside:
    """Tells whether a path stays inside a folder. A repository can hold a link to any file of this server."""

    def __init__(self, root: Path):
        self.root = os.path.realpath(root)
        self._folders: Dict[str, bool] = {}

    def __call__(self, path: str) -> bool:
        full = os.path.join(self.root, path)
        folder = os.path.dirname(full)
        if folder not in self._folders:
            self._folders[folder] = self._holds(os.path.realpath(folder))
        return self._folders[folder] and (not os.path.islink(full) or self._holds(os.path.realpath(full)))

    def _holds(self, path: str) -> bool:
        return path == self.root or path.startswith(self.root + os.sep)


class RepoSnapshot:
    """A local, read-only copy of a repository at one commit."""

    def __init__(self, root: Path):
        self.root = root
        self.paths: List[str] = []
        for folder, dirs, names in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
            for name in sorted(names):
                self.paths.append((Path(folder) / name).relative_to(root).as_posix())

    def exists(self, path: str) -> bool:
        return (self.root / path).exists()

    def mode(self, path: str) -> str:
        return "100755" if os.access(self.root / path, os.X_OK) else "100644"

    def read(self, path: str) -> Optional[str]:
        """Text of a file, or None if it is missing, binary, too large, likely a secret or a link out of the repository."""
        file = self.root / path
        if SECRET.search(file.name) or not Inside(self.root)(path) or not file.is_file() or file.stat().st_size > MAX_FILE_BYTES:
            return None
        try:
            # Bytes, not text mode: line endings must survive a round trip.
            return file.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            return None

    def select(self, query: str, budget: int) -> Dict[str, str]:
        """The most relevant files, as `path -> text`, using at most `budget` characters."""
        texts = {}
        for path in self.paths:
            if path.rsplit("/", 1)[-1].lower() not in NOISE:
                text = self.read(path)
                if text:
                    texts[path] = text
        scores = bm25(query, texts)
        ranked = sorted(texts, key=lambda p: (-scores[p], p))
        # Conventions first: root manifests and the most relevant existing test.
        first = [p for p in ranked if p.lower() in MANIFESTS] + [p for p in ranked if is_test(p)][:1]
        chosen: Dict[str, str] = {}
        for path in dict.fromkeys(first + ranked):
            limit = min(MAX_FILE_CHARS, 3000) if path.lower() in MANIFESTS else MAX_FILE_CHARS
            text = texts[path]
            if len(text) > limit:
                text = text[:limit] + f"\n[... {len(texts[path]) - limit} more characters not shown ...]"
            if len(text) <= budget:
                chosen[path] = text
                budget -= len(text)
            if budget < 200:
                break
        return chosen

    def manifests(self, budget: int) -> Dict[str, str]:
        """The start of the root manifests: they name the stack and its dependencies."""
        chosen = {}
        for path in self.paths:
            text = self.read(path) if path.lower() in MANIFESTS else None
            if text and budget > 0:
                chosen[path] = text[: min(1500, budget)]
                budget -= len(chosen[path])
        return chosen

    def listing(self) -> str:
        shown = self.paths[:MAX_LISTED]
        rest = len(self.paths) - len(shown)
        return "\n".join(shown) + (f"\n[... {rest} more files ...]" if rest else "")


# How people ask, and how the same thing is called in code.
_CALLED = [
    ({"sign", "signed", "signin", "login", "log", "logged", "password"}, "login signin sign_in auth authenticate session token user credential"), ({"pay", "paid", "payment", "price", "bill"}, "payment charge invoice price checkout billing"),
    ({"save", "saved", "store", "stored", "kept", "database"}, "save store insert database db repository write persist"), ({"mail", "email", "notify", "message"}, "mail email send notify smtp message"),
    ({"start", "starts", "started", "begin"}, "main start run app create_app serve"), ({"delete", "removed", "remove"}, "delete remove destroy drop"), ({"error", "errors", "fail", "fails"}, "error exception handle retry fail"),
    ({"allowed", "permission", "rights", "access"}, "permission role allow access authorize policy guard"), ({"upload", "file", "files"}, "upload file read write path"), ({"limit", "limits", "often"}, "limit rate throttle quota"),
]  # fmt: skip


def widen(question: str) -> str:
    """The question with the words that code uses for the same things."""
    said = set(re.findall(r"[a-z]+", question.lower()))
    return " ".join([question, *(words for asked, words in _CALLED if asked & said)])


def bm25(query: str, texts: Dict[str, str]) -> Dict[str, float]:
    """Okapi BM25 over path and contents; path words count five times."""
    terms = set(tokenize(query))
    docs = {p: Counter(tokenize(t) + tokenize(p) * 5) for p, t in texts.items()}
    lengths = {p: sum(c.values()) for p, c in docs.items()}
    average = (sum(lengths.values()) / len(lengths) if lengths else 0) or 1
    scores = {}
    frequency = {t: sum(1 for c in docs.values() if t in c) for t in terms}
    for path, counts in docs.items():
        score = 0.0
        for term in terms:
            if counts[term]:
                idf = math.log(1 + (len(docs) - frequency[term] + 0.5) / (frequency[term] + 0.5))
                tf = counts[term]
                score += idf * tf * 2.5 / (tf + 1.5 * (0.25 + 0.75 * lengths[path] / average))
        scores[path] = score
    return scores
