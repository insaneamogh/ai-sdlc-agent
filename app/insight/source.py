"""One source file, ready for questions: its syntax tree, its comments, and its code with the comments blanked out."""

import re
from functools import cached_property
from typing import Iterator, List, NamedTuple, Optional, Tuple

from app.codegraph.parser import language_of, syntax_tree

SCRIPT = {"javascript", "typescript", "tsx"}
_FUNCTIONS = {
    "function_definition", "function_declaration", "function_item", "method_definition", "method_declaration", "constructor_declaration",
    "method", "singleton_method", "arrow_function", "function_expression", "generator_function_declaration",
}  # fmt: skip
_BLOCKS = {
    "block", "statement_block", "compound_statement", "function_body", "body_statement", "statement_list", "statements", "constructor_body",
}  # fmt: skip

_TEXTS = {"string_content", "string_fragment", "jsx_text", "escape_sequence", "line_str_text", "heredoc_content", "regex_pattern", "raw_string_literal_content"}


class Comment(NamedTuple):
    start: int  # lines, counted from 1
    end: int
    text: str  # without its markers
    own_line: bool  # nothing else is on its first line
    docstring: bool = False


class Function(NamedTuple):
    name: str
    start: int
    end: int
    node: object
    body: object


def _bare(text: str) -> str:
    """The words of a comment, without `#`, `//`, `/* */`, `<!-- -->` or quotes."""
    text = re.sub(r"^\s*(/\*+|<!--|[rRbBuU]{0,2}(\"\"\"|'''|\"|'))|(\*+/|-->|\"\"\"|'''|\"|')\s*$", "", text)
    return "\n".join(re.sub(r"^\s*(#+['*]?|//+[/!]?|\*|--)\s?", "", line).rstrip() for line in text.split("\n")).strip()


def _wipe(data: bytearray, start: int, end: int, keep: bytes) -> None:
    """Blank a stretch of UTF-8, one space per character. 0x7f marks what to drop, so that lengths in characters stay the same."""
    for i in range(start, min(end, len(data))):
        if data[i] not in keep:
            data[i] = 0x7F if data[i] & 0xC0 == 0x80 else 32


class Source:
    def __init__(self, path: str, text: str):
        self.path, self.text = path, text
        self.name = path.rsplit("/", 1)[-1]
        self.language: Optional[str] = language_of(path)

    @cached_property
    def lines(self) -> List[str]:
        return self.text.split("\n")

    @cached_property
    def raw(self) -> bytes:
        return self.text.encode("utf-8")

    @cached_property
    def root(self):
        return syntax_tree(self.path, self.raw)

    def walk(self, node=None) -> Iterator:
        stack = [node or self.root] if (node or self.root) else []
        while stack:
            at = stack.pop()
            yield at
            stack.extend(reversed(at.children))

    def of(self, node) -> str:
        return self.raw[node.start_byte : node.end_byte].decode("utf-8", "replace")

    @cached_property
    def _marked(self) -> Tuple[List[Comment], str]:
        """(comments, the text with every comment replaced by blanks). Offsets and lines stay the same."""
        if self.root is None:
            return self._marked_by_pattern()
        found, blank = [], bytearray(self.raw)
        for node in self.walk():
            docstring = (
                self.language == "python" and node.type == "expression_statement" and node.child_count == 1 and node.children[0].type == "string"
            )
            if not docstring and "comment" not in node.type:
                continue
            if node.parent and "comment" in node.parent.type:
                continue
            row, column = node.start_point
            before = self.lines[row].encode("utf-8")[:column] if row < len(self.lines) else b""
            text = self.of(node)
            end = node.end_point[0] + (0 if text.endswith("\n") else 1)
            found.append(Comment(row + 1, max(end, row + 1), _bare(text), not before.strip(), docstring))
            _wipe(blank, node.start_byte, node.end_byte, b"\r\n")
        return found, blank.replace(b"\x7f", b"").decode("utf-8", "replace")

    def _marked_by_pattern(self) -> Tuple[List[Comment], str]:
        """For files without a grammar: `#` comments in configuration, `/* */` in styles, `<!-- -->` in markup."""
        suffix = self.name.rsplit(".", 1)[-1].lower()
        if suffix in ("html", "htm", "vue", "svelte", "xml", "md", "urdf", "xacro", "sdf", "mjcf", "launch"):
            pattern = r"<!--.*?-->"
        elif suffix in ("css", "scss", "less"):
            pattern = r"/\*.*?\*/"
        elif suffix == "sql":
            pattern = r"--[^\n]*|/\*.*?\*/"
        elif suffix in ("json", "kicad_sch", "kicad_pcb") or suffix == "txt" and self.name != "CMakeLists.txt":
            return [], self.text
        else:
            pattern = r"(?m)(?:(?<=\s)|^)#[^\n]*"
        found = []

        def blank(match) -> str:
            row = self.text.count("\n", 0, match.start()) + 1
            line = self.text[self.text.rfind("\n", 0, match.start()) + 1 : match.start()]
            found.append(Comment(row, row + match[0].count("\n"), _bare(match[0]), not line.strip()))
            return re.sub(r"[^\r\n]", " ", match[0])

        return found, re.sub(pattern, blank, self.text, flags=re.DOTALL)

    @property
    def comments(self) -> List[Comment]:
        return self._marked[0]

    @property
    def code(self) -> str:
        return self._marked[1]

    @cached_property
    def bare(self) -> str:
        """The code with the contents of strings blanked too, for questions about code only."""
        if self.root is None:
            return self.code
        blank = bytearray(self.raw)
        for node in self.walk():
            if not node.child_count and (node.type in _TEXTS or node.type.endswith(("string_literal", "string_content", "string_text"))):
                _wipe(blank, node.start_byte, node.end_byte, b"\r\n\"'`")
        text = blank.replace(b"\x7f", b"").decode("utf-8", "replace")
        return "".join(b if c != " " else " " for b, c in zip(text, self.code))

    def seen(self, pattern: str, texts: bool = False) -> Optional[re.Match]:
        """The first match that is code. With `texts`, one that is the start of a text counts too."""
        for m in re.finditer(pattern, self.code, re.M):
            at = m.start() + len(m[0]) - len(m[0].lstrip())
            if self.root is None or self.bare[at : at + 1].strip() or texts and self.code[at - 1 : at] in ("'", '"', "`"):
                return m
        return None

    @cached_property
    def code_lines(self) -> List[str]:
        return self.code.split("\n")

    def line_at(self, offset: int, text: Optional[str] = None) -> int:
        return (self.code if text is None else text).count("\n", 0, offset) + 1

    @cached_property
    def functions(self) -> List[Function]:
        found = []
        for node in self.walk():
            if node.type not in _FUNCTIONS or not node.is_named:
                continue
            body = node.child_by_field_name("body") or next((c for c in node.children if c.type in _BLOCKS), None)
            if body is None:
                continue
            name = node.child_by_field_name("name")
            if name is None and node.type in ("arrow_function", "function_expression") and node.parent:
                name = node.parent.child_by_field_name("name") or node.parent.child_by_field_name("key")
            declarator = node.child_by_field_name("declarator")
            text = self.of(name) if name else re.split(r"[({]", self.of(declarator))[0] if declarator else ""
            found.append(Function(text.strip().split()[-1] if text.strip() else "", node.start_point[0] + 1, node.end_point[0] + 1, node, body))
        return found


def statements(block) -> list:
    """The statements of a block, without braces and comments."""
    if block.type in ("function_body", "constructor_body") and block.named_child_count == 1 and block.named_children[0].type in _BLOCKS:
        block = block.named_children[0]
    if block.type not in _BLOCKS:
        return [block]
    return [c for c in block.named_children if "comment" not in c.type]
