"""KiCad drawings: which parts are in the circuit, and what they are worth."""

import posixpath
import re
from collections import defaultdict
from typing import Dict, List, Tuple

from app.insight.project import Project
from app.services.repo_context import Inside

MAX_BYTES, MAX_FILES = 8_000_000, 20
# The letters in front of a number on the board -> what kind of part it is.
_PARTS = {"R": "resistor", "C": "capacitor", "L": "coil", "D": "diode or LED", "Q": "transistor", "U": "chip", "IC": "chip", "J": "connector", "P": "connector", "CN": "connector", "SW": "switch", "S": "switch", "Y": "clock crystal", "X": "clock crystal", "F": "fuse", "K": "relay", "M": "motor", "BT": "battery", "LS": "speaker", "BZ": "buzzer", "RV": "adjustable resistor", "TP": "test point", "H": "mounting hole", "FB": "filter bead", "T": "transformer", "RN": "resistor row", "LED": "diode or LED", "A": "module", "MK": "microphone"}


def _parts(text: str, board: bool) -> List[Tuple[str, str, str]]:
    """(name on the board, value, library entry) of every part."""
    found = []
    # Each part begins at the first level below the drawing, with two spaces or one tab before it.
    for block in re.split(r"\n(?:  |\t)\((?=\w)", text)[1:]:
        if not re.match(r"footprint\b|module\b" if board else r"symbol\b(?!s|_)", block):
            continue
        fields = dict(re.findall(r'\(property\s+"([^"]+)"\s+"((?:[^"\\]|\\.)*)"', block))
        name = fields.get("Reference") or next(iter(re.findall(r'\(fp_text\s+reference\s+"?([^"\s)]+)', block)), "")
        value = fields.get("Value") or next(iter(re.findall(r'\(fp_text\s+value\s+"?([^"\s)]+)', block)), "")
        entry = re.search(r'\(lib_id\s+"([^"]+)"' if not board else r'(?:footprint|module)\s+"?([^"\s)]+)', block)
        if name and not name.startswith("#") and re.match(r"[A-Za-z]+", name):
            found.append((name, value, entry[1] if entry else ""))
    return found


def read(project: Project) -> List[dict]:
    out, inside = [], Inside(project.root)
    paths = [p for p in project.paths if p.lower().endswith((".kicad_sch", ".kicad_pcb"))]
    drawn = {p.rsplit(".", 1)[0] for p in paths if p.endswith(".kicad_sch")}
    for path in [p for p in paths if p.endswith(".kicad_sch") or p.rsplit(".", 1)[0] not in drawn][:MAX_FILES]:
        file = project.root / path
        if not inside(path) or not file.is_file() or file.stat().st_size > MAX_BYTES:
            continue
        groups: Dict[Tuple[str, str, str], List[str]] = defaultdict(list)
        for name, value, entry in _parts(file.read_text("utf-8", "replace"), path.endswith(".kicad_pcb")):
            kind = _PARTS.get(re.match(r"[A-Za-z]+", name)[0].upper(), "part")
            if name not in groups[kind, value, entry]:
                groups[kind, value, entry].append(name)
        if groups:
            rows = [{"kind": k, "value": v, "entry": e, "names": sorted(names, key=lambda n: (re.sub(r"\d+", "", n), int(re.search(r"\d+", n)[0]) if re.search(r"\d+", n) else 0))[:60], "count": len(names)} for (k, v, e), names in groups.items()]
            out.append({"file": path, "name": posixpath.basename(path).rsplit(".", 1)[0], "count": sum(r["count"] for r in rows), "parts": sorted(rows, key=lambda r: (-r["count"], r["kind"], r["value"]))[:200]})
    return out
