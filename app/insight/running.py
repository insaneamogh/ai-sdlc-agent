"""How to run a project, what it needs around it, and what stands between it and a live server."""

import posixpath
import re
from collections import Counter
from typing import Dict, List, NamedTuple

from app.codegraph.modules import _loose_json
from app.insight.map import read_yaml
from app.insight.project import Project, in_tests
from app.insight.source import Source
from app.insight.wiring import STARTS, Wiring

_ENV = [
    r"os\.environ(?:\.get\(|\[)\s*[\"'](\w+)[\"']\s*(?:,\s*([^)\n]+))?", r"os\.getenv\(\s*[\"'](\w+)[\"']\s*(?:,\s*([^)\n]+))?",
    r"process\.env\.([A-Z]\w+)(?:\s*(?:\|\||\?\?)\s*([^;,)\n]+))?", r"import\.meta\.env\.([A-Z]\w+)(?:\s*(?:\|\||\?\?)\s*([^;,)\n]+))?",
    r"os\.(?:Getenv|LookupEnv)\(\s*\"(\w+)\"()", r"env::var\(\s*\"(\w+)\"()", r"System\.getenv\(\s*\"(\w+)\"()", r"Sys\.getenv\(\s*[\"'](\w+)[\"']()",
]  # fmt: skip
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASS|PWD|CREDENTIAL|DSN|DATABASE_URL", re.I)
_GIVEN = {"PATH", "HOME", "USER", "CI", "PWD", "SHELL", "TERM", "NODE_ENV", "DEV", "PROD", "MODE", "TMPDIR", "LANG"}


class Check(NamedTuple):
    status: str  # good, bad, missing or idea
    title: str
    detail: str
    file: str = ""
    line: int = 0


def _count(n: int, one: str, many: str = "") -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def _line(source: Source, pattern: str) -> int:
    found = re.search(pattern, source.text)
    return source.line_at(found.start(), source.text) if found else 1


def commands(project: Project) -> List[dict]:
    """What to type, taken from the files that define it."""
    found: List[dict] = []

    def add(what: str, command: str, path: str, note: str = "", folder: str = None) -> None:
        folder = posixpath.dirname(path) if folder is None else folder
        if command not in [c["command"] for c in found if c["folder"] == folder]:
            found.append({"what": what, "command": command, "folder": folder, "file": path, "note": note})

    def home(path: str) -> str:
        """Where Python has to be started for this file's imports to work: next to the list of its packages."""
        folder = posixpath.dirname(path)
        while folder and not any(posixpath.join(folder, n) in project.sources for n in ("pyproject.toml", "requirements.txt", "setup.py")):
            folder = posixpath.dirname(folder)
        return folder

    def module(path: str) -> str:
        return path[len(home(path)) :].strip("/")[:-3].replace("/", ".")

    shallow = sorted((s for s in project.sources.values() if s.path.count("/") <= 2 and not in_tests(s.path)), key=lambda s: (s.path.count("/"), s.path))
    names = {s.path for s in shallow} | set(project.generated)
    for source in shallow:
        folder, name = posixpath.split(source.path)
        if name == "requirements.txt":
            add("install", "python3 -m venv .venv && .venv/bin/pip install -r requirements.txt", source.path)
        elif name == "pyproject.toml":
            tool = next((t for t, lock in (("uv sync", "uv.lock"), ("poetry install", "poetry.lock"), ("pdm install", "pdm.lock")) if posixpath.join(folder, lock) in names), "python3 -m venv .venv && .venv/bin/pip install -e .")
            add("install", tool, source.path)
            scripts = re.search(r"(?ms)^\[(?:project\.scripts|tool\.poetry\.scripts)\]\s*\n(.*?)(?=^\[|\Z)", source.code)
            for script in re.findall(r"(?m)^\s*[\"']?([\w-]+)[\"']?\s*=", scripts[1]) if scripts else ():
                add("start", script, source.path, "A command this package installs")
        elif name == "package.json":
            manager = next((m for m, lock in (("pnpm", "pnpm-lock.yaml"), ("yarn", "yarn.lock"), ("bun", "bun.lockb")) if posixpath.join(folder, lock) in names), "npm")
            add("install", f"{manager} {'ci' if manager == 'npm' and posixpath.join(folder, 'package-lock.json') in names else 'install'}", source.path)
            scripts = _loose_json(source.text).get("scripts")
            for key, value in scripts.items() if isinstance(scripts, dict) else ():
                what = {"dev": "start", "start": "start", "serve": "start", "build": "build", "test": "test", "lint": "check", "typecheck": "check"}.get(str(key))
                if what and not str(value).startswith("echo "):
                    add(what, f"{manager} run {key}", source.path, str(value)[:120])
        elif name == "Makefile":
            for target in re.findall(r"(?m)^([a-z][\w-]*)\s*:(?!=)", source.code):
                what = {"install": "install", "setup": "install", "dev": "start", "run": "start", "start": "start", "serve": "start", "up": "start", "build": "build", "test": "test", "lint": "check", "check": "check"}.get(target)
                if what:
                    recipe = re.search(rf"(?m)^{re.escape(target)}\s*:.*\n((?:\t.+\n?)+)", source.code)
                    add(what, f"make {target}", source.path, " ; ".join(x.strip().lstrip("@") for x in recipe[1].split("\n") if x.strip())[:120] if recipe else "")
        elif name == "go.mod":
            add("install", "go mod download", source.path)
            add("build", "go build ./...", source.path)
            add("test", "go test ./...", source.path)
        elif name == "Cargo.toml":
            add("build", "cargo build --release", source.path)
            add("test", "cargo test", source.path)
        elif name == "pom.xml":
            tool = "./mvnw" if posixpath.join(folder, "mvnw") in project.paths else "mvn"
            add("build", f"{tool} package", source.path)
            add("test", f"{tool} test", source.path)
        elif name in ("build.gradle", "build.gradle.kts") and not folder:
            add("build", "./gradlew build", source.path)
        elif name == "Gemfile":
            add("install", "bundle install", source.path)
        elif name == "composer.json":
            add("install", "composer install", source.path)
        elif name == "DESCRIPTION" and "Package:" in source.text:
            add("install", "R CMD INSTALL .", source.path)
        elif name == "CMakeLists.txt" and not folder:
            add("build", "cmake -B build && cmake --build build", source.path)
        elif name == "platformio.ini":
            add("build", "pio run", source.path, "Needs PlatformIO: pip install platformio")
            add("start", "pio run -t upload && pio device monitor", source.path, "Sends it to the board, then shows what the board prints")
        elif name == "package.xml" and "<depend" in source.text.replace("exec_", "").replace("build_", ""):
            add("install", "rosdep install --from-paths . --ignore-src -y", source.path, "The ROS packages it needs", "")
            add("build", "colcon build && source install/setup.bash", source.path, "", "")
        elif name == "manage.py" and "django" in source.text.lower():
            add("start", "python manage.py migrate && python manage.py runserver", source.path)
        elif name == "Procfile":
            for kind, command in re.findall(r"(?m)^(\w+):\s*(.+)$", source.code):
                add("start", command.strip(), source.path, f"The `{kind}` process on a hosting service")
        elif re.fullmatch(r"(docker-)?compose[\w.-]*\.ya?ml", name):
            add("start", "docker compose up --build", source.path, "Everything together in containers")
        elif name == "Dockerfile":
            tag = re.sub(r"[^a-z0-9]+", "-", (folder or "app").lower()).strip("-")
            add("build", f"docker build -t {tag} .", source.path)
    for source in project.code:
        app = re.search(r"(?m)^(\w+)\s*(?::[^=\n]+)?=\s*(?:fastapi\.)?FastAPI\(", source.code) if source.language == "python" and not in_tests(source.path) else None
        if app:
            add("start", f"uvicorn {module(source.path)}:{app[1]} --port 8000", source.path, "Starts the web server", home(source.path))
        elif source.language == "python" and re.search(r"(?m)^\w+\s*=\s*Flask\(", source.code) and not in_tests(source.path):
            add("start", f"flask --app {module(source.path)} run", source.path, "Starts the web server", home(source.path))
    if not any(c["what"] == "test" for c in found) and any(in_tests(s.path) and s.language == "python" for s in project.code):
        first = next(s.path for s in project.code if in_tests(s.path) and s.language == "python")
        add("test", "python -m pytest", first, "", home(first))
    order = ["install", "build", "start", "test", "check"]
    return sorted(found, key=lambda c: (order.index(c["what"]), c["folder"].count("/"), c["folder"]))


def ports(project: Project) -> List[dict]:
    found: Dict[int, dict] = {}
    patterns = [
        (r"(?m)^EXPOSE\s+(\d+)", "The container listens here"), (r"--port[= ,\"']+(\d{2,5})", "Given to the server when it starts"), (r"\.listen\(\s*(\d{2,5})", "The server listens here"),
        (r"\bport\s*[:=]\s*(?:int\s*=\s*)?[\"']?(\d{4,5})\b", "Set in the code"), (r"ListenAndServe\(\s*\"[\w.]*:(\d+)", "The server listens here"), (r"server\.port\s*[=:]\s*(\d+)", "The server listens here"),
        (r"PORT\s*(?:\|\||\?\?|:-|=)\s*[\"']?(\d{4,5})", "Used when PORT is not set"), (r"0\.0\.0\.0:(\d{2,5})|127\.0\.0\.1:(\d{4,5})", "Named as an address"),
    ]  # fmt: skip
    for source in project.sources.values():
        if in_tests(source.path) or source.name.lower().endswith((".md", ".lock", ".rst", ".css")):
            continue
        for pattern, what in patterns:
            for m in re.finditer(pattern, source.code) if source.root is None or source.seen(pattern, texts=True) else ():
                number = int(next(g for g in m.groups() if g))
                if 1 < number < 65536 and number not in found:
                    found[number] = {"port": number, "what": what, "file": source.path, "line": source.line_at(m.start())}
    return sorted(found.values(), key=lambda p: p["port"])[:20]


def variables(project: Project) -> List[dict]:
    """Settings read from the environment, and whether anybody wrote them down."""
    documented = {}
    for path, source in project.sources.items():
        if re.search(r"\.env\.(example|sample|template)$|(^|/)(README|readme)\.md$", path):
            for m in re.finditer(r"(?m)\b([A-Z][A-Z0-9_]{2,})\b", source.text):
                documented.setdefault(m[1], path)
    found: Dict[str, dict] = {}
    for source in project.code:
        if in_tests(source.path):
            continue
        spots = [(m[1], (m[2] or "").strip(" \"'"), source.line_at(m.start())) for pattern in _ENV for m in re.finditer(pattern, source.code)]
        for m in re.finditer(r"class\s+\w+\([^)]*BaseSettings[^)]*\):", source.code):  # pydantic: every field is a variable
            body = source.code[m.end() :]
            body = body[: re.search(r"\n(?=\S)|\Z", body).start()]
            start = source.line_at(m.end())
            for f in re.finditer(r"(?m)^    (\w+)\s*:\s*[^=\n]+(?:=\s*(.+))?$", body):
                if f[1] != "model_config" and 'validation_alias="_' not in (f[2] or ""):
                    spots.append((f[1].upper(), (f[2] or "").strip(" \"'"), start + body.count("\n", 0, f.start(1))))
        for name, default, line in spots:
            if name not in found and name not in _GIVEN:
                secret = bool(_SECRET_NAME.search(name)) and not re.search(r"MAX|LIMIT|EXPIRE|MINUTES|ENABLED?$|DISABLED?$|^(USE|ALLOW|HAS|IS)_|_(TTL|SIZE|COUNT|SECONDS|NAME)$", name)
                found[name] = {"name": name, "default": "" if secret else default[:80], "secret": secret, "file": source.path, "line": line, "documented": documented.get(name, "")}
    return sorted(found.values(), key=lambda v: (not v["secret"], v["name"]))


def containers(project: Project) -> dict:
    images, services, objects, jobs = [], [], [], []
    for source in project.sources.values():
        name = source.name.lower()
        if name == "dockerfile" or name.endswith(".dockerfile") or name.startswith("dockerfile."):
            code = re.sub(r"\\\n", " ", source.code)
            stages = re.findall(r"(?mi)^FROM\s+(?:--\S+\s+)?(\S+)", code)
            user = re.findall(r"(?mi)^USER\s+(\S+)", code)
            images.append({
                "file": source.path, "base": stages[-1] if stages else "", "stages": len(stages), "user": user[-1] if user else "root", "health": bool(re.search(r"(?mi)^HEALTHCHECK\s+(?!NONE)", code)),
                "start": (re.findall(r"(?mi)^(?:CMD|ENTRYPOINT)\s+(.+)$", code) or [""])[-1].strip()[:200], "ports": [int(p) for p in re.findall(r"(?mi)^EXPOSE\s+(\d+)", code)],
            })  # fmt: skip
        elif name.endswith((".yml", ".yaml")):
            documents = [d for d in read_yaml(source.text) if isinstance(d, dict)]
            for document in documents:
                if "compose" in name and isinstance(document.get("services"), dict):
                    for service, about in document["services"].items():
                        about = about if isinstance(about, dict) else {}
                        needs = about.get("depends_on") or []
                        services.append({"name": str(service), "file": source.path, "image": str(about.get("image") or ("built here" if about.get("build") else "")), "ports": [str(p) for p in about.get("ports") or [] if isinstance(p, (str, int))],
                                         "needs": [str(n) for n in needs], "keeps": bool(about.get("volumes")), "line": _line(source, rf"(?m)^\s+{re.escape(str(service))}:")})  # fmt: skip
                elif document.get("kind") and document.get("apiVersion"):
                    spec = document.get("spec") if isinstance(document.get("spec"), dict) else {}
                    meta = document.get("metadata") if isinstance(document.get("metadata"), dict) else {}
                    objects.append({"kind": str(document["kind"]), "name": str(meta.get("name") or ""), "copies": spec.get("replicas") if isinstance(spec.get("replicas"), int) else None, "file": source.path,
                                    "line": _line(source, rf"(?m)^kind:\s*{re.escape(str(document['kind']))}"), "limits": "limits:" in source.text, "probes": "livenessProbe" in source.text or "readinessProbe" in source.text})  # fmt: skip
                elif source.path.startswith(".github/workflows/") and isinstance(document.get("jobs"), dict):
                    for job, about in document["jobs"].items():
                        steps = about.get("steps") if isinstance(about, dict) and isinstance(about.get("steps"), list) else []
                        jobs.append({"name": str(job), "file": source.path, "runs": [str(s["run"]).strip().split("\n")[0][:120] for s in steps if isinstance(s, dict) and s.get("run")][:12]})
    images.sort(key=lambda i: (i["file"].startswith("."), i["file"].count("/"), i["file"] != "Dockerfile", i["file"]))
    return {"images": images, "services": services, "kubernetes": objects, "ci": jobs}


def transports(project: Project, wiring: Wiring) -> List[dict]:
    """How other programs talk to this one."""
    found = []
    if wiring.routes:
        found.append({"name": "HTTP", "what": f"Answers {len(wiring.routes)} web addresses on a port. Browsers and other programs call it over the network.", "file": wiring.routes[0].file, "line": wiring.routes[0].line})
    patterns = [
        ("WebSocket", r"\bWebSocket(?:Server|Route)?\b|@\w+\.websocket\(|socket\.io", "Keeps two-way connections open."),
        ("Server-sent events", r"text/event-stream|EventSourceResponse", "Sends a stream of updates over one long HTTP answer."),
        ("MCP over stdio", r"StdioServerTransport|stdio_server|transport\s*=\s*[\"']stdio", "An AI assistant starts it as a program and talks through its input and output. No port."),
        ("MCP over HTTP", r"StreamableHTTPServerTransport|streamable[_-]http|SSEServerTransport", "An AI assistant calls it at an address."),
        ("gRPC", r"grpc\.(?:aio\.)?server\(|grpc\.NewServer|Server::builder", "Other services call it through a compiled contract."),
        ("Queue", r"@(?:shared_task|celery\.task|app\.task)|new Worker\(|KafkaConsumer|basic_consume", "Takes work from a queue and needs no port of its own."),
    ]  # fmt: skip
    for name, pattern, what in patterns:
        for source in project.code:
            m = None if in_tests(source.path) or source.path.endswith("_client.py") else source.seen(pattern, texts=name == "Server-sent events")
            if m:
                found.append({"name": name, "what": what, "file": source.path, "line": source.line_at(m.start())})
                break
    for source in project.code:
        if source.language in STARTS and not in_tests(source.path) and re.search(r"ArgumentParser\(|@\w*\.?command\b|typer\.Typer|clap::|cobra\.Command|process\.argv|sys\.argv|flag\.Parse\(\)|commandArgs\(", source.bare):
            found.append({"name": "Command line", "what": "Started by typing a command. Reads its arguments, prints its answer, and ends.", "file": source.path, "line": 1})
            break
    return found


def state(project: Project, wiring: Wiring) -> List[dict]:
    """What lives inside one copy of the program, and so gets in the way of running several."""
    found = []
    patterns = [
        ("A database in a local file", r"\bsqlite3\.connect\(|sqlite:///|new Database\(|better-sqlite3|rusqlite::Connection", "Each copy would have its own data. Move to a database server, or run exactly one copy on a permanent disk."),
        ("Uploaded or created files on the local disk", r"\bUploadFile\b|multer\(|upload\.save\(|MEDIA_ROOT|c\.SaveUploadedFile", "Another copy cannot see them, and a new release may delete them. Use shared storage such as S3."),
        ("Sign-ins kept in memory", r"express-session|MemoryStore|SESSION_TYPE\s*=\s*[\"']filesystem", "People are signed out when the next request reaches another copy. Keep sessions in a database or Redis."),
        ("Open connections", r"\bWebSocketServer\b|@\w+\.websocket\(|text/event-stream|EventSourceResponse|socket\.io", "A long connection stays with one copy. Messages for that person must reach that copy, usually through Redis, and proxies need long time limits."),
        ("Work in the background of the web server", r"asyncio\.create_task\(|BackgroundTasks|threading\.Thread\(|setInterval\(|node-cron|APScheduler|BackgroundScheduler", "It stops when this copy stops, and runs once per copy. Long or scheduled work belongs in a separate worker."),
    ]  # fmt: skip
    served = {r.file for r in wiring.routes}
    server = [s for s in project.code if not in_tests(s.path) and s.language not in ("html", "vue", "svelte", "tsx") and not s.path.endswith(".jsx")]
    for title, pattern, advice in patterns:
        for source in server if served else ():
            m = source.seen(pattern, texts=True)
            if m and not (project.is_script(source) and re.search(r"\bdocument\.|\bwindow\.", source.code)):
                found.append({"title": title, "advice": advice, "file": source.path, "line": source.line_at(m.start())})
                break
    return found


def costs(project: Project, wiring: Wiring) -> List[dict]:
    """What the bill will depend on. No prices: they change, and depend on where it runs."""
    found = []
    spend = [
        ("Calls to a language model", r"^(openai|anthropic|@anthropic-ai/sdk|google\.generativeai|cohere|mistralai|litellm)", "You pay for every token sent and received. One long request can cost more than a day of the server it runs on. Set a limit per request and per user."),
        ("A GPU", r"^(torch|tensorflow|vllm|transformers|jax)", "Machines with a GPU cost many times more per hour than ordinary ones, also while idle. Stop them when nothing runs."),
        ("A managed database", r"^(psycopg|asyncpg|pg$|pymysql|mysql|mongodb|pymongo|mongoose|@prisma|sqlalchemy|sqlmodel)", "Charged for size and time, whether used or not. Backups are extra."),
        ("Redis or a queue", r"^(redis|ioredis|celery|bullmq|kafkajs|pika)", "One more service that has to run all the time."),
        ("Cloud storage and services", r"^(boto3|aws-sdk|@aws-sdk|google\.cloud|firebase|@supabase)", "Charged for stored data, requests and traffic leaving the cloud."),
        ("Payments or messages", r"^(stripe|twilio|sendgrid|resend)", "A fee per payment or message."),
    ]  # fmt: skip
    for title, pattern, why in spend:
        spot = next(((p, i.line) for p, items in project.graph.imports.items() if not in_tests(p) for i, files in items if not files and re.match(pattern, i.module)), None)
        if spot:
            found.append({"title": title, "why": why, "file": spot[0], "line": spot[1]})
    if wiring.routes:
        found.append({"title": "A server that is always on", "why": "Mostly charged for memory over time. Start small, watch how much it uses, then decide.", "file": wiring.routes[0].file, "line": 1})
    return found


def checks(project: Project, wiring: Wiring, around: dict, settings: List[dict], findings: List[dict], held: List[dict]) -> List[Check]:
    """What is right, what is wrong and what is missing, each with its evidence."""
    out: List[Check] = []
    paths, sources = set(project.paths) | set(project.generated), project.sources
    names = Counter(posixpath.basename(p).lower() for p in paths)
    tests = [s for s in project.code if in_tests(s.path)]
    code = [s for s in project.code if not in_tests(s.path)]
    web = bool(wiring.routes)

    readme = next((s for p, s in sources.items() if p.lower() in ("readme.md", "readme.rst", "readme.txt", "readme")), None)
    if readme and len(readme.text) > 250:
        starts = re.search(r"(?i)install|getting started|quick ?start|usage|set ?up|how to run", readme.text)
        out.append(Check("good", "The README says how to start", "", readme.path, _line(readme, starts.re.pattern)) if starts else Check("idea", "The README does not say how to start", "A newcomer finds no install or start command.", readme.path, 1))
    else:
        out.append(Check("missing", "A useful README", "Say what this is, how to start it and how to test it."))
    if any(n.startswith(("license", "copying")) for n in names):
        out.append(Check("good", "It has a licence", "Others know what they may do with it.", next(p for p in paths if posixpath.basename(p).lower().startswith(("license", "copying")))))
    else:
        out.append(Check("missing", "A licence", "Without one, nobody else may legally use or change this code."))

    lines, tested = sum(len(s.lines) for s in code), sum(len(s.lines) for s in tests)
    if tests:
        reached = set(project.graph.files[n] for n in project.graph.reached_from([project.graph.base[s.path] + k for s in tests for k in range(1 + len(project.graph.facts[s.path].symbols))]))
        unseen = [s.path for s in code if s.path not in reached and len(project.symbols_in(s.path)) >= 3]
        out.append(Check("good" if tested * 5 >= lines else "idea", _count(len(tests), "test file"), f"{tested:,} lines of tests for {lines:,} lines of code." + (f" Not called by any test directly: {_count(len(unseen), 'file')}, such as {', '.join(unseen[:3])}." if unseen else ""), tests[0].path))
    elif lines > 50:
        out.append(Check("missing", "Tests", "Nothing shows whether a change broke something. Start with the part that would hurt most if it failed."))

    jobs = around["ci"]
    if jobs and any(re.search(r"test|pytest|jest|vitest|cargo|go vet|mvn|gradle", " ".join(j["runs"])) for j in jobs):
        out.append(Check("good", "Checks run on every push", ", ".join(j["name"] for j in jobs[:6]), jobs[0]["file"]))
    elif jobs or any(p.endswith((".gitlab-ci.yml", "Jenkinsfile")) for p in paths):
        out.append(Check("idea", "Automation runs, but no tests in it were recognised", "", jobs[0]["file"] if jobs else ""))
    else:
        out.append(Check("missing", "Checks that run on every push", "A short GitHub Actions file can run the tests by itself."))

    locks = [p for p in project.generated if posixpath.basename(p).lower() in ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "cargo.lock", "go.sum")]
    needs = next((s for p, s in sources.items() if posixpath.basename(p) == "requirements.txt"), None)
    loose = [x for x in re.findall(r"(?m)^\s*([A-Za-z][\w.-]*(?:\[[^\]]*\])?)\s*$", needs.code)] if needs else []
    if locks or needs and not loose:
        out.append(Check("good", "Package versions are fixed", "Every install gives the same code.", (locks or [needs.path])[0]))
    elif needs or "package.json" in names or "pyproject.toml" in names:
        out.append(Check("bad", "Package versions are not fixed", f"{', '.join(loose[:5])} can change under you." if loose else "There is no lock file, so tomorrow's install can differ from today's.", needs.path if needs else ""))

    if ".env" in names:
        out.append(Check("bad", "A .env file is in the project", "It usually holds real keys. Remove it from Git, and replace the keys in it.", next(p for p in paths if posixpath.basename(p) == ".env")))
    secret = [f for f in findings if f["rule"] == "secret"]
    if secret:
        out.append(Check("bad", f"{_count(len(secret), 'possible key')} in the code", "Withdraw them and make new ones.", secret[0]["file"], secret[0]["line"]))
    unwritten = [v for v in settings if not v["documented"]]
    if settings and not unwritten:
        out.append(Check("good", "Every setting is written down", _count(len(settings), "environment variable") + ".", settings[0]["documented"]))
    elif unwritten and ".env" not in names:
        out.append(Check("bad" if len(unwritten) > len(settings) / 2 else "idea", f"{len(unwritten)} of {len(settings)} settings are not written down", "List them in .env.example: " + ", ".join(v["name"] for v in unwritten[:6]), unwritten[0]["file"], unwritten[0]["line"]))

    if web:
        health = next((r for r in wiring.routes if re.search(r"health|ready|alive|/ping|/up$", r.path)), None)
        out.append(Check("good", "There is a health address", f"{health.method} {health.path}", health.file, health.line) if health else Check("missing", "A health address", "Hosting services call it to see whether the app is alive. Add one that answers quickly, such as GET /health."))
        guard = r"current_user|require_auth|login_required|authenticate|requireAuth|isAuthenticated|passport|jwt|@PreAuthorize|SecurityFilterChain|AuthMiddleware|HTTPBearer|OAuth2"
        guarded = next((s for s in code if re.search(guard, s.bare)), None)
        writes = [r for r in wiring.routes if re.search(r"POST|PUT|PATCH|DELETE", r.method)]
        if guarded:
            out.append(Check("good", "Some addresses check who is asking", "Whether every one that should does, is worth a look by a person.", guarded.path, _line(guarded, guard)))
        elif writes:
            out.append(Check("bad", "No sign-in check was found", f"{len(writes)} addresses change data, for example {writes[0].method} {writes[0].path}. If this is reachable from the internet, anyone can call them.", writes[0].file, writes[0].line))
        wide = next(((s, m) for s in code if (m := re.search(r"allow_origins\s*=\s*\[\s*[\"']\*|origin\s*:\s*[\"']\*|\bcors\(\s*\)|Access-Control-Allow-Origin[\"',\s:]+\*", s.code))), None)
        if wide:
            out.append(Check("bad", "Every website may call this API from a browser", "Name the addresses you trust in place of `*`.", wide[0].path, wide[0].line_at(wide[1].start())))
        debug = next(((s, m) for s in code if (m := re.search(r"\bdebug\s*=\s*True\b|\bDEBUG\s*=\s*True\b|\breload\s*=\s*True\b", s.bare))), None)
        if debug:
            out.append(Check("bad", "Debug mode is switched on in the code", "In production it can show source code and settings to visitors.", debug[0].path, debug[0].line_at(debug[1].start())))
        limited = any(re.search(r"(?i)rate.?limit|throttle|slowapi|RateLimited", s.bare) for s in code)
        out.append(Check("good", "Requests are limited", "One person cannot use up everything.") if limited else Check("idea", "Limit how often one person may call", "Without it, one script can take the app down or run up a bill."))

    if around["images"]:
        image = around["images"][0]
        out.append(Check("good", "It can be packed into a container", f"Built on {image['base']}.", image["file"]))
        if image["user"] in ("root", "0"):
            out.append(Check("bad", "The container runs as root", "A hole in the app gives away the whole container. Add a user and `USER` in the Dockerfile.", image["file"]))
        if re.search(r":latest$|^[^:@]+$", image["base"]) and image["base"] not in ("scratch",) and image["stages"] == 1:
            out.append(Check("bad", "The base image is not fixed", f"`{image['base']}` is a different image next month. Name a version.", image["file"]))
        if ".dockerignore" not in names:
            out.append(Check("missing", "A .dockerignore", "Without it, `.git`, local packages and perhaps `.env` are copied into the image.", image["file"]))
    elif web:
        out.append(Check("idea", "Pack it into a container", "A Dockerfile makes it run the same on every machine."))
    for item in around["kubernetes"]:
        if item["kind"] == "Deployment" and not (item["limits"] and item["probes"]):
            out.append(Check("bad", f"The Kubernetes deployment {item['name']} is missing limits or health checks", "Without limits one copy can starve the others. Without checks, broken copies keep getting visitors.", item["file"], item["line"]))
    if held:
        out.append(Check("idea", "It can only run as one copy for now", f"{held[0]['title']}{f' and {len(held) - 1} more reasons' if len(held) > 1 else ''}. See the part on several copies.", held[0]["file"], held[0]["line"]))

    linters = next((p for p in sorted(paths) if re.search(r"(^|/)(\.?eslint[\w.]*|\.prettierrc[\w.]*|ruff\.toml|\.ruff\.toml|\.flake8|\.pre-commit-config\.yaml|\.golangci\.ya?ml|rustfmt\.toml|\.clang-format|biome\.json|\.lintr|\.editorconfig)$", p)), None)
    tool = next((p for p, s in sources.items() if p.endswith("pyproject.toml") and re.search(r"\[tool\.(ruff|black|isort|pylint|flake8|mypy)", s.text)), None)
    out.append(Check("good", "The style is checked by a tool", "", linters or tool) if linters or tool else Check("idea", "Let a tool keep the style", "A formatter ends discussions about spaces and keeps changes small."))
    swallowed = [f for f in findings if f["rule"] == "swallowed-error" and not in_tests(f["file"])]
    if swallowed:
        out.append(Check("bad", f"{_count(len(swallowed), 'place')} where errors are thrown away", "Problems there stay invisible.", swallowed[0]["file"], swallowed[0]["line"]))
    broken = [f for f in findings if f["kind"] == "bug" and f["severity"] == "high"]
    if broken:
        out.append(Check("bad", _count(len(broken), "likely bug"), broken[0]["title"], broken[0]["file"], broken[0]["line"]))
    elif lines > 50:
        out.append(Check("good", "The rules found no obvious bug", "They only know common mistakes, so this is no proof."))
    unused = [r for i, r in enumerate(wiring.routes) if not any(q.route == i for q in wiring.requests) and not re.search(r"health|docs|/$", r.path)]
    if wiring.requests and unused:
        out.append(Check("idea", f"{_count(len(unused), 'address', 'addresses')} not called by the interface", f"For example {unused[0].method} {unused[0].path}. Keep them if other programs use them, otherwise delete them.", unused[0].file, unused[0].line))
    if project.unread:
        out.append(Check("idea", f"{_count(len(project.unread), 'file')} not read", f"Too large or not text, such as {project.unread[0]}."))
    order = {"bad": 0, "missing": 1, "idea": 2, "good": 3}
    return sorted(out, key=lambda c: order[c.status])


def kind_of(project: Project, wiring: Wiring, how: List[dict]) -> str:
    names = {h["name"] for h in how}
    screens = [s for s in project.code if s.path.endswith((".jsx", ".tsx", ".vue", ".svelte", ".html")) and not in_tests(s.path)]
    training = any(re.match(r"(torch|tensorflow|transformers|trl|sklearn|xgboost)", i.module) for p, items in project.graph.imports.items() if not in_tests(p) for i, _ in items)
    if any(n.startswith("MCP over stdio") for n in names):
        return "a tool server for AI assistants"
    if wiring.routes and len(screens) > 2:
        return "a web app with its own server"
    if wiring.routes:
        return "a web service"
    if len(screens) > 2:
        return "a web interface"
    if training:
        return "a machine learning project"
    if "Command line" in names:
        return "a command-line program"
    if any(posixpath.basename(p) in ("setup.py", "pyproject.toml", "DESCRIPTION", "Cargo.toml", "go.mod") for p in project.sources):
        return "a library or program"
    return "a collection of code"
