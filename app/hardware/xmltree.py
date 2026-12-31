"""Reads XML from strangers. Every element knows its line. Documents that define entities are refused: a few lines of those can fill the memory."""

from typing import Dict, Iterator, List, Optional
from xml.parsers import expat

MAX_CHARS, MAX_NODES, MAX_DEPTH = 5_000_000, 200_000, 400


class BadXml(ValueError):
    def __init__(self, text: str, line: int = 1):
        super().__init__(text)
        self.line = line


class Node:
    __slots__ = ("tag", "attrs", "children", "text", "line", "parent", "file")

    def __init__(self, tag: str, attrs: Dict[str, str], line: int, parent: Optional["Node"]):
        self.tag, self.attrs, self.line, self.parent = tag, attrs, line, parent
        self.children: List[Node] = []
        self.text = self.file = ""

    def all(self, tag: str) -> List["Node"]:
        return [c for c in self.children if c.tag == tag]

    def one(self, tag: str) -> Optional["Node"]:
        return next((c for c in self.children if c.tag == tag), None)

    def walk(self) -> Iterator["Node"]:
        stack = [self]
        while stack:
            at = stack.pop()
            yield at
            stack.extend(reversed(at.children))

    def get(self, name: str, other: str = "") -> str:
        return self.attrs.get(name, other).strip()


def parse(text: str) -> Node:
    if len(text) > MAX_CHARS:
        raise BadXml("The file is too large to read")
    parser, root, stack, count = expat.ParserCreate(), None, [], 0

    def refuse(*_):
        raise BadXml("The file defines its own entities. That is refused here, because such files can be made to fill the memory.", parser.CurrentLineNumber)

    def start(tag, attrs):
        nonlocal root, count
        count += 1
        if count > MAX_NODES or len(stack) > MAX_DEPTH:
            raise BadXml("The file is nested too deep or has too many parts", parser.CurrentLineNumber)
        node = Node(tag, attrs, parser.CurrentLineNumber, stack[-1] if stack else None)
        if stack:
            stack[-1].children.append(node)
        else:
            root = node
        stack.append(node)

    def words(data):
        if stack and len(stack[-1].text) < 10_000:
            stack[-1].text += data

    parser.StartDoctypeDeclHandler = parser.EntityDeclHandler = refuse
    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = start, lambda _: stack.pop(), words
    try:
        parser.Parse(text.lstrip("\ufeff"), True)
    except expat.ExpatError as e:
        raise BadXml(expat.ErrorString(e.code), e.lineno) from None
    if root is None:
        raise BadXml("The file is empty")
    return root


def numbers(text: str, count: int = 0) -> Optional[List[float]]:
    """The numbers of an attribute, or None when it holds anything else, such as an expression."""
    try:
        found = [float(x) for x in text.split()]
    except ValueError:
        return None
    return found if found and (not count or len(found) == count) and all(abs(x) < 1e12 and x == x for x in found) else None


def number(text: str) -> Optional[float]:
    found = numbers(text, 1)
    return found[0] if found else None
