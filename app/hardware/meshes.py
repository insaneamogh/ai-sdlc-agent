"""Finds the shape files a robot model names, and measures them. They are only read, and only from inside the project."""

import base64
import posixpath
import re
import struct
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

from app.services.repo_context import Inside

SENT = (".stl", ".obj", ".xml", ".urdf", ".mtl")  # what the 3D page can open
MAX_SENT = 25_000_000
MAX_MEASURED = 60_000_000


class Shape(NamedTuple):
    name: str  # as the model writes it
    path: str  # in the project, or nothing
    status: str  # here, missing, outside (another package) or unknown (cannot be read without expanding)
    hint: str = ""  # a file whose name differs only in capital letters


class Places:
    """Where files are: package names, folders, and names without regard to capital letters."""

    def __init__(self, root: Path, paths: List[str]):
        self.root, self.paths = root, set(paths)
        self.inside = Inside(root)
        self._lower = {p.lower(): p for p in paths}
        self.packages: Dict[str, str] = {}
        for path in paths:
            if posixpath.basename(path) == "package.xml":
                file = root / path
                text = file.read_text("utf-8", "replace")[:100_000] if self.inside(path) and file.is_file() else ""
                name = re.search(r"<name>\s*([\w-]+)\s*</name>", text)
                if name:
                    self.packages.setdefault(name[1], posixpath.dirname(path))

    def find(self, base: str, name: str, folder: str = "") -> Shape:
        """`base` is the file that names it, `folder` where that kind of file is kept (MuJoCo's meshdir)."""
        text = name.strip()
        if "$" in text and not re.match(r"\$\(find(-pkg-share)?\s+[\w-]+\)", text):
            return Shape(name, "", "unknown")
        found = re.match(r"(?:package|model)://([\w.-]+)/(.*)|(?:file://)?\$\(find(?:-pkg-share)?\s+([\w-]+)\)/(.*)", text)
        if found:
            package, rest = found[1] or found[3], found[2] or found[4]
            sure = package in self.packages
            homes = [self.packages[package]] if sure else sorted({p[: p.index(f"/{package}/") + len(package) + 1] for p in self.paths if f"/{package}/" in p} | ({package} if any(p.startswith(package + "/") for p in self.paths) else set()), key=len)
            tries = [posixpath.normpath(posixpath.join(h, rest)) for h in homes]
            if not any(t in self.paths for t in tries):
                # A model that was copied out of its package still lies next to its meshes.
                near = self._up(base, rest)
                if near or not sure:
                    return Shape(name, near, "here") if near else Shape(name, "", "outside")
        elif re.match(r"[a-z]+://", text) and not text.startswith("file://"):
            return Shape(name, "", "outside")
        else:
            text = text.removeprefix("file://")
            if text.startswith("/"):
                return Shape(name, "", "outside")
            tries = [posixpath.normpath(posixpath.join(posixpath.dirname(base), folder, text)), posixpath.normpath(posixpath.join(posixpath.dirname(base), text))]
        for path in tries:
            if path in self.paths and self.inside(path):
                return Shape(name, path, "here")
        other = next((self._lower[p.lower()] for p in tries if p.lower() in self._lower), "")
        if any(p.startswith("..") for p in tries):
            return Shape(name, "", "outside")
        return Shape(name, "", "missing", other)

    def _up(self, base: str, rest: str) -> str:
        folder = posixpath.dirname(base)
        while True:
            path = posixpath.normpath(posixpath.join(folder, rest))
            if path in self.paths and self.inside(path):
                return path
            if not folder:
                return ""
            folder = posixpath.dirname(folder)


@lru_cache(maxsize=2_000)
def size(root: Path, path: str) -> Optional[Tuple[List[float], List[float]]]:
    """(lowest, highest) corner of an STL or OBJ file, in its own units."""
    file, suffix = root / path, posixpath.splitext(path)[1].lower()
    if suffix not in (".stl", ".obj") or not file.is_file() or file.stat().st_size > MAX_MEASURED:
        return None
    data = file.read_bytes()
    if suffix == ".stl" and len(data) >= 84:
        count = struct.unpack_from("<I", data, 80)[0]
        if len(data) == 84 + 50 * count and count:
            step = max(1, count // 5_000)  # enough points for the outline
            low, high = [1e30] * 3, [-1e30] * 3
            for i in range(0, count, step):
                values = struct.unpack_from("<9f", data, 84 + 50 * i + 12)
                for k in range(9):
                    axis = k % 3
                    low[axis], high[axis] = min(low[axis], values[k]), max(high[axis], values[k])
            return (low, high) if all(-1e9 < x < 1e9 for x in (*low, *high)) else None
    pattern = rb"(?m)^\s*vertex\s+(\S+)\s+(\S+)\s+(\S+)" if suffix == ".stl" else rb"(?m)^v\s+(\S+)\s+(\S+)\s+(\S+)"
    low, high, any_found = [1e30] * 3, [-1e30] * 3, False
    for m in re.finditer(pattern, data):
        try:
            point = [float(x) for x in m.groups()]
        except ValueError:
            return None
        any_found = True
        for k in range(3):
            low[k], high[k] = min(low[k], point[k]), max(high[k], point[k])
    return (low, high) if any_found else None


def is_pointer(root: Path, path: str) -> bool:
    """Git LFS leaves a short text in place of a large file that was not fetched."""
    file = root / path
    return file.is_file() and file.stat().st_size < 400 and file.read_bytes().startswith(b"version https://git-lfs")


def send(root: Path, paths: List[str], file: str, limit: int = MAX_SENT) -> dict:
    """A model and the files it names, as the 3D page needs them. What cannot be sent is listed as missing."""
    places = Places(root, paths)
    xml = (root / file).read_text("utf-8", "replace")
    meshes: Dict[str, str] = {}
    missing: List[str] = []
    left, queue, seen = limit - len(xml), [(file, xml)], {file}
    # MuJoCo keeps the folder of the shapes in one place for all files.
    folder = re.search(r"<compiler\b[^>]*\b(?:meshdir|assetdir)\s*=\s*\"([^\"]*)\"", xml)
    while queue:
        base, text = queue.pop(0)
        named = re.findall(r"<mesh\b[^>]*?\b(?:filename|file)\s*=\s*[\"']([^\"']+)", text) + re.findall(r"<uri>\s*([^<\s]+\.(?:stl|obj|dae))\s*</uri>", text, re.I)
        for name in dict.fromkeys([*named, *re.findall(r"<include\b[^>]*?\bfile\s*=\s*[\"']([^\"']+)", text)]):
            shape = places.find(file if name in named else base, name, folder[1] if folder and name in named else "")
            if shape.path in seen:
                continue
            if shape.status != "here" or is_pointer(root, shape.path):
                missing.append(name)
                continue
            seen.add(shape.path)
            size_now = (root / shape.path).stat().st_size
            if posixpath.splitext(shape.path)[1].lower() not in SENT or size_now > left:
                missing.append(name)
                continue
            left -= size_now
            data = (root / shape.path).read_bytes()
            meshes[shape.path] = base64.b64encode(data).decode("ascii")
            if shape.path.lower().endswith((".xml", ".urdf")):
                queue.append((shape.path, data.decode("utf-8", "replace")))
    return {"file": file, "xml": xml, "meshes": meshes, "missing": list(dict.fromkeys(missing))}
