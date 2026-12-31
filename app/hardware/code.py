"""Reads firmware as text with structure: calls and their values, constants across files, functions, and which `#if` a line stands under.

Nothing is compiled. Where a value cannot be known for sure, the answer is None, and the checks stay silent.
"""

import re
from bisect import bisect_right
from collections import Counter, defaultdict
from functools import cached_property
from typing import Dict, Iterator, List, NamedTuple, Optional, Set, Tuple, Union

from app.insight.source import Source

_CALL = re.compile(r"(?<!\w)(?:([A-Za-z_]\w*)(?:\[[^\]\n]*\])?\s*(?:\.|->|::)\s*)?([A-Za-z_]\w*)\s*(<[\w:,\s<>*&]*>)?\s*\(")
_WORDS = {"if", "for", "while", "switch", "return", "sizeof", "catch", "defined", "else", "do", "elif", "and", "or", "not", "in", "lambda", "print", "assert"}
NUMBER = re.compile(r"[+-]?(0[xX][0-9a-fA-F]+|0[bB][01]+|\d+)([uUlL]*)$")
_SIDES = re.compile(r"""[()\[\]{}"'`]""")
_CLOSES = {")": "(", "]": "[", "}": "{"}
Condition = Tuple[Tuple[int, int], ...]  # which branch of which #if, from the outside in
Value = Union[int, float, str, None]


def match_end(text: str, start: int) -> int:
    """Where the bracket at `start` closes, or -1. `text` has the contents of its strings blanked."""
    depth, quote = 0, ""
    for m in _SIDES.finditer(text, start):
        char = m[0]
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'`":
            quote = char
        elif char in "([{":
            depth += 1
        else:
            depth -= 1
            if not depth:
                return m.start()
    return -1


def split_arguments(bare: str, text: str, start: int, end: int) -> List[str]:
    """The arguments between two brackets."""
    parts, depth, quote, at = [], 0, "", start
    for i in range(start, end):
        char = bare[i]
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and not depth:
            parts.append(text[at:i].strip())
            at = i + 1
    last = text[at:end].strip()
    return [*parts, last] if parts or last else []


class Call(NamedTuple):
    name: str
    owner: str  # what stands before the dot
    generic: str  # what stands in <...>
    args: List[str]
    at: int  # offset of the name
    end: int  # offset of the closing bracket
    line: int
    file: str


class Constant(NamedTuple):
    name: str
    value: str
    kind: str  # define, const, variable or array
    type: str
    file: str
    line: int
    where: Condition


class Part(NamedTuple):
    """A function: its lines, and its body as text."""

    name: str
    file: str
    start: int
    end: int
    at: int  # offsets of the body
    until: int


def _without_notes(text: str, bare: str) -> Tuple[str, str]:
    """The grammar keeps a `#define` as one piece, so comments and strings in it, and the words of an `#error`, look like code."""
    a, b, at = [], [], 0
    blank = lambda m: re.sub(r"[^\n\\]", " ", m[0])  # noqa: E731
    for m in re.finditer(r"(?m)^[ \t]*#[ \t]*(\w+)(?:[^\n]*\\\r?\n)*[^\n]*", bare):
        if m[1] in ("error", "warning", "pragma"):
            full = empty = re.sub(r"[^\n]", " ", m[0])
        else:
            pieces = r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\""
            full = re.sub(pieces, lambda x: x[0] if x[0][0] == '"' else blank(x), text[m.start() : m.end()], flags=re.S)
            empty = re.sub(pieces, lambda x: '"' + " " * (len(x[0]) - 2) + '"' if x[0][0] == '"' else blank(x), text[m.start() : m.end()], flags=re.S)
        a += [text[at : m.start()], full]
        b += [bare[at : m.start()], empty]
        at = m.end()
    return "".join([*a, text[at:]]), "".join([*b, bare[at:]])


class Code:
    """One source file, with everything the checks ask it for."""

    def __init__(self, source: Source):
        self.source, self.path = source, source.path
        self.python = source.language == "python"
        self.text, self.bare = source.code, source.bare
        if len(self.text) != len(self.bare):  # never seen, but offsets are shared between the two
            self.bare = self.text
        if not self.python and "#" in self.bare:
            self.text, self.bare = _without_notes(self.text, self.bare)

    @cached_property
    def _starts(self) -> List[int]:
        return [0, *(m.end() for m in re.finditer(r"\n", self.text))]

    def line(self, offset: int) -> int:
        return bisect_right(self._starts, offset)

    def offset(self, line: int) -> int:
        return self._starts[min(line, len(self._starts)) - 1]

    @cached_property
    def words(self) -> Counter:
        return Counter(re.findall(r"[A-Za-z_]\w*", self.bare))

    @cached_property
    def calls(self) -> List[Call]:
        found = []
        for m in _CALL.finditer(self.bare):
            if m[2] in _WORDS and not m[1]:
                continue
            opening = m.end() - 1
            end = match_end(self.bare, opening)
            if end > 0 and end - opening < 4_000:
                found.append(Call(m[2], m[1] or "", (m[3] or "").strip("<> \n"), split_arguments(self.bare, self.text, opening + 1, end), m.start(2), end, self.line(m.start(2)), self.path))
        return found

    @cached_property
    def parts(self) -> List[Part]:
        found, ascii_only = [], len(self.source.raw) == len(self.source.text)
        for f in self.source.functions:
            at, until = f.body.start_byte, f.body.end_byte
            if not ascii_only:
                at, until = (len(self.source.raw[:x].decode("utf-8", "replace")) for x in (at, until))
            found.append(Part(f.name.split("::")[-1].strip("*&"), self.path, f.start, f.end, at, until))
        return found

    def inside(self, offset: int) -> Optional[Part]:
        """The innermost function around an offset."""
        around = [p for p in self.parts if p.at <= offset < p.until]
        return min(around, key=lambda p: p.until - p.at) if around else None

    @cached_property
    def conditions(self) -> List[Condition]:
        """For each line, the branches of `#if` it stands in. The guard around a whole header does not count."""
        out: List[Condition] = []
        stack: List[Optional[Tuple[int, int]]] = []
        lines, number, guard = self.text.split("\n"), 0, True
        for i, line in enumerate(lines):
            m = re.match(r"\s*#\s*(ifdef|ifndef|if|elif|else|endif)\b\s*(\w*)", line)
            if m and not self.python:
                if m[1].startswith("if"):
                    number += 1
                    follows = re.match(r"\s*#\s*define\s+(\w+)\s*$", next((x for x in lines[i + 1 : i + 4] if x.strip()), ""))
                    only = guard and m[1] == "ifndef" and follows and follows[1] == m[2]
                    stack.append(None if only else (number, 0))
                elif m[1] == "endif":
                    stack = stack[:-1]
                elif stack and stack[-1]:
                    stack[-1] = (stack[-1][0], stack[-1][1] + 1)
                guard = False
            elif line.strip() and not re.match(r"\s*#\s*pragma", line):
                guard = False
            out.append(tuple(s for s in stack if s))
        return out

    def where(self, line: int) -> Condition:
        return self.conditions[line - 1] if 0 < line <= len(self.conditions) else ()

    @cached_property
    def _outside(self) -> Iterator:
        """Declarations at the top level of a C++ file, also those inside #if and namespaces."""
        found, stack = [], [self.source.root] if self.source.root else []
        while stack:
            node = stack.pop()
            for child in node.children:
                if child.type == "declaration":
                    found.append(child)
                elif child.type in ("preproc_if", "preproc_ifdef", "preproc_else", "preproc_elif", "preproc_elifdef", "namespace_definition", "declaration_list", "linkage_specification", "ERROR"):
                    stack.append(child)
        return found

    @cached_property
    def globals(self) -> List[Constant]:
        """Variables that live as long as the program."""
        found = []
        if self.python:
            for m in re.finditer(r"(?m)^([A-Za-z_]\w*)\s*(?::[^=\n]+)?=(?!=)\s*([^\n]+)", self.text):
                found.append(Constant(m[1], m[2].strip(), "variable", "", self.path, self.line(m.start()), ()))
            return found
        for node in self._outside:
            text = " ".join(re.sub(r"//[^\n]*|/\*.*?\*/", " ", self.source.of(node), flags=re.S).split())
            line = node.start_point[0] + 1
            m = re.match(r"((?:(?:static|volatile|const|constexpr|unsigned|signed|long|short|extern|inline|IRAM_ATTR|DRAM_ATTR|RTC_DATA_ATTR|PROGMEM|register)\s+)*(?:[A-Za-z_][\w:]*(?:<[^;=]*?>)?(?:\s*[*&]+\s*|\s+))?)(?=[A-Za-z_])(.+);$", text)
            if not m or re.match(r"(return|using|typedef|extern)\b", text):
                continue
            kind = "const" if re.search(r"\bconst(expr)?\b", m[1]) else "variable"
            rest = m[2]
            for piece in split_arguments(rest, rest, 0, len(rest)):
                item = re.match(r"([*&\s]*)([A-Za-z_]\w*)\s*((?:\[[^\]]*\])*)\s*(?:=\s*(.+)|\{(.*)\}|(\(.*\)))?$", piece)
                if item and not re.search(r"\b(for|if|while)\b", piece):
                    value = item[4] or item[5] or (item[6] or "")
                    found.append(Constant(item[2], value.strip(), "array" if item[3] else "object" if item[6] else kind, " ".join((m[1] + item[1]).split()), self.path, line + 0, self.where(line)))
        return found

    @cached_property
    def defines(self) -> List[Constant]:
        if self.python:
            return []
        return [Constant(m[1], m[2].strip(), "define", "", self.path, self.line(m.start()), self.where(self.line(m.start())))
                for m in re.finditer(r"(?m)^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)[ \t]+([^\n]*\S)", self.text)]  # fmt: skip


def code_of(source: Source) -> Code:
    """Read once, however many programs include the file."""
    if "_hardware" not in source.__dict__:
        source.__dict__["_hardware"] = Code(source)
    return source.__dict__["_hardware"]


def unwrap(text: str) -> str:
    """Without casts and brackets around the whole."""
    text = text.strip()
    while True:
        before = text
        text = re.sub(r"^\(\s*(?:const\s+)?(?:u?int\d*_t|int|byte|long|unsigned(?:\s+\w+)?|gpio_num_t|pin_size_t|float|double)\s*\)\s*", "", text)
        m = re.match(r"(?:static_cast\s*<[^>]*>|digitalPinToInterrupt|int|uint8_t|byte|Pin|machine\.Pin|GPIO_NUM)\s*(?=\()", text)
        if m and match_end(text, m.end()) == len(text) - 1:
            text = text[m.end() :]
        if text.startswith("(") and match_end(text, 0) == len(text) - 1:
            text = text[1:-1].strip()
        if text == before:
            return text


class Scope:
    """The files of one program together: what a name stands for in all of them."""

    def __init__(self, codes: List[Code]):
        self.codes = codes
        self.known: Dict[str, List[Constant]] = defaultdict(list)
        for code in codes:
            for constant in [*code.defines, *code.globals]:
                self.known[constant.name].append(constant)
        self._changed: Optional[Set[str]] = None

    @property
    def changed(self) -> Set[str]:
        """Names that are given a new value somewhere after their declaration."""
        if self._changed is None:
            self._changed = set()
            for code in self.codes:
                if code.python:
                    seen: Dict[str, int] = defaultdict(int)
                    for m in re.finditer(r"(?m)^\s*(\w+)\s*(?::[^=\n]+)?(?:[-+*/|&]|//)?=(?!=)", code.bare):
                        seen[m[1]] += 1
                    self._changed |= {n for n, k in seen.items() if k > 1}
                else:
                    self._changed |= {m[1] or m[2] or m[3] for m in re.finditer(r"(?:^|[;{})]|\belse\b)\s*(\w+)\s*(?:=(?!=)|[-+*/|&^%]=|<<=|>>=|\+\+|--)|(?:\+\+|--)\s*(\w+)|&\s*(\w+)\s*[,)]", code.bare)}
                    self._changed |= {m[1] for m in re.finditer(r"\b(\w+)\s*(?:\+\+|--)", code.bare)}
        return self._changed

    def constant(self, name: str) -> Optional[Constant]:
        """The one meaning of a name, or None when there are several or it changes."""
        found = self.known.get(name, ())
        if not found or len({c.value for c in found}) != 1 or found[0].kind == "variable" and name in self.changed:
            return None
        return found[0]

    def resolve(self, text: str, part: Optional[Part] = None, code: Optional[Code] = None, depth: int = 8) -> Tuple[Value, Tuple[Constant, ...]]:
        """(value, the constants it went through). The value of a pin such as `A0` stays a text."""
        text = unwrap(text)
        number = NUMBER.match(text)
        if number:
            digits = number[1]
            return int(digits, 0 if digits[:2].lower() in ("0x", "0b") else 8 if len(digits) > 1 and digits[0] == "0" and set(digits) <= set("01234567") else 10) * (-1 if text[0] == "-" else 1), ()
        if re.fullmatch(r"\d*\.\d+[fF]?|\d+\.[fF]?", text):
            return float(text.rstrip("fF")), ()
        gpio = re.fullmatch(r"(?:GPIO_NUM_|GPIO|IO|board\.(?:GP|IO|D)?|PIN_)(\d+)", text)
        if gpio:
            return int(gpio[1]), ()
        if re.fullmatch(r"(?:board\.)?([AD]\d{1,2}|LED_BUILTIN|SDA|SCL|SCK|MOSI|MISO|SS|LED|BUILTIN_LED)", text) and text not in self.known:
            return text.removeprefix("board."), ()
        if re.fullmatch(r"[A-Za-z_]\w*", text) and depth:
            if part and code and self.local(text, part, code):
                return None, ()
            found = self.constant(text)
            if found and found.kind != "array" and found.value and found.kind != "object":
                value, way = self.resolve(found.value, None, None, depth - 1)
                return (value, (found, *way)) if value is not None else (None, ())
            return None, ()
        product = re.split(r"\s*\*\s*", text)
        if len(product) > 1 and depth and all(re.fullmatch(r"\w+", p) for p in product):
            total: Value = 1
            for piece in product:
                value, _ = self.resolve(piece, part, code, depth - 1)
                if not isinstance(value, (int, float)):
                    return None, ()
                total *= value
            return total, ()
        return None, ()

    def local(self, name: str, part: Part, code: Code) -> bool:
        """Is this name a parameter or a variable of the function itself?"""
        head = code.bare[code.offset(part.start) : part.at]
        body = code.bare[part.at : part.until]
        if code.python:
            return bool(re.search(rf"[(,]\s*{name}\b", head) or re.search(rf"(?m)^\s*(?:for\s+[^\n]*\b{name}\b[^\n]*\bin\b|{name}\s*=(?!=))", body) and not re.search(rf"\bglobal\b[^\n]*\b{name}\b", body))
        return bool(re.search(rf"[\w>&*\]]\s*[ &*]{name}\s*[,)=\[]", head) or re.search(rf"\b(?:u?int\w*|byte|long|char|bool|auto|float|double|short|size_t|uint\d+_t|int\d+_t)\s+(?:[\w\s=,]*,\s*)?{name}\s*[=;,\[:]", body))

    def listed(self, name: str) -> Optional[List[Tuple[Value, Tuple[Constant, ...]]]]:
        """The entries of an array of constants."""
        found = self.known.get(name, ())
        if len(found) != 1 or found[0].kind != "array":
            return None
        inside = found[0].value.strip().removeprefix("{").removesuffix("}")
        entries = [self.resolve(x) for x in split_arguments(inside, inside, 0, len(inside)) if x]
        return [(v, (found[0], *way)) for v, way in entries] if entries and all(v is not None for v, _ in entries) else None
