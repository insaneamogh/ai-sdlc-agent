import io
import subprocess
import tarfile

import pytest

from app.config import get_settings
from app.errors import SDLCError
from app.llm.client import extract_json
from app.schemas.pipeline import CodeChange, RequirementSpec, ResolvedFile, TestOutput
from app.services.changes import resolve, unified_diff
from app.services.github_service import extract_archive, parse_reference, parse_repo
from app.services.jira_service import acceptance_criteria, adf_to_text
from app.services.repo_context import RepoSnapshot
from app.services.sandbox import run_command
from app.services.verifier import verify
from app.services.workspace import Workspace


def change(path, action="create", **kwargs):
    return CodeChange(filepath=path, action=action, purpose="p", implements_requirements=["REQ-001"], **kwargs)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src/login.py").write_text("def login(user):\n    return user\n")
    (root / "src/billing.py").write_text("def invoice():\n    return 1\n")
    (root / "crlf.txt").write_bytes(b"one\r\ntwo\r\n")
    (root / ".env").write_text("SECRET=hunter2")
    return RepoSnapshot(root)


@pytest.mark.parametrize("path", ["/etc/passwd", "../x", "a/../../x", ".git/hooks/pre-commit", "a\\b", ""])
def test_unsafe_paths_are_rejected(path):
    with pytest.raises(ValueError):
        change(path, content="x")


def test_edits_must_match_exactly_once(repo):
    for search in ("missing", "user"):
        with pytest.raises(ValueError, match="edit 1"):
            resolve([change("src/login.py", "modify", edits=[{"search": search, "replace": "x"}])], Workspace(repo, []))


def test_cannot_overwrite_or_touch_secrets(repo):
    with pytest.raises(ValueError, match="already exists"):
        resolve([change("src/login.py", content="x")], Workspace(repo, []))
    with pytest.raises(ValueError, match="cannot be changed"):
        resolve([change(".env", "modify", edits=[{"search": "hunter2", "replace": "x"}])], Workspace(repo, []))


def test_line_endings_are_kept(repo):
    file = resolve(
        [change("crlf.txt", "modify", edits=[{"search": "one\ntwo", "replace": "one\n2"}])], Workspace(repo, [])
    )[0]
    assert file.content == "one\r\n2\r\n"


@pytest.mark.parametrize(
    "before, after",
    [
        ("a\nb\n", "a\nc\n"), ("a\nb", "a\nb\n"), ("a\n", "a"), (None, "new\n"), (None, "no newline"),
        ("gone\n", None), ("a\r\nb\r\n", "a\r\nc\r\n"), ("a\x0cb\nc\n", "a\x0cb\nd\n"), (None, ""),
    ],
)  # fmt: skip
def test_diffs_apply_with_git(tmp_path, before, after):
    target = tmp_path / "f.txt"
    if before is not None:
        target.write_bytes(before.encode())
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    diff = unified_diff("f.txt", before, after).encode()
    subprocess.run(["git", "apply", "--whitespace=nowarn", "-"], cwd=tmp_path, input=diff, check=True)
    assert (target.read_bytes().decode() if target.exists() else None) == after


def test_context_ranks_by_relevance_and_hides_secrets(repo):
    chosen = repo.select("Users cannot log in: login fails", 10_000)
    assert list(chosen)[0] == "src/login.py"
    assert ".env" not in chosen
    assert sum(map(len, repo.select("login", 40).values())) <= 40


def test_archive_cannot_escape(tmp_path):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        archive.addfile(tarfile.TarInfo("top/../../evil"), io.BytesIO())
    buffer.seek(0)
    with pytest.raises(tarfile.FilterError):
        extract_archive(buffer, tmp_path / "out")


def test_github_references():
    for value in ("https://github.com/o/r.git", "git@github.com:o/r.git", "o/r", "https://github.com/o/r/tree/main"):
        assert parse_repo(value) == "o/r"
    for value in ("nope", "../..", "o/r?x=1", ""):
        with pytest.raises(SDLCError):
            parse_repo(value)
    assert parse_reference("https://github.com/o/r/pull/3/files") == ("o/r", 3)
    assert parse_reference("o/r#4") == ("o/r", 4)
    assert parse_reference("PROJ-1") is None


def test_jira_acceptance_criteria():
    names = {"customfield_7": "Acceptance Criteria", "customfield_10014": "Epic Link"}
    assert acceptance_criteria({"customfield_7": "Works", "customfield_10014": "EPIC-1"}, names, "") == "Works"
    text = "Users access the page.\n\n## Acceptance Criteria\n- one\n- two\n\n## Notes\nx"
    assert acceptance_criteria({}, {}, text) == "- one\n- two"
    assert acceptance_criteria({}, {}, "Users access the account page.") is None
    item = {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "hi"}]}]}
    assert adf_to_text({"type": "doc", "content": [{"type": "bulletList", "content": [item]}]}).strip() == "- hi"


def test_extract_json():
    assert extract_json('<think>{"no": 1}</think>Here:\n```json\n{"a": {"b": 1}}\n```') == {"a": {"b": 1}}
    for text in ("nothing", '{"a": 1'):
        with pytest.raises(ValueError):
            extract_json(text)


SPEC = RequirementSpec(
    context_summary="s",
    requirements=[{"id": "REQ-001", "type": "functional", "description": "It does the thing", "priority": "high"}],
)


def run_verify(monkeypatch, test_source, path="test_x.py", name="test_x", **env):
    monkeypatch.setenv("RUN_GENERATED_TESTS", "true")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    file = {"filepath": path, "content": test_source}
    tests = TestOutput(
        testing_framework="t", framework_evidence="e", files=[file],
        tests=[{"name": name, "description": "d", "covers_requirements": ["REQ-001"]}],
    )  # fmt: skip
    files = [ResolvedFile(**file, action="create", kind="test")]
    result = verify(SPEC, files, tests, None, get_settings())
    return result.verdict, {c.name: c for c in result.checks}


def test_verdicts(monkeypatch):
    assert run_verify(monkeypatch, "def test_x():\n    assert 1\n")[0] == "verified"
    assert run_verify(monkeypatch, "def test_x():\n    assert 0\n")[0] == "failed"
    verdict, checks = run_verify(monkeypatch, "def test_x(:\n")
    assert (verdict, checks["syntax"].status, checks["tests"].status) == ("failed", "failed", "skipped")


def test_claimed_tests_must_exist(monkeypatch):
    verdict, checks = run_verify(monkeypatch, "def test_y():\n    assert 1\n")
    assert (verdict, checks["requirement_coverage"].status) == ("failed", "failed")


def test_missing_dependency_is_unverified_not_failed(monkeypatch):
    verdict, checks = run_verify(monkeypatch, "import not_installed_here\n\n\ndef test_x():\n    assert 1\n")
    assert verdict == "unverified" and "not_installed_here" in checks["tests"].summary


def test_hanging_tests_are_stopped(monkeypatch):
    source = "import time\n\n\ndef test_x():\n    time.sleep(60)\n"
    verdict, checks = run_verify(monkeypatch, source, TEST_TIMEOUT_SECONDS="2")
    assert verdict == "failed" and "Timed out" in checks["tests"].summary


def test_unsupported_language_is_unverified(monkeypatch):
    assert run_verify(monkeypatch, "class XTest { void test_x() {} }", path="XTest.java")[0] == "unverified"


def test_commands_do_not_see_credentials(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    code, output = run_command(["env"], tmp_path, 10)
    assert code == 0 and "sk-secret" not in output
