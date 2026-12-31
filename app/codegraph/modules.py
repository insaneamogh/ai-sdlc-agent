"""Finds the files an import refers to, by the rules of each language. An import of an outside package finds none."""

import json
import posixpath
import re
import sys
from collections import defaultdict
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from app.codegraph.parser import language_of

SCRIPTS = {"javascript", "typescript", "tsx", "html", "vue", "svelte"}
PACKAGED = {"java", "kotlin", "scala", "csharp", "php", "swift"}
_INDEX = {"__init__", "index", "mod"}


def _loose_json(text: Optional[str]) -> dict:
    """tsconfig.json may hold comments and trailing commas."""
    text = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m[1] or "", text or "", flags=re.DOTALL)
    try:
        value = json.loads(re.sub(r",\s*([}\]])", r"\1", text))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


class Modules:
    def __init__(self, code: Iterable[str], paths: Iterable[str], read: Callable[[str], Optional[str]]):
        self.stems: Dict[str, List[str]] = defaultdict(list)  # path without its ending -> files
        self._ending: Dict[str, List[str]] = defaultdict(list)  # last part -> stems
        self._folders: Dict[str, List[str]] = defaultdict(list)
        for path in code:
            folder, name = posixpath.split(path)
            stem = name.rsplit(".", 1)[0]
            self._folders[folder].append(path)
            self.stems[posixpath.join(folder, stem)].append(path)
            if stem in _INDEX:
                self.stems[folder].append(path)
        for stem in self.stems:
            self._ending[posixpath.basename(stem)].append(stem)
        self._folder_ending: Dict[str, List[str]] = defaultdict(list)
        for folder in self._folders:
            self._folder_ending[posixpath.basename(folder)].append(folder)
        self._go: Dict[str, str] = {}
        self._named: Dict[str, str] = {}  # package or crate name -> its folder
        self._aliases: Dict[str, List[Tuple[str, str]]] = {}  # folder of a tsconfig -> (pattern, target)
        for path in paths:
            folder, name = posixpath.split(path)
            if name == "go.mod":
                found = re.search(r"(?m)^module\s+(\S+)", read(path) or "")
                self._go[found[1] if found else ""] = folder
            elif name == "Cargo.toml":
                found = re.search(r'(?m)^name\s*=\s*"([^"]+)"', read(path) or "")
                if found:
                    self._named[found[1].replace("-", "_")] = folder
            elif name == "package.json" and "node_modules" not in path:
                declared = _loose_json(read(path)).get("name")
                if isinstance(declared, str) and folder:
                    self._named[declared] = folder
            elif re.fullmatch(r"[tj]sconfig(\.\w+)?\.json", name):
                self._read_aliases(folder, _loose_json(read(path)).get("compilerOptions"))

    def _read_aliases(self, folder: str, options) -> None:
        if not isinstance(options, dict):
            return
        base = posixpath.normpath(posixpath.join(folder, str(options.get("baseUrl") or ".")))
        found = self._aliases.setdefault(folder, [])
        listed = options.get("paths")
        for pattern, targets in listed.items() if isinstance(listed, dict) else ():
            for target in targets if isinstance(targets, list) else ():
                found.append((pattern, _clean(posixpath.join(base, str(target)))))
        if options.get("baseUrl"):
            found.append(("*", _clean(posixpath.join(base, "*"))))

    def find(self, path: str, module: str) -> List[str]:
        language, folder = language_of(path), posixpath.dirname(path)
        if not module:
            return []
        if language == "python":
            return self._python(folder, module)
        if language in SCRIPTS:
            return self._script(folder, module)
        if language == "go":
            return self._go_package(module)
        if language == "rust":
            return self._rust(path, module)
        if language in ("c", "cpp"):
            return self._header(folder, module)
        if language in PACKAGED:
            return self._packaged(module)
        if language in ("bash", "r"):
            target = re.sub(r"\.\w+$", "", re.sub(r"^(\$\{?\w+\}?|\$\(.*\))/", "", module))
            return self._first(posixpath.join(folder, target), target)
        if module.startswith("."):  # Ruby
            return self._first(posixpath.join(folder, module))
        target = module.replace(".", "/") if language == "lua" else module
        return self._first(target, posixpath.join("lib", target)) or self._suffix(target.split("/"))

    def _first(self, *tries: str) -> List[str]:
        return next((self.stems[t] for t in map(_clean, tries) if t in self.stems), [])

    def _suffix(self, parts: List[str]) -> List[str]:
        """Files whose path ends in these parts, when there is only one such place."""
        target = "/".join(parts)
        found = [s for s in self._ending.get(parts[-1], ()) if s == target or s.endswith("/" + target)] if parts else []
        return self.stems[found[0]] if len(found) == 1 else []

    def _python(self, folder: str, module: str) -> List[str]:
        name = module.lstrip(".")
        dots, target = len(module) - len(name), name.replace(".", "/")
        if dots:
            for _ in range(dots - 1):
                folder = posixpath.dirname(folder)
            return self._first(posixpath.join(folder, target))
        if target in self.stems:
            return self.stems[target]
        if name.split(".")[0] in sys.stdlib_module_names:
            return []
        roots = []  # the folder that would have to be on Python's path
        for stem in self._ending.get(posixpath.basename(target), ()):
            if stem.endswith("/" + target):
                root = stem[: -len(target) - 1]
                above = folder == root or folder.startswith(root + "/")
                if above or "/" in target or posixpath.basename(root) in ("src", "lib", "python"):
                    roots.append((not above, -len(root), stem))
        roots.sort()
        return self.stems[roots[0][2]] if roots and (not roots[0][0] or len(roots) == 1) else []

    def _script(self, folder: str, module: str) -> List[str]:
        module = re.sub(r"\?.*$|\.([cm]?[jt]sx?|vue|svelte)$", "", module)
        if module.startswith("."):
            return self._first(posixpath.join(folder, module))
        at = folder
        while True:
            for pattern, target in self._aliases.get(at, ()):
                head, star, _ = pattern.partition("*")
                if module.startswith(head) if star else module == pattern:
                    found = self._first(target.replace("*", module[len(head) :]))
                    if found:
                        return found
            if module[:2] in ("@/", "~/", "#/"):
                found = self._first(posixpath.join(at, "src", module[2:]), posixpath.join(at, module[2:]))
                if found:
                    return found
            if not at:
                break
            at = posixpath.dirname(at)
        parts = module.split("/")
        for n in range(len(parts), 0, -1):
            home, rest = self._named.get("/".join(parts[:n])), "/".join(parts[n:])
            if home is not None:
                return self._first(*(posixpath.join(home, d, rest or "index") for d in ("", "src", "lib")))
        return []

    def _go_package(self, module: str) -> List[str]:
        for name, home in self._go.items():
            if name and (module == name or module.startswith(name + "/")):
                return [p for p in self._folders.get(_clean(posixpath.join(home, module[len(name) :].strip("/"))), ()) if not p.endswith("_test.go")]
        return [p for f in self._folders if f and not self._go and module.endswith("/" + f) for p in self._folders[f] if p.endswith(".go")]

    def _rust(self, path: str, module: str) -> List[str]:
        parts, folder = module.split("."), posixpath.dirname(path)
        name = posixpath.basename(path)
        inside = folder if name in ("mod.rs", "lib.rs", "main.rs") else path[:-3]
        source = re.match(r"(.*?\bsrc)(/|$)", folder)
        if parts[0] == "crate":
            base, parts = source[1] if source else folder, parts[1:]
        elif parts[0] in ("self", "super"):
            base = inside
            while parts and parts[0] in ("self", "super"):
                base = posixpath.dirname(base) if parts.pop(0) == "super" else base
        elif parts[0] in self._named:
            base = posixpath.join(self._named[parts[0]], "src")
            parts = parts[1:]
        else:
            return self._first(posixpath.join(inside, *parts))
        for n in range(len(parts), 0, -1):  # what is left over names something inside the file
            found = self._first(posixpath.join(base, *parts[:n]))
            if found:
                return found
        return self._first(posixpath.join(base, "lib"), posixpath.join(base, "main"), base) if not parts else []

    def _header(self, folder: str, module: str) -> List[str]:
        target = re.sub(r"\.(h|hh|hpp|hxx|inc)$", "", module)
        found = self._first(posixpath.join(folder, target), target, posixpath.join("include", target), posixpath.join("src", target))
        found = found or (self._suffix(target.split("/")) if target != module else [])
        if not found:
            return []
        # The functions a header announces are written in the source file of the same name.
        name = posixpath.basename(target)
        return list(dict.fromkeys(found + [p for s in self._ending.get(name, ())[:20] for p in self.stems[s] if p.endswith((".c", ".cc", ".cpp", ".cxx", ".ino"))]))

    def _packaged(self, module: str) -> List[str]:
        parts = [p for p in module.strip(".*_").split(".") if p]
        for n in range(max(1, len(parts) - 1)):  # the first parts may not be folders
            found = self._suffix(parts[n:])
            if found:
                return found
        for tail in (parts, parts[:-1]):
            target = "/".join(tail)
            found = [f for f in self._folder_ending.get(tail[-1], ()) if f == target or f.endswith("/" + target)] if len(tail) > 1 else []
            if len(found) == 1:
                return self._folders[found[0]]
        return []


def _clean(path: str) -> str:
    path = posixpath.normpath(path)
    return "" if path == "." else path
