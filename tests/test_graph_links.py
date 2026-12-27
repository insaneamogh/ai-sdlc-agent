"""Who calls whom, across the ways languages have of naming code in another file."""

import pytest

from app.codegraph.graph import CodeGraph
from app.services.repo_context import RepoSnapshot


def build(root, files):
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    return CodeGraph(RepoSnapshot(root))


def callers(graph, name, path):
    """{file of the caller} for the symbol `name` in `path`."""
    (node,) = graph.find(name, path)
    return {graph.files[e.target] for e in graph.into[node] if e.kind != "inherit"}


# name of the case -> (files, the symbol meant, its file). `use.*` must be its one and only caller, although `other.*` has the same name.
LINKS = {
    "python re-export": ({
        "pkg/__init__.py": "from .real import load\n", "pkg/real.py": "def load(): pass\n", "other.py": "def load(): pass\n",
        "use.py": "from pkg import load\ndef go():\n    load()\n"}, "load", "pkg/real.py"),
    "python class of a local variable": ({
        "a.py": "class Svc:\n    def save(self): pass\n", "other.py": "class Log:\n    def save(self): pass\n",
        "use.py": "from a import Svc\ndef go():\n    s = Svc()\n    s.save()\n"}, "Svc.save", "a.py"),
    "python class of an attribute": ({
        "a.py": "class Svc:\n    def save(self): pass\n", "other.py": "class Log:\n    def save(self): pass\n",
        "use.py": "from a import Svc\nclass App:\n    def __init__(self):\n        self.s = Svc()\n    def go(self):\n        self.s.save()\n"}, "Svc.save", "a.py"),
    "python annotation": ({
        "a.py": "class Svc:\n    def save(self): pass\n", "other.py": "class Log:\n    def save(self): pass\n",
        "use.py": "from a import Svc\ndef go(s: Svc):\n    s.save()\n"}, "Svc.save", "a.py"),
    "python what a function returns": ({
        "a.py": "class Svc:\n    def save(self): pass\ndef make() -> Svc:\n    return Svc()\n", "other.py": "class Log:\n    def save(self): pass\n",
        "use.py": "from a import make\ndef go():\n    make().save()\n"}, "Svc.save", "a.py"),
    "python inherited method": ({
        "a.py": "class Base:\n    def keep(self): pass\nclass Svc(Base): pass\n", "other.py": "class Log:\n    def keep(self): pass\n",
        "use.py": "from a import Svc\ndef go():\n    Svc().keep()\n"}, "Base.keep", "a.py"),
    "js default import under another name": ({
        "Button.jsx": "export default function Button() {}\n", "other.jsx": "export function Button() {}\n",
        "use.jsx": "import Btn from './Button';\nexport const App = () => <Btn />;\n"}, "Button", "Button.jsx"),
    "js barrel file": ({
        "ui/Button.jsx": "function Button() {}\nexport default Button;\n", "ui/index.js": "export { default as Button } from './Button';\n",
        "other.jsx": "export function Button() {}\n", "use.jsx": "import { Button } from './ui';\nexport const App = () => <Button />;\n"}, "Button", "ui/Button.jsx"),
    "js require": ({
        "a.js": "function load() {}\nmodule.exports = { load };\n", "other.js": "function load() {}\n",
        "use.js": "const { load: get } = require('./a');\nfunction go() { get(); }\n"}, "load", "a.js"),
    "js object of functions": ({
        "api.js": "export default {\n  start: (x) => x,\n};\n", "other.js": "export function start() {}\n",
        "use.js": "import api from './api';\nfunction go() { api.start(1); }\n"}, "start", "api.js"),
    "ts path alias": ({
        "tsconfig.json": '{ // comment\n "compilerOptions": {"baseUrl": ".", "paths": {"#lib/*": ["src/lib/*"],}}}', "src/lib/util.ts": "export function load() {}\n",
        "other.ts": "export function load() {}\n", "use.ts": "import { load } from '#lib/util';\nexport const go = () => load();\n"}, "load", "src/lib/util.ts"),
    "ts @ means src": ({
        "web/src/lib/util.ts": "export function load() {}\n", "other.ts": "export function load() {}\n",
        "web/src/use.ts": "import { load } from '@/lib/util';\nexport const go = () => load();\n"}, "load", "web/src/lib/util.ts"),
    "vue script": ({
        "a.ts": "export function load() {}\n", "other.ts": "export function load() {}\n",
        "use.vue": "<template><p/></template>\n<script setup lang=\"ts\">\nimport { load } from './a'\nfunction go() { load() }\n</script>\n"}, "load", "a.ts"),
    "rust use": ({
        "Cargo.toml": '[package]\nname = "shop"\n', "src/lib.rs": "mod store;\nmod other;\nmod r#use;\n", "src/store.rs": "pub fn load() {}\n",
        "src/other.rs": "pub fn load() {}\n", "src/use.rs": "use crate::store::{load, Thing};\nfn go() { load(); }\n"}, "load", "src/store.rs"),
    "rust module path": ({
        "src/main.rs": "mod store;\nmod other;\nfn main() { store::load(); }\n", "src/store.rs": "pub fn load() {}\n", "src/other.rs": "pub fn load() {}\n"},
        "load", "src/store.rs"),
    "c++ method in its own file": ({
        "cart.h": "class Cart { public: int total(); };\n", "cart.cpp": '#include "cart.h"\nint Cart::total() { return 1; }\n',
        "other.cpp": "class Bill { public: int total() { return 2; } };\n",
        "use.cpp": '#include "cart.h"\nint go(Cart& c) { return c.total(); }\n'}, "Cart.total", "cart.cpp"),
    "go package": ({
        "go.mod": "module example.com/shop\n", "store/store.go": "package store\nfunc Load() {}\n", "other/other.go": "package other\nfunc Load() {}\n",
        "use.go": 'package main\nimport "example.com/shop/store"\nfunc main() { store.Load() }\n'}, "Load", "store/store.go"),
    "java": ({
        "src/main/java/com/x/Svc.java": "package com.x;\npublic class Svc { public void save() {} }\n", "Log.java": "class Log { void save() {} }\n",
        "src/main/java/com/y/Use.java": "package com.y;\nimport com.x.Svc;\nclass Use { void go(Svc s) { s.save(); } }\n"}, "Svc.save", "src/main/java/com/x/Svc.java"),
    "kotlin": ({
        "a/Svc.kt": "package a\nclass Svc { fun save() {} }\n", "Log.kt": "class Log { fun save() {} }\n",
        "use.kt": "import a.Svc\nfun go(s: Svc) { s.save() }\n"}, "Svc.save", "a/Svc.kt"),
    "swift": ({
        "Svc.swift": "class Svc { func keep() {} }\n", "Log.swift": "class Log { func keep() {} }\n", "Use.swift": "func go(s: Svc) { s.keep() }\n"}, "Svc.keep", "Svc.swift"),
    "scala": ({
        "a/Svc.scala": "package a\nclass Svc { def keep(): Int = 1 }\n", "Log.scala": "class Log { def keep(): Int = 2 }\n",
        "use.scala": "import a.Svc\nobject Use { def go(s: Svc): Int = s.keep() }\n"}, "Svc.keep", "a/Svc.scala"),
    "shell": ({
        "lib/log.sh": "say() { echo \"$1\"; }\n", "other.sh": "say() { :; }\n", "use.sh": '. "$(dirname "$0")/lib/log.sh"\ngo() { say hi; }\n'}, "say", "lib/log.sh"),
    "lua": ({
        "shop/cart.lua": "local M = {}\nfunction M.total() end\nreturn M\n", "other.lua": "local N = {}\nfunction N.total() end\n",
        "use.lua": 'local cart = require("shop.cart")\nlocal function go() cart.total() end\n'}, "total", "shop/cart.lua"),
    "r": ({
        "R/load.R": "# load <- function() in a comment\nload_all <- function(path = \"}\") {\n  if (TRUE) { path }\n}\n", "other.R": "load_all <- function(x) x\n",
        "use.R": 'library(dplyr)\nsource("R/load.R")\ngo <- function() {\n  load_all("x")\n}\n'}, "load_all", "R/load.R"),
}  # fmt: skip


@pytest.mark.parametrize("case", LINKS)
def test_a_call_finds_the_one_it_means(tmp_path, case):
    files, name, path = LINKS[case]
    graph = build(tmp_path, files)
    found = callers(graph, name, path) - {p for p in files if p.endswith(("lib.rs", "index.js", "__init__.py", ".h"))} - {path}
    assert [p.rsplit("/", 1)[-1].split(".")[0].lower() for p in found] in (["use"], ["main"]), graph.imports


def test_outside_packages_are_not_mistaken_for_files_here(tmp_path):
    graph = build(tmp_path, {
        "app/logging.py": "def getLogger(name): pass\n", "app/tools.py": "class Toolbox:\n    def research(self): pass\n    def search(self): pass\n",
        "app/main.py": "import logging\nimport re\nlogging.getLogger('x')\nre.search('a', 'b')\nre.research('a')\n",
        "react.js": "export function useState() {}\n", "App.jsx": "import { useState } from 'react';\nuseState();\n",
        "utils.js": "export const a = () => 1;\n", "deep/utils.js": "export const a = () => 2;\n", "b.js": "import { a } from './utils';\na();\n",
    })  # fmt: skip
    assert not callers(graph, "getLogger", "app/logging.py") and not callers(graph, "useState", "react.js")
    assert not callers(graph, "search", "app/tools.py") and not callers(graph, "research", "app/tools.py")
    assert callers(graph, "a", "utils.js") == {"b.js"} and not callers(graph, "a", "deep/utils.js")


def test_calls_that_stay_open_are_kept_for_impact(tmp_path):
    graph = build(tmp_path, {
        "a.py": "class A:\n    def save(self): pass\nclass B:\n    def save(self): pass\n", "use.py": "def go(thing):\n    thing.save()\n",
    })  # fmt: skip
    ((node, line),) = graph.unresolved["save"]
    assert (graph.files[node], line) == ("use.py", 2)
