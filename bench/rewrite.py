"""Rewrites code without changing what it does. A checker that reports one of these raises a false alarm."""

import re
from typing import List, Tuple

from app.codegraph.parser import language_of, syntax_tree
from app.proof.ir import FUNCTIONS, LAMBDAS

_FLIP = {"<": ">", ">": "<", "<=": ">=", ">=": "<=", "==": "==", "!=": "!=", "===": "===", "!==": "!=="}
_SIMPLE = {"identifier", "integer", "number", "int_literal", "integer_literal", "decimal_integer_literal", "number_literal"}


def rewrite(path: str, text: str) -> Tuple[str, List[str]]:
    """(the new code, what was done to it): comparisons turned around and local names replaced."""
    raw, language = text.encode("utf-8"), language_of(path)
    root, edits, done = syntax_tree(path, raw), [], []

    def visit(node) -> None:
        if node.type in ("comparison_operator", "binary_expression", "binary"):
            kids = [c for c in node.children if c.type != "comment"]
            if len(kids) == 3 and kids[1].type in _FLIP and all(k.type in _SIMPLE for k in (kids[0], kids[2])):
                op = kids[1].type
                edits.append((node.start_byte, node.end_byte, b" ".join((kids[2].text, _FLIP[op].encode(), kids[0].text))))
                done.append("turned a comparison around")
                return
        for child in node.children:
            visit(child)

    visit(root)
    for start, end, new in sorted(edits, reverse=True):
        raw = raw[:start] + new + raw[end:]
    root = syntax_tree(path, raw)
    names = {n for f in _functions(root) for n in _locals(f, language)}
    taken = set(re.findall(rb"\w+", raw))
    quoted = b" ".join(re.findall(rb"\"(?:[^\"\\\\]|\\\\.)*\"", raw))  # a name may be used inside a text: "{total}"
    names = {n for n in names if not re.search(rb"\b" + re.escape(n) + rb"\b", quoted)}
    renames = []

    def rename(node) -> None:
        if node.type in ("identifier", "simple_identifier", "variable_name") and node.text in names:
            parent = node.parent
            label = parent is not None and parent.type in ("keyword_argument", "pair", "labeled_statement") and parent.children[0] == node
            field = parent is not None and parent.type in ("attribute", "field_access", "method_invocation", "selector_expression") and parent.child_by_field_name("object") != node and parent.child_by_field_name("operand") != node and parent.type != "method_invocation" or parent is not None and parent.type == "method_invocation" and parent.child_by_field_name("name") == node or parent is not None and parent.type == "method_reference"
            if not label and not field:
                renames.append((node.start_byte, node.end_byte))
        for child in node.children:
            rename(child)

    rename(root)
    for start, end in sorted(renames, reverse=True):
        new = raw[start:end] + b"_renamed"
        if new not in taken:
            raw = raw[:start] + new + raw[end:]
    if renames:
        done.append("renamed local variables")
    return raw.decode("utf-8"), done


def _functions(node):
    for child in node.named_children:
        if child.type in FUNCTIONS:
            yield child
        else:
            yield from _functions(child)


def _locals(function, language: str) -> List[bytes]:
    """Names given a value inside a function, that are nothing else in it."""
    found, other = [], set()
    todo = [function]
    while todo:
        node = todo.pop()
        todo += node.children
        parent = node.parent
        if node.type != "identifier" or parent is None:
            continue
        first = parent.child_by_field_name("name") or parent.child_by_field_name("left") or parent.child_by_field_name("declarator") or parent.child_by_field_name("pattern")
        if parent.type in ("assignment", "variable_declarator", "init_declarator", "let_declaration") and first == node or parent.type == "expression_list" and parent.parent.type == "short_var_declaration" and parent.parent.child_by_field_name("left") == parent:
            found.append(node.text)
        elif parent.type in (*FUNCTIONS, "keyword_argument", "global_statement", "nonlocal_statement", "macro_invocation", "token_tree", "interpolation", *LAMBDAS) or parent.type.endswith(("shorthand", "initializer")):
            other.add(node.text)
    return [n for n in dict.fromkeys(found) if n not in other]
