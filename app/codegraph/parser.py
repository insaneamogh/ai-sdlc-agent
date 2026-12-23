"""Extracts symbols, references and imports from source files with tree-sitter.

The syntax trees are lossless: every node knows its exact byte range, so a symbol can be
read or replaced without touching anything around it.
"""

import importlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Dict, List, Optional, Tuple

import tree_sitter

VERSION = 1  # part of the cache key; raise it when the extraction changes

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
}
_SUFFIXES = {
    ".py": "python", ".pyi": "python", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
    ".cjs": "javascript", ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "tsx",
    ".go": "go", ".java": "java", ".rs": "rust", ".c": "c", ".h": "cpp", ".cc": "cpp", ".cpp": "cpp",
    ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp", ".cs": "csharp", ".rb": "ruby", ".php": "php",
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
    "type_alias_declaration": "type", "type_item": "type",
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
    "using_directive", "namespace_use_declaration", "preproc_include",
}  # fmt: skip
# Call node type -> (field with the called name, field with the receiver)
_CALLS: Dict[str, Tuple[str, Optional[str]]] = {
    "call": ("function", None), "call_expression": ("function", None), "invocation_expression": ("function", None),
    "function_call_expression": ("function", None), "method_invocation": ("name", "object"),
    "member_call_expression": ("name", "object"), "nullsafe_member_call_expression": ("name", "object"),
    "scoped_call_expression": ("name", "scope"), "object_creation_expression": ("type", None),
    "new_expression": ("constructor", None), "macro_invocation": ("macro", None),
}  # fmt: skip
_HERITAGE = {
    "class_heritage", "superclass", "super_interfaces", "extends_interfaces", "base_list", "base_clause",
    "class_interface_clause", "base_class_clause",
}  # fmt: skip
_NAMES = {
    "identifier",
    "type_identifier",
    "field_identifier",
    "property_identifier",
    "constant",
    "name",
    "shorthand_property_identifier",
}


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
    names: Dict[str, str]  # local name -> original name


@dataclass
class FileFacts:
    symbols: List[Symbol]
    references: List[Reference]
    imports: List[Import]
    has_errors: bool


def language_of(path: str) -> Optional[str]:
    return _SUFFIXES.get(PurePosixPath(path).suffix.lower())


@lru_cache
def _parser(language: str) -> tree_sitter.Parser:
    module, function = _GRAMMARS[language]
    return tree_sitter.Parser(tree_sitter.Language(getattr(importlib.import_module(module), function)()))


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
        return _text(name), owner[-1] if owner else ""
    declarator = node.child_by_field_name("declarator")
    while declarator and declarator.child_by_field_name("declarator"):
        declarator = declarator.child_by_field_name("declarator")
    return _tail(declarator) if declarator else ("", "")


def _signature(node, source: bytes) -> str:
    body = node.child_by_field_name("body")
    value = node.child_by_field_name("value")
    if not body and value:
        body = value.child_by_field_name("body")
    text = source[node.start_byte : body.start_byte if body else node.end_byte].decode("utf-8", "replace")
    return " ".join(text.split()).rstrip("{:= >")[:240]


def _import(node) -> Import:
    text = _text(node)
    names: Dict[str, str] = {}
    if node.type == "import_from_statement":
        module = _text(node.child_by_field_name("module_name"))
        for item in node.children_by_field_name("name"):
            original = _text(item.child_by_field_name("name")) if item.type == "aliased_import" else _text(item)
            names[_text(item.child_by_field_name("alias")) or original] = original
        return Import(module, names)
    quoted = re.search(r"""["'<]([^"'>]+)["'>]""", text)
    if quoted:  # JavaScript, TypeScript, Go, C
        for original, alias in re.findall(r"([A-Za-z_$][\w$]*)(?:\s+as\s+([A-Za-z_$][\w$]*))?", text[: quoted.start()]):
            if original not in ("import", "from", "type", "include"):
                names[alias or original] = original
        return Import(quoted[1], names)
    body = re.sub(r"^\s*(import|use|using|pub|static)\b", "", text).strip(" ;")
    path = re.split(r"\s+as\s+|[{,]", body)[0].strip()
    for original, alias in re.findall(r"([A-Za-z_]\w*)\s*(?:as\s+([A-Za-z_]\w*)\s*)?(?=[,}]|$)", body):
        names[alias or original] = original
    return Import(re.sub(r"::|\\", ".", path).strip("."), names)


def parse(path: str, source: bytes) -> Optional[FileFacts]:
    """The facts of one file, or None when its language is not supported."""
    language = language_of(path)
    if not language:
        return None
    root = _parser(language).parse(source).root_node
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
        if kind in _IMPORTS:
            if kind != "import_declaration" or language != "go":  # Go lists its specs inside
                imports.append(_import(node))
                continue
        if kind == "impl_item":
            owner = _tail(node.child_by_field_name("type"))[0]
        definition = _DEFINITIONS.get(kind) if node.is_named else None
        if kind == "module" and language != "ruby":
            definition = None
        if kind in ("class_specifier", "struct_specifier", "enum_specifier") and not node.child_by_field_name("body"):
            definition = None  # only a mention of the type
        value = (
            node.child_by_field_name("value")
            if kind in ("variable_declarator", "public_field_definition", "field_definition")
            else None
        )
        if value and value.type in _FUNCTION_VALUES:
            definition = "function"
        if definition:
            name, outside = _definition_name(node)
            if not name and value:
                name = _text(node.child_by_field_name("property"))
            if name:
                outer = node
                while outer.parent and outer.parent.type in _WRAPPERS and outer.parent.named_child_count <= 3:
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
                    }:
                        references.append(Reference(inside, name, "", "inherit", node.start_point[0] + 1))
        elif kind in _CALLS:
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
    for index, name in owners:
        symbols[index].parent = classes.get(name, symbols[index].parent)
    # One "use" per name and symbol is enough, and none where a call says more.
    seen, kept = {(r.source, r.name) for r in references if r.kind != "use"}, []
    for reference in references:
        key = (reference.source, reference.name)
        if reference.kind == "use":
            if key in seen:
                continue
            seen.add(key)
        kept.append(reference)
    return FileFacts(symbols, kept, imports, root.has_error)
