"""What gets installed for a repository's tests, and how runs without it are judged."""

import json

import pytest

from app.config import Settings
from app.services import environments, sandbox
from app.services.diagnostics import failures, some_passed, test_commands


def write(root, files):
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)


def test_python_requirements_from_every_common_place(tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("stolen\n")
    root = tmp_path / "repo"
    write(root, {
        "requirements.txt": "-r requirements/base.txt\n-r ../secret.txt\n--index-url https://evil.example\n-e .\nflask==3.0 --hash=sha256:00  # web\ngit+https://x.example/y.git\n",
        "requirements/base.txt": "Django>=4 ; python_version > '3'\n",
        "docs/requirements.txt": "sphinx\n",
        "pyproject.toml": """
[project]
name = "My_App"
dependencies = ["httpx>=0.2", "my-app[extra]", "thing @ https://x.example/t.whl"]
[project.optional-dependencies]
test = ["pytest-mock"]
docs = ["mkdocs"]
[dependency-groups]
dev = [{include-group = "lint"}, "faker"]
lint = ["ruff"]
[tool.poetry.dependencies]
python = "^3.11"
attrs = "^23.1"
zeroed = "^0.2.3"
tilde = "~1.4"
local = {path = "../x"}
extra = {version = "*", extras = ["a", "b"]}
""",
        "setup.cfg": "[options]\ninstall_requires =\n    click\n",
    })  # fmt: skip
    wanted, unsupported = environments.python_requirements(root)
    names = {w.split(";")[0].strip() for w in wanted}
    assert names == {
        "Django>=4", "flask==3.0", "httpx>=0.2", "pytest-mock", "ruff", "faker",
        "attrs<24,>=23.1", "zeroed<0.3,>=0.2.3", "tilde<1.5,>=1.4",
        "extra[a,b]", "click",
    }  # fmt: skip
    assert len(unsupported) == 3 and not any("stolen" in w or "evil" in w for w in wanted + unsupported)


@pytest.mark.parametrize(
    "version, lock, allowed",
    [
        ("^1.0", None, True),
        ("npm:other@^2", None, True),
        ("git+ssh://git@internal/x.git", None, False),
        ("user/repo", None, False),
        ("file:../x", None, False),
        ("^1.0", "https://registry.npmjs.org/a/-/a-1.tgz", True),
        ("^1.0", "http://169.254.169.254/a.tgz", False),
    ],
)
def test_npm_packages_come_from_the_registry_only(tmp_path, monkeypatch, version, lock, allowed):
    commands = []
    monkeypatch.setattr(sandbox, "install_command", lambda command, *_: commands.append(command) or (0, ""))
    write(tmp_path, {"package.json": json.dumps({"devDependencies": {"a": version}})})
    if lock:
        write(tmp_path, {"package-lock.json": json.dumps({"packages": {"node_modules/a": {"resolved": lock}}})})
    settings = Settings(data_dir=str(tmp_path / "data"))
    result = environments.prepare(tmp_path, ["a.test.js"], settings, "sandbox")
    assert bool(commands) == allowed == bool(result.folders) == (not result.problems)
    if allowed:
        assert "--ignore-scripts" in commands[0] and commands[0][1] == ("ci" if lock else "install")
        environments.prepare(tmp_path, ["a.test.js"], settings, "sandbox")
        assert len(commands) == 1  # built once


def test_failed_installs_are_reported_and_not_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "install_command", lambda *_: (1, "ERROR: No matching distribution found for nope"))
    write(tmp_path, {"requirements.txt": "nope\n"})
    settings = Settings(data_dir=str(tmp_path / "data"))
    result = environments.prepare(tmp_path, ["test_a.py"], settings, "sandbox")
    assert "No matching distribution" in result.problems[0] and not result.folders
    assert not list((tmp_path / "data" / "environments").iterdir())
    off = Settings(data_dir=str(tmp_path / "data"), install_dependencies=False)
    assert not environments.prepare(tmp_path, ["test_a.py"], off, "sandbox").problems


def test_runners_are_chosen_by_what_is_installed(tmp_path):
    files = {"a.test.ts": "import { test } from 'vitest'", "b_test.go": "", "pkg/c_test.go": "", "D.java": ""}
    assert test_commands(files) == ([["go", "test", "-count=1", "./", "./pkg"]], ["a.test.ts", "D.java"])
    write(tmp_path, {"node_modules/jest/package.json": "{}"})
    assert test_commands({"a.test.ts": ""}, tmp_path)[0][0][1] == "node_modules/jest/bin/jest.js"
    write(tmp_path, {"node_modules/vitest/package.json": "{}"})
    assert test_commands({"a.test.ts": ""}, tmp_path)[0][0][1] == "node_modules/vitest/vitest.mjs"


def test_failures_are_named_for_every_runner():
    jest = "FAIL ./a.test.js\n  sums\n    ✓ adds (2 ms)\n    ✕ breaks (13 ms)\nTests: 1 failed, 1 passed"
    vitest = " ✓ a.test.ts > adds 1ms\n × a.test.ts > breaks 4ms\n"
    go = (
        "--- FAIL: TestBad (0.00s)\n    --- FAIL: TestBad/sub (0.00s)\nFAIL\nFAIL\tdemo/x\t0.003s\nok  \tdemo/y\t0.002s"
    )
    assert failures(jest) == ["./a.test.js", "breaks"] and some_passed(jest)
    assert failures(vitest) == ["a.test.ts > breaks"]
    assert failures(go) == ["TestBad", "TestBad/sub", "demo/x"] and some_passed(go)
    assert not some_passed("0 passed, 3 failed")


def test_containers_are_locked_down(tmp_path):
    folders = {"python": tmp_path / "py", "node": tmp_path / "js"}
    command = " ".join(sandbox._docker(["node", "x"], tmp_path, True, folders, "n", False))
    for flag in ("--network none", "--cap-drop ALL", "--read-only", "no-new-privileges", "--memory", "--pids-limit"):
        assert flag in command
    assert f"{tmp_path}/js/node_modules:/work/node_modules:ro" in command and "certificates" not in command
