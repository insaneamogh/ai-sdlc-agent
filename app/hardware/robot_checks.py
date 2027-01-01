"""What is wrong with a robot model: the tree, the joints, the masses and the shapes."""

import math
from collections import Counter, defaultdict
from typing import Dict, Iterator, List, Optional, Tuple

from app.hardware.meshes import size
from app.hardware.robots import TURNS, Broken, Joint, Link, Robot
from app.hardware.rules import Found
from app.insight.project import Project


def _open(name: str) -> bool:
    """Not known before a tool fills it in."""
    return "$" in name


def tree(robot: Robot) -> Iterator[Found]:
    """One base, and every other part on exactly one joint."""
    for kind, items in (("part", robot.links), ("joint", [j for j in robot.joints if j.name])):
        first: Dict[str, object] = {}
        for item in items:
            if item.name in first and robot.expanded and not _open(item.name):
                yield Found("duplicate-name", item.file, item.line, f"There is another {kind} called `{item.name}` in line {first[item.name].line}.", f"{kind} {item.name}")
            first.setdefault(item.name, item)
    if not robot.expanded or robot.format == "MJCF":
        return
    names = {x.name for x in robot.links}
    parents: Dict[str, List[Joint]] = defaultdict(list)
    for joint in robot.joints:
        for side, name in (("parent", joint.parent), ("child", joint.child)):
            if not name and robot.format == "URDF":
                yield Found("joint-incomplete", joint.file, joint.line, f"Joint `{joint.name}` has no {side} link.", f"{joint.name} {side}")
            if name and name not in names and not (robot.format == "SDF" and (name in ("world", "__model__") or "::" in name)):
                yield Found("link-unknown", joint.file, joint.line, f"The {side} of `{joint.name}` is `{name}`, and there is no such part.", f"{joint.name} {side} {name}")
        if joint.child in names:
            parents[joint.child].append(joint)
    if robot.format == "SDF":
        return  # there, several pieces and loops are allowed
    for name, joints in parents.items():
        if len(joints) > 1:
            yield Found("robot-two-parents", joints[1].file, joints[1].line, f"`{name}` hangs on `{joints[0].name}` and on `{joints[1].name}`.", name)
    roots = [x for x in robot.links if x.name not in parents]
    if len(roots) > 1 and all(j.parent and j.child for j in robot.joints):
        children = Counter(j.parent for j in robot.joints)
        roots.sort(key=lambda x: -children[x.name])
        extra = roots[1]
        shown = ", ".join(f"`{x.name}`" for x in roots[:5]) + (f" and {len(roots) - 5} more" if len(roots) > 5 else "")
        yield Found("robot-roots", extra.file, extra.line, f"{len(roots)} parts hang on nothing: {shown}.", "roots", also=tuple(f"{x.file}:{x.line}" for x in roots if x is not extra))
    # Walking up from any part must end at a root.
    above = {name: joints[0] for name, joints in parents.items()}
    told = set()
    for name in above:
        way, at = [], name
        while at in above and at not in way:
            way.append(at)
            at = above[at].parent
        if at in way and not told & set(way):
            circle = way[way.index(at) :]
            told |= set(circle)
            joint = above[circle[0]]
            yield Found("robot-cycle", joint.file, joint.line, " → ".join(f"`{x}`" for x in [*reversed(circle), circle[-1]]) + ".", " ".join(sorted(circle)))


def joints(robot: Robot) -> Iterator[Found]:
    known = {j.name for j in robot.joints}
    for j in robot.joints:
        if robot.format in ("URDF", "Xacro") and j.type in ("revolute", "prismatic"):
            limit = j.node.one("limit")
            filled = any(c.tag.startswith("xacro:") for c in j.node.children)
            if limit is None and not filled:
                yield Found("joint-no-limit", j.file, j.line, f"`{j.name}` is `{j.type}` and has no `<limit>`.", j.name)
            elif limit is not None:
                missing = [k for k in ("effort", "velocity") if k not in limit.attrs]
                if missing:
                    yield Found("joint-no-limit", j.file, limit.line, f"The limit of `{j.name}` has no {' and no '.join(f'`{k}`' for k in missing)}.", j.name)
        if j.lower is not None and j.upper is not None and j.lower > j.upper:
            unit = "rad" if j.type in TURNS else "m"
            yield Found("joint-limit-order", j.file, j.line, f"`{j.name or 'This joint'}` goes from {j.lower:g} to {j.upper:g} {unit}.", j.name)
        if j.moves and j.axis is not None and not any(j.axis) and j.type not in ("floating", "planar", "free", "ball", "spherical"):
            yield Found("joint-axis-zero", j.file, j.line, f"The axis of `{j.name or 'this joint'}` is 0 0 0.", j.name)
        if robot.expanded and j.mimic and j.mimic not in known:
            yield Found("mimic-unknown", j.file, j.line, f"`{j.name}` follows `{j.mimic}`.", f"{j.name} {j.mimic}")
    if robot.expanded:
        for a in robot.actuators:
            if a["joint"] and a["joint"] not in known and not _open(a["joint"]):
                what = f"`{a['name']}`" if a["name"] else f"This `{a['kind']}`" if robot.format == "MJCF" else "It"
                yield Found("control-unknown-joint", a["file"], a["line"], f"{what} names `{a['joint']}`.", a["joint"])


# ---- masses ------------------------------------------------------------------------------------------------------------------------


def main_values(six: List[float]) -> List[float]:
    """The three main moments of inertia, from the smallest up."""
    xx, yy, zz, xy, xz, yz = six
    off = xy * xy + xz * xz + yz * yz
    if not off:
        return sorted((xx, yy, zz))
    q = (xx + yy + zz) / 3
    p = math.sqrt(((xx - q) ** 2 + (yy - q) ** 2 + (zz - q) ** 2 + 2 * off) / 6)
    a, b, c, d, e, f = (xx - q) / p, (yy - q) / p, (zz - q) / p, xy / p, xz / p, yz / p
    half = (a * (b * c - f * f) - d * (d * c - f * e) + e * (d * f - b * e)) / 2
    angle = math.acos(max(-1.0, min(1.0, half))) / 3
    high, low = q + 2 * p * math.cos(angle), q + 2 * p * math.cos(angle + 2 * math.pi / 3)
    return sorted((low, 3 * q - high - low, high))


def _moving(robot: Robot) -> Tuple[Dict[str, str], set]:
    """(part -> name of the rigid piece it belongs to, the pieces that hang on a joint that moves)."""
    group = {x.name: x.name for x in robot.links}

    def top(name: str) -> str:
        while group.get(name, name) != name:
            name = group[name]
        return name

    for j in robot.joints:
        if not j.moves and j.parent in group and j.child in group:
            group[top(j.child)] = top(j.parent)
    return {x.name: top(x.name) for x in robot.links}, {top(j.child) for j in robot.joints if j.moves and j.child in group}


def masses(robot: Robot) -> Iterator[Found]:
    group, moving = _moving(robot)
    heavy = {group[x.name] for x in robot.links if x.inertial}
    if robot.format in ("URDF", "SDF") and robot.expanded and moving:
        light = [x for x in robot.links if group[x.name] == x.name and x.name in moving and x.name not in heavy]
        if light and not heavy:
            yield Found("inertia-missing", light[0].file, light[0].line, "No part of this robot has a mass. It can be shown, but not simulated.", "all", severity="low")
        else:
            for x in light:
                yield Found("inertia-missing", x.file, x.line, f"`{x.name}` hangs on a joint that moves and has no `<inertial>`.", x.name)
    for x in robot.links:
        moves = group[x.name] in moving
        spot = _line(x, "inertial")
        if robot.format == "URDF" and x.inertial:
            inertial = x.node.one("inertial")
            missing = [tag for tag in ("mass", "inertia") if not inertial.one(tag)]
            if missing:
                yield Found("inertial-incomplete", x.file, spot, f"The inertial data for `{x.name}` lacks {' and '.join(missing)}.", x.name)
        if x.mass is not None and (x.mass < 0 or x.mass == 0 and moves and not _weighs(robot, group, x)):
            yield Found("mass-not-positive", x.file, spot, f"The mass of `{x.name}` is {x.mass:g} kg.", x.name)
        if x.inertia is None or x.mass is not None and x.mass <= 0:
            continue
        low, middle, high = (0.0 if abs(v) < 1e-12 else v for v in main_values(x.inertia))
        low = 0.0 if abs(low) < 1e-9 * abs(high) else low
        # What never moves is not affected, and a small part that is fixed to a heavy one hardly is.
        light = any((o.mass or 0) > (x.mass or 0) for o in robot.links if group[o.name] == group[x.name])
        quiet = "" if moves and not light else "low"
        shown = ", ".join(f"{v:.3g}" for v in (low, middle, high))
        if low < 0:
            yield Found("inertia-invalid", x.file, spot, f"The main values of `{x.name}` are {shown}. One of them is negative.", x.name, severity=quiet)
        elif low == 0 and high >= 0:
            if moves and not light:
                yield Found("inertia-invalid", x.file, spot, f"The main values of `{x.name}` are {shown}. {'All of them are' if not high else 'At least one is'} zero.", x.name)
        elif low + middle < high * 0.99:
            yield Found("inertia-invalid", x.file, spot, f"The main values of `{x.name}` are {shown}. The largest is more than the other two together.", x.name, severity=quiet)
        elif x.mass and robot.format != "MJCF":
            reach = _reach(x)
            most = x.mass * reach * reach if reach else 0
            if x.mass <= 0.05:
                quiet = "low"  # tiny parts often get a made-up number, to keep the simulation calm
            if most and high > 20 * most:
                yield Found("inertia-scale", x.file, spot, f"`{x.name}` weighs {x.mass:g} kg and reaches {reach:.3g} m, so its inertia is at most about {most:.2g} kg·m². The file says {high:.2g}.", x.name, "likely", quiet)
            elif most and high < most / 5000:
                yield Found("inertia-scale", x.file, spot, f"`{x.name}` weighs {x.mass:g} kg and reaches {reach:.3g} m. An inertia of {high:.2g} kg·m² would mean that all of its weight sits in one point.", x.name, "likely", quiet)


def _weighs(robot: Robot, group: Dict[str, str], link: Link) -> bool:
    return any(o.mass and o.mass > 0 and group[o.name] == group[link.name] for o in robot.links)


def _line(link: Link, tag: str) -> int:
    node = link.node.one(tag)
    return node.line if node else link.line


def _reach(link: Link) -> Optional[float]:
    """How far the shape of a part goes from its centre of mass. None when not all of it can be measured."""
    if not link.geometry or link.centre is None or any(not g.size or not g.centre for g in link.geometry):
        return None
    return max(math.dist(g.centre, link.centre) + math.hypot(*g.size) / 2 for g in link.geometry) or None


# ---- shapes ---------------------------------------------------------------------------------------------------------------------------


def shapes(robot: Robot, project: Project) -> Iterator[Found]:
    done = set()
    for shape, line, scale, where in robot.meshes:
        file = where if robot.format == "MJCF" else robot.file
        if shape.name in done:
            continue
        done.add(shape.name)
        if shape.status == "missing":
            hint = f" There is `{shape.hint}`, written with other capital letters." if shape.hint else ""
            yield Found("mesh-missing", file, line, f"`{shape.name}` is not in the project.{hint}", shape.name)
        elif shape.status == "here" and scale and robot.format in ("URDF", "Xacro"):
            corners = size(project.root, shape.path)
            large = max(abs(b - a) * abs(s) for a, b, s in zip(*corners, scale)) if corners else 0
            if large > 10:
                yield Found("mesh-millimetres", file, line, f"`{shape.name.rsplit('/', 1)[-1]}` would be {large:,.0f} metres long.", shape.name, "likely")
    if robot.format == "URDF" and robot.expanded:
        bare = [x for x in robot.links if x.visual and not x.collision]
        if bare:
            every = all(not x.collision for x in robot.links)
            names = ", ".join(f"`{x.name}`" for x in bare[:5]) + (f" and {len(bare) - 5} more" if len(bare) > 5 else "")
            yield Found("collision-missing", bare[0].file, bare[0].line, "No part of this robot can be touched." if every else f"Without `<collision>`: {names}.", "collision", also=tuple(f"{x.file}:{x.line}" for x in bare[1:]))


def check(robots: List[Robot], broken: List[Broken], project: Project) -> List[Found]:
    out = [Found("robot-unreadable", b.file, b.line, b.note, "xml") for b in broken]
    for robot in robots:
        for look in (tree(robot), joints(robot), masses(robot), shapes(robot, project)):
            out += look
    return out
