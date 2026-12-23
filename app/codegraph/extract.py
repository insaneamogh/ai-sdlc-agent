"""Turn one source file into symbols and references, using its tree-sitter syntax tree."""

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Dict, List, Optional, Tuple

EXTENSIONS = {
    ".py": "python", ".pyi": "python", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "tsx", ".go": "go", ".rs": "rust",
    ".java": "java", ".cs": "csharp", ".rb": "ruby", ".php": "php", ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp",
    ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp", ".kt": "kotlin", ".kts": "kotlin", ".swift": "swift",
}

_JS_DEFS = {
    "function_declaration": "function", "generator_function_declaration": "function", "class_declaration": "class",
    "abstract_class_declaration": "class", "method_definition": "method", "interface_declaration": "interface",
    "type_alias_declaration": "type", "enum_declaration": "enum",
}
_JS_CALLS = {"call_expression": "function", "new_expression": "constructor",
             "jsx_opening_element": "name", "jsx_self_closing_element": "name"}

# definitions: node type -> kind;  calls: node type -> field holding the callee
LANGS: Dict[str, dict] = {
    "python": {"defs": {"function_definition": "function", "class_definition": "class"},
               "calls": {"call": "function"}, "imports": {"import_statement", "import_from_statement"}, "bases": {"argument_list"}},
    "javascript": {"defs": _JS_DEFS, "calls": _JS_CALLS, "imports": {"import_statement"}, "bases": {"class_heritage"}},
    "typescript": {"defs": _JS_DEFS, "calls": _JS_CALLS, "imports": {"import_statement"}, "bases": {"class_heritage", "extends_type_clause"}},
    "go": {"defs": {"function_declaration": "function", "method_declaration": "method", "type_spec": "type"},
           "calls": {"call_expression": "function"}, "imports": {"import_spec"}, "bases": set()},
    "rust": {"defs": {"function_item": "function", "struct_item": "struct", "enum_item": "enum", "trait_item": "trait",
                      "impl_item": "impl", "mod_item": "module", "macro_definition": "macro", "type_item": "type"},
             "calls": {"call_expression": "function", "macro_invocation": "macro"}, "imports": {"use_declaration"}, "bases": set()},
    "java": {"defs": {"class_declaration": "class", "interface_declaration": "interface", "enum_declaration": "enum",
                      "record_declaration": "class", "method_declaration": "method", "constructor_declaration": "method"},
             "calls": {"method_invocation": "name", "object_creation_expression": "type"},
             "imports": {"import_declaration"}, "bases": {"superclass", "super_interfaces"}},
    "csharp": {"defs": {"class_declaration": "class", "interface_declaration": "interface", "struct_declaration": "struct",
                        "enum_declaration": "enum", "record_declaration": "class", "method_declaration": "method",
                        "constructor_declaration": "method"},
               "calls": {"invocation_expression": "function", "object_creation_expression": "type"},
               "imports": {"using_directive"}, "bases": {"base_list"}},
    "ruby": {"defs": {"method": "method", "singleton_method": "method", "class": "class", "module": "module"},
             "calls": {"call": "method"}, "imports": set(), "bases": {"superclass"}},
    "php": {"defs": {"function_definition": "function", "method_declaration": "method", "class_declaration": "class",
                     "interface_declaration": "interface", "trait_declaration": "trait"},
            "calls": {"function_call_expression": "function", "member_call_expression": "name", "scoped_call_expression": "name",
                      "object_creation_expression": None},
            "imports": {"namespace_use_declaration"}, "bases": {"base_clause", "class_interface_clause"}},
    "c": {"defs": {"function_definition": "function", "struct_specifier": "struct", "enum_specifier": "enum"},
          "calls": {"call_expression": "function"}, "imports": {"preproc_include"}, "bases": set()},
    "kotlin": {"defs": {"function_declaration": "function", "class_declaration": "class", "object_declaration": "class"},
               "calls": {"call_expression": None}, "imports": {"import_header", "import"}, "bases": {"delegation_specifiers"}},
    "swift": {"defs": {"function_declaration": "function", "class_declaration": "class", "protocol_declaration": "interface"},
              "calls": {"call_expression": None}, "imports": {"import_declaration"}, "bases": {"inheritance_specifier"}},
}
LANGS["tsx"] = LANGS["typescript"]
LANGS["cpp"] = {**LANGS["c"], "defs": {**LANGS["c"]["defs"], "class_specifier": "class", "namespace_definition": "module"},
                "bases": {"base_class_clause"}}

_CONTAINERS = {"class", "interface", "struct", "trait", "impl", "module", "enum"}
_IDENT = re.compile(r"[A-Za-z_$][\w$]*[!?]?")


@dataclass
class Symbol:
    qname: str
    name: str
    kind: str
    start: int
    end: int
    signature: str
    doc: str = ""


@dataclass
class Ref:
    src: str        # qname of the enclosing symbol, "" for file level
    name: str
    kind: str       # calls, extends, references
    line: int
    receiver: str = ""


@dataclass
class Parsed:
    language: str
    symbols: List[Symbol] = field(default_factory=list)
    refs: List[Ref] = field(default_factory=list)
    imports: List[Tuple[str, str]] = field(default_factory=list)  # (module text, names text)
    errors: List[Tuple[int, str]] = field(default_factory=list)   # (line, source line)


def language_of(path: str) -> Optional[str]:
    return EXTENSIONS.get(PurePosixPath(path).suffix.lower())


@lru_cache()
def _parser(lang: str):
    from tree_sitter_language_pack import get_parser
    return get_parser(lang)


def _callee(text: str) -> Tuple[str, str]:
    """'self.repo.save' -> ('save', 'self.repo')"""
    for _ in range(6):  # drop arguments of earlier calls in a chain, innermost first
        shorter = re.sub(r"\([^()]*\)|\[[^\[\]]*\]|<[^<>()]*>", "", text)
        if shorter == text:
            break
        text = shorter
    parts = [p for p in re.split(r"\?\.|\.|::|->|\\", text) if p.strip()]
    if not parts:
        return "", ""
    m = _IDENT.fullmatch(parts[-1].strip())
    return (m.group(0) if m else ""), ".".join(p.strip() for p in parts[:-1])[-80:]


def _name(node, src: bytes) -> str:
    for f in ("name", "type") if node.type == "impl_item" else ("name",):
        n = node.child_by_field_name(f)
        if n:
            return re.sub(r"<.*", "", src[n.start_byte:n.end_byte].decode("utf-8", "replace")).split("::")[-1].strip()
    n = node.child_by_field_name("declarator")
    while n is not None:  # C and C++ bury the name inside nested declarators
        inner = n.child_by_field_name("declarator")
        if inner is None:
            break
        n = inner
    if n is None:
        n = next((c for c in node.children if "identifier" in c.type), None)
    return src[n.start_byte:n.end_byte].decode("utf-8", "replace").split("::")[-1].strip("*& ") if n else ""


def parse(path: str, text: str) -> Optional[Parsed]:
    lang = language_of(path)
    if not lang:
        return None
    src = text.encode("utf-8", "replace")
    root = _parser(lang).parse(src).root_node
    cfg, lines, out = LANGS[lang], text.split("\n"), Parsed(lang)

    def txt(n) -> str:
        return src[n.start_byte:n.end_byte].decode("utf-8", "replace")

    # Explicit stack: generated code can nest deeper than Python's recursion limit.
    stack = [(root, "", "")]  # node, enclosing qname, enclosing kind
    while stack:
        node, scope, scope_kind = stack.pop()
        kind = node.type
        if node.is_error or node.is_missing:
            row = node.start_point[0]
            if len(out.errors) < 20:
                out.errors.append((row + 1, lines[row].strip()[:120] if row < len(lines) else ""))
        next_scope, next_kind = scope, scope_kind

        def_kind = cfg["defs"].get(kind)
        name = _name(node, src) if def_kind else ""
        if kind in ("struct_specifier", "enum_specifier", "class_specifier") and not node.child_by_field_name("body"):
            def_kind = None  # a use of the type, not its definition
        if kind in ("variable_declarator", "public_field_definition", "field_definition"):
            value = node.child_by_field_name("value")
            if value is not None and value.type in ("arrow_function", "function_expression", "function"):
                def_kind = "function"
                target = node.child_by_field_name("name") or node.child_by_field_name("property")
                name = txt(target) if target else ""
        if def_kind and name and len(name) < 200:
            if def_kind == "function" and scope_kind in _CONTAINERS - {"module"}:
                def_kind = "method"
            start, end = node.start_point[0], node.end_point[0]
            parent = node.parent
            if parent is not None and parent.type == "decorated_definition":
                start = parent.start_point[0]
            qname = f"{scope}.{name}" if scope else name
            if def_kind == "method" and lang == "go":
                recv = node.child_by_field_name("receiver")
                m = re.search(r"\*?(\w+)(?:\[.*\])?\s*\)$", txt(recv)) if recv else None
                qname = f"{m.group(1)}.{name}" if m else qname
            body = node.child_by_field_name("body")
            sig_end = body.start_byte if body is not None else node.end_byte
            signature = re.sub(r"\s+", " ", src[node.start_byte:sig_end].decode("utf-8", "replace")).strip(" {:")[:240]
            out.symbols.append(Symbol(qname, name, def_kind, start + 1, end + 1, signature, _doc(node, body, txt, lang)))
            next_scope, next_kind = qname, def_kind
            for c in node.children:
                if c.type in cfg["bases"]:
                    for base in _IDENT.findall(re.sub(r"\b(extends|implements|public|private|protected|virtual)\b|\w+\s*=", " ", txt(c))):
                        out.refs.append(Ref(qname, base, "extends", c.start_point[0] + 1))

        if kind in cfg["calls"]:
            f = cfg["calls"][kind]
            callee = node.child_by_field_name(f) if f else next((c for c in node.named_children), None)
            if callee is not None:
                called, receiver = _callee(txt(callee))
                obj = (node.child_by_field_name("object") or node.child_by_field_name("receiver")
                       or node.child_by_field_name("scope"))
                if obj is not None and not receiver:
                    receiver = txt(obj)[-80:]
                is_html = kind.startswith("jsx") and called[:1].islower() and not receiver
                if called and not is_html:
                    out.refs.append(Ref(scope, called, "calls", node.start_point[0] + 1, receiver))
            args = node.child_by_field_name("arguments")
            for a in (args.named_children if args is not None else ()):  # callbacks and injected dependencies
                if a.type == "identifier":
                    out.refs.append(Ref(scope, txt(a), "references", a.start_point[0] + 1))
        elif kind in cfg["imports"]:
            _import(node, txt, lang, out)
            continue
        stack.extend((c, next_scope, next_kind) for c in reversed(node.children))
    return out


def _doc(node, body, txt, lang) -> str:
    if lang == "python" and body is not None and body.named_children:
        first = body.named_children[0]
        if first.type == "expression_statement" and first.named_children and first.named_children[0].type == "string":
            return txt(first).strip("\"' \n")[:300]
        return ""
    outer = node.parent if node.parent is not None and node.parent.type in ("export_statement", "lexical_declaration") else node
    prev = outer.prev_named_sibling
    if prev is not None and "comment" in prev.type and prev.end_point[0] >= outer.start_point[0] - 1:
        return re.sub(r"^[\s/*#!]+|[\s*/]+$", "", txt(prev), flags=re.M)[:300]
    return ""


def _import(node, txt, lang, out: Parsed) -> None:
    text = re.sub(r"\s+", " ", txt(node))
    if lang == "python":
        m = re.match(r"from (\S+) import (.+)", text)
        if m:
            out.imports.append((m.group(1), m.group(2).strip("() ")))
        else:
            for part in text.removeprefix("import ").split(","):
                out.imports.append((part.split(" as ")[0].strip(), ""))
    elif lang in ("javascript", "typescript", "tsx"):
        m = re.search(r"""["']([^"']+)["']""", text)
        if m:
            out.imports.append((m.group(1), re.sub(r"\bfrom\b.*|\bimport\b|\btype\b|[{}*]", " ", text).strip()))
    else:
        cleaned = re.sub(r"^(import|use|using|#include)\s+|[;\"<>]", "", text).strip()
        out.imports.append((cleaned, cleaned))
