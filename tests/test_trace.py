"""Following one function step by step, over several files and in both versions of a change."""

import pytest

from app.proof import trace

FILES = {
    "shop/rates.py": 'RATES = {"INR": 83.0, "USD": 1.0}\n\n\ndef rate_of(currency: str) -> float:\n    if currency not in RATES:\n        raise ValueError("unknown currency")\n    return RATES[currency]\n',
    "shop/cart.py": (
        "import logging\n\nfrom shop.rates import rate_of\n\n\ndef total(items: list[float], currency: str, user) -> dict:\n    lines = []\n    amount = 0.0\n    for price in items:\n        amount += price\n        lines.append(price)\n"
        '    try:\n        rate = rate_of(currency)\n    except ValueError:\n        logging.warning("no rate")\n        rate = 1.0\n    if user.member:\n        amount = amount * 0.8\n    return {"lines": lines, "total": amount * rate}\n\n\n'
        "def outer(n: int):\n    def inner(m: int) -> int:\n        return m + 1\n    return inner(n)\n"
    ),
}


def code(files):
    return trace.Code(files.get, lambda p: [trace.Import("shop.rates", 3, ["rate_of"], ["shop/rates.py"]), trace.Import("logging", 1, ["logging"], [])] if p == "shop/cart.py" else [])


def test_values_calls_and_result():
    t = trace.trace(code(FILES), "shop/cart.py", "total", '[10, 20], "INR", {"member": true}')
    assert (t["ends"], t["text"], t["files"]) == ("gives", '{"lines": [10, 20], "total": 1992.0}', ["shop/cart.py", "shop/rates.py"])
    assert [s["text"] for s in t["steps"] if s["kind"] == "call"][1] == 'rate_of(currency="INR")'
    assert next(s["took"] for s in t["steps"] if s["kind"] == "if" and s["file"] == "shop/rates.py") is False
    assert [s["values"]["amount"] for s in t["steps"] if s["line"] == 10] == ["10.0", "30.0"]
    fates = {m["name"]: m["fate"] for m in t["memory"]}
    assert fates["lines"] == "returned" and fates["items"] == "given" and fates["amount"] == "simple"


def test_an_error_is_followed_to_where_it_is_caught():
    t = trace.trace(code(FILES), "shop/cart.py", "total", '[1], "XXX", {"member": false}')
    assert [(s["kind"], s["file"], s["error"]) for s in t["steps"] if s["kind"] in ("raises", "caught")] == [("raises", "shop/rates.py", "ValueError"), ("caught", "shop/cart.py", "ValueError")]
    assert next(s["text"] for s in t["steps"] if s["kind"] == "asks") == 'logging.warning("no rate")' and "catches ValueError" in trace.told(t)


def test_fitting_inputs_are_found_and_both_ways_are_shown():
    cases = trace.trace(code(FILES), "shop/rates.py", "rate_of")["cases"]
    assert {c["ends"] for c in cases} == {"gives", "raises"}


def test_the_step_where_two_versions_part():
    old = {**FILES, "shop/cart.py": FILES["shop/cart.py"].replace("* 0.8", "* 0.9")}
    t = trace.trace(code(FILES), "shop/cart.py", "total", '[10, 20], "INR", {"member": true}', 0, code(old))
    assert t["steps"][t["parts"]]["line"] == 18 and "2241" in t["before"]["text"]


def test_a_function_inside_another_and_what_cannot_be_followed():
    assert trace.trace(code(FILES), "shop/cart.py", "outer.inner", "4")["text"] == "5"
    for name, typed in (("nothing", ""), ("total", "not json"), ("rate_of", "")):
        with pytest.raises(trace.NoTrace):
            trace.trace(code(FILES), "shop/cart.py" if name != "rate_of" else "no/such.py", name, typed)


def test_a_long_run_is_cut_and_not_endless():
    t = trace.trace(trace.Code({"a.py": "def f(n: int) -> int:\n    t = 0\n    while True:\n        t += n\n"}.get, lambda p: []), "a.py", "f", "1")
    assert t["ends"] == "cut" and len(t["steps"]) <= trace.MOST_STEPS


@pytest.mark.parametrize("path, text, args, gives", [
    ("a.js", "export function f(xs) {\n  const out = [];\n  for (const x of xs) { if (x > 1) out.push(x * 2); }\n  return out;\n}\n", "[1, 2, 3]", "[4, 6]"),
    ("a.go", "package a\n\nfunc f(n int) int {\n\tt := 0\n\tfor i := 0; i < n; i++ {\n\t\tt += i\n\t}\n\treturn t\n}\n", "4", "6"),
    ("A.java", "class A {\n  static int f(int a, int b) {\n    int c = a * b;\n    return c + 1;\n  }\n}\n", "3, 4", "13"),
])  # fmt: skip
def test_other_languages(path, text, args, gives):
    t = trace.trace(trace.Code({path: text}.get, lambda p: []), path, "f", args)
    assert t["text"] == gives and t["cleans"]


def test_through_the_app(client):
    import time

    i = client.post("/api/v1/insights", json={"source": {"type": "example"}}).json()["id"]
    for _ in range(100):
        if client.get(f"/api/v1/insights/{i}").json()["status"] != "working":
            break
        time.sleep(0.2)
    ask = lambda **body: client.post(f"/api/v1/insights/{i}/trace", json=body)  # noqa: E731
    t = ask(target="server/store.py::Store.all_notes").json()
    assert "before" in t, t
    assert t["before"] and t["parts"] is not None and t["code"]["server/store.py"]["text"] and t["callers"]
    t = ask(target="server/notebook.py::Notebook.pin").json()
    assert t["files"] == ["server/notebook.py", "server/store.py"]  # self.store is an object of this project
    assert t["ways"][0]["title"] == "Pin" and t["layers"]["server/notebook.py"]
    assert ask(target="server/store.py::nothing").status_code == 400
