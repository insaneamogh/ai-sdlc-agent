"""An independent reviewer that needs no model: it marks exact lines, says why, and says what a careful person would write.

"Slop" here means code that costs a reader time and gives nothing back. The rules find the habit, not the author: people write
such code too, and nobody can prove from the text alone that a model wrote it.
"""

import ast
import hashlib
import posixpath
import re
from collections import Counter, defaultdict
from typing import Dict, Iterator, List, NamedTuple, Optional, Tuple

from app.insight import knowledge
from app.insight.map import Packages, node_package
from app.insight.project import Project, closing, in_tests
from app.insight.source import SCRIPT, Function, Source, statements
from app.insight.wiring import Wiring
from app.llm.redact import has_secret

SEVERITIES = ["high", "medium", "low"]
C_LIKE = {"java", "kotlin", "csharp", "cpp", "c", "go", "rust", "php", "swift", "scala", *SCRIPT}


class Rule(NamedTuple):
    title: str
    kind: str  # slop, bug or risk
    severity: str
    why: str
    instead: str


RULES: Dict[str, Rule] = {
    # ---- slop
    "echo-comment": Rule("Comment repeats the code", "slop", "low",
        "It says in words what the next line already says in code. It has to be read, and it goes out of date the first time the line changes.",
        "Delete it. Keep comments for what the code cannot say: why it is done this way, or what would go wrong otherwise."),
    "step-comment": Rule("Numbered step comments", "slop", "low",
        "Comments such as 'Step 1' retell the order the lines are already in.",
        "Delete them, or move each step into a function whose name says what it does."),
    "chat-residue": Rule("Text from a chat reply left in the code", "slop", "high",
        "This reads like an answer to somebody, not like part of a program. It suggests the code was pasted without being read.",
        "Delete it, then read the code around it once more: whatever came with it was probably not checked either."),
    "placeholder": Rule("Unfinished code that looks finished", "slop", "high",
        "The comment admits that this is not the real thing. Callers cannot see that, so they rely on something that does not work.",
        "Write the real behaviour, or raise an error that says it is missing, so nobody ships it by accident."),
    "todo": Rule("Left to do", "slop", "medium",
        "A note to write the real thing later. Notes in code have no owner and no date, so most of them stay for years.",
        "Do it now, or make a ticket and put its number in the comment."),
    "stub": Rule("Function that does nothing", "slop", "medium",
        "It has a name and a place, but no body. Whoever calls it gets no result and no warning.",
        "Implement it, delete it, or raise `NotImplementedError` with one line on what is missing."),
    "swallowed-error": Rule("Error is caught and thrown away", "bug", "medium",
        "When something fails here, nobody finds out. The program carries on with missing or wrong data, and the cause is gone by the time someone looks.",
        "Catch only the error you expect and handle it. Let the others go up, or log them with enough detail to find the cause."),
    "rethrow-only": Rule("Error is caught only to be thrown again", "slop", "low",
        "The handler changes nothing. Without it the program does exactly the same.",
        "Remove the try block."),
    "type-recheck": Rule("Checks what the type already says", "slop", "low",
        "The parameter is declared with this type, and then checked again by hand. Such guards pile up and hide the real work.",
        "Trust the declaration inside your own code. Check values where they come in from outside: requests, files, user input."),
    "boolean-detour": Rule("Long way round to true or false", "slop", "low",
        "The condition is already true or false.",
        "Return the condition itself."),
    "pass-through": Rule("Function that only calls another one", "slop", "low",
        "It hands the same arguments to another function and is used once. The reader has to open one more place to learn nothing.",
        "Call the other function directly."),
    "duplicate": Rule("Same code in more than one place", "slop", "medium",
        "A fix in one copy will be forgotten in the other. This is how the same bug gets fixed twice.",
        "Keep one, and call it from both places."),
    "unused-import": Rule("Import that is never used", "slop", "low",
        "The name does not appear again in this file.",
        "Delete the import."),
    "dead-code": Rule("Nothing uses this", "slop", "low",
        "The name appears nowhere else in the project. It still has to be read, tested and kept working.",
        "Delete it. Git remembers it if you need it back. Keep it only when code outside this project calls it."),
    "docstring-bloat": Rule("Description longer than the code", "slop", "low",
        "Several lines describe a function of a few lines, mostly by repeating its parameter names.",
        "One sentence is enough: what it returns and anything surprising."),
    "version-name": Rule("Name carries its history", "slop", "low",
        "Names such as `_v2`, `_new` or `enhanced_` say when code was written, not what it does. Usually the old version is still there too.",
        "Give it the plain name and delete the version it replaces."),
    "emoji-log": Rule("Emoji in a log message", "slop", "low",
        "Logs are searched and parsed. Emoji break simple tools and add nothing to find a problem with.",
        "Use words and a log level."),
    "loose-type": Rule("Type check switched off", "slop", "low",
        "`any` or an ignore comment tells the checker to look away, so mistakes in this place surface only when the program runs.",
        "Write the real type, or `unknown` with a check."),
    "debug-left": Rule("Debugging output left in", "slop", "low",
        "It was useful for one afternoon. Now it fills the console of everyone who uses the page.",
        "Delete it, or use the project's logger."),
    "long-function": Rule("Very long function", "slop", "low",
        "Nobody can hold this much in their head at once, so changes here go wrong more often.",
        "Split it where the subject changes. Each part should have a name that says what it does."),
    "deep-nesting": Rule("Code nested very deep", "slop", "low",
        "To understand the innermost line, a reader has to remember every condition around it.",
        "Handle the special cases first and return early, or move the inner part into its own function."),
    # ---- bugs
    "missing-file": Rule("Import of a file that does not exist", "bug", "high",
        "Nothing in the project has this path. The program stops with an error when it gets here.",
        "Correct the path, or add the file if it was forgotten."),
    "undeclared-package": Rule("Package that the project does not declare", "bug", "medium",
        "The code imports it, but no list of dependencies names it. On a clean machine the import fails. Models also invent package names, and attackers register them.",
        "Check that the package exists and is the one you mean. Then add it to the dependencies, or remove the import."),
    "indirect-package": Rule("Uses a package that only comes along with another one", "risk", "low",
        "It works because a package from the list needs it too. When that one stops needing it, or moves to another version of it, this import breaks.",
        "Add it to the dependencies yourself, next to the package that brings it now."),
    "not-awaited": Rule("Async function called without await", "bug", "high",
        "This only creates a coroutine. Its body never runs, and the program goes on as if it had.",
        "Put `await` in front, or start it with `asyncio.create_task` and keep the result."),
    "mutable-default": Rule("Default value shared between calls", "bug", "medium",
        "Python creates the default once, when the function is defined. What one call adds is still there in the next one.",
        "Use `None` as the default and create the list or dictionary inside the function."),
    "unreachable": Rule("Code that can never run", "bug", "medium",
        "The line before it always leaves the function or loop.",
        "Delete it, or move it above the exit if it was meant to run."),
    "same-compare": Rule("Compares something with itself", "bug", "medium",
        "Both sides are the same, so the answer never changes.",
        "One side was probably meant to be something else."),
    "literal-is": Rule("Compares a value with `is`", "bug", "medium",
        "`is` asks whether two names are the very same object. For text and numbers that is often false although they are equal.",
        "Use `==`."),
    "assert-tuple": Rule("Check that always passes", "bug", "high",
        "`assert (condition, message)` tests a tuple, and a tuple with something in it is always true.",
        "Remove the brackets: `assert condition, message`."),
    # ---- computed by app/proof
    "breaks-input": Rule("Stops working for an input that worked before", "bug", "high",
        "Both versions were computed with the same input. The old one had an answer, the new one does not.",
        "Handle this case the way the old version did, and add a test with this input."),
    "fails-on-input": Rule("New function that fails on an input its types allow", "bug", "low",
        "Nothing in it says that this input must not come.",
        "Handle the case, or say in the function's description that callers must not do this."),
    "misfit-call": Rule("Call that no longer fits the function", "bug", "high",
        "What the function takes was changed, and this call was not. It fails when it runs.",
        "Change this call too, or give the new parameter a default."),
    "outside-data": Rule("Outside data reaches a dangerous place", "risk", "high", "", ""),
    "lost-address": Rule("Calls an address that is gone", "bug", "high",
        "The other side of this call was removed or renamed, so it now gets an error.",
        "Change both sides together, or keep the old address until nobody uses it."),
    "lost-field": Rule("Reads a field that is gone", "bug", "high",
        "The answer no longer has this field, so it is empty here and nothing says so.",
        "Change both sides together, or send both names for a while."),
    # ---- risks
    "secret": Rule("Key or password in the code", "risk", "high",
        "Everyone who can read the code can use it, and it stays in the Git history after you delete it.",
        "Withdraw this key now and make a new one. Read it from an environment variable."),
    "sql-text": Rule("Query put together from text", "risk", "high",
        "If any part comes from a user, they can change what the query does. This is SQL injection.",
        "Pass values separately, with placeholders such as `?` or `%s`."),
    "shell-text": Rule("Command run through a shell", "risk", "medium",
        "With a shell, characters such as `;` in the input start further commands.",
        "Pass the program and its arguments as a list, without a shell."),
    "eval": Rule("Runs text as code", "risk", "high",
        "Whoever controls the text controls the program.",
        "Parse the input, for example as JSON, or look the action up in a table."),
    "raw-html": Rule("Puts raw HTML into the page", "risk", "medium",
        "If the text contains a script from another user, it runs with your visitor's login. This is cross-site scripting.",
        "Show it as text, or clean it with a sanitiser first."),
    "unsafe-load": Rule("Opens data that can run code", "risk", "medium",
        "`pickle` and `yaml.load` can execute commands hidden in the file.",
        "Use JSON or `yaml.safe_load`, unless only your own program writes these files."),
    "no-tls-check": Rule("Security check of the connection switched off", "risk", "high",
        "Anyone on the network path can read and change the traffic without being noticed.",
        "Remove the option. If a certificate fails, fix the certificate."),
    "memory-unsafe": Rule("Function that can write past the end", "risk", "high",
        "It copies until the input ends, not until the buffer is full. Longer input overwrites other memory.",
        "Use a version with a length, such as `snprintf` or `fgets`."),
    "crash-on-error": Rule("Stops the whole program on an error", "risk", "low",
        "`unwrap`, `!!` or `!` ends the program when the value is missing, with a message that says little.",
        "Pass the error on with `?`, or handle the missing case."),
}  # fmt: skip


class Mark(NamedTuple):
    rule: str
    file: str
    line: int
    end: int
    note: str = ""  # what is special about this place
    also: Tuple[str, ...] = ()  # other places, as file:line


# ---- comments ------------------------------------------------------------------------

_SMALL = set("a an the this that these those to of in on for from with and or is are be it its we our you your now here then if into by as at all any new current given "
             "function method variable value object using use uses used so".split())  # fmt: skip
_SAME = {
    "return": "return", "returns": "return", "import": "import", "imports": "import", "loop": "for", "iterate": "for", "initialize": "init", "initialise": "init",
    "initializes": "init", "increment": "+=", "decrement": "-=", "add": "add", "print": "print", "log": "log", "define": "def", "create": "", "creates": "", "set": "", "sets": "",
    "get": "", "gets": "", "call": "", "calls": "", "check": "if", "store": "", "instantiate": "", "start": "", "handle": "", "update": "", "over": "", "through": "", "each": "",
    "calculate": "", "compute": "", "convert": "", "make": "", "assign": "", "declare": "", "initialized": "", "result": "return", "results": "return", "list": "", "variables": "", "libraries": "import",
    "modules": "import", "dependencies": "import", "packages": "import",
}  # fmt: skip
_CHAT = re.compile(
    r"\b(as an ai\b|as a language model|here(?:'s| is) (?:the|your|an?) (?:updated|complete|full|corrected|improved|refactored|modified|fixed) (?:code|version|implementation|function|file|script)"
    r"|(?:certainly|sure|absolutely|great question)!|i(?:'ve| have) (?:updated|added|fixed|implemented|refactored|created|modified)\b|let me know if|hope this helps|feel free to (?:modify|adjust|change|customize)"
    r"|as (?:you )?requested|per your request|you asked)", re.I)  # fmt: skip
_UNFINISHED = re.compile(
    r"(\b(?:rest|remainder) of (?:the |your )?(?:code|implementation|function|file|logic)\b|\.\.\. ?(?:existing|rest|remaining|other|more) (?:code|methods|functions|implementation|logic)"
    r"|\byour (?:code|logic|implementation|api key) (?:goes )?here\b|\badd your (?:code|logic|implementation)\b|\bin a real(?:-world)? (?:app|application|implementation|system|scenario|world|project|product)"
    r"|\bin production,? (?:you|this|we) (?:would|should|might)|\b(?:this is|just) a (?:placeholder|mock|dummy|stub|simplified)|\bsimplified (?:version|implementation|for)|\bfor (?:demonstration|demo) purposes"
    r"|\bplaceholder (?:implementation|logic|for (?:the )?(?:actual|real))|\bmock implementation|\bsimulate (?:an? |the )?(?:api|network|delay|processing))", re.I)  # fmt: skip
_TODO = re.compile(r"\b(?:TODO|FIXME|XXX)\b[:( ]*(?!.*(?:#\d+|https?://|[A-Z]{2,}-\d+))(?:\w+\)?:? *)?(?:implement|add|replace|fix|handle|support|remove|finish|write)\b", re.I)
_EMOJI = re.compile("[\U0001f300-\U0001faff\u2705\u274c\u2728\u26a0\u2b50\u2714\u2716]")


def _echoes(comment: str, line: str) -> bool:
    """Do all the words of a short comment occur in the line it stands above?"""
    if re.match(r"\W{2,}", comment):
        return False  # a heading for the part below
    words = [w for w in re.findall(r"[a-z]+", comment.lower()) if w not in _SMALL]
    if not 1 <= len(words) <= 6 or re.search(r"[?:`()\d\"]|https?|todo|note|\bnot\b|because|\bsince\b|avoid|must|\bonly\b", comment.lower()):
        return False
    pieces = {p for p in re.findall(r"[a-z]+|\+=|-=", re.sub(r"([a-z])([A-Z])", r"\1 \2", line).replace("_", " ").lower())}
    known = 0
    for word in dict.fromkeys(words):
        same = _SAME.get(word)
        if same == "" and len(words) > 1:
            continue
        if word in pieces or same in pieces or any(len(p) > 3 and len(word) > 3 and (p.startswith(word[: max(4, len(word) - 3)]) or word.startswith(p)) for p in pieces):
            known += 1
        else:
            return False
    return known > 1


def _comments(source: Source) -> Iterator[Mark]:
    steps = []
    for comment in source.comments:
        if comment.docstring or not comment.text:
            pass
        elif re.match(r"(?i)\s*step\s*#?\d+\b|^\s*\d+[.)]\s+[A-Z]", comment.text) and comment.own_line:
            steps.append(comment)
        elif comment.own_line and comment.start == comment.end and comment.end < len(source.lines):
            after, before = source.lines[comment.end], source.lines[comment.start - 2] if comment.start > 1 else ""
            alone = not re.match(r"\s*(#|//)", after) and not re.match(r"\s*(#|//)", before)
            documents = re.match(r"\s*(///|/\*\*|#')", source.lines[comment.start - 1])
            if alone and not documents and after.strip() and _echoes(comment.text, after):
                yield Mark("echo-comment", source.path, comment.start, comment.start, f"“{comment.text[:80]}” is what line {comment.start + 1} does.")
        if _CHAT.search(comment.text):
            yield Mark("chat-residue", source.path, comment.start, comment.end)
        elif _UNFINISHED.search(comment.text) and not in_tests(source.path):
            yield Mark("placeholder", source.path, comment.start, comment.end, f"It says: “{_UNFINISHED.search(comment.text)[0].strip()}”.")
        elif _TODO.search(comment.text) and not in_tests(source.path):
            yield Mark("todo", source.path, comment.start, comment.end, f"“{comment.text.splitlines()[0][:100]}”")
    if len(steps) >= 2:
        yield Mark("step-comment", source.path, steps[0].start, steps[0].end, f"{len(steps)} of them in this file.", tuple(f"{source.path}:{c.start}" for c in steps[1:9]))


# ---- functions --------------------------------------------------------------------------

_NEST = {
    "if_statement", "for_statement", "while_statement", "for_in_statement", "try_statement", "with_statement", "match_statement", "switch_statement", "for_expression",
    "while_expression", "if_expression", "match_expression", "enhanced_for_statement", "foreach_statement",
}  # fmt: skip


def _depth(function: Function) -> Tuple[int, int]:
    """(deepest nesting, the line it is at). `else if` does not count as deeper."""
    best, stack = (0, function.start), [(function.body, 0)]
    while stack:
        node, depth = stack.pop()
        if node.type in _NEST and not (node.parent and node.parent.type in ("else_clause", "elif_clause") or node.parent and node.parent.type == node.type == "if_statement"):
            depth += 1
            best = max(best, (depth, node.start_point[0] + 1), key=lambda x: x[0])
        stack.extend((c, depth) for c in node.children if c.type not in ("function_definition", "arrow_function", "function_declaration", "class_definition"))
    return best


def _parameters(source: Source, function: Function) -> List[str]:
    node = function.node.child_by_field_name("parameters")
    return re.findall(r"[\w$]+", re.sub(r"=[^,]*|:[^,]*", "", source.of(node).strip("()"))) if node else []


def _functions(project: Project, source: Source) -> Iterator[Mark]:
    test = in_tests(source.path)
    for function in source.functions:
        node, body = function.node, statements(function.body)
        length = function.end - function.start + 1
        text = source.of(function.body)
        before = source.lines[function.start - 2] if function.start > 1 else ""
        abstract = re.search(r"abstract|overload|override", before + source.lines[function.start - 1], re.I) or _in_interface(source, node)
        real = [s for s in body if not (s.type == "expression_statement" and s.named_child_count == 1 and s.named_children[0].type == "string")]
        if source.language == "python":
            empty = all(source.of(s).strip() in ("pass", "...") for s in real)
        else:
            empty = not real and node.type not in ("arrow_function", "function_expression", "constructor_declaration") and function.name not in ("constructor", "init")
            empty = empty and not any(c.type.endswith("comment") for c in function.body.children)
        empty = empty and not (source.name.endswith((".ino", ".pde")) and function.name in ("setup", "loop"))  # an Arduino program must have both
        names = function.name.split("::")  # in C++, creating and destroying often needs no work of its own
        empty = empty and not (source.language == "cpp" and ("~" in function.name or len(names) > 1 and names[-1] == names[-2] or re.match(r"\s*(explicit\s+)?" + re.escape(names[-1]) + r"\s*\(", source.lines[function.start - 1])))
        given = _parameters(source, function)
        chosen = len(project.graph.by_name.get(function.name, ())) > 1 or given and all(p.startswith("_") for p in given)  # one of several with this name, or meant to do nothing
        if empty and not abstract and not test and not chosen and function.name and not function.name.startswith("__"):
            yield Mark("stub", source.path, function.start, function.end, f"`{function.name}` has no body.")
        if length > 120 and not test and source.language not in ("html", "r") and node.type != "class_declaration":
            yield Mark("long-function", source.path, function.start, function.start, f"`{function.name or 'This function'}` is {length} lines long.")
        depth, line = _depth(function)
        if depth >= 6:
            yield Mark("deep-nesting", source.path, line, line, f"{depth} levels deep inside `{function.name or 'a function'}`.")
        if re.search(r"(?i)(_v\d+|_new|_old|_final|_updated|_improved|_enhanced)$|^(enhanced|improved|optimized)_\w+", function.name) and not test:
            base = re.sub(r"(?i)(_v\d+|_new|_old|_final|_updated|_improved|_enhanced)$|^(enhanced|improved|optimized)_", "", function.name)
            if project.graph.by_name.get(base):
                yield Mark("version-name", source.path, function.start, function.start, f"`{base}` exists as well.")
        if source.language == "python":
            yield from _python_function(project, source, function, real, text)
        for block in _blocks(function.body):
            inside = [c for c in block.named_children if "comment" not in c.type]
            for one, after in zip(inside, inside[1:]):
                leaves = one.type in ("return_statement", "raise_statement", "throw_statement", "break_statement", "continue_statement")
                if leaves and after.type not in ("function_declaration", "case_clause", "default_clause", "labeled_statement", "class_declaration", "empty_statement") and not source.of(after).startswith("#"):
                    yield Mark("unreachable", source.path, after.start_point[0] + 1, inside[-1].end_point[0] + 1, f"Line {one.start_point[0] + 1} always leaves first.")
                    break


def _in_interface(source: Source, node) -> bool:
    while node.parent:
        node = node.parent
        if node.type in ("interface_declaration", "trait_item", "protocol_declaration", "trait_definition"):
            return True
        if node.type in ("class_definition", "class_declaration"):
            return bool(re.search(r"\b(Protocol|ABC|abstract)\b", source.of(node).split("\n")[0]))
    return False


def _blocks(node) -> Iterator:
    stack = [node]
    while stack:
        at = stack.pop()
        if at.type in ("block", "statement_block", "compound_statement", "function_body"):
            yield at
        stack.extend(at.children)


def _python_function(project: Project, source: Source, function: Function, real: list, text: str) -> Iterator[Mark]:
    parameters = function.node.child_by_field_name("parameters")
    head = source.of(parameters) if parameters else ""
    if re.search(r"=\s*(\[\s*\]|\{\s*\}|(?:list|dict|set)\(\s*\))\s*(?=[,)])", head):
        name = re.search(r"(\w+)\s*(?::[^=,]+)?=\s*(\[|\{|list|dict|set)", head)
        changed = name and re.search(rf"\b{name[1]}\.(append|add|update|extend|insert|pop|setdefault)\(|\b{name[1]}\[[^\]]+\]\s*=", text)
        if changed:
            yield Mark("mutable-default", source.path, function.start, function.start, f"`{name[1]}` is changed inside `{function.name}`.")
    for name, kind in re.findall(r"(\w+)\s*:\s*(str|int|float|bool|dict|list)\s*(?=[,)=])", head):
        found = re.search(rf"if not isinstance\(\s*{name}\s*,\s*{kind}\s*\)\s*:\s*\n\s*raise", text)
        if found and not in_tests(source.path):
            line = function.body.start_point[0] + 1 + text.count("\n", 0, found.start())
            yield Mark("type-recheck", source.path, line, line + 1, f"`{name}` is declared as `{kind}` in line {function.start}.")
    doc = next((c for c in source.comments if c.docstring and function.start < c.start <= function.start + 12 and c.end <= function.end), None)
    if doc and real:
        code = real[-1].end_point[0] - real[0].start_point[0] + 1
        size = doc.end - doc.start + 1
        if size >= 8 and size > 2 * code and re.search(r"(?m)^\s*(Args|Arguments|Parameters|Returns)\s*:?\s*$", doc.text):
            yield Mark("docstring-bloat", source.path, doc.start, doc.end, f"{size} lines describe {code} {'line' if code == 1 else 'lines'} of code.")
    if len(real) == 1 and real[0].type == "return_statement" and not in_tests(source.path):
        called = re.fullmatch(r"return\s+(?:self\.)?(\w+)\((.*)\)", source.of(real[0]).strip(), re.DOTALL)
        own = [p for p in _parameters(source, function) if p not in ("self", "cls")]
        if called and own and called[1] != function.name and [a.strip().split("=")[-1] for a in called[2].split(",")] == own:
            node = project.around(source.path, function.start)
            users = {e.target for e in project.graph.into.get(node, ())}
            decorated = source.lines[function.start - 2].strip().startswith("@") if function.start > 1 else False
            if len(users) == 1 and not decorated and project.graph.by_name.get(called[1]):
                yield Mark("pass-through", source.path, function.start, function.end, f"`{function.name}` only calls `{called[1]}`.")


# ---- patterns on the code --------------------------------------------------------------------


def _errors(source: Source) -> Iterator[Mark]:
    if source.language == "python":
        for node in source.walk():
            if node.type != "except_clause":
                continue
            block = next((c for c in node.children if c.type == "block"), None)
            head = source.of(node).split(":")[0]
            inside = [source.of(s).strip() for s in statements(block)] if block else []
            broad = re.fullmatch(r"except(\s+\(?(Base)?Exception\b.*)?\s*", head)
            line, end = node.start_point[0] + 1, node.end_point[0] + 1
            explained = any(line <= c.start <= end + 1 and len(c.text) > 12 for c in source.comments)
            if broad and inside and all(re.fullmatch(r"pass|continue|\.\.\.|return(\s+(None|False|\[\]|\{\}|\"\"|''))?", s) for s in inside) and not explained:
                yield Mark("swallowed-error", source.path, line, end, "It catches every kind of error, including mistakes in the code itself.")
            elif len(inside) == 1 and (inside[0] == "raise" or re.fullmatch(r"raise (\w+)", inside[0]) and re.search(rf"\bas {inside[0].split()[-1]}\b", head)):
                parent = node.parent
                if parent and sum(c.type == "except_clause" for c in parent.children) == 1 and not any(c.type == "finally_clause" for c in parent.children):
                    yield Mark("rethrow-only", source.path, line, end)
    elif source.language in C_LIKE:
        for node in source.walk():
            if node.type not in ("catch_clause", "catch_block"):
                continue
            block = node.child_by_field_name("body") or next((c for c in node.children if c.type in ("block", "statement_block", "compound_statement", "statements")), None)
            inside = [source.of(s).strip().rstrip(";") for s in statements(block)] if block else []
            line, end = node.start_point[0] + 1, node.end_point[0] + 1
            explained = any(line <= c.start <= end and len(c.text) > 8 for c in source.comments)
            name = re.search(r"catch\s*\(\s*(?:[\w.<>|\s]+\s)?(\w+)", source.of(node))
            if not explained and (not inside or all(re.match(r"\w+\.printStackTrace\(\)$", s) for s in inside)):
                yield Mark("swallowed-error", source.path, line, end, "The catch block is empty." if not inside else "It only prints the error and goes on.")
            elif len(inside) == 1 and name and inside[0] == f"throw {name[1]}":
                yield Mark("rethrow-only", source.path, line, end)


# rule -> (languages, pattern, whether tests count too). Matched on code without comments.
_PATTERNS: List[Tuple[str, set, str, bool]] = [
    ("same-compare", {"python", *C_LIKE}, r"(?<![\w.\])*/%+-])([A-Za-z_][\w.]*(?:\[\w+\])?)\s*(?:===?|!==?|<|>)\s*\1(?![\w.(\[*/%+-])(?!\s*[*/%+-])", False),
    ("literal-is", {"python"}, r"\bis (?:not )?(?:\"[^\"\n]*\"|'[^'\n]*'|\d+)(?=\s*(?::|\band\b|\bor\b|\)|$))", True),
    ("assert-tuple", {"python"}, r"(?m)^\s*assert\s*\([^()\n]+,\s*[frb]?[\"'][^\n]*[\"']\s*\)\s*$", True),
    ("sql-text", {"python"}, r"(?s)\.(?:execute|executemany|executescript|raw)\(\s*r?f(?P<q>\"\"\"|'''|\"|')(?:(?!(?P=q)).)*?\b(?:SELECT|INSERT|UPDATE|DELETE)\b(?:(?!(?P=q)).)*?\b(?:WHERE|VALUES|SET|LIKE)\b(?:(?!(?P=q)|\{).)*\{", False),
    ("sql-text", {"python"}, r"\.execute\(\s*[\"'][^\"'\n]*\b(?:WHERE|VALUES)\b[^\"'\n]*[\"']\s*(?:%\s*[\w(]|\+\s*\w|\.format\()", False),
    ("sql-text", SCRIPT, r"\.(?:query|execute|raw)\(\s*`[^`]*\b(?:WHERE|VALUES|SET)\b[^`]*\$\{", False),
    ("sql-text", {"java", "php", "csharp", "go"}, r"(?:executeQuery|execute|query|Query|Exec|SqlCommand)\(\s*\"[^\"\n]*\b(?:WHERE|VALUES)\b[^\"\n]*[\"']?\"\s*[+.]\s*\$?\w", False),
    ("shell-text", {"python"}, r"\bsubprocess\.\w+\([^\n]*?\bshell\s*=\s*True|\bos\.system\(\s*(?:f[\"']|[^\"')]*\+|\w+\s*\))", False),
    ("shell-text", SCRIPT, r"\b(?:child_process\.)?exec(?:Sync)?\(\s*`[^`]*\$\{", False),
    ("eval", {"python"}, r"(?<![\w.])(?:eval|exec)\(\s*(?!compile\(|[\"')])", False),
    ("eval", SCRIPT, r"(?<![\w.])eval\(|\bnew Function\(", False),
    ("raw-html", {*SCRIPT, "html", "vue", "svelte"}, r"dangerouslySetInnerHTML|\.innerHTML\s*\+?=\s*(?![\"'`]{2}|[\"'][^\"'$]*[\"']\s*;)|\bv-html=|document\.write\(", False),
    ("unsafe-load", {"python"}, r"\bpickle\.loads?\(|\byaml\.load\((?![^)\n]*Safe)", False),
    ("no-tls-check", {"python"}, r"\bverify\s*=\s*False\b|ssl\._create_unverified_context", False),
    ("no-tls-check", {*SCRIPT, "go"}, r"rejectUnauthorized\s*:\s*false|InsecureSkipVerify\s*:\s*true|NODE_TLS_REJECT_UNAUTHORIZED", False),
    ("memory-unsafe", {"c", "cpp"}, r"(?<![\w.>])(?:gets|strcpy|strcat|sprintf|vsprintf)\s*\(", False),
    ("debug-left", SCRIPT, r"\bconsole\.log\(|(?m:^\s*debugger;?\s*$)", False),
    ("loose-type", {"typescript", "tsx"}, r"\bas any\b|:\s*any\b(?!\w)", False),
    ("crash-on-error", {"rust"}, r"\.unwrap\(\)", False),
    ("crash-on-error", {"kotlin"}, r"\w!!", False),
    ("todo", {"rust"}, r"\b(?:todo|unimplemented)!\(", False),
    ("boolean-detour", {"python"}, r"\breturn True if [^\n]+ else False\b|\bif [^\n:]+:\s*\n\s*return True\s*\n\s*(?:else:\s*\n\s*)?return False\b", False),
    ("boolean-detour", C_LIKE, r"\?\s*true\s*:\s*false\b|\bif\s*\([^\n]+\)\s*\{\s*return true;?\s*\}\s*(?:else\s*\{\s*)?return false", False),
]  # fmt: skip


def _patterns(source: Source) -> Iterator[Mark]:
    test = in_tests(source.path)
    script = re.search(r"(^|/)(scripts?|bin|tools|cli|examples?)/", source.path) or source.text.startswith("#!")
    for rule, languages, pattern, everywhere in _PATTERNS:
        if source.language not in languages or test and not everywhere:
            continue
        if rule == "debug-left" and (script or not re.search(r"\b(document|window|useState|useEffect)\b|</\w|/>", source.text)):
            continue  # on a server, the console is the log
        code = source.code if rule in ("sql-text", "shell-text", "assert-tuple", "unsafe-load") else source.bare
        for m in re.finditer(pattern, code, re.M):
            if rule == "crash-on-error" and "#[cfg(test)]" in source.code[: m.start()]:
                continue
            if rule == "same-compare" and source.language in ("c", "cpp") and (re.search(r"(typename|class)\s*$", code[: m.start()]) or "!=" in m[0]):
                continue  # `template<typename T> T f()`, and `x != x`, which asks whether a number is none
            if rule == "sql-text" and re.search(r"\bIN\s*\(\s*\{\w+\}\s*\)[^{]*$", m[0] + code[m.end() : m.end() + 40].split("\n")[0], re.I):
                continue  # a row of question marks
            line = source.line_at(m.start() + len(m[0]) - len(m[0].lstrip()), code)
            yield Mark(rule, source.path, line, source.line_at(m.end(), code))
    if not test:
        for number, line in enumerate(source.lines, 1):
            if len(line) < 2_000 and _EMOJI.search(line) and re.search(r"\b(print|console\.\w+|log(?:ger|ging)?\.\w+|echo|println!?|Printf?|Println)\b\s*[(!\"']", line):
                yield Mark("emoji-log", source.path, number, number)
            elif len(line) < 2_000 and re.search(r"@ts-(ignore|nocheck)|# type: ignore\s*$", line):
                yield Mark("loose-type", source.path, number, number)
            if len(line) < 2_000 and has_secret(line) and not re.search(r"example|placeholder|your[-_ ]|xxx|<|\.\.\.|dummy|fake|sample", line, re.I):
                yield Mark("secret", source.path, number, number)


# ---- imports -------------------------------------------------------------------------------------


def _imports(project: Project, source: Source, packages: Packages) -> Iterator[Mark]:
    path, language = source.path, source.language
    whole = Counter(re.findall(r"[A-Za-z_$][\w$]*", source.code))
    every = {p.rsplit(".", 1)[0] for p in project.repo.paths} | set(project.repo.paths)
    told: set = set()
    for item, files in project.graph.imports.get(path, ()):
        line = source.lines[item.line - 1] if 0 < item.line <= len(source.lines) else ""
        end = item.line
        while end < len(source.lines) and source.code_lines[item.line - 1].count("(") and ")" not in "".join(source.code_lines[item.line - 1 : end]):
            end += 1
        module = item.module
        indent = len(line) - len(line.lstrip())
        above = next((x for x in reversed(source.code_lines[: item.line - 1]) if x.strip() and len(x) - len(x.lstrip()) < indent), "") if indent else ""
        guarded = "TYPE_CHECKING" in above or re.match(r"\s*(try|except|if|elif|else)\b", above) or re.search(r"\btry\s*:\s*(\n\s*)*$", "\n".join(source.code_lines[max(0, item.line - 6) : item.line - 1])) or "noqa" in line
        if language == "python":
            passes_on = source.name == "__init__.py" or "__all__" in source.code or path.endswith(".pyi")
            for local in {module.split(".")[0] if original == "" and "." in module and local == module.split(".")[-1] else local for local, original in item.names.items()}:
                if local != "*" and whole[local] <= sum(local in i.names or i.module.split(".")[-1] == local for i, _ in project.graph.imports[path] if i.line == item.line) \
                        and not passes_on and "noqa" not in line and module != "__future__":  # fmt: skip
                    if whole[local] == 1 or whole[local] == source.code_lines[item.line - 1].count(local) and source.code.count(local) == source.code_lines[item.line - 1].count(local):
                        yield Mark("unused-import", path, item.line, end, f"`{local}` is not used.")
            if files or guarded:
                continue
            if module.startswith("."):
                base = posixpath.dirname(path)
                for _ in range(len(module) - len(module.lstrip(".")) - 1):
                    base = posixpath.dirname(base)
                target = posixpath.normpath(posixpath.join(base, module.lstrip(".").replace(".", "/")))
                exists = target in every or any(p.startswith(target + "/") for p in project.repo.paths) or target in (".", "")
                if not exists and not any(p.startswith(f"{target}.") for p in project.generated):
                    yield Mark("missing-file", path, item.line, end, f"There is no `{target}.py`.")
            elif packages.python_known and not re.match(r"(docs?|examples?)/", path) and not in_tests(path):
                top = module.split(".")[0]
                local = any(p.startswith(f"{top}/") or f"/{top}/" in p or p.endswith((f"/{top}.py", f"/{top}.pyi")) or p == f"{top}.py" for p in project.repo.paths)
                kit = known.role == "hardware" if (known := knowledge.describe(top)) else False
                on_board = kit and re.search(knowledge.ON_BOARD, source.code)  # comes with the Python on the board, or with ROS
                if packages.ros and (kit or any(not f or path.startswith(f + "/") for f in packages.ros)) or on_board:
                    continue
                if top and top not in knowledge.STDLIB["python"] and not local and top.lower() not in packages.own and not packages.declares_python(module):
                    if (path, top) not in told:
                        told.add((path, top))
                        brought = packages.brings_python(module)
                        yield Mark("indirect-package" if brought else "undeclared-package", path, item.line, end, f"`{top}` is not in the dependencies{', only in the lock file' if brought else ''}.")
        elif language in SCRIPT or language in ("vue", "svelte"):
            for local, original in item.names.items():
                react = local == "React" or original == ""
                if local != "*" and whole[local] == 1 and not react and not re.search(r"\bexport\b", line) and language != "vue" and language != "svelte":
                    yield Mark("unused-import", path, item.line, item.line, f"`{local}` is not used.")
            if files:
                continue
            clean = re.sub(r"[?#].*$", "", module)
            if clean.startswith("."):
                target = posixpath.normpath(posixpath.join(posixpath.dirname(path), clean))
                stem = re.sub(r"\.[cm]?[jt]sx?$", "", target)
                there = {target, stem, f"{target}/index", f"{stem}/index"} & every or any(p.startswith((f"{stem}.", f"{target}/package.json")) for p in project.generated)
                built = re.search(r"(^|/)(dist|build|generated|__generated__|\.next|types)(/|$)", target)
                if not there and not built and not target.startswith("..") and not (project.root / target).exists():
                    yield Mark("missing-file", path, item.line, item.line, f"There is no `{target}`.")
            elif re.match(r"^(@[\w-]+/)?[\w.-]+(/|$)", clean) and not clean.startswith(("@/", "~/")):
                name = node_package(clean)
                known = packages.declares_node(path, name)
                if known is False and name.split("/")[0] not in knowledge.STDLIB["node"] and name not in packages.own and not _aliased(project, path, clean):
                    yield Mark("undeclared-package", path, item.line, item.line, f"`{name}` is not in package.json.")


def _aliased(project: Project, path: str, module: str) -> bool:
    """Bundlers and tsconfig may give this name a meaning of their own."""
    first = module.split("/")[0]
    configs = [s for p, s in project.sources.items() if re.search(r"(tsconfig|jsconfig|(vite|webpack|next|babel|jest|metro|rollup|astro|nuxt)\.config)[\w.]*$|\.babelrc$", posixpath.basename(p))]
    return any(re.search(rf"[\"']?{re.escape(first)}(/\*)?[\"']?\s*:", s.code) for s in configs) or any(first == p.split("/")[0] for p in project.repo.paths)


# ---- across files ------------------------------------------------------------------------------------


def _shape(source: Source, function: Function) -> Tuple[str, int]:
    """(a fingerprint of the body that ignores layout, comments and the names of local variables, its number of tokens)."""
    names: Dict[str, str] = {}
    called, tokens = set(), []
    for node in source.walk(function.body):
        if node.child_count and node.type not in ("string", "template_string", "string_literal", "interpreted_string_literal"):
            continue
        if "comment" in node.type:
            continue
        text = source.of(node)
        parent = node.parent
        if node.type == "identifier" and parent and parent.type not in ("call", "call_expression", "attribute", "member_expression", "keyword_argument"):
            text = names.setdefault(text, f"v{len(names)}")
        elif node.type == "identifier" and text in names:
            text = names[text]
        else:
            called.add(text)
        tokens.append(text)
    return hashlib.sha1("\0".join(tokens).encode()).hexdigest(), len(tokens)


def _duplicates(project: Project) -> Iterator[Mark]:
    groups: Dict[Tuple[str, str], List[Tuple[Source, Function]]] = defaultdict(list)
    for source in project.code:
        if in_tests(source.path) or source.language in ("html", "r") or project.by_tool(source):
            continue
        for function in source.functions:
            if function.end - function.start >= 4:
                shape, size = _shape(source, function)
                if size >= (40 if function.name else 120):
                    # Arduino programs cannot share a file, so a copy in another one is no mistake.
                    place = posixpath.dirname(source.path) if source.name.endswith((".ino", ".pde")) else ""
                    groups[source.language, shape + place].append((source, function))
    for places in groups.values():
        outer = [(s, f) for s, f in places if not any(o is not f and s2 is s and o.start <= f.start and f.end <= o.end for s2, o in places)]
        if len(outer) > 1:
            source, function = outer[0]
            others = tuple(f"{s.path}:{f.start}" for s, f in outer[1:])
            yield Mark("duplicate", source.path, function.start, function.end, f"`{function.name or 'This function'}` has the same body as {', '.join(others[:3])}.", others)


def _unused(project: Project, wiring: Wiring) -> Iterator[Mark]:
    words: Counter = Counter()
    for source in project.sources.values():
        words.update(set(re.findall(r"[A-Za-z_$][\w$]*", source.text)) if source.path not in project.graph.facts else re.findall(r"[A-Za-z_$][\w$]*", source.text))
    handlers = {r.handler for r in wiring.routes}
    library = any(p in project.sources for p in ("setup.py", "setup.cfg")) or "[project]" in getattr(project.sources.get("pyproject.toml"), "text", "")
    built = {(s.path, m) for s in project.code for m in re.findall(r"getattr\([^,\n]+,\s*f[\"'](\w+)\{", s.code)}  # names put together while running
    for node, symbol in enumerate(project.graph.symbols):
        if not symbol or symbol.kind not in ("function", "method") or words[symbol.name] != 1 or node in handlers:
            continue
        path = project.graph.files[node]
        source = project.sources[path]
        if source.language not in ("python", *SCRIPT) or in_tests(path) or project.by_tool(source) or symbol.name.startswith("__") or symbol.name in ("main", "constructor", "render", "default", "generate_launch_description"):
            continue
        if any(symbol.name.startswith(start) and (len(start) > 2 or path == file) for file, start in built):
            continue
        head = "\n".join(source.lines[symbol.start - 1 : symbol.start + 1])
        in_object = re.match(r"\s*[\w$'\"]+\s*:", head) and source.language in SCRIPT  # a setting some library reads
        owner = project.graph.parent(node)
        shared = owner is not None and re.search(r"\bexport\b", source.lines[project.graph.symbols[owner].start - 1]) and source.language in SCRIPT
        if in_object or shared or re.search(r"^\s*@|\bexport\b|override|module\.exports", head, re.M) or library and not symbol.name.startswith("_"):
            continue
        parent = project.graph.parent(node)
        if parent is not None and (project.graph.out.get(parent) and any(e.kind == "inherit" for e in project.graph.out[parent]) or re.search(r"\(\s*\w|\bextends\b", project.graph.symbols[parent].signature)):
            continue  # a base class outside this project may call it, as with visitors and request handlers
        yield Mark("dead-code", path, symbol.start, symbol.end, f"`{symbol.name}` is defined here and never mentioned again.")


def _not_awaited(project: Project) -> Iterator[Mark]:
    graph = project.graph
    for source in project.code:
        if source.language != "python":
            continue
        for node in source.walk():
            if node.type != "expression_statement" or node.child_count != 1 or node.children[0].type != "call":
                continue
            called = source.of(node.children[0].child_by_field_name("function"))
            if not re.fullmatch(r"(self\.)?\w+", called):
                continue
            line = node.start_point[0] + 1
            holder = project.around(source.path, line)
            name = called.split(".")[-1]
            targets = [e.target for e in graph.out.get(holder, ()) if e.certain and graph.symbols[e.target] and graph.symbols[e.target].name == name]
            if targets and all(re.match(r"(@[^\n]*\s+)*async\b", graph.symbols[t].signature) for t in targets):
                yield Mark("not-awaited", source.path, line, line, f"`{name}` is an async function.")


# ---- the whole ------------------------------------------------------------------------------------------

MANY = 4  # the same small thing more often than this in one file is one finding


def review(project: Project, wiring: Wiring) -> List[dict]:
    packages, marks = Packages(project), []
    for source in project.code:
        for find in (_comments, _errors, _patterns):
            marks += find(source)
        marks += _functions(project, source)
        marks += _imports(project, source, packages)
    tools = {s.path for s in project.code if project.by_tool(s)}
    marks = [m for m in marks if m.file not in tools or RULES[m.rule].kind != "slop"]
    marks += [*_duplicates(project), *_not_awaited(project)]
    if len(project.graph.facts) > 2:  # in a snippet, the callers are simply not there
        marks += _unused(project, wiring)
    grouped: Dict[Tuple[str, str], List[Mark]] = defaultdict(list)
    for mark in dict.fromkeys(marks):
        grouped[mark.rule, mark.file].append(mark)
    found = []
    for (rule, _), group in grouped.items():
        group.sort(key=lambda m: m.line)
        if len(group) > MANY and RULES[rule].severity == "low":
            first = group[0]
            also = tuple(f"{m.file}:{m.line}" for m in group[1:])
            group = [first._replace(note=f"{len(group)} times in this file. {first.note}".strip(), also=also)]
        found += [_finding(project, m) for m in group]
    found.sort(key=lambda f: (SEVERITIES.index(f["severity"]), f["kind"] == "slop", in_tests(f["file"]), f["file"], f["line"]))
    for number, finding in enumerate(found, 1):
        finding["id"] = f"R{number}"
    return found


def _finding(project: Project, mark: Mark) -> dict:
    rule, source = RULES[mark.rule], project.sources[mark.file]
    end = min(max(mark.end, mark.line), len(source.lines))
    severity = "low" if in_tests(mark.file) and rule.severity == "medium" else rule.severity
    return {
        "rule": mark.rule, "title": rule.title, "kind": rule.kind, "severity": severity, "file": mark.file, "line": mark.line, "end": end,
        "level": "opinion" if rule.kind == "slop" else "likely", "note": mark.note, "why": rule.why, "instead": rule.instead, "also": list(mark.also[:30]), "code": excerpt(source, mark.line, end), "by": "rules",
        "where": (project.graph.label(project.around(mark.file, mark.line)).split(" (")[0] if mark.file in project.graph.facts else ""),
    }  # fmt: skip


def excerpt(source: Source, line: int, end: int, around: int = 2, most: int = 14) -> dict:
    """The lines of a finding with a little context. Lines that hold a key are not repeated."""
    first, last = max(1, line - around), min(len(source.lines), min(end, line + most) + around)
    return {"start": first, "lines": ["[a line with a key]" if has_secret(text) else text[:300] for text in source.lines[first - 1 : last]]}
