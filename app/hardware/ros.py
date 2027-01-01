"""How the programs of a ROS project talk to each other: nodes, topics, services, actions, timers, settings and launch files.

Reads Python and C++, ROS 1 and ROS 2. A name that is put together while the program runs is shown as such and never judged.
"""

import posixpath
import re
from collections import defaultdict
from typing import Dict, Iterator, List, NamedTuple, Optional, Set, Tuple

from app.hardware.code import Code, code_of, match_end
from app.hardware.rules import Found
from app.hardware.xmltree import BadXml, parse
from app.insight.project import Project, in_tests

USES_ROS = re.compile(r"\b(rclpy|rospy|rclcpp|roscpp|rclcpp_action|rclcpp_lifecycle)\b|#\s*include\s*[<\"]ros/ros\.h")
_TEXT = re.compile(r"""^[rbuf]{0,2}(["'])([^"'\n]*)\1$""")


class End(NamedTuple):
    """One side of a topic, service or action."""

    kind: str  # topic, service or action
    role: str  # sends, listens, answers, asks
    name: Optional[str]  # None: only known while running
    type: str
    quality: str  # reliable, best effort or nothing when unknown
    keeps: str  # transient_local, volatile or nothing
    node: str
    callback: str
    file: str
    line: int
    code: Code
    where: tuple


class Package(NamedTuple):
    name: str
    folder: str
    file: str
    needs: Set[str]
    lines: Dict[str, int]


# method -> (kind, role, place of the type or None for <...>, place of the name, place of the callback, place of the quality)
_PYTHON = {
    "create_publisher": ("topic", "sends", 0, 1, None, 2), "create_subscription": ("topic", "listens", 0, 1, 2, 3), "create_service": ("service", "answers", 0, 1, 2, None), "create_client": ("service", "asks", 0, 1, None, None),
    "ActionServer": ("action", "answers", 1, 2, 3, None), "ActionClient": ("action", "asks", 1, 2, None, None), "Publisher": ("topic", "sends", 1, 0, None, None), "Subscriber": ("topic", "listens", 1, 0, 2, None),
    "Service": ("service", "answers", 1, 0, 2, None), "ServiceProxy": ("service", "asks", 1, 0, None, None), "SimpleActionServer": ("action", "answers", 1, 0, None, None), "SimpleActionClient": ("action", "asks", 1, 0, None, None),
}  # fmt: skip
_CPP = {
    "create_publisher": ("topic", "sends", None, 0, None, 1), "create_subscription": ("topic", "listens", None, 0, 2, 1), "create_service": ("service", "answers", None, 0, 1, None), "create_client": ("service", "asks", None, 0, None, None),
    "create_server": ("action", "answers", None, 1, None, None), "advertise": ("topic", "sends", None, 0, None, None), "subscribe": ("topic", "listens", None, 0, 2, None), "advertiseService": ("service", "answers", None, 0, 1, None), "serviceClient": ("service", "asks", None, 0, None, None),
}  # fmt: skip


def _texts(code: Code) -> Dict[str, str]:
    """Names that stand for one text in the whole file: `TOPIC = '/scan'`."""
    found: Dict[str, Set[str]] = defaultdict(set)
    pattern = r"(?m)^\s*(?:self\.)?(\w+)\s*(?::\s*\w+)?\s*=\s*([^\n]+)" if code.python else r"\b(?:std::string|char\s*\*?|string|auto)\s*\*?\s*(\w+)(?:\[\])?\s*[={(]\s*([^;\n]+?)[)}]?\s*;"
    for m in re.finditer(pattern, code.text):
        text = _TEXT.match(m[2].strip())
        found[m[1]].add(text[2] if text else "\0")
    for m in re.finditer(r"(?m)^\s*#\s*define\s+(\w+)\s+\"([^\"\n]*)\"", "" if code.python else code.text):
        found[m[1]].add(m[2])
    return {k: next(iter(v)) for k, v in found.items() if len(v) == 1 and "\0" not in v}


def _imports(code: Code) -> Dict[str, str]:
    """Class name -> package/Class, from the imports of the file."""
    found = {}
    if code.python:
        for m in re.finditer(r"(?m)^\s*from\s+(\w+)\.(?:msg|srv|action)(?:\.\w+)?\s+import\s+(\([^)]*\)|[^\n]+)", code.text):
            for name, other in re.findall(r"(\w+)(?:\s+as\s+(\w+))?", m[2]):
                found[other or name] = f"{m[1]}/{name}"
    else:
        for m in re.finditer(r"\busing\s+(?:(\w+)\s*=\s*)?(\w+)::(?:msg::|srv::|action::)?(\w+)\s*;", code.bare):
            found[m[1] or m[3]] = f"{m[2]}/{m[3]}"
    return found


def _type(text: str, code: Code, known: Dict[str, str]) -> str:
    text = re.sub(r"\s|\bconst\b|&|::(?:ConstPtr|SharedPtr|ConstSharedPtr|UniquePtr)\b", "", text)
    m = re.fullmatch(r"(?:::)?(\w+)(?:::|\.)(?:msg|srv|action)(?:::|\.)(\w+)", text) or re.fullmatch(r"(\w+)::([A-Z]\w*)", text)
    return f"{m[1]}/{m[2]}" if m else known.get(text, "")


def _quality(text: str, code: Code, depth: int = 3) -> Tuple[str, str]:
    """(reliable or best effort, how long it keeps messages) of a QoS argument. Empty when it cannot be known."""
    text = text.strip()
    if re.fullmatch(r"\d+|rclcpp::QoS\(\s*\d+\s*\)|(?:qos_profile\s*=\s*)?\d+", text):
        return "reliable", "volatile"
    if re.search(r"\bqos_profile_sensor_data\b|\bSensorDataQoS\s*\(\s*\)$|\brmw_qos_profile_sensor_data\b", text):
        return "best effort", "volatile"
    if re.fullmatch(r"rclcpp::SystemDefaultsQoS\(\)|rclcpp::QoS\([^()]*\)|QoSProfile\(\s*depth\s*=\s*\w+\s*\)", text):
        return "reliable", "volatile"
    made = re.match(r"(?:rclcpp::)?(?:QoSProfile|QoS|SensorDataQoS)\s*\(", text)
    if made:
        # Both words of a mistake would be needed to call it wrong, so an unclear one is left open.
        best, sure = bool(re.search(r"BEST_EFFORT|\.best_effort\(\)", text)), bool(re.search(r"\bRELIABLE\b|\.reliable\(\)", text))
        plain = not re.search(r"reliability|SensorData|\w+\s*\(\s*\w+\s*\)\s*\)", text) or text.startswith("rclcpp::QoS")
        keeps = "transient_local" if re.search(r"TRANSIENT_LOCAL|\.transient_local\(\)", text) else "volatile" if not re.search(r"durability", text) or "VOLATILE" in text else ""
        return "" if best and sure else "best effort" if best else "reliable" if sure or plain else "", keeps
    name = re.fullmatch(r"(?:self\.|this->)?(\w+)", text)
    if name and depth:
        opening = re.compile(rf"(?<![\w.])(?:self\.)?{name[1]}\s*(?:=(?!=)\s*|(?=[({{]))")
        values = []
        for m in opening.finditer(code.bare):
            line_end = code.bare.find("\n", m.end())
            bracket = re.search(r"\(", code.bare[m.end() : line_end if line_end > 0 else len(code.bare)])
            end = match_end(code.bare, m.end() + bracket.start()) + 1 if bracket else line_end
            while end > 0 and code.bare[end : end + 1] == ".":  # rclcpp::QoS(10).best_effort()
                more = match_end(code.bare, code.bare.find("(", end))
                end = more + 1 if more > 0 else end + 1
            values.append(code.text[m.end() : end].strip(" ;"))
        if re.search(rf"(?<![\w.])(?:self\.)?{name[1]}\s*\.\s*\w+\s*(=(?!=)|\()", code.bare):
            return "", ""  # changed after it was made
        if len(values) == 1 and values[0] != text:
            return _quality(values[0] if not values[0].startswith("(") else f"rclcpp::QoS{values[0]}", code, depth - 1)
    return "", ""


def _node_of(code: Code, at: int) -> str:
    """The name of the node whose class or file this is."""
    names = [(m.start(), m[2]) for m in re.finditer(r"(?:super\(\s*[^)]*\)\.__init__|\bNode|\bLifecycleNode|\bcreate_node|\binit_node|\bcreateNode)\s*\(\s*[rbuf]?([\"'])([^\"'\n]+)\1", code.text)]
    names += [(m.start(), m[1]) for m in re.finditer(r"\bros::init\s*\([^;]*?\"([^\"]+)\"\s*[,)]|\bmake_shared<rclcpp::Node>\s*\(\s*\"", code.text) if m[1]]
    names.sort()
    classes = [m.start() for m in re.finditer(r"(?m)^(?:class|struct)\s+\w+", code.bare)]
    first = max((c for c in classes if c <= at), default=0)
    last = min((c for c in classes if c > at), default=10**9)
    return next((n for p, n in names if first <= p < last), names[0][1] if names else posixpath.basename(code.path).split(".")[0])


def _callback(text: str) -> str:
    """The name of the function in `self.on_scan`, `std::bind(&Node::on_scan, this, _1)` or `&on_scan`."""
    bound = re.search(r"\bbind\s*\(\s*&\s*(?:\w+::)*(\w+)", text)
    plain = re.fullmatch(r"(?:callback\s*=\s*)?(?:self\.|&\s*)?(?:\w+::)*(\w+)", text.strip())
    return bound[1] if bound else plain[1] if plain else ""


def _expand(name, space, node):
    if not name or not re.fullmatch(r"(?:~?/)?[\w/]+", name):
        return None
    if name.startswith("/"):
        return name
    if space is None or not re.fullmatch(r"[\w/]*", space):
        return None
    if name.startswith("~/"):
        if not node:
            return None
        name = node + name[1:]
    return "/" + "/".join(filter(None, (space.strip("/"), name)))


def _resolve(code, call, name, node, texts, launch):
    def literal(value):
        match = _TEXT.match(value.strip())
        return match[2] if match else texts.get(value.strip())

    classes = [m.start() for m in re.finditer(r"(?m)^(?:class|struct)\s+\w+", code.bare)]
    first = max((c for c in classes if c <= call.at), default=0)
    last = min((c for c in classes if c > call.at), default=len(code.bare))
    constructors = [x for x in code.calls if first <= x.at < last and x.args and
                    (x.name in ("Node", "LifecycleNode", "create_node") or x.name == "__init__" and code.bare[:x.at].rstrip().endswith(").") or x.generic == "rclcpp::Node")]
    if call.owner and call.owner not in ("self", "this"):
        bound = [x for x in constructors if re.search(rf"\b{re.escape(call.owner)}\s*=\s*(?:\w+[.:]+)*$", code.bare[:x.at])]
        if bound:
            constructors = bound
    space, private = None, None
    if len(constructors) == 1:
        ctor = constructors[0]
        space = ""
        named = {m[1]: m[2] for arg in ctor.args if (m := re.match(r"(\w+)\s*=\s*(.+)", arg, re.S))}
        private = literal(named.get("node_name", ctor.args[0]))
        node = private or node
        if "cli_args" in named or any(x.startswith("**") for x in ctor.args):
            yield node, None
            return
        if "namespace" in named:
            space = literal(named["namespace"])
        elif not code.python and len(ctor.args) > 1:
            space = literal(ctor.args[1])
    stem = posixpath.basename(code.path).split(".")[0]
    matches = [x for x in launch if x["program"].removesuffix(".py") in (node, stem) or x["name"] == node]
    if not matches:
        yield node, _expand(name, space, private)
    for config in matches:
        instance = config["name"] or node
        namespace = config["namespace"] if config["space"] else space
        owner = config["name"] or private
        full = None if config.get("unknown") else _expand(name, namespace, owner)
        for old, new in config["changes"]:
            key = _expand(old, namespace, owner)
            if not key or key == full:
                full = _expand(new, namespace, owner) if key and full else None
                break
        yield instance, full


def ends(code: Code, launch=()) -> List[End]:
    known, texts, found = _imports(code), _texts(code), []
    table = _PYTHON if code.python else _CPP
    spaces = {}
    if not code.python:  # `ros::NodeHandle nh("~")`
        spaces = {m[1]: m[2] for m in re.finditer(r"\bNodeHandle\s+(\w+)\s*[({]\s*\"([^\"]*)\"", code.text)}
    for call in code.calls:
        way = table.get(call.name)
        if not way or call.name in ("Publisher", "Subscriber", "Service", "ServiceProxy") and call.owner not in ("rospy", "") or call.name in ("Service",) and call.owner != "rospy" or call.name in ("subscribe", "advertise") and not re.search(r"ros/ros\.h", code.text) and not known:
            continue
        kind, role, type_at, name_at, back_at, quality_at = way
        named = {m[1]: m[2] for x in call.args if (m := re.match(r"(\w+)\s*=\s*(?!=)(.+)", x, re.S))} if code.python else {}
        plain = [x for x in call.args if not (code.python and re.match(r"\w+\s*=(?!=)", x))]
        get = lambda at, *names: plain[at] if at is not None and at < len(plain) else next((named[n] for n in names if n in named), "")  # noqa: E731
        if len(plain) + len(named) < 2 and code.python or not plain and not named:
            continue
        written = get(name_at, "topic", "name", "srv_name", "action_name")
        text = _TEXT.match(written.strip()) if not re.match(r"[rbu]*f[\"']", written.strip()) or "{" not in written else None
        variable = re.fullmatch(r"(?:self\.|this->)?(\w+)", written.strip())
        name = text[2] if text else texts.get(variable[1]) if variable else None
        if not code.python and type_at is None and not call.generic and call.name == "subscribe":
            back = _callback(get(back_at))
            taken = re.search(rf"\b{re.escape(back)}\s*\(\s*const\s+([\w:]+?)(?:::ConstPtr|ConstPtr|)\s*&", code.bare) if back else None
            kind_of = _type(taken[1], code, known) if taken else ""
        else:
            kind_of = _type(call.generic.split(",")[0] if type_at is None else get(type_at, "msg_type", "srv_type", "action_type", "data_class", "service_class"), code, known)
        quality, keeps = _quality(get(quality_at, "qos_profile", "qos"), code) if quality_at is not None and re.search(r"\brclpy\b|\brclcpp\b", code.text) else ("", "")
        node = _node_of(code, call.at)
        resolved = None
        if name is not None and re.search(r"\b(?:rclpy|rclcpp)\b", code.text):
            resolved = _resolve(code, call, name, node, texts, launch)
        elif name is not None:
            space = spaces.get(call.owner, "")
            name = f"/{node}/{name[1:].lstrip('/')}" if name.startswith("~") else f"/{node}/{name}" if space == "~" and not name.startswith("/") else f"/{space.strip('/')}/{name}" if space.strip("~/") and not name.startswith("/") else "/" + name.lstrip("/")
        for instance, topic in resolved or [(node, name)]:
            found.append(End(kind, role, topic, kind_of, quality, keeps, instance, _callback(get(back_at, "callback", "handler", "execute_callback")), code.path, call.line, code, code.where(call.line) if not code.python else ()))
    return found


def packages(project: Project) -> List[Package]:
    found = []
    for path, source in project.sources.items():
        if source.name != "package.xml":
            continue
        try:
            root = parse(source.text)
        except BadXml:
            continue
        name = root.one("name")
        needs, lines = set(), {}
        for node in root.children:
            if re.fullmatch(r"(build_|exec_|run_|build_export_|buildtool_|test_|doc_)?depend|member_of_group", node.tag):
                needs.add(node.text.strip())
                lines.setdefault(node.text.strip(), node.line)
        if name:
            found.append(Package(name.text.strip(), posixpath.dirname(path), path, needs, lines))
    return found


def _launch(project: Project) -> List[dict]:
    """What the launch files start, and which names they change."""
    found = []
    for path, source in project.sources.items():
        if re.search(r"\.launch\.py$|_launch\.py$|(^|/)launch/[^/]+\.py$", path):
            code = code_of(source)
            nodes = []
            groups = [x for x in code.calls if x.name == "GroupAction"]
            pushes = [x for x in code.calls if x.name in ("PushRosNamespace", "PushROSNamespace")]
            for call in code.calls:
                if call.name in ("Node", "ComposableNode", "LifecycleNode"):
                    named = {m[1]: m[2].strip() for x in call.args if (m := re.match(r"(\w+)\s*=\s*(.+)", x, re.S))}
                    word = lambda k: (t[2] if (t := _TEXT.match(named.get(k, ""))) else "")  # noqa: E731
                    pair = re.compile(r"\(\s*[\"']([^\"']+)[\"']\s*,\s*[\"']([^\"']+)[\"']\s*\)")
                    remaps = named.get("remappings", "")
                    changed = pair.findall(remaps)
                    unknown = bool(re.sub(r"[\s,\[\]]", "", pair.sub("", remaps)))
                    space = word("namespace") if "namespace" in named else ""
                    if "namespace" in named and not space:
                        space = None
                    for push in reversed(pushes):
                        if push.at >= call.at or any(group.at < push.at < group.end < call.at for group in groups):
                            continue
                        prefix = _TEXT.match(push.args[0].split("=", 1)[-1].strip()) if push.args else None
                        if space is not None and not space.startswith("/"):
                            space = posixpath.join(prefix[2], space) if prefix else None
                    nodes.append({"package": word("package"), "program": word("executable") or word("node_executable") or word("plugin"),
                                  "name": word("name"), "line": call.line, "changes": [list(c) for c in changed],
                                  "space": space != "", "namespace": space, "unknown": unknown})
            found.append({"file": path, "nodes": nodes})
        elif path.endswith((".launch", ".launch.xml")) and "<launch" in source.text:
            try:
                root = parse(source.text)
            except BadXml:
                continue
            nodes = []
            for n in root.walk():
                if n.tag != "node":
                    continue
                space = n.get("ns") or n.get("namespace")
                changes = []
                parent = n
                while parent:
                    changes.extend([r.get("from"), r.get("to")] for r in parent.all("remap"))
                    if parent.tag == "group":
                        push = parent.one("push-ros-namespace") or parent.one("push_ros_namespace")
                        prefix = push.get("namespace") if push else parent.get("ns") or parent.get("namespace")
                        if prefix and not space.startswith("/"):
                            space = posixpath.join(prefix, space)
                    parent = parent.parent
                nodes.append({"package": n.get("pkg"), "program": n.get("type") or n.get("exec"), "name": n.get("name"), "line": n.line, "changes": changes, "space": bool(space), "namespace": space})
            found.append({"file": path, "nodes": nodes})
    return found


class Graph(NamedTuple):
    codes: List[Code]
    ends: List[End]
    packages: List[Package]
    launch: List[dict]

    def package_of(self, path: str) -> Optional[Package]:
        return max((p for p in self.packages if not p.folder or path.startswith(p.folder + "/")), key=lambda p: len(p.folder), default=None)


def read(project: Project) -> Optional[Graph]:
    codes = [code_of(s) for s in project.sources.values() if s.language in ("python", "cpp", "c") and USES_ROS.search(s.text)]
    kits = packages(project)
    if not codes and not kits:
        return None
    graph = Graph(codes, [], kits, _launch(project))
    for code in codes:
        package = graph.package_of(code.path)
        launch = [n for f in graph.launch for n in f["nodes"] if not package or n["package"] == package.name]
        graph.ends.extend(ends(code, launch))
    return graph


def view(graph: Graph) -> Optional[dict]:
    """What the page shows. Topics are listed once, with both sides."""
    ordinary = [e for e in graph.ends if not in_tests(e.file)]
    nodes: Dict[Tuple[str, str], dict] = {}
    groups: Dict[Tuple[str, str], List[End]] = defaultdict(list)
    for e in ordinary:
        nodes.setdefault((e.file, e.node), {"name": e.node, "file": e.file, "line": 1, "package": p.name if (p := graph.package_of(e.file)) else "", "timers": [], "settings": []})
        groups[e.kind, e.name or f"?{e.file}:{e.line}"].append(e)
    for code in graph.codes:
        if in_tests(code.path):
            continue
        for call in code.calls:
            node = nodes.get((code.path, _node_of(code, call.at))) if call.name in ("create_timer", "create_wall_timer", "createTimer", "Timer", "declare_parameter") else None
            if node and call.name == "declare_parameter" and call.args:
                node["settings"].append({"name": call.args[0].strip("\"'")[:60], "value": call.args[1][:60] if len(call.args) > 1 else "", "line": call.line})
            elif node and call.args and not (call.name == "Timer" and call.owner != "rospy"):
                node["timers"].append({"every": _period(call.args[0]), "calls": _callback(call.args[1]) if len(call.args) > 1 else "", "line": call.line})
    listed: Dict[str, List[dict]] = {"topic": [], "service": [], "action": []}
    for (kind, name), items in groups.items():
        listed[kind].append({
            "name": items[0].name or "", "types": sorted({e.type for e in items if e.type}),
            "ends": [{"role": e.role, "node": e.node, "file": e.file, "line": e.line, "quality": e.quality, "callback": e.callback} for e in items[:30]],
        })  # fmt: skip
    if not (nodes or graph.packages or graph.launch):
        return None
    for items in listed.values():
        items.sort(key=lambda t: (not t["name"], -len({e["role"] for e in t["ends"]}), t["name"]))
    return {
        "nodes": list(nodes.values())[:150], "topics": listed["topic"][:200], "services": listed["service"][:100], "actions": listed["action"][:60],
        "launch": [{**x, "nodes": x["nodes"][:40]} for x in graph.launch[:60]], "packages": [{"name": p.name, "file": p.file} for p in graph.packages[:100]],
    }  # fmt: skip


def _period(text: str) -> str:
    text = re.sub(r"\bstd::chrono::(\w+)\((\d+)\)", r"\2 \1", text.strip())
    if re.fullmatch(r"[\d.]+", text):
        return f"{float(text):g} s"
    rate = re.fullmatch(r"1(?:\.0?)?\s*/\s*([\d.]+)", text)
    return f"{1 / float(rate[1]):g} s" if rate and float(rate[1]) else re.sub(r"^(\d+)(ms|s|us)$", r"\1 \2", text)[:40]


# ---- checks ----------------------------------------------------------------------------------------------------------------------------


def _apart(a: str, b: str) -> int:
    """How many letters have to be typed differently to get from one name to the other. Swapped neighbours count once."""
    rows = [list(range(len(b) + 1))]
    for i, x in enumerate(a, 1):
        rows.append([i])
        for j, y in enumerate(b, 1):
            cost = min(rows[i - 1][j] + 1, rows[i][j - 1] + 1, rows[i - 1][j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, rows[i - 2][j - 2] + 1)
            rows[i].append(cost)
    return rows[-1][-1]


def topics(graph: Graph) -> Iterator[Found]:
    ordinary = [e for e in graph.ends if e.kind == "topic" and not in_tests(e.file) and not e.where]
    level = "likely" if graph.launch or any(not e.name for e in ordinary) else "proven"
    sent, heard = defaultdict(list), defaultdict(list)
    for e in ordinary:
        if e.name:
            (sent if e.role == "sends" else heard)[e.name].append(e)
    package = lambda e: p.name if (p := graph.package_of(e.file)) else ""  # noqa: E731
    open_senders = {package(e) for e in ordinary if e.role == "sends" and not e.name}
    for name, listeners in heard.items():
        senders = sent.get(name, [])
        for e in listeners:
            if not senders:
                # A letter apart from a topic that nobody listens to, in the same package: that is a slip, not another topic.
                near = [n for n in sent if posixpath.dirname(n) == posixpath.dirname(name) and n not in heard and min(len(n), len(name)) >= 6 and _apart(n, name) == 1 and not _only_count(n, name) and any(package(s) == package(e) and (not s.type or not e.type or s.type == e.type) for s in sent[n])]
                if len(near) == 1:
                    s = sent[near[0]][0]
                    yield Found("topic-typo", e.file, e.line, f"This listens to `{name}`. `{s.node}` sends to `{near[0]}` in {s.file.rsplit('/', 1)[-1]}:{s.line}.", f"{name} {near[0]}", "likely", also=(f"{s.file}:{s.line}",))
                elif package(e) not in open_senders:
                    yield Found("topic-unheard", e.file, e.line, f"`{e.node}` listens to `{name}`.", name, level)
                continue
            mine = [s for s in senders if package(s) == package(e)]
            if len(mine) != len(senders):
                continue  # programs of different packages may never run together
            types = {s.type for s in mine}
            if e.type and "" not in types and e.type not in types:
                s = mine[0]
                yield Found("topic-type", e.file, e.line, f"`{name}` is read as `{e.type}` here and sent as `{s.type}` in {s.file.rsplit('/', 1)[-1]}:{s.line}.", name, level if len(mine) == 1 else "likely", also=(f"{s.file}:{s.line}",))
            elif e.quality == "reliable" and all(s.quality == "best effort" for s in mine):
                s = mine[0]
                yield Found("topic-qos", e.file, e.line, f"This side of `{name}` wants every message (reliable). `{s.node}` sends without a guarantee (best effort) in {s.file.rsplit('/', 1)[-1]}:{s.line}.", name, level, also=(f"{s.file}:{s.line}",))
            elif e.keeps == "transient_local" and all(s.keeps == "volatile" for s in mine):
                s = mine[0]
                yield Found("topic-qos", e.file, e.line, f"This side of `{name}` asks for messages from before it started (transient local). `{s.node}` does not keep any (volatile) in {s.file.rsplit('/', 1)[-1]}:{s.line}.", name, level, also=(f"{s.file}:{s.line}",))


def _only_count(a: str, b: str) -> bool:
    """`camera1` and `camera2`, or `image` and `images`, are two topics on purpose more often than not."""
    bare = lambda x: re.sub(r"\d+", "", x)  # noqa: E731
    return bare(a) == bare(b) or bare(a) + "s" == bare(b) or bare(b) + "s" == bare(a)


_SLEEP = r"\b(?:time\s*\.\s*sleep|rospy\s*\.\s*sleep|rclcpp\s*::\s*sleep_for|(?:std\s*::\s*)?this_thread\s*::\s*sleep_for|usleep|(?<![\w.:])sleep)\s*\(\s*([^()]*(?:\([^()]*\))?)"


def callbacks(graph: Graph) -> Iterator[Found]:
    for code in graph.codes:
        if in_tests(code.path) or not re.search(r"\brclpy\b|\brclcpp\b", code.text) or re.search(r"MultiThreadedExecutor|ReentrantCallbackGroup|CallbackGroupType|callback_group|\bThread\(|std::thread", code.text):
            continue
        names = {e.callback: f"messages on `{e.name}`" if e.name else "messages" for e in graph.ends if e.code is code and e.kind == "topic" and e.callback}
        for call in code.calls:
            if call.name in ("create_timer", "create_wall_timer") and len(call.args) > 1 and _callback(call.args[1]):
                names.setdefault(_callback(call.args[1]), "a timer")
        for name, what in names.items():
            parts = [p for p in code.parts if p.name == name]
            m = re.search(_SLEEP, code.bare[parts[0].at : parts[0].until]) if len(parts) == 1 else None
            if m and not re.match(r"0?\.0\d*\s*$|\d{1,2}\s*ms", m[1].strip()):
                yield Found("callback-sleep", code.path, code.line(parts[0].at + m.start()), f"`{name}` handles {what} and sleeps here.", name)


def stops(graph: Graph) -> Iterator[Found]:
    """Programs that send a speed and never say stop. Advice only: the robot may stop by itself."""
    for e in graph.ends:
        if e.kind == "topic" and e.role == "sends" and e.type in ("geometry_msgs/Twist", "geometry_msgs/TwistStamped") and e.name and re.search(r"cmd_vel", e.name) and not in_tests(e.file):
            if not re.search(r"(?i)\b(?:stop|brake|halt|zero)\w*\s*\(|publish\s*\(\s*Twist(Stamped)?\s*\(\s*\)\s*\)", e.code.bare):
                yield Found("velocity-no-stop", e.file, e.line, f"`{e.node}` sends to `{e.name}`.", e.name, "opinion")


# Packages of ROS that code imports by name, and what each of them installs as well.
_BRINGS = {
    "rclcpp": "builtin_interfaces rcl_interfaces rosgraph_msgs rcutils rcl rmw", "rclpy": "builtin_interfaces rcl_interfaces rosgraph_msgs action_msgs unique_identifier_msgs", "std_msgs": "builtin_interfaces", "geometry_msgs": "std_msgs builtin_interfaces",
    "sensor_msgs": "geometry_msgs std_msgs builtin_interfaces", "nav_msgs": "geometry_msgs std_msgs builtin_interfaces sensor_msgs", "visualization_msgs": "geometry_msgs std_msgs builtin_interfaces sensor_msgs", "trajectory_msgs": "geometry_msgs std_msgs builtin_interfaces", "control_msgs": "trajectory_msgs geometry_msgs std_msgs sensor_msgs action_msgs builtin_interfaces",
    "diagnostic_msgs": "geometry_msgs std_msgs builtin_interfaces", "stereo_msgs": "sensor_msgs std_msgs", "nav2_msgs": "geometry_msgs nav_msgs std_msgs action_msgs builtin_interfaces", "moveit_msgs": "geometry_msgs sensor_msgs std_msgs trajectory_msgs shape_msgs action_msgs octomap_msgs object_recognition_msgs", "tf2_msgs": "geometry_msgs builtin_interfaces action_msgs",
    "tf2_ros": "tf2 tf2_msgs geometry_msgs builtin_interfaces rclcpp rclcpp_action rclpy", "tf2_geometry_msgs": "tf2 tf2_ros geometry_msgs", "tf2_ros_py": "tf2_msgs geometry_msgs std_msgs sensor_msgs", "tf2_sensor_msgs": "tf2 tf2_ros sensor_msgs", "tf_transformations": "", "cv_bridge": "sensor_msgs", "image_transport": "sensor_msgs rclcpp", "message_filters": "rclcpp rclpy std_msgs",
    "rclcpp_action": "rclcpp action_msgs", "rclcpp_lifecycle": "rclcpp lifecycle_msgs", "rclcpp_components": "rclcpp ament_index_cpp class_loader composition_interfaces", "nav2_simple_commander": "rclpy geometry_msgs nav2_msgs", "nav2_util": "rclcpp rclcpp_action rclcpp_lifecycle geometry_msgs nav_msgs nav2_msgs tf2 tf2_ros tf2_geometry_msgs lifecycle_msgs std_msgs", "nav2_core": "geometry_msgs nav_msgs nav2_util nav2_costmap_2d rclcpp rclcpp_lifecycle tf2_ros pluginlib nav2_behavior_tree std_msgs",
    "nav2_costmap_2d": "geometry_msgs nav_msgs sensor_msgs std_msgs map_msgs rclcpp rclcpp_lifecycle tf2 tf2_ros tf2_geometry_msgs laser_geometry message_filters pluginlib nav2_msgs nav2_util visualization_msgs", "nav2_behavior_tree": "rclcpp rclcpp_action geometry_msgs nav_msgs nav2_msgs tf2 tf2_ros std_msgs behaviortree_cpp nav2_util", "nav2_behaviors": "rclcpp rclcpp_action rclcpp_lifecycle geometry_msgs nav_msgs nav2_msgs nav2_util nav2_core nav2_costmap_2d tf2 tf2_ros tf2_geometry_msgs",
    "hardware_interface": "rclcpp rclcpp_lifecycle lifecycle_msgs pluginlib control_msgs", "controller_interface": "rclcpp rclcpp_lifecycle hardware_interface", "controller_manager": "controller_interface hardware_interface rclcpp", "pluginlib": "class_loader rcutils", "laser_geometry": "sensor_msgs tf2 rclcpp", "turtlesim": "geometry_msgs rclcpp std_msgs", "gazebo_ros": "gazebo_dev rclcpp", "gazebo_msgs": "geometry_msgs sensor_msgs std_msgs trajectory_msgs", "example_interfaces": "action_msgs", "launch_ros": "launch", "ros2launch": "launch launch_ros",
    "rospy": "std_msgs roslib", "roscpp": "std_msgs", "robot_state_publisher": "geometry_msgs sensor_msgs std_msgs tf2_ros rclcpp", "ackermann_msgs": "std_msgs", "launch": "", "tf2": "", "ament_index_python": "", "ament_index_cpp": "", "octomap_msgs": "geometry_msgs std_msgs", "action_msgs": "builtin_interfaces unique_identifier_msgs", "lifecycle_msgs": "", "map_msgs": "nav_msgs sensor_msgs std_msgs", "rcl_interfaces": "builtin_interfaces", "shape_msgs": "geometry_msgs",
}  # fmt: skip
_BUILT_IN = {"launch", "launch_ros", "ament_index_python", "ament_index_cpp", "ros2launch", "builtin_interfaces", "rcl_interfaces", "action_msgs", "unique_identifier_msgs", "rosgraph_msgs"}


def undeclared(graph: Graph, project: Project) -> Iterator[Found]:
    every = {p.name for p in graph.packages}
    known = set(_BRINGS) | every
    for package in graph.packages:
        mine = [s for p, s in project.sources.items() if s.language in ("python", "cpp", "c") and graph.package_of(p) is package and not in_tests(p)]
        closed, queue = set(package.needs), list(package.needs)
        while queue:
            name = queue.pop()
            more = set(_BRINGS.get(name, "").split()) | next((p.needs for p in graph.packages if p.name == name), set())
            queue += more - closed
            closed |= more
        told = set()
        # What a package outside this list brings along is not known here.
        open_ended = any(n not in known and not re.match(r"ament_|rosidl_|python3?-|catkin|cmake|message_(generation|runtime)|xacro$|rviz2?$|eigen|lib|generate_parameter_library", n) for n in closed)
        for source in mine:
            pattern = r"(?m)^(?:from|import)\s+(\w+)" if source.language == "python" else r"(?m)^\s*#\s*include\s*[<\"](\w+)/[\w./]+[>\"]"
            for m in re.finditer(pattern, source.code):
                name = m[1]
                if name not in known or name == package.name or name in package.needs | told | _BUILT_IN:
                    continue
                if any(p.startswith((f"{package.folder}/{name}/" if package.folder else f"{name}/", f"{package.folder}/include/{name}/".lstrip("/"))) for p in project.paths):
                    continue  # its own folder happens to have this name
                if name == "tf2_ros" and "tf2_ros_py" in package.needs:
                    continue
                told.add(name)
                line = source.line_at(m.start(1))
                through = name in closed
                yield Found("package-undeclared", source.path, line, f"`{name}` is not in {package.file}." + (" It is installed now because another package of the list needs it." if through else " Perhaps another package of the list brings it along." if open_ended else ""), f"{package.name} {name}", severity="low" if through or open_ended else "")


def check(graph: Graph, project: Project) -> List[Found]:
    return [*topics(graph), *callbacks(graph), *stops(graph), *undeclared(graph, project)]
