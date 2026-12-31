"""Robot models: URDF, xacro, SDF and MuJoCo's MJCF, read into one form: parts, the joints between them, limits, masses and shapes."""

import ast
import math
import posixpath
import re
from typing import Dict, List, NamedTuple, Optional, Tuple

from app.hardware.meshes import Places, Shape, size
from app.hardware.xmltree import BadXml, Node, number, numbers, parse
from app.insight.project import Project, in_tests

FIXED = {"fixed", "weld"}
TURNS = {"revolute", "continuous", "hinge", "revolute2", "universal", "ball", "gearbox", "screw"}


class Geometry(NamedTuple):
    centre: Optional[List[float]]
    size: Optional[List[float]]  # of the box around it, in metres
    shape: Optional[Shape]


class Link(NamedTuple):
    name: str
    line: int
    file: str
    node: Node
    mass: Optional[float]
    inertia: Optional[List[float]]  # xx, yy, zz, xy, xz, yz about the centre of mass
    inertial: bool  # the element is there, whether its numbers can be read or not
    centre: Optional[List[float]]
    visual: bool
    collision: bool
    geometry: List[Geometry]


class Joint(NamedTuple):
    name: str
    type: str
    parent: str
    child: str
    axis: Optional[List[float]]
    lower: Optional[float]  # radians or metres
    upper: Optional[float]
    effort: Optional[float]
    velocity: Optional[float]
    mimic: str
    line: int
    file: str
    node: Node

    @property
    def moves(self) -> bool:
        return self.type not in FIXED


class Robot(NamedTuple):
    file: str
    format: str
    name: str
    root: Node
    links: List[Link]
    joints: List[Joint]
    sensors: List[dict]
    actuators: List[dict]
    meshes: List[Tuple[Shape, int, Optional[List[float]], str]]  # (file, line, scale, where it is written)
    expanded: bool  # everything is known. False for xacro, where a tool has to fill in the rest
    note: str


class Broken(NamedTuple):
    file: str
    line: int
    note: str


# ---- xacro: small sums and names of values, without the tool -----------------------------------------------------------------------


class Properties:
    """`${width / 2}` where width is written in the same file."""

    def __init__(self, root: Optional[Node] = None):
        self.known: Dict[str, str] = {}
        twice = set()
        for node in root.walk() if root else ():
            if node.tag in ("xacro:property", "property") and "name" in node.attrs and "value" in node.attrs:
                if node.attrs["name"] in self.known or node.parent and node.parent.tag != "robot":
                    twice.add(node.attrs["name"])
                self.known[node.attrs["name"]] = node.attrs["value"]
        for name in twice:
            self.known.pop(name, None)

    def fill(self, text: str, depth: int = 6) -> str:
        """The text with everything that can be worked out put in. What cannot stays as it is."""
        if "${" not in text or not depth:
            return text

        def value(m) -> str:
            try:
                return f"{self._sum(ast.parse(m[1].strip(), mode='eval').body, depth):.12g}"
            except (SyntaxError, ValueError, KeyError, ZeroDivisionError, OverflowError, TypeError, RecursionError, MemoryError):
                return m[0]

        return re.sub(r"\$\{([^{}]{1,200})\}", value, text)

    def _sum(self, node: ast.AST, depth: int) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in ("pi", "M_PI"):
                return math.pi
            return float(self.fill(self.known[node.id], depth - 1))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return self._sum(node.operand, depth) * (-1 if isinstance(node.op, ast.USub) else 1)
        if isinstance(node, ast.BinOp):
            a, b = self._sum(node.left, depth), self._sum(node.right, depth)
            if isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
                return a + b if isinstance(node.op, ast.Add) else a - b if isinstance(node.op, ast.Sub) else a * b if isinstance(node.op, ast.Mult) else a / b
        if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "radians" and len(node.args) == 1:
            return math.radians(self._sum(node.args[0], depth))
        if isinstance(node, ast.Attribute) and node.attr == "pi":
            return math.pi
        raise ValueError("not a simple sum")


# ---- the formats --------------------------------------------------------------------------------------------------------------


def _box(node: Node, kind: str, given: Properties, places: Places, file: str, meshes: list) -> Geometry:
    """The box around one `<visual>` or `<collision>` of a URDF."""
    origin = node.one("origin")
    centre = numbers(given.fill(origin.get("xyz", "0 0 0")), 3) if origin else [0.0, 0.0, 0.0]
    inside = node.one("geometry")
    if not inside:
        return Geometry(centre, None, None)
    for shape in inside.children:
        if shape.tag == "box":
            return Geometry(centre, numbers(given.fill(shape.get("size")), 3), None)
        if shape.tag in ("cylinder", "capsule"):
            r, length = number(given.fill(shape.get("radius"))), number(given.fill(shape.get("length")))
            return Geometry(centre, [2 * r, 2 * r, length] if r is not None and length is not None else None, None)
        if shape.tag == "sphere":
            r = number(given.fill(shape.get("radius")))
            return Geometry(centre, [2 * r] * 3 if r is not None else None, None)
        if shape.tag == "mesh":
            found = places.find(file, given.fill(shape.get("filename")))
            scale = numbers(given.fill(shape.get("scale", "1 1 1")), 3)
            meshes.append((found, shape.line, scale, kind))
            corners = size(places.root, found.path) if found.status == "here" and scale else None
            if corners:
                low, high = corners
                middle = [(a + b) / 2 * s for a, b, s in zip(low, high, scale)]
                turned = origin and any(numbers(given.fill(origin.get("rpy", "0 0 0")), 3) or [1])
                reach = max(abs(x) for x in middle) if turned else 0
                return Geometry([c + (0 if turned else m) for c, m in zip(centre, middle)] if centre else None, [abs(b - a) * abs(s) + 2 * reach for a, b, s in zip(low, high, scale)], found)
            return Geometry(centre, None, found)
    return Geometry(centre, None, None)


def _urdf(file: str, root: Node, places: Places, xacro: bool) -> Robot:
    given = Properties(root if xacro else None)
    links, joints, sensors, actuators, meshes = [], [], [], [], []
    get = lambda node, name, other="": given.fill(node.get(name, other)) if node else other  # noqa: E731
    skip = ("ros2_control", "gazebo", "transmission", "sensor")
    for node in root.walk():
        above, hidden = node.parent, False
        while above:
            hidden = hidden or above.tag in skip
            above = above.parent
        if hidden:
            continue
        if node.tag == "link" and "name" in node.attrs:
            inertial = node.one("inertial")
            tensor = inertial.one("inertia") if inertial else None
            six = [number(get(tensor, k)) for k in ("ixx", "iyy", "izz", "ixy", "ixz", "iyz")] if tensor else []
            # Leaving out a zero is allowed by most tools.
            six = [0.0 if v is None and k > 2 and not tensor.get(("ixy", "ixz", "iyz")[k - 3]) else v for k, v in enumerate(six)]
            centre = numbers(get(inertial.one("origin"), "xyz", "0 0 0"), 3) if inertial and inertial.one("origin") else [0.0, 0.0, 0.0]
            shapes = [_box(v, v.tag, given, places, file, meshes) for v in node.children if v.tag in ("visual", "collision")]
            macros = any(c.tag.startswith("xacro:") for c in node.children)
            links.append(Link(get(node, "name"), node.line, file, node, number(get(inertial.one("mass"), "value")) if inertial and inertial.one("mass") else None, six if six and None not in six else None, bool(inertial) or macros, centre,
                              bool(node.one("visual")), bool(node.one("collision")) or macros, shapes))  # fmt: skip
        elif node.tag == "joint" and "type" in node.attrs:
            parent, child, limit, axis, mimic = (node.one(t) for t in ("parent", "child", "limit", "axis", "mimic"))
            joints.append(Joint(get(node, "name"), get(node, "type"), get(parent, "link"), get(child, "link"), numbers(get(axis, "xyz"), 3) if axis else [1.0, 0.0, 0.0],
                                *(number(get(limit, k)) if limit else None for k in ("lower", "upper", "effort", "velocity")), get(mimic, "joint") if mimic else "", node.line, file, node))  # fmt: skip
    for node in root.walk():
        if node.tag == "sensor" and (node.get("type") or node.get("name")):
            sensors.append({"name": get(node, "name"), "type": node.get("type"), "file": file, "line": node.line})
        elif node.tag == "ros2_control":
            for joint in node.all("joint"):
                orders = [c.get("name") for c in joint.all("command_interface")]
                if orders or joint.all("state_interface"):
                    actuators.append({"name": get(node, "name"), "joint": get(joint, "name"), "kind": f"controlled by {', '.join(orders)}" if orders else "only measured", "file": file, "line": joint.line})
        elif node.tag == "transmission":
            for joint in node.all("joint"):
                actuators.append({"name": get(node, "name"), "joint": get(joint, "name"), "kind": "motor with gears", "file": file, "line": joint.line})
    open_ends = xacro and any(n.tag.startswith("xacro:") and n.tag not in ("xacro:property",) or any("${" in given.fill(v) or "$(" in v for v in n.attrs.values()) for n in root.walk())
    includes = sum(n.tag == "xacro:include" for n in root.walk())
    note = "" if not open_ends else "This is a xacro file: a template that a tool fills in. It was read without doing that, so names such as `${prefix}` and parts from " + (f"its {includes} included files" if includes > 1 else "its included file" if includes else "its macros") + " are missing here."
    return Robot(file, "Xacro" if xacro else "URDF", root.get("name"), root, links, joints, sensors, actuators, meshes, not open_ends, note)


def _sdf(file: str, root: Node, places: Places) -> List[Robot]:
    out = []
    models = [n for n in root.walk() if n.tag == "model" and n.parent and n.parent.tag in ("sdf", "world")]
    word = lambda node, *way: _down(node, way)  # noqa: E731
    for model in models:
        links, joints, sensors, meshes = [], [], [], []
        for node in model.walk():
            if node.tag == "link" and node.parent.tag == "model" and "name" in node.attrs:
                tensor = _find(node, ("inertial", "inertia"))
                six = [number(word(tensor, k)) for k in ("ixx", "iyy", "izz")] + [number(word(tensor, k) or "0") for k in ("ixy", "ixz", "iyz")] if tensor else []
                links.append(Link(node.get("name"), node.line, file, node, number(word(node, "inertial", "mass")), six if six and None not in six else None, bool(node.one("inertial")), None, bool(node.one("visual")), bool(node.one("collision")), []))
                for shape in (n for n in node.walk() if n.tag == "mesh"):
                    found = places.find(file, word(shape, "uri"))
                    meshes.append((found, shape.line, numbers(word(shape, "scale") or "1 1 1", 3), "visual"))
            elif node.tag == "joint" and node.parent.tag == "model" and "type" in node.attrs:
                limit = _find(node, ("axis", "limit"))
                joints.append(Joint(node.get("name"), node.get("type"), word(node, "parent"), word(node, "child"), numbers(word(node, "axis", "xyz"), 3) if word(node, "axis", "xyz") else [0.0, 0.0, 1.0],
                                    *(number(word(limit, k)) if limit else None for k in ("lower", "upper", "effort", "velocity")), "", node.line, file, node))  # fmt: skip
            elif node.tag == "sensor":
                sensors.append({"name": node.get("name"), "type": node.get("type"), "file": file, "line": node.line})
        parts = any(n.tag in ("include", "model") and n is not model for n in model.walk())
        if links:
            out.append(Robot(file, "SDF", model.get("name"), model, links, joints, sensors, [], meshes, not parts, "It includes other models, which are not shown here." if parts else ""))
    return out


def _find(node: Optional[Node], way: Tuple[str, ...]) -> Optional[Node]:
    for tag in way:
        node = node.one(tag) if node else None
    return node


def _down(node: Optional[Node], way: Tuple[str, ...]) -> str:
    found = _find(node, way)
    return found.text.strip() if found else ""


def _splice(root: Node, file: str, project: Project, seen: List[str]) -> bool:
    """Put the content of `<include file=...>` in its place. False when a file is missing."""
    whole = True
    for node in list(root.walk()):
        node.file = node.file or file
        if node.tag != "include" or not node.get("file") or not node.parent:
            continue
        path = posixpath.normpath(posixpath.join(posixpath.dirname(seen[0]), node.get("file")))
        source = project.sources.get(path)
        try:
            other = parse(source.text) if source and path not in seen and len(seen) < 30 else None
        except BadXml:
            other = None
        if not other:
            whole = False
            continue
        seen.append(path)
        whole = _splice(other, path, project, seen) and whole
        spot = node.parent.children.index(node)
        for child in other.children:
            child.parent = node.parent
        node.parent.children[spot : spot + 1] = other.children
    return whole


def _mjcf(file: str, root: Node, places: Places, project: Project) -> Optional[Robot]:
    whole = _splice(root, file, project, [file])
    worlds = root.all("worldbody")
    if not worlds:
        return None
    settings: Dict[str, str] = {}
    for node in root.all("compiler"):
        settings.update(node.attrs)
    degrees = settings.get("angle", "degree") != "radian"
    preset: Dict[str, Dict[str, Dict[str, str]]] = {"main": {}}

    def defaults(node: Node, above: str) -> None:
        name = node.get("class") or ("main" if above == "main" else above)
        mine = {k: dict(v) for k, v in preset.get(above, {}).items()}
        for child in node.children:
            if child.tag != "default":
                mine.setdefault(child.tag, {}).update(child.attrs)
        preset[name] = mine
        for child in node.all("default"):
            defaults(child, name)

    for node in root.all("default"):
        defaults(node, "main")

    links, joints, sensors, actuators, meshes, names = [], [], [], [], [], {}

    def attr(node: Node, name: str, kind: str, other: str = "") -> str:
        if name in node.attrs:
            return node.get(name)
        at, chosen = node, node.get("class")
        while at and not chosen:
            chosen, at = at.get("childclass"), at.parent
        return preset.get(chosen or "main", preset["main"]).get(kind, {}).get(name, other)

    stack = [(b, "world") for w in worlds for b in reversed(w.children) if b.tag in ("body", "frame")]
    while stack:
        body, above = stack.pop()
        if body.tag == "frame":
            stack.extend((b, above) for b in reversed(body.children) if b.tag in ("body", "frame"))
            continue
        name = body.get("name") or f"part {len(links) + 1}"
        inertial = body.one("inertial")
        three = numbers(inertial.get("diaginertia"), 3) if inertial and inertial.get("diaginertia") else None
        full = numbers(inertial.get("fullinertia"), 6) if inertial and inertial.get("fullinertia") else None
        given = [number(g.get("mass")) for g in body.all("geom") if g.get("mass")]
        mass = number(inertial.get("mass")) if inertial else sum(given) if given and None not in given and len(given) == len(body.all("geom")) else None
        links.append(Link(name, body.line, body.file or file, body, mass, [*three, 0.0, 0.0, 0.0] if three else full, bool(inertial), None, bool(body.all("geom")), bool(body.all("geom")), []))
        names.setdefault(name, body)
        moving = [j for j in body.children if j.tag in ("joint", "freejoint")]
        for j in moving:
            kind = "free" if j.tag == "freejoint" else attr(j, "type", "joint", "hinge")
            span = numbers(attr(j, "range", "joint"), 2) if attr(j, "range", "joint") and kind in ("hinge", "slide") else None
            limited = attr(j, "limited", "joint", "auto")
            if limited == "false" or limited == "auto" and settings.get("autolimits") == "false":
                span = None
            if span and kind == "hinge" and degrees:
                span = [math.radians(x) for x in span]
            joints.append(Joint(j.get("name"), kind, above, name, numbers(attr(j, "axis", "joint", "0 0 1"), 3), span[0] if span else None, span[1] if span else None, None, None, "", j.line, j.file or file, j))
        if not moving:
            joints.append(Joint("", "fixed", above, name, None, None, None, None, None, "", body.line, body.file or file, body))
        stack.extend((b, name) for b in reversed(body.children) if b.tag in ("body", "frame"))
    if any(j.parent == "world" for j in joints):
        links.insert(0, Link("world", worlds[0].line, worlds[0].file or file, worlds[0], None, None, False, None, False, False, []))
    folder = settings.get("meshdir") or settings.get("assetdir") or ""
    for node in (m for a in root.all("asset") for m in a.all("mesh")):
        if node.get("file"):
            meshes.append((places.find(file, node.get("file"), folder), node.line, numbers(attr(node, "scale", "mesh", "1 1 1"), 3), node.file or file))
    for group, out in (("actuator", actuators), ("sensor", sensors)):
        for node in (n for g in root.all(group) for n in g.children):
            target = next((node.get(k) for k in ("joint", "tendon", "site", "body", "objname", "actuator", "jointinparent") if node.get(k)), "")
            out.append({"name": node.get("name"), "joint": target if node.get("joint") else "", "on": target, "kind" if group == "actuator" else "type": node.tag, "file": node.file or file, "line": node.line})
    return Robot(file, "MJCF", root.get("model"), root, links, joints, sensors, actuators, meshes, whole, "" if whole else "It includes files that are not in this project, so parts are missing here.")


# ---- all of them -----------------------------------------------------------------------------------------------------------------


def _kind(path: str, text: str) -> str:
    suffix, head = posixpath.splitext(path)[1].lower(), text[:6_000]
    if re.search(r"\{\{|<%|@\(|\{%", head) or head.startswith("version https://git-lfs"):
        return ""  # a template for another tool, or a file that was not fetched
    if suffix == ".xacro" or suffix == ".urdf" and "xmlns:xacro" in head:
        return "xacro" if "<robot" in head else ""
    if suffix in (".urdf", ".xml") and re.search(r"<robot\b", head):
        return "xacro" if "xmlns:xacro" in head else "urdf" if suffix == ".urdf" or "<link" in text else ""
    if suffix == ".sdf" and "<sdf" in head:
        return "sdf"
    return "mjcf" if suffix in (".xml", ".mjcf") and re.search(r"<mujoco\b", head) else ""


def read(project: Project) -> Tuple[List[Robot], List[Broken]]:
    found, broken = [], []
    candidates = [(p, s, k) for p, s in project.sources.items() if p.lower().endswith((".urdf", ".xacro", ".sdf", ".xml", ".mjcf")) and (k := _kind(p, s.text))]
    if not candidates:
        return [], []
    places = Places(project.root, project.paths)
    for path, source, kind in candidates[:400]:
        try:
            root = parse(source.text)
        except BadXml as e:
            if not in_tests(path):
                broken.append(Broken(path, e.line, f"{str(e)[:1].upper()}{str(e)[1:]}, in line {e.line}." if not str(e).endswith(".") else str(e)))
            continue
        if kind in ("urdf", "xacro") and root.tag == "robot":
            robot = _urdf(path, root, places, kind == "xacro")
            found += [robot] if robot.links or robot.joints else []
        elif kind == "sdf":
            found += _sdf(path, root, places)
        elif kind == "mjcf" and root.tag == "mujoco":
            robot = _mjcf(path, root, places, project)
            found += [robot] if robot and any(x.name != "world" for x in robot.links) else []
    # A scene that only adds a floor and lights to a robot of its own file says nothing new.
    own = {r.file for r in found if any(x.file == r.file and x.name != "world" for x in r.links)}
    return [r for r in found if r.format != "MJCF" or r.file in own], broken


def view(robot: Robot) -> dict:
    """What the page shows."""
    known = [x.mass for x in robot.links if x.mass is not None]
    r = lambda v: round(v, 6) if v is not None else None  # noqa: E731
    children = {j.child for j in robot.joints}
    seen: Dict[str, dict] = {}
    for shape, line, _, _ in robot.meshes:
        seen.setdefault(shape.name, {"name": shape.name, "path": shape.path, "status": shape.status, "line": line})
    return {
        "file": robot.file, "format": robot.format, "name": robot.name or posixpath.basename(robot.file).split(".")[0], "expanded": robot.expanded, "note": robot.note, "mass": round(sum(known), 4) if known else None, "weighed": len(known),
        "roots": [x.name for x in robot.links if x.name not in children][:20],
        "links": [{"name": x.name, "line": x.line, "file": x.file, "mass": r(x.mass)} for x in robot.links[:400]],
        "joints": [{"name": j.name, "type": j.type, "parent": j.parent, "child": j.child, "lower": r(j.lower), "upper": r(j.upper), "effort": r(j.effort), "velocity": r(j.velocity), "mimic": j.mimic, "unit": "rad" if j.type in TURNS else "m", "line": j.line, "file": j.file} for j in robot.joints[:400]],
        "moving": sum(j.moves and not j.mimic for j in robot.joints), "sensors": robot.sensors[:60], "actuators": robot.actuators[:100], "meshes": list(seen.values())[:200],
    }  # fmt: skip
