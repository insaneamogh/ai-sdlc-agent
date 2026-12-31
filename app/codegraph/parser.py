"""Extracts symbols, references and imports from source files with tree-sitter.

The syntax trees are lossless: every node knows its exact byte range, so a symbol can be
read or replaced without touching anything around it.
"""

import importlib
import re
import threading
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Dict, Iterator, List, Optional, Tuple

import tree_sitter

VERSION = 2  # part of the cache key; raise it when the extraction changes

_GRAMMARS = {
    "python": ("tree_sitter_python", "language"),
    "javascript": ("tree_sitter_javascript", "language"),
    "typescript": ("tree_sitter_typescript", "language_typescript"),
    "tsx": ("tree_sitter_typescript", "language_tsx"),
    "go": ("tree_sitter_go", "language"),
    "java": ("tree_sitter_java", "language"),
    "rust": ("tree_sitter_rust", "language"),
    "c": ("tree_sitter_c", "language"),
    "cpp": ("tree_sitter_cpp", "language"),
    "csharp": ("tree_sitter_c_sharp", "language"),
    "ruby": ("tree_sitter_ruby", "language"),
    "php": ("tree_sitter_php", "language_php"),
    "kotlin": ("tree_sitter_kotlin", "language"),
    "swift": ("tree_sitter_swift", "language"),
    "scala": ("tree_sitter_scala", "language"),
    "bash": ("tree_sitter_bash", "language"),
    "lua": ("tree_sitter_lua", "language"),
}
# Pages with scripts inside: everything outside <script> is blanked, so lines stay the same.
_EMBEDDED = {"html": "javascript", "vue": "typescript", "svelte": "typescript"}
_SUFFIXES = {
    ".py": "python", ".pyi": "python", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
    ".cjs": "javascript", ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "tsx",
    ".go": "go", ".java": "java", ".rs": "rust", ".c": "c", ".h": "cpp", ".cc": "cpp", ".cpp": "cpp",
    ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp", ".ino": "cpp", ".pde": "cpp", ".cs": "csharp", ".rb": "ruby", ".php": "php",
    ".kt": "kotlin", ".kts": "kotlin", ".swift": "swift", ".scala": "scala", ".sh": "bash", ".bash": "bash", ".lua": "lua", ".r": "r",
    ".html": "html", ".htm": "html", ".vue": "vue", ".svelte": "svelte",
}  # fmt: skip

# Node types that define something, across all grammars.
_DEFINITIONS = {
    "function_definition": "function", "function_declaration": "function", "function_item": "function",
    "generator_function_declaration": "function", "method_definition": "method", "method_declaration": "method",
    "constructor_declaration": "method", "method": "method", "singleton_method": "method",
    "class_definition": "class", "class_declaration": "class", "abstract_class_declaration": "class",
    "class_specifier": "class", "class": "class", "module": "class", "record_declaration": "class",
    "struct_specifier": "class", "struct_item": "class", "struct_declaration": "class", "enum_item": "class",
    "enum_declaration": "class", "enum_specifier": "class", "interface_declaration": "interface",
    "trait_item": "interface", "trait_declaration": "interface", "type_spec": "type",
    "type_alias_declaration": "type", "type_item": "type", "object_declaration": "class", "object_definition": "class",
    "trait_definition": "interface", "protocol_declaration": "interface", "protocol_function_declaration": "method", "init_declaration": "method",
}  # fmt: skip
_WRAPPERS = {
    "decorated_definition",
    "export_statement",
    "lexical_declaration",
    "variable_declaration",
    "type_declaration",
}
_FUNCTION_VALUES = {"arrow_function", "function_expression", "function", "generator_function"}
_IMPORTS = {
    "import_statement", "import_from_statement", "import_spec", "import_declaration", "use_declaration",
    "using_directive", "namespace_use_declaration", "preproc_include", "import",
}  # fmt: skip
# Call node type -> (field with the called name, field with the receiver)
_CALLS: Dict[str, Tuple[str, Optional[str]]] = {
    "call": ("function", None), "call_expression": ("function", None), "invocation_expression": ("function", None),
    "function_call_expression": ("function", None), "method_invocation": ("name", "object"),
    "member_call_expression": ("name", "object"), "nullsafe_member_call_expression": ("name", "object"),
    "scoped_call_expression": ("name", "scope"), "object_creation_expression": ("type", None),
    "new_expression": ("constructor", None), "macro_invocation": ("macro", None), "function_call": ("name", None),
    "instance_expression": ("type", None), "command": ("name", None),
}  # fmt: skip
_HERITAGE = {
    "class_heritage", "superclass", "super_interfaces", "extends_interfaces", "base_list", "base_clause",
    "class_interface_clause", "base_class_clause", "delegation_specifiers", "inheritance_specifier", "extends_clause",
}  # fmt: skip
_NAMES = {
    "identifier",
    "type_identifier",
    "field_identifier",
    "property_identifier",
    "constant",
    "name",
    "shorthand_property_identifier",
    "simple_identifier",
}
_BODIES = {"function_body", "class_body", "template_body", "enum_class_body", "protocol_body"}


@dataclass
class Symbol:
    name: str
    kind: str
    parent: int  # index of the enclosing symbol in the same file, or -1
    start: int  # first and last line, counted from 1
    end: int
    start_byte: int
    end_byte: int
    signature: str


@dataclass
class Reference:
    source: int  # index of the enclosing symbol, or -1 for module level
    name: str
    receiver: str
    kind: str  # call, inherit or use
    line: int


@dataclass
class Import:
    module: str
    names: Dict[str, str]  # local name -> original name; "default" for a default export, "" for the module itself, "*" for all
    line: int = 0


@dataclass
class FileFacts:
    symbols: List[Symbol]
    references: List[Reference]
    imports: List[Import]
    has_errors: bool
    exports: Dict[str, str] = field(default_factory=dict)  # public name -> local name, where they differ
    types: Dict[str, str] = field(default_factory=dict)  # "<symbol index>:<variable>" -> class it was made from
    outside: Dict[str, str] = field(default_factory=dict)  # symbol index -> its class, when that is in another file


def language_of(path: str) -> Optional[str]:
    return _SUFFIXES.get(PurePosixPath(path).suffix.lower())


_local = threading.local()  # a parser holds state while it works, so every thread has its own


@lru_cache
def _grammar(language: str) -> tree_sitter.Language:
    module, function = _GRAMMARS[language]
    return tree_sitter.Language(getattr(importlib.import_module(module), function)())


def _parser(language: str) -> tree_sitter.Parser:
    parsers = _local.__dict__.setdefault("parsers", {})
    if language not in parsers:
        parsers[language] = tree_sitter.Parser(_grammar(language))
    return parsers[language]


def _scripts_only(source: bytes) -> bytes:
    kept = bytearray(re.sub(rb"[^\r\n]", b" ", source))
    for found in re.finditer(rb"<script\b([^>]*)>(.*?)</script>", source, re.DOTALL | re.IGNORECASE):
        if b"json" not in found[1]:
            kept[found.start(2) : found.end(2)] = found[2]
    return bytes(kept)


def syntax_tree(path: str, source: bytes):
    """The root of the syntax tree, or None when there is no grammar for this kind of file."""
    language = language_of(path)
    if language in _EMBEDDED:
        return _parser(_EMBEDDED[language]).parse(_scripts_only(source)).root_node
    return _parser(language).parse(source).root_node if language in _GRAMMARS else None


def _text(node) -> str:
    return node.text.decode("utf-8", "replace") if node else ""


def _tail(node) -> Tuple[str, str]:
    """(last name, what comes before it) of an expression such as `a.b.c`."""
    parts = re.findall(r"[A-Za-z_$][\w$]*", re.sub(r"\(.*?\)|<.*?>|\[.*?\]", "", _text(node), flags=re.DOTALL))
    return (parts[-1], parts[-2] if len(parts) > 1 else "") if parts else ("", "")


def _definition_name(node) -> Tuple[str, str]:
    """(name, class named outside the body), e.g. `void X::run()` or `func (x *X) run()`."""
    name = node.child_by_field_name("name")
    if name:
        receiver = node.child_by_field_name("receiver")
        owner = re.findall(r"[A-Za-z_]\w*", re.sub(r"\[.*?\]", "", _text(receiver)))
        if name.type.endswith("index_expression"):  # Lua: `function shop.total()`
            return _tail(name)
        return _text(name), owner[-1] if owner else ""
    if node.type == "init_declaration":
        return "init", ""
    declarator = node.child_by_field_name("declarator")
    while declarator and declarator.child_by_field_name("declarator"):
        declarator = declarator.child_by_field_name("declarator")
    return _tail(declarator) if declarator else ("", "")


def _signature(node, source: bytes) -> str:
    body = node.child_by_field_name("body")
    value = node.child_by_field_name("value")
    if not body and value:
        body = value.child_by_field_name("body")
    body = body or next((c for c in node.children if c.type in _BODIES), None)
    text = source[node.start_byte : body.start_byte if body else node.end_byte].decode("utf-8", "replace")
    return " ".join(text.split()).rstrip("{:= >")[:240]


def _exported(node) -> Dict[str, str]:
    """What `export default X` and `export { a as b }` call things."""
    listed = next((c for c in node.children if c.type == "export_clause"), None)
    if listed:
        pairs = [re.findall(r"[\w$]+", item) for item in _text(listed).strip("{} \n").split(",")]
        return {words[-1]: words[0] for words in pairs if words}
    if not any(c.type == "default" for c in node.children):
        return {}
    value = node.child_by_field_name("value") or node.child_by_field_name("declaration")
    if value is None:
        return {}
    name = value.child_by_field_name("name")
    inner = re.findall(r"[\w$]+", _text(value)) if value.type in ("identifier", "call_expression") else []
    return {"default": _text(name) if name else inner[-1] if inner else ""}


def _rust_paths(text: str) -> Iterator[Tuple[List[str], str]]:
    """(path, local name) of everything in `a::{b, c::{D, E as F}}`."""
    head, brace, rest = text.strip().partition("{")
    if not brace:
        path, _, alias = head.partition(" as ")
        parts = [p.strip() for p in path.split("::") if p.strip()]
        if parts:
            yield parts, alias.strip() or parts[-1]
        return
    prefix = [p.strip() for p in head.split("::") if p.strip()]
    depth, item = 0, ""
    for char in rest[: rest.rfind("}")] + ",":
        if char == "," and not depth:
            for parts, alias in _rust_paths(item) if item.strip() else ():
                yield (prefix, prefix[-1] if prefix else "") if parts == ["self"] else (prefix + parts, alias)
            item = ""
        else:
            depth += (char == "{") - (char == "}")
            item += char


def _script_import(node, text: str) -> Optional[Import]:
    """`import a, {b as c} from "m"`, `import * as d from "m"` and `export {default as E} from "m"`."""
    source = node.child_by_field_name("source")
    if not source:
        return None
    names: Dict[str, str] = {}
    clause = text[: source.start_byte - node.start_byte]
    listed = re.search(r"\{(.*)\}", clause, re.DOTALL)
    for item in listed[1].split(",") if listed else ():
        words = re.findall(r"[\w$]+", re.sub(r"^\s*type\s+", "", item))
        if words:
            names[words[-1]] = words[0]
    rest = re.sub(r"\{.*\}", "", clause, flags=re.DOTALL)
    whole = re.search(r"\*(?:\s*as\s+([\w$]+))?", rest)
    if whole:
        names[whole[1] or "*"] = "" if whole[1] else "*"
    default = re.match(r"\s*import\s+(?:type\s+)?([\w$]+)", rest)
    if default and default[1] != "from":
        names[default[1]] = "default"
    return Import(_text(source).strip("'\"`"), names, node.start_point[0] + 1)


def _imports(node, language: str) -> List[Import]:
    text, line = node.text.decode("utf-8", "replace"), node.start_point[0] + 1
    names: Dict[str, str] = {}
    if node.type == "import_from_statement":
        module = _text(node.child_by_field_name("module_name"))
        for item in node.children_by_field_name("name"):
            original = _text(item.child_by_field_name("name")) if item.type == "aliased_import" else _text(item)
            names[_text(item.child_by_field_name("alias")) or original] = original
        if any(c.type == "wildcard_import" for c in node.children):
            names["*"] = "*"
        return [Import(module, names, line)]
    if language == "python":  # `import a.b, c as d`
        found = []
        for item in node.children_by_field_name("name"):
            module, alias = _text(item.child_by_field_name("name")) if item.type == "aliased_import" else _text(item), item.child_by_field_name("alias")
            found.append(Import(module, {_text(alias) if alias else module.split(".")[0] if "." not in module else module.split(".")[-1]: ""}, line))
        return found
    if language in ("javascript", "typescript", "tsx", "html", "vue", "svelte"):
        found = _script_import(node, text)
        return [found] if found else []
    if language == "rust":
        body = re.sub(r"^\s*(pub(\([^)]*\))?\s+)?use\s+|;\s*$", "", text)
        return [Import(".".join(path[:-1]), {alias: path[-1]}, line) for path, alias in _rust_paths(body)]
    quoted = re.search(r"""["'<]([^"'>]+)["'>]""", text)
    if quoted:  # Go and C
        alias = re.match(r"\s*([A-Za-z_]\w*)\s", text[: quoted.start()]) if language == "go" else None
        return [Import(quoted[1], {alias[1]: ""} if alias and alias[1] != "import" else {}, line)]
    body = re.sub(r"^\s*(import|use|using|pub|static)\b", "", text).strip(" ;")
    path = re.split(r"\s+as\s+|[{,]", body)[0].strip()
    for original, alias in re.findall(r"([A-Za-z_]\w*)\s*(?:as\s+([A-Za-z_]\w*)\s*)?(?=[,}]|$)", body):
        names[alias or original] = original
    return [Import(re.sub(r"::|\\", ".", path).strip("."), names, line)]


def _loaded(node, language: str) -> Optional[Import]:
    """Imports that look like calls: `require("x")`, `import("x")`, `require_relative "x"`, `source ./x.sh`."""
    called = node.child_by_field_name("method" if language == "ruby" else "name") or node.child_by_field_name("function")
    name, line = _text(called), node.start_point[0] + 1
    if language == "bash":
        argument = node.child_by_field_name("argument")
        return Import(_text(argument).strip("'\""), {}, line) if name in ("source", ".") and argument else None
    if name not in ("require", "import", "require_relative"):
        return None
    module = re.search(r"""["'`]([^"'`$]+)["'`]""", _text(node))
    if not module:
        return None
    names: Dict[str, str] = {}
    holder = node.parent
    while holder and holder.type in ("await_expression", "member_expression", "expression_list", "assignment_statement"):
        holder = holder.parent
    if holder and holder.type == "variable_declarator":
        target = _text(holder.child_by_field_name("name"))
        if target.startswith("{"):
            for item in target.strip("{} \n").split(","):
                words = re.findall(r"[\w$]+", item)
                if words:
                    names[words[-1]] = words[0]
        else:
            names[target] = ""
    elif holder and holder.type == "variable_declaration" and language == "lua":
        words = re.findall(r"\w+", re.sub(r"^\s*local\b", "", _text(holder)))
        names[words[0]] = ""
    path = module[1] if name != "require_relative" or module[1].startswith(".") else f"./{module[1]}"
    return Import(path, names, line)


def _made_from(node) -> Optional[Tuple[str, str]]:
    """(variable, class) of `x = Shop()`, `const x = new Shop()` and `self.x = Shop()`."""
    left = node.child_by_field_name("left") or node.child_by_field_name("name")
    right = node.child_by_field_name("right") or node.child_by_field_name("value")
    if not left or not right or right.type not in ("call", "new_expression", "object_creation_expression", "call_expression"):
        return None
    made = right.child_by_field_name("function") or right.child_by_field_name("constructor") or right.child_by_field_name("type")
    variable, name = _text(left), _tail(made)[0] if made else ""
    return (re.sub(r"^this\.", "self.", variable), name) if name[:1].isupper() and re.fullmatch(r"[\w$.]+", variable) else None


def _parse_r(text: str) -> FileFacts:
    """R has no packaged grammar, but functions, calls and library() are easy to recognise."""
    code = re.sub(r"""#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'""", lambda m: re.sub(r"[^\n]", " ", m[0]), text)
    lines = lambda offset: code.count("\n", 0, offset) + 1  # noqa: E731
    symbols, spans = [], []
    for found in re.finditer(r"([A-Za-z.][\w.]*)\s*(?:<<?-|=)\s*function\s*\(", code):
        depth, end, braces = 0, len(code), False
        for i in range(found.end() - 1, len(code)):
            char = code[i]
            depth += (char in "({") - (char in ")}")
            braces = braces or char == "{"
            if char == "\n" and not depth or char == "}" and not depth:
                end = i + 1
                break
        head = code[found.start() : end].split("{")[0]
        parent = next((n for n in range(len(spans) - 1, -1, -1) if spans[n][1] >= end), -1)
        spans.append((found.start(), end))
        before, inside = len(code[: found.start()].encode()), len(code[:end].encode())
        symbols.append(Symbol(found[1], "function", parent, lines(found.start()), lines(end - 1), before, inside, " ".join(head.split())[:240]))

    def owner(offset: int) -> int:
        return next((n for n in range(len(spans) - 1, -1, -1) if spans[n][0] < offset < spans[n][1]), -1)

    calls = [
        Reference(owner(m.start()), m[2], m[1] or "", "call", lines(m.start()))
        for m in re.finditer(r"(?:([A-Za-z.][\w.]*)::)?([A-Za-z.][\w.]*)\s*\(", code)
        if m[2] not in ("function", "if", "for", "while", "c", "library", "require")
    ]
    imports = [Import(m[1], {}, lines(m.start())) for m in re.finditer(r"\b(?:library|require|requireNamespace)\s*\(\s*[\"']?([\w.]+)", text)]
    imports += [Import(m[1], {"*": "*"}, lines(m.start())) for m in re.finditer(r"\bsource\s*\(\s*[\"']([^\"']+)", text)]
    return FileFacts(symbols, calls, imports, False)


def parse(path: str, source: bytes) -> Optional[FileFacts]:
    """The facts of one file, or None when its language is not supported."""
    language = language_of(path)
    if not language:
        return None
    if language == "r":
        return _parse_r(source.decode("utf-8", "replace"))
    root = syntax_tree(path, source)
    exports: Dict[str, str] = {}
    types: Dict[str, str] = {}
    symbols: List[Symbol] = []
    references: List[Reference] = []
    imports: List[Import] = []
    owners: List[Tuple[int, str]] = []  # methods defined outside their class

    # An explicit stack: generated code can nest deeper than Python's recursion limit.
    stack = [(root, -1, "")]
    while stack:
        node, parent, owner = stack.pop()
        kind = node.type
        inside = parent
        if kind in _IMPORTS and node.is_named:
            if kind != "import_declaration" or language != "go":  # Go lists its specs inside
                imports += _imports(node, language)
                continue
        if kind == "export_statement":
            again = _script_import(node, _text(node))
            if again:  # a file that passes on what others define
                imports.append(again)
                continue
            exports.update(_exported(node))
        if kind == "mod_item" and not node.child_by_field_name("body"):  # Rust: the module is in its own file
            name = _text(node.child_by_field_name("name"))
            imports.append(Import(f"self.{name}", {name: ""}, node.start_point[0] + 1))
            continue
        if kind in ("assignment", "variable_declarator", "assignment_expression"):
            made = _made_from(node)
            if made:
                types[f"{parent}:{made[0]}"] = made[1]
        if kind == "impl_item":
            owner = _tail(node.child_by_field_name("type"))[0]
        definition = _DEFINITIONS.get(kind) if node.is_named else None
        if kind == "module" and language != "ruby":
            definition = None
        if kind in ("class_specifier", "struct_specifier", "enum_specifier") and not node.child_by_field_name("body"):
            definition = None  # only a mention of the type
        value = (
            node.child_by_field_name("value")
            if kind in ("variable_declarator", "public_field_definition", "field_definition", "pair")
            else None
        )
        if value and value.type in _FUNCTION_VALUES:
            definition = "function"
        if definition:
            name, outside = _definition_name(node)
            if not name and value:
                name = _text(node.child_by_field_name("property") or node.child_by_field_name("key")).strip("'\"")
            if name:
                outer = node
                while (
                    outer.parent
                    and outer.parent.type in _WRAPPERS
                    and (outer.parent.named_child_count <= 3 or outer.parent.type == "decorated_definition")
                ):
                    outer = outer.parent
                outside = outside or owner
                if definition == "function" and (
                    outside or (parent >= 0 and symbols[parent].kind in ("class", "interface"))
                ):
                    definition = "method"
                inside = len(symbols)
                symbols.append(
                    Symbol(
                        name,
                        definition,
                        parent,
                        outer.start_point[0] + 1,
                        outer.end_point[0] + 1,
                        outer.start_byte,
                        outer.end_byte,
                        _signature(node, source),
                    )  # fmt: skip
                )
                if outside:
                    owners.append((inside, outside))
                bases = node.child_by_field_name("superclasses")
                for base in [bases] if bases else [c for c in node.children if c.type in _HERITAGE]:
                    for name in set(re.findall(r"[A-Za-z_]\w*", _text(base))) - {
                        "extends",
                        "implements",
                        "public",
                        "private",
                        "protected",
                        "with",
                    }:
                        references.append(Reference(inside, name, "", "inherit", node.start_point[0] + 1))
        elif kind in _CALLS:
            loaded = _loaded(node, language) if kind in ("call", "call_expression", "function_call", "command") else None
            if loaded:
                imports.append(loaded)
                continue
            field, receiver_field = _CALLS[kind]
            if language == "ruby":
                field, receiver_field = "method", "receiver"
            called = node.child_by_field_name(field) or node.child_by_field_name("type")
            if not called and node.named_child_count:
                called = node.named_children[0]
            name, receiver = _tail(called) if called else ("", "")
            if receiver_field:
                receiver = (
                    _tail(node.child_by_field_name(receiver_field))[0]
                    if node.child_by_field_name(receiver_field)
                    else ""
                )
            if name:
                references.append(Reference(parent, name, receiver, "call", node.start_point[0] + 1))
        elif kind in _NAMES and not node.child_count:
            references.append(Reference(parent, _text(node), "", "use", node.start_point[0] + 1))
        stack.extend((child, inside, owner) for child in reversed(node.children))

    # Attach methods written outside their class to it when it is in the same file.
    classes = {s.name: i for i, s in enumerate(symbols) if s.kind in ("class", "interface", "type")}
    outside = {}
    for index, name in owners:
        if name in classes:
            symbols[index].parent = classes[name]
        else:
            outside[str(index)] = name
    # One "use" per name and symbol is enough, and none where a call says more.
    seen, kept = {(r.source, r.name) for r in references if r.kind != "use"}, []
    for reference in references:
        key = (reference.source, reference.name)
        if reference.kind == "use":
            if key in seen:
                continue
            seen.add(key)
        kept.append(reference)
    return FileFacts(symbols, kept, imports, root.has_error, exports, types, outside)
