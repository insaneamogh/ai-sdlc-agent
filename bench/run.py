"""Measures the checks on known bugs, harmless rewrites and real commits. Writes data/scoreboard.json.

    python -m bench.run                       known bugs and rewrites (about two minutes, no model, no key)
    python -m bench.run --repos DIR [DIR ..]  also real commits of the Git repositories in these folders
    python -m bench.run --own N               also plants N mistakes in this project's own code (300 take about two minutes)
    python -m bench.run --model N             also asks YOUR connected model to review N of the known bugs in two ways,
                                              and compares hits, false alarms and tokens. This spends your tokens.

Known bugs: HumanEvalPack (MIT licence, https://huggingface.co/datasets/bigcode/humanevalpack): 164 small programs in six
languages, each in a correct version and one with a bug that a person put in.
"""

import argparse
import json
import random
import re
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Dict, List

from app.config import PROJECT_ROOT
from app.proof import behaviour, check, gate
from app.proof.ir import lower
from bench import plant
from bench.rewrite import rewrite

LANGUAGES = {"python": ("py", "Python"), "js": ("js", "JavaScript"), "java": ("java", "Java"), "go": ("go", "Go"), "cpp": ("cpp", "C++"), "rust": ("rs", "Rust")}
OUT = PROJECT_ROOT / "data" / "scoreboard.json"
CACHE = Path.home() / ".cache" / "sdlc-bench"


def rows(language: str) -> List[dict]:
    place = CACHE / f"{language}.jsonl"
    if not place.is_file():
        CACHE.mkdir(parents=True, exist_ok=True)
        found = []
        for offset in (0, 100):
            url = f"https://datasets-server.huggingface.co/rows?dataset=bigcode%2Fhumanevalpack&config={language}&split=test&offset={offset}&length=100"
            with urllib.request.urlopen(url, timeout=60) as answer:  # noqa: S310 - a fixed address
                found += [r["row"] for r in json.load(answer)["rows"]]
        place.write_text("\n".join(map(json.dumps, found)), "utf-8")
    return [json.loads(line) for line in place.read_text("utf-8").split("\n") if line]


def _found(path: str, before: str, after: str) -> tuple:
    """(different, level) for a whole file."""
    result = check.check({path: before}, {path: after}, seconds=6)
    different = [r for r in result["functions"] if r["status"] == "changed" and r["kind"] in check.DIFFERENT]
    proven = any(r["level"] == "proven" for r in different)
    claimed = any(r["status"] == "changed" and r["kind"] == "same" and r["level"] == "proven" for r in result["functions"])
    return bool(different), proven, claimed and not different


def known(job: tuple) -> dict:
    language, part = job
    ending = LANGUAGES[language][0]
    count = {"bugs": 0, "caught": 0, "proven": 0, "wrong_proofs": 0, "rewrites": 0, "alarms": 0, "proven_alarms": 0, "missed": [], "seconds": 0.0}
    began = time.monotonic()
    for row in rows(language)[part::2]:
        path, good, bad = f"x.{ending}", row["declaration"] + row["canonical_solution"], row["declaration"] + row["buggy_solution"]
        different, proven, claimed = _found(path, good, bad)
        count["bugs"] += 1
        count["caught"] += different
        count["proven"] += proven
        count["wrong_proofs"] += claimed
        if not different:
            count["missed"].append(row["task_id"])
        same, _ = rewrite(path, good)
        if same != good and not (lower(path, same).broken and not lower(path, good).broken):
            different, proven, _ = _found(path, good, same)
            count["rewrites"] += 1
            count["alarms"] += different
            count["proven_alarms"] += proven
    count["seconds"] = time.monotonic() - began
    return {"language": language, **count}


# ---- real commits ------------------------------------------------------------------------------------------------------


def commits(folder: Path, most: int) -> List[tuple]:
    """(id, first line) of the newest commits that change code and not only tests."""
    log = subprocess.run(["git", "log", "--no-merges", "--name-only", "--format=%x1e%H%x1f%s", "-400"], cwd=folder, capture_output=True, text=True, check=True).stdout
    found = []
    for block in log.split("\x1e")[1:]:
        head, *names = block.strip().split("\n")
        if any(gate._wanted(n) and not gate.is_test(n) for n in names if n) and len(names) < 60:
            found.append(tuple(head.split("\x1f", 1)))
    return found[:most]


def real(job: tuple) -> dict:
    """What the checks say about commits that the maintainers accepted, and whether taking a fix back is noticed."""
    folder, commit, subject = job
    out = {"repo": Path(folder).name, "commit": commit[:10], "subject": subject[:100], "blockers": [], "changed": 0, "fix": False, "noticed": False}
    try:
        change = gate.Change(Path(folder), f"{commit}^", commit)
        result = gate.look(change, 12)
    except (gate.NotHere, subprocess.SubprocessError):
        return out
    totals = result["totals"]
    out.update(changed=totals["changed"], inputs=totals["inputs"], proven_same=totals["proven_same"], unclear=totals["unclear"], different=totals["different"], blockers=[check.sentence(r) for r in result["functions"] if r["blocks"]] + [f"{c['file']}:{c['line']} {c['name']} {c['takes']}" for c in result["callers"]])
    if re.match(r"(?i)(fix|bug|correct|prevent|handle)\b|fix(\(|:)", subject) and totals["changed"]:
        old, new = change.texts()
        back = check.check(new, old, seconds=12, skip=gate.is_test)
        out.update(fix=True, noticed=any(r["kind"] in check.DIFFERENT for r in back["functions"] if r["status"] == "changed"))
    return out


def replay(folders: List[str], pool: ProcessPoolExecutor, each: int) -> dict:
    jobs = [(f, c, s) for f in folders for c, s in commits(Path(f), each)]
    done = [found for found in pool.map(real, jobs) if found["changed"]]
    fixes = [d for d in done if d["fix"]]
    return {
        "commits": len(done), "repos": sorted({d["repo"] for d in done}), "functions": sum(d["changed"] for d in done), "unclear": sum(d["unclear"] for d in done), "proven_same": sum(d["proven_same"] for d in done),
        "stopped": [d for d in done if d["blockers"]], "fixes": len(fixes), "fixes_noticed": sum(d["noticed"] for d in fixes), "fixes_missed": [f"{d['repo']} {d['commit']} {d['subject']}" for d in fixes if not d["noticed"]],
    }  # fmt: skip


# ---- against a model -------------------------------------------------------------------------------------------------------


async def against(count: int) -> dict:
    """The same model, once with the plain diff and once with what was computed. The bug is there in half of the cases."""
    from app.cli import App
    from app.insight import ask
    from app.llm.client import LLMClient

    app = App()
    connection = app.accounts.connection(app.user)
    if connection.kind == "demo":
        raise SystemExit("Connect a model first: sdlc login")
    picks = random.Random(1).sample([(lang, row) for lang in LANGUAGES for row in rows(lang)], count)
    score: Dict[str, dict] = {k: {"hits": 0, "bugs": 0, "alarms": 0, "clean": 0, "tokens": 0} for k in ("diff_only", "with_facts")}
    for number, (language, row) in enumerate(picks):
        path, good, bug = f"x.{LANGUAGES[language][0]}", row["declaration"] + row["canonical_solution"], number % 2 == 0
        new = row["declaration"] + row["buggy_solution"] if bug else rewrite(path, good)[0]
        facts = check.report(check.check({path: good}, {path: new}, seconds=6))
        for way in score:
            llm = LLMClient(connection, app.settings)
            text = f"<before>\n{good}\n</before>\n<after>\n{new}\n</after>" + (f"\n<computed>\n{facts}\n</computed>" if way == "with_facts" else "") + "\nThe change is meant to keep the behaviour exactly as it is. Report only bugs it brings in."
            try:
                found = await llm.ask("Reviewer", ask.REVIEW, text, ask.Review)
            finally:
                await llm.close()
            wrong = any(f.kind == "bug" for f in found.findings)
            score[way]["tokens"] += llm.tokens
            score[way]["bugs" if bug else "clean"] += 1
            score[way]["hits" if bug else "alarms"] += wrong
    await app.close()
    return {"model": connection.model, "cases": count, **score}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repos", nargs="*", default=[])
    p.add_argument("--each", type=int, default=25, help="commits per repository")
    p.add_argument("--model", type=int, default=0, metavar="N")
    p.add_argument("--skip-known", action="store_true", help="keep the numbers for known bugs from the last run")
    p.add_argument("--own", type=int, default=0, metavar="N", help="also plant N mistakes in this project's own code")
    a = p.parse_args()
    out = json.loads(OUT.read_text("utf-8")) if OUT.is_file() else {}
    with ProcessPoolExecutor(6) as pool:
        if not a.skip_known:
            for language in LANGUAGES:
                rows(language)
            parts = list(pool.map(known, [(lang, i) for lang in LANGUAGES for i in (0, 1)]))
            table = []
            for language, (_, name) in LANGUAGES.items():
                mine = [x for x in parts if x["language"] == language]
                table.append({"language": name, **{k: sum(x[k] for x in mine) for k in ("bugs", "caught", "proven", "wrong_proofs", "rewrites", "alarms", "proven_alarms")}, "missed": sorted(m for x in mine for m in x["missed"]), "seconds": round(sum(x["seconds"] for x in mine), 1)})
            out["known"] = table
        if a.own:
            out["own"] = plant.measure(pool, a.own)
        if a.repos:
            out["real"] = replay(a.repos, pool, a.each)
    if a.model:
        import asyncio

        out["model"] = asyncio.run(against(a.model))
    out["measured"] = time.strftime("%Y-%m-%d")
    out["inputs_per_function"] = behaviour.TRIES
    OUT.write_text(json.dumps(out, indent=1) + "\n", "utf-8")
    for row in out.get("known", []):
        print(f"{row['language']:<11} caught {row['caught']}/{row['bugs']}  false alarms {row['alarms']}/{row['rewrites']}  wrong proofs {row['wrong_proofs']}  {row['seconds']} s")
    if "own" in out:
        print("Planted in this project:", out["own"])
    if "real" in out:
        r = out["real"]
        print(f"{r['commits']} real commits, {r['functions']} functions: stopped {len(r['stopped'])}. Fixes taken back: noticed {r['fixes_noticed']} of {r['fixes']}")
    if "model" in out:
        print(json.dumps(out["model"]))


if __name__ == "__main__":
    sys.setrecursionlimit(15_000)
    main()
