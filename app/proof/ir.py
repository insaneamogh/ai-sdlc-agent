"""One small language for many: turns the functions of a source file into plain tuples that `machine` can compute.

Expressions and statements are `(kind, line, ...)`. What has no counterpart becomes `("unknown", line, label, parts)`: later
steps treat it as a mystery that behaves the same in both versions of the code, and say that they did.
"""

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from app.codegraph.parser import language_of, syntax_tree

FUNCTIONS = {
    "function_definition", "function_declaration", "function_item", "method_definition", "method_declaration", "constructor_declaration", "method", "singleton_method",
    "generator_function_declaration", "local_function_statement", "init_declaration",
}  # fmt: skip
QUOTED = {"string", "string_literal", "interpreted_string_literal", "raw_string_literal", "template_string", "char_literal", "character_literal", "rune_literal", "encapsed_string", "line_string_literal", "concatenated_string", "interpolated_string_expression", "regex"}
CLASSES = {
    "class_definition", "class_declaration", "abstract_class_declaration", "class_specifier", "struct_specifier", "impl_item", "class", "module", "object_declaration", "record_declaration",
    "struct_declaration", "trait_item", "interface_declaration", "enum_declaration", "object_definition", "trait_declaration",
}  # fmt: skip
LAMBDAS = {"lambda", "arrow_function", "function_expression", "lambda_expression", "closure_expression", "func_literal", "anonymous_function", "lambda_literal", "anonymous_function_creation_expression", "generator_function", "anonymous_method_expression"}
BLOCKS = {"block", "statement_block", "compound_statement", "function_body", "body_statement", "statement_list", "statements", "constructor_body", "then", "do", "else", "declaration_list", "block_body", "control_structure_body", "switch_block_statement_group"}
BINARY = {
    "binary_operator", "binary_expression", "binary", "boolean_operator", "additive_expression", "multiplicative_expression", "comparison_expression", "equality_expression", "conjunction_expression",
    "disjunction_expression", "range_expression", "infix_expression", "elvis_expression", "check_expression", "nil_coalescing_expression", "bitwise_operation",
}  # fmt: skip
WRAPPERS = {
    "parenthesized_expression", "parenthesized_statements", "await_expression", "await", "as_expression", "satisfies_expression", "non_null_expression", "expression_statement", "reference_expression", "checked_expression",
    "argument", "expression", "literal_value", "literal_element", "condition_clause", "else_clause", "value_argument", "async_block", "unsafe_block", "const_block",
    "navigation_expression_only", "else_branch", "primary_expression", "error_suppression_expression", "value_binding", "switch_expression_only", "constant_expression", "arrow_expression_clause", "default_expression_only", "by_ref", "case_pattern", "tuple_only",
}  # fmt: skip
IDENTIFIERS = {
    "identifier", "simple_identifier", "field_identifier", "variable_name", "constant", "type_identifier", "property_identifier", "name", "shorthand_property_identifier", "scoped_identifier",
    "qualified_identifier", "scoped_type_identifier", "namespace_identifier", "global_variable", "generic_function", "template_function", "generic_name", "scope_resolution", "qualified_name", "package_identifier",
    "generic_type", "predefined_type", "primitive_type", "class_constant_access_expression", "dependent_name", "template_type", "private_property_identifier", "undefined", "super", "base", "blank_identifier", "label_name", "type_descriptor",
    "simple_symbol", "bare_symbol",
}  # fmt: skip
ASSIGNS = {
    "assignment", "augmented_assignment", "assignment_expression", "augmented_assignment_expression", "compound_assignment_expr", "operator_assignment", "assignment_statement", "short_var_declaration",
    "named_expression", "reference_assignment_expression", "directly_assignable_assignment",
}  # fmt: skip
OPERATORS = {
    "===": "==", "!==": "!=", "is not": "isnot", "not in": "notin", "<>": "!=", "&&": "and", "||": "or", "~/": "//", "eq": "==",
}  # fmt: skip
COLLECTIONS = {
    "list": "list", "tuple": "tuple", "set": "set", "array": "list", "array_expression": "list", "tuple_expression": "tuple", "initializer_list": "list", "array_initializer": "list", "array_literal": "list",
    "expression_list": "tuple", "initializer_expression": "list", "pattern_list": "tuple", "tuple_pattern": "tuple", "array_pattern": "tuple", "list_pattern": "tuple", "left_assignment_list": "tuple", "right_assignment_list": "tuple", "array_creation_expression": "list",
    "implicit_array_creation_expression": "list", "structured_binding_declarator": "tuple", "collection_expression": "list", "parenthesized_variable_designation": "tuple", "string_array": "list", "multi_variable_declaration": "tuple",
}  # fmt: skip
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "b": "\b", "f": "\f", "v": "\v", "a": "\a", "\\": "\\", "'": "'", '"': '"', "`": "`", "$": "$", "e": "\x1b"}


@dataclass
class Param:
    name: str
    type: str = ""
    default: Optional[tuple] = None
    kind: str = ""  # "", rest, named
    target: Optional[tuple] = None  # a pattern such as `{a, b}`


@dataclass
class Function:
    name: str
    owner: str
    params: List[Param]
    body: tuple
    line: int
    end: int
    language: str
    receiver: str = ""  # what the object is called inside: self, this or Go's own name for it
    returns: str = ""
    marks: str = ""  # decorators, annotations and modifiers
    text: str = ""
    words: frozenset = frozenset()  # names and numbers in the code, to notice what got lost on the way
    generator: bool = False

    @property
    def title(self) -> str:
        return f"{self.owner}.{self.name}" if self.owner else self.name


@dataclass
class Module:
    path: str
    language: str
    functions: Dict[str, Function] = field(default_factory=dict)
    constants: Dict[str, tuple] = field(default_factory=dict)
    fields: Dict[str, Dict[str, tuple]] = field(default_factory=dict)  # class -> field -> first value
    broken: bool = False
    watched: Optional[frozenset] = None  # names of functions and values that the change touches, see behaviour.watch
    unsure: set = field(default_factory=set)  # names at the top of the file that do not keep the value they get there


def unescape(text: str) -> str:
    def one(m) -> str:
        code = m[1]
        if code[0] in "xu":
            digits = code[1:].strip("{}")
            try:
                return chr(int(digits, 16))
            except (ValueError, OverflowError):
                return m[0]
        return _ESCAPES.get(code, "" if code == "\n" else m[0])

    return re.sub(r"\\(x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|.|\n)", one, text, flags=re.S)


class Lowering:
    def __init__(self, language: str, raw: bytes):
        self.language, self.raw = language, raw
        self.script = language in ("javascript", "typescript", "tsx")

    # ---- small helpers ----------------------------------------------------------

    def text(self, node) -> str:
        return self.raw[node.start_byte : node.end_byte].decode("utf-8", "replace") if node is not None else ""

    @staticmethod
    def leaves(node):
        """The smallest pieces of code, with a text in quotes as one piece."""
        todo = [node]
        while todo:
            at = todo.pop()
            if "comment" in at.type:
                continue
            if at.child_count and at.type not in QUOTED:
                todo += reversed(at.children)
            else:
                yield at

    def tokens(self, node) -> str:
        """The code without comments and layout."""
        return " ".join(t for t in map(self.text, self.leaves(node)) if t.strip())

    def words(self, node) -> frozenset:
        return frozenset(t for leaf in self.leaves(node) if leaf.type not in QUOTED and re.fullmatch(r"[A-Za-z_]\w*", t := self.text(leaf)))

    @staticmethod
    def line(node) -> int:
        return node.start_point[0] + 1

    @staticmethod
    def kids(node) -> list:
        return [c for c in node.named_children if "comment" not in c.type and c.type not in ("attribute_list", "ERROR")]

    def f(self, node, *names):
        for name in names:
            found = node.child_by_field_name(name)
            if found is not None:
                return found
        return None

    def token(self, node) -> str:
        """The operator between or before the operands."""
        found = self.f(node, "operator", "op")
        if found is not None:
            return self.text(found)
        return " ".join(self.text(c) for c in node.children if not c.is_named and self.text(c) not in ("(", ")", ",", ";", "{", "}"))

    def unknown(self, node, parts=None) -> tuple:
        words = "".join(self.text(c) for c in node.children if not c.is_named)[:40]
        return ("unknown", self.line(node), f"{node.type}{words}" if node.child_count else self.text(node)[:80], tuple(self.e(c) for c in (self.kids(node) if parts is None else parts)[:40]))

    # ---- expressions ------------------------------------------------------------

    def e(self, node) -> tuple:
        if node is None:
            return ("const", 0, None)
        t, line = node.type, self.line(node)
        special = getattr(self, f"e_{t}", None)
        if special:
            return special(node)
        if t in IDENTIFIERS:
            return self.name(node)
        if t in WRAPPERS:
            inner = self.kids(node)
            return self.e(self.f(node, "value", "expression") or inner[0]) if inner else self.unknown(node)
        if t in BINARY:
            return self.binary(node)
        if t in COLLECTIONS:
            return self.collection(node, COLLECTIONS[t])
        if t in LAMBDAS:
            return self.function_value(node)
        if t in ASSIGNS:
            return ("assignx", line, self.assign(node))
        if t in BLOCKS:
            return ("block", line, self.body(node))
        if t.startswith("if") or t.startswith("match") or t.startswith("when") or t in ("switch_expression", "case", "return_expression", "break_expression", "continue_expression", "for_expression", "while_expression", "loop_expression", "unless", "return", "raise_expression", "throw_expression", "begin"):
            return ("block", line, self.valued((self.s(node),)))
        return self.unknown(node)

    def name(self, node) -> tuple:
        text = re.sub(r"\s+", "", self.text(node))
        if node.type in ("generic_function", "template_function", "generic_name", "generic_type", "template_type"):
            text = re.sub(r"::<.*|<.*", "", text)
        if node.type in ("simple_symbol", "bare_symbol"):
            return ("const", self.line(node), text.lstrip(":"))
        text = text.lstrip("$") if self.language == "php" else text
        text = text.replace("::", ".").lstrip(".") if "::" in text else text
        if text in ("undefined", "nil", "NULL", "nullptr", "None", "null"):
            return ("const", self.line(node), None)
        if text in ("true", "false", "True", "False", "TRUE", "FALSE"):
            return ("const", self.line(node), text.lower() == "true")
        parts = text.split(".")
        out = ("var", self.line(node), parts[0])
        for part in parts[1:]:
            out = ("attr", self.line(node), out, part, False)
        return out

    def e_generic_function(self, node) -> tuple:  # Rust: `x.sum::<i32>()`
        inner = self.f(node, "function", "name")
        return self.e(inner) if inner is not None and inner.type not in ("identifier", "scoped_identifier") else self.name(node)

    def e_type_assertion_expression(self, node) -> tuple:  # Go: x.(int)
        return ("typed", self.line(node), self.e(self.f(node, "operand")), self.text(self.f(node, "type")))

    def e_instanceof_expression(self, node) -> tuple:
        kids = self.kids(node)
        found = ("isa", self.line(node), self.e(self.f(node, "left") or kids[0]), self.text(self.f(node, "right") or kids[1]))
        name = self.f(node, "name")
        return ("and", self.line(node), found, ("block", self.line(node), (("assign", self.line(node), self.target(name), found[2]), ("value", self.line(node), ("const", self.line(node), True))))) if name is not None else found

    def e_method_reference(self, node) -> tuple:
        kids = self.kids(node)
        word = self.text(node).split("::")[-1].strip()
        return ("ref", self.line(node), self.e(kids[0]), word)

    def number(self, node) -> tuple:
        text = self.text(node).replace("_", "").replace("'", "").lower()
        line = self.line(node)
        if text.startswith(("0x", "-0x")):
            return ("const", line, int(re.sub(r"[ul]+$", "", text), 16))
        kind = re.search(r"(f32|f64|[iu](?:8|16|32|64|128|size)|[uljn]+|[fdm])$", text)
        body = text[: kind.start()] if kind else text
        try:
            if body.startswith(("0b", "0o")):
                return ("const", line, int(body, 0))
            if re.fullmatch(r"\d+", body) and not (kind and kind[1] in ("f", "d", "f32", "f64")):
                if len(body) > 1 and body[0] == "0" and self.language in ("c", "cpp", "java", "go", "php"):
                    return ("const", line, int(body, 8))
                return ("const", line, int(body))
            value = float(body)
            return ("const", line, int(value) if self.script and value.is_integer() and abs(value) < 2**53 else value)
        except ValueError:
            return self.unknown(node, [])

    e_integer = e_float = e_number = e_int_literal = e_float_literal = e_decimal_integer_literal = e_hex_integer_literal = e_octal_integer_literal = e_binary_integer_literal = number
    e_decimal_floating_point_literal = e_integer_literal = e_number_literal = e_real_literal = e_long_literal = e_unsigned_literal = e_hex_literal = e_bin_literal = e_float_literal

    def constant(self, node) -> tuple:
        return ("const", self.line(node), self.text(node).lower() in ("true",) if self.text(node).lower() in ("true", "false") else None)

    e_true = e_false = e_none = e_null = e_nil = e_boolean = e_boolean_literal = e_null_literal = e_unit_expression = e_undefined = constant

    def e_this(self, node) -> tuple:
        return ("var", self.line(node), "this")

    e_this_expression = e_this

    def e_self(self, node) -> tuple:
        return ("var", self.line(node), "self")

    e_self_expression = e_self

    def e_instance_variable(self, node) -> tuple:
        return ("attr", self.line(node), ("var", self.line(node), "self"), self.text(node).lstrip("@"), False)

    e_class_variable = e_instance_variable

    def string(self, node) -> tuple:
        """A text, or a text with values inside."""
        line, raw = self.line(node), self.text(node)
        parts, last = [], None
        holes = [c for c in node.named_children if c.type in ("interpolation", "template_substitution", "variable_name", "interpolated_expression", "line_string_expression", "string_interpolation") or self.language == "php" and c.type not in ("string_content", "escape_sequence", "string_value", "heredoc_body")]
        prefix = re.match(r"(?:[A-Za-z@$]{0,3}#*)(\"\"\"|'''|\"|'|`)|<<<", raw)
        is_raw = bool(re.match(r"[a-zA-Z]*[rR][a-zA-Z]*#*[\"']|@\"", raw)) or raw[:1] == "`" and not self.script or self.language in ("php", "ruby") and raw[:1] == "'"
        start = node.start_byte + (len(prefix[0]) if prefix else 0)
        end = node.end_byte - (len(prefix[1] or "") if prefix else 0) - (len(re.match(r"r(#*)", raw)[1]) if self.language == "rust" and raw[:2] == "r#" else 0)

        def plain(a: int, b: int) -> None:
            piece = self.raw[a:b].decode("utf-8", "replace")
            if piece:
                parts.append(("const", line, piece if is_raw else unescape(re.sub(r"\{\{", "{", re.sub(r"\}\}", "}", piece)) if holes and self.language == "python" else piece)))

        for hole in holes:
            plain(start, hole.start_byte)
            inner = hole if hole.type == "variable_name" or self.language == "php" else next((c for c in self.kids(hole)), None)
            style = next((self.text(c) for c in hole.children if c.type in ("format_specifier", "interpolation_format_clause")), "")
            value = self.e(inner)
            parts.append(("format", line, value, style.lstrip(":")) if style else value)
            start = hole.end_byte
        plain(start, end)
        if not holes:
            last = parts[0][2] if parts else ""
            if "b" in raw[: raw.find(prefix[1]) if prefix and prefix[1] else 0].lower() and self.language == "python":
                return ("const", line, last.encode("utf-8", "replace"))
            return ("const", line, last)
        return ("fmt", line, tuple(parts))

    e_string = e_template_string = e_string_literal = e_interpreted_string_literal = e_raw_string_literal = e_encapsed_string = e_interpolated_string_expression = e_verbatim_string_literal = e_line_string_literal = e_multiline_string_literal = e_multi_line_string_literal = string

    def e_concatenated_string(self, node) -> tuple:
        return ("fmt", self.line(node), tuple(self.e(c) for c in self.kids(node)))

    e_chained_string = e_concatenated_string

    def char(self, node) -> tuple:
        text = unescape(re.sub(r"^[bLuU]?'|'$", "", self.text(node)))
        return ("char", self.line(node), ord(text[0]) if text else 0)

    e_char_literal = e_character_literal = e_rune_literal = char

    def e_regex(self, node) -> tuple:
        return ("unknown", self.line(node), self.text(node), ())

    def binary(self, node) -> tuple:
        kids, line = self.kids(node), self.line(node)
        left, right = self.f(node, "left", "lhs", "start"), self.f(node, "right", "rhs", "end")
        if left is None or right is None or left == right:
            if len(kids) < 2:
                if node.type == "range_expression":
                    return ("range", line, self.e(kids[0]) if kids and self.text(node)[:2] != ".." else None, self.e(kids[0]) if kids and self.text(node)[:2] == ".." else None, "..=" in self.text(node))
                return self.unknown(node)
            left, right = kids[0], kids[-1]
        op = re.sub(r"\s+", " ", self.token(node)).strip()
        if self.script and op in ("==", "!="):
            op = "loose" + op
        op = OPERATORS.get(op, op)
        if op in ("..", "..=", "...", "..<", "until"):
            inclusive = op == "..=" or op == ".." and self.language in ("ruby", "kotlin", "scala") or op == "..." and self.language == "swift"
            return ("range", line, self.e(left), self.e(right), inclusive)
        if op == "downTo":
            return ("call", line, ("var", line, "downTo"), (self.e(left), self.e(right)), ())
        if op == "and" or op == "or":
            return (op, line, self.e(left), self.e(right))
        if op in ("??", "?:"):
            return ("coalesce", line, self.e(left), self.e(right))
        if self.language == "php" and op == ".":
            return ("fmt", line, (self.e(left), self.e(right)))
        if op == "instanceof":
            return ("isa", line, self.e(left), self.text(right))
        if op == "=~":
            return ("unknown", line, op, (self.e(left), self.e(right)))
        return ("bin", line, op, self.e(left), self.e(right))

    def e_comparison_operator(self, node) -> tuple:
        """`a < b <= c`, and `not in`."""
        operands, ops, word = self.kids(node), [], ""
        for child in node.children:
            if child.is_named and "comment" not in child.type:
                if word:
                    ops.append(word.strip())
                word = ""
            elif "comment" not in child.type:
                word += f" {self.text(child)}"
        out, line = None, self.line(node)
        for i, op in enumerate(ops[: len(operands) - 1]):
            op = re.sub(r"\s+", " ", op)
            one = ("bin", line, OPERATORS.get(op, op), self.e(operands[i]), self.e(operands[i + 1]))
            out = one if out is None else ("and", line, out, one)
        return out or self.unknown(node)

    def unary(self, node) -> tuple:
        op, line = self.token(node), self.line(node)
        value = self.f(node, "argument", "operand") or (self.kids(node) or [None])[-1]
        if op in ("++", "--"):
            return self.update(node)
        inner = self.e(value)
        if op in ("!", "not"):
            return ("not", line, inner)
        if op == "-":
            return ("const", line, -inner[2]) if inner[0] == "const" and type(inner[2]) in (int, float) else ("neg", line, inner)
        if op in ("+", "*", "&", "&mut", "&&", "^", "<-", "&mut "):
            return inner
        return ("typeof", line, inner) if op == "typeof" else ("unknown", line, op, (inner,))

    e_unary_operator = e_unary_expression = e_unary = e_unary_op_expression = e_prefix_unary_expression = e_pointer_expression = e_not_operator = e_prefix_expression = e_postfix_unary_expression = unary

    def update(self, node) -> tuple:
        value = self.f(node, "argument", "operand") or self.kids(node)[0]
        op = "+" if "++" in self.text(node)[:2] + self.text(node)[-2:] else "-"
        return ("step", self.line(node), self.target(value), op, self.text(node)[:2] in ("++", "--"))

    e_update_expression = e_inc_statement = e_dec_statement = update

    def e_postfix_expression(self, node) -> tuple:
        return self.update(node) if self.text(node)[-2:] in ("++", "--") else self.e(self.kids(node)[0])

    def e_conditional_expression(self, node) -> tuple:
        kids = self.kids(node)
        if self.language == "python" and len(kids) == 3:
            return ("cond", self.line(node), self.e(kids[1]), self.e(kids[0]), self.e(kids[2]))
        test, yes, no = self.f(node, "condition"), self.f(node, "consequence", "body"), self.f(node, "alternative")
        if test is None or no is None:
            return self.unknown(node)
        return ("cond", self.line(node), self.e(test), self.e(yes) if yes is not None else self.e(test), self.e(no))

    e_ternary_expression = e_conditional = e_conditional_expression

    def member(self, node) -> tuple:
        whole = self.f(node, "object", "operand", "value", "argument", "expression", "scope") or (self.kids(node) or [None])[0]
        part = self.f(node, "attribute", "property", "field", "name", "suffix") or self.kids(node)[-1]
        safe = "?." in self.text(node)[whole.end_byte - node.start_byte :][:4] or "?->" in self.text(node)
        owner = self.e(whole)
        if owner == ("var", owner[1], "this"):
            pass
        return ("attr", self.line(node), owner, self.text(part).lstrip("$.?!"), safe)

    e_attribute = e_member_expression = e_field_access = e_selector_expression = e_field_expression = e_member_access_expression = e_navigation_expression = e_nullsafe_member_access_expression = e_scoped_property_access_expression = member

    def e_conditional_access_expression(self, node) -> tuple:  # C#: a?.B
        kids = self.kids(node)
        inner = self.kids(kids[1])
        return ("attr", self.line(node), self.e(kids[0]), self.text(inner[0]) if inner else self.text(kids[1]).strip("?."), True)

    def index(self, node) -> tuple:
        line, kids = self.line(node), self.kids(node)
        whole = self.f(node, "value", "object", "array", "operand", "argument", "expression") or kids[0]
        rest = [c for c in kids if c.start_byte >= whole.end_byte]
        rest = [x for c in rest for x in (self.kids(c) if c.type in ("subscript_argument_list", "bracketed_argument_list", "indexing_suffix", "value_arguments") else [c])]
        if not rest:
            return self.unknown(node)
        one = rest[0]
        if one.type == "slice":
            return self.slice(line, whole, one)
        where = self.e(one)
        if where[0] == "range":
            return ("slice", line, self.e(whole), where[2], ("bin", line, "+", where[3], ("const", line, 1)) if where[4] else where[3], None)
        if len(rest) > 1 and self.language == "ruby":
            return ("slice", line, self.e(whole), where, ("bin", line, "+", where, self.e(rest[1])), None)
        if len(rest) > 1:
            return ("index", line, self.e(whole), ("list", line, tuple(self.e(r) for r in rest), "tuple"))
        return ("index", line, self.e(whole), where)

    e_subscript = e_subscript_expression = e_array_access = e_index_expression = e_element_access_expression = e_element_reference = e_indexing_expression = index

    def slice(self, line: int, whole, node) -> tuple:
        parts, at = [None, None, None], 0
        for child in node.children:
            if not child.is_named and self.text(child) == ":":
                at += 1
            elif child.is_named and at < 3:
                parts[at] = self.e(child)
        return ("slice", line, self.e(whole), *parts)

    def e_slice_expression(self, node) -> tuple:  # Go
        lo, hi = self.f(node, "start"), self.f(node, "end")
        return ("slice", self.line(node), self.e(self.f(node, "operand")), self.e(lo) if lo else None, self.e(hi) if hi else None, None)

    def collection(self, node, kind: str) -> tuple:
        if node.type.endswith("array_creation_expression") and self.language != "php":
            value = self.f(node, "value") or next((c for c in self.kids(node) if "initializer" in c.type), None)
            if value is not None:
                return self.e(value)
            size = next((x for c in node.named_children if c.type in ("dimensions_expr",) for x in self.kids(c)), None)
            return ("blank", self.line(node), self.e(size), self.text(self.f(node, "type"))) if size is not None else self.unknown(node)
        kids = self.kids(node)
        if self.language == "php" and any(c.type == "array_element_initializer" and c.named_child_count == 2 for c in kids):
            return ("dict", self.line(node), tuple((self.e(self.kids(c)[0]), self.e(self.kids(c)[1])) for c in kids if c.named_child_count == 2))
        if node.type == "array_expression" and ";" in [self.text(c) for c in node.children]:
            return ("repeat", self.line(node), self.e(kids[0]), self.e(kids[1]))
        if node.type == "expression_list" and len(kids) == 1:
            return self.e(kids[0])
        if self.language in ("ruby", "go") and node.type in ("expression_list",):
            kind = "tuple"
        items = tuple(self.e(self.kids(c)[0] if c.type == "array_element_initializer" else c) for c in kids)
        return ("list", self.line(node), items, kind)

    def dictionary(self, node) -> tuple:
        pairs, line = [], self.line(node)
        for child in self.kids(node):
            key, value = self.f(child, "key"), self.f(child, "value")
            if child.type in ("shorthand_property_identifier", "shorthand_property_identifier_pattern"):
                pairs.append((("const", line, self.text(child)), self.e(child)))
            elif child.type in ("spread_element", "dictionary_splat", "hash_splat_argument"):
                pairs.append((None, self.e(self.kids(child)[0])))
            elif child.type in FUNCTIONS:
                pairs.append((("const", line, self.text(self.f(child, "name"))), self.function_value(child)))
            elif key is None:
                return self.unknown(node)
            else:
                named = key.type in ("property_identifier", "hash_key_symbol") or key.type == "identifier" and self.script
                pairs.append((("const", line, self.text(key).rstrip(":")) if named else self.e(self.kids(key)[0] if key.type == "computed_property_name" else key), self.e(value) if value is not None else ("var", line, self.text(key))))
        return ("dict", line, tuple(pairs))

    e_dictionary = e_object = e_hash = dictionary

    def e_spread_element(self, node) -> tuple:
        return ("spread", self.line(node), self.e(self.kids(node)[0]))

    e_list_splat = e_splat_argument = e_variadic_unpacking = e_spread_expression = e_variadic_argument = e_spread_element

    def e_composite_literal(self, node) -> tuple:  # Go
        kind, body, line = self.text(self.f(node, "type")), self.f(node, "body"), self.line(node)
        items, pairs = [], []
        for child in self.kids(body):
            if child.type == "keyed_element":
                key, value = self.kids(child)[:2]
                inner = self.kids(key)[0] if key.type == "literal_element" and key.named_child_count else key
                name = ("const", line, self.text(inner)) if inner.type in ("identifier", "field_identifier") and not kind.startswith("map") else self.e(key)
                pairs.append((name, self._element(value, kind)))
            else:
                items.append(self._element(child, kind))
        if kind.startswith("map") or pairs:
            made = ("dict", line, tuple(pairs))
            return made if kind.startswith("map") else ("object", line, kind, made)
        return ("list", line, tuple(items), "list") if kind.startswith("[") else ("object", line, kind, ("list", line, tuple(items), "list"))

    def _element(self, node, kind: str) -> tuple:
        inner = self.kids(node)[0] if node.type == "literal_element" and node.named_child_count else node
        if inner.type == "literal_value":
            return ("list", self.line(node), tuple(self._element(c, "") for c in self.kids(inner)), "list")
        return self.e(inner)

    def e_struct_expression(self, node) -> tuple:  # Rust
        pairs = []
        for child in self.kids(self.f(node, "body")):
            if child.type == "shorthand_field_initializer":
                pairs.append((("const", self.line(node), self.text(child)), self.e(self.kids(child)[0])))
            elif self.f(child, "value") is not None:
                pairs.append((("const", self.line(node), self.text(self.f(child, "field", "name"))), self.e(self.f(child, "value"))))
            else:
                pairs.append((None, self.e(self.kids(child)[0])))
        return ("object", self.line(node), self.text(self.f(node, "name")), ("dict", self.line(node), tuple(pairs)))

    def comprehension(self, node) -> tuple:
        kind = {"list_comprehension": "list", "set_comprehension": "set", "dictionary_comprehension": "dict", "generator_expression": "gen"}[node.type]
        body, clauses = self.f(node, "body"), []
        for child in self.kids(node):
            if child.type == "for_in_clause":
                clauses.append(("for", self.target(self.f(child, "left")), self.e(self.f(child, "right"))))
            elif child.type == "if_clause":
                clauses.append(("if", self.e(self.kids(child)[0])))
        value = (self.e(self.f(body, "key")), self.e(self.f(body, "value"))) if kind == "dict" else self.e(body)
        return ("comp", self.line(node), kind, value, tuple(clauses))

    e_list_comprehension = e_set_comprehension = e_dictionary_comprehension = e_generator_expression = comprehension

    def function_value(self, node) -> tuple:
        params = self.params(self.f(node, "parameters", "parameter", "declarator") or next((c for c in node.named_children if c.type in ("lambda_parameters", "block_parameters")), None))
        body = self.f(node, "body")
        if body is None:
            rest = [c for c in self.kids(node) if c.type not in ("lambda_parameters", "block_parameters", "lambda_capture_specifier", "abstract_function_declarator")]
            if node.type == "lambda_literal":
                return ("lambda", self.line(node), tuple(params) or (Param("it"),), self.last_value(tuple(self.s(c) for c in rest)))
            body = rest[-1] if rest else None
        inside = self.body(body) if body is not None and body.type in BLOCKS else (("return", self.line(node), self.e(body)),) if body is not None else ()
        if self.language in ("rust", "ruby", "kotlin", "scala", "swift"):
            inside = self.last_value(inside)
        return ("lambda", self.line(node), tuple(params), inside)

    def e_block(self, node) -> tuple:
        if self.language == "ruby":
            return self.function_value(node)
        return ("block", self.line(node), self.body(node))

    def e_do_block(self, node) -> tuple:
        return self.function_value(node)

    def e_block_argument(self, node) -> tuple:  # Ruby: map(&:to_s)
        inner = self.kids(node)
        if inner and inner[0].type == "simple_symbol":
            line = self.line(node)
            return ("lambda", line, (Param("it"),), (("return", line, ("call", line, ("attr", line, ("var", line, "it"), self.text(inner[0]).lstrip(":"), False), (), ())),))
        return self.e(inner[0]) if inner else self.unknown(node)

    def arguments(self, node) -> Tuple[tuple, tuple]:
        plain, named = [], []
        for child in self.kids(node) if node is not None else ():
            if child.type in ("keyword_argument", "pair") and (self.language in ("python", "ruby")):
                key = self.f(child, "name", "key")
                named.append((self.text(key).strip(":"), self.e(self.f(child, "value"))))
            elif child.type in ("argument", "value_argument"):
                inner = self.kids(child)
                label = self.f(child, "name") or (inner[0] if len(inner) == 2 else None)
                (named.append((self.text(label).strip(":"), self.e(inner[-1]))) if label is not None and len(inner) > 1 else plain.append(self.e(inner[-1])) if inner else None)
            elif child.type == "dictionary_splat":
                named.append(("**", self.e(self.kids(child)[0])))
            else:
                plain.append(self.e(child))
        return tuple(plain), tuple(named)

    def call(self, node) -> tuple:
        line = self.line(node)
        args = self.f(node, "arguments")
        block = self.f(node, "block")
        if args is not None and args.type == "generator_expression":
            plain, named = (self.e(args),), ()
        else:
            if args is None:
                args = next((c for c in node.named_children if c.type in ("argument_list", "arguments", "value_arguments", "call_suffix")), None)
                if args is not None and args.type == "call_suffix":
                    more = [c for c in self.kids(args) if c.type in ("annotated_lambda", "lambda_literal")]
                    args = next((c for c in self.kids(args) if c.type == "value_arguments"), None)
                    block = more[0] if more else None
            plain, named = self.arguments(args)
        for extra in ([block] if block is not None else []) + [c for c in node.named_children if c.type == "annotated_lambda"]:
            plain += (self.e(self.kids(extra)[0] if extra.type == "annotated_lambda" else extra),)
        owner = self.f(node, "object", "scope", "receiver")
        name = self.f(node, "name", "method")
        if name is not None:  # Java, PHP and Ruby keep the two apart
            word = self.text(name).lstrip("$")
            safe = "&." in self.text(node)[: name.end_byte - node.start_byte] or "?->" in self.text(node)[: name.end_byte - node.start_byte]
            if self.language == "ruby" and word in ("raise", "puts", "print", "p") and owner is None:
                return ("raise", line, plain[0] if plain else None) if word == "raise" else ("call", line, ("var", line, "print"), plain, named)
            called = ("attr", line, self.e(owner), word, safe) if owner is not None else ("var", line, word)
            if self.language == "ruby" and owner is not None and args is None and not plain:
                return ("get", line, called)
            return ("call", line, called, plain, named)
        function = self.f(node, "function", "constructor", "type") or next(iter(self.kids(node)), None)
        if function is None:
            return self.unknown(node)
        if self.language == "cpp" and function.type == "template_function" and self.text(self.f(function, "name")).endswith("_cast") and plain:
            return ("cast", line, self.text(self.f(function, "arguments")).strip("<> "), plain[0])
        if function.type in ("primitive_type", "sized_type_specifier", "array_type", "slice_type", "map_type") and plain:
            return ("cast", line, self.text(function), plain[0])
        if self.language == "go" and self.text(function) in ("make", "new"):
            first = args.named_children[0] if args.named_child_count else None
            return ("blank", line, plain[1] if len(plain) > 1 else ("const", line, 0), self.text(first))
        if self.language == "go" and self.text(function) in ("int", "int64", "int32", "float64", "float32", "string", "byte", "rune", "uint", "uint64", "uint8", "uint32", "int8", "int16", "uint16") and plain:
            return ("cast", line, self.text(function), plain[0])
        return ("call", line, self.e(function), plain, named)

    e_call = e_call_expression = e_invocation_expression = e_function_call_expression = e_method_invocation = e_member_call_expression = e_scoped_call_expression = e_method_call = e_function_call = e_nullsafe_member_call_expression = e_command = call

    def e_type_conversion_expression(self, node) -> tuple:
        return ("cast", self.line(node), self.text(self.f(node, "type")), self.e(self.f(node, "operand")))

    def cast(self, node) -> tuple:
        return ("cast", self.line(node), self.text(self.f(node, "type")), self.e(self.f(node, "value") or self.kids(node)[-1]))

    e_cast_expression = e_type_cast_expression = cast

    def new(self, node) -> tuple:
        line, kind = self.line(node), self.f(node, "type", "constructor") or next(iter(self.kids(node)), None)
        plain, named = self.arguments(self.f(node, "arguments") or next((c for c in node.named_children if c.type in ("argument_list", "arguments")), None))
        extra = self.f(node, "initializer")
        body = next((c for c in node.named_children if c.type == "class_body"), None)
        if body is not None:
            return self.unknown(node, [])
        return ("new", line, re.sub(r"<.*", "", self.text(kind), flags=re.S).strip(), plain, named, self.e(extra) if extra is not None else None)

    e_object_creation_expression = e_new_expression = e_instance_expression = new

    def e_implicit_object_creation_expression(self, node) -> tuple:
        plain, named = self.arguments(self.f(node, "arguments"))
        return ("new", self.line(node), "", plain, named, None)

    def e_compound_literal_expression(self, node) -> tuple:
        kind = self.text(self.f(node, "type"))
        return ("new", self.line(node), re.sub(r"<.*", "", kind), (), (), self.e(self.f(node, "value")))

    def e_try_expression(self, node) -> tuple:  # Rust: x?
        return ("try", self.line(node), self.e(self.kids(node)[0]))

    def e_macro_invocation(self, node) -> tuple:
        """`vec![1, 2]` and friends: the text between the brackets is read again as code."""
        name, line = self.text(self.f(node, "macro")), self.line(node)
        tokens = next((c for c in node.named_children if c.type == "token_tree"), None)
        inner = self.text(tokens)[1:-1] if tokens is not None else ""
        wrapped = f"fn f() {{ m({inner}); }}" if ";" not in inner else f"fn f() {{ m([{inner}]); }}"
        root = syntax_tree("x.rs", wrapped.encode())
        if root.has_error:
            return ("unknown", line, f"{name}!({' '.join(inner.split())[:120]})", ())
        again = Lowering("rust", wrapped.encode())
        called = next(iter(again.body(again.f(again.kids(root)[0], "body"))))
        args = tuple(_at(a, line) for a in called[2][3])
        if name == "vec":
            return args[0] if ";" in inner else ("list", line, args, "list")
        if name in ("format", "println", "print", "eprintln", "write", "writeln", "panic", "unreachable", "todo"):
            if name in ("write", "writeln") and args:
                return ("call", line, ("attr", line, args[0], "write", False), (_format(args[1:], line),), ())
            text = _format(args, line)
            return ("raise", line, ("call", line, ("var", line, "panic"), (text,), ())) if name in ("panic", "unreachable", "todo") else text if name == "format" else ("call", line, ("var", line, "print"), (text,), ())
        if name in ("assert", "debug_assert") and args:
            return ("block", line, (("assert", line, args[0]),))
        if name in ("assert_eq", "debug_assert_eq", "assert_ne") and len(args) > 1:
            return ("block", line, (("assert", line, ("bin", line, "!=" if name.endswith("ne") else "==", args[0], args[1])),))
        return ("call", line, ("var", line, f"{name}!"), args, ())

    def e_yield(self, node) -> tuple:
        inner = self.kids(node)
        return ("yield", self.line(node), self.e(inner[0]) if inner else ("const", self.line(node), None), "from" in self.text(node)[:12])

    e_yield_expression = e_yield

    def e_throw_expression(self, node) -> tuple:
        return ("raise", self.line(node), self.e(self.kids(node)[0]))

    def e_let_condition(self, node) -> tuple:  # Rust: if let Some(x) = y
        return ("matches", self.line(node), self.e(self.f(node, "value")), self.pattern(self.f(node, "pattern")))

    def e_let_chain(self, node) -> tuple:
        out = None
        for part in self.kids(node):
            out = self.e(part) if out is None else ("and", self.line(node), out, self.e(part))
        return out or self.unknown(node)

    def e_sequence_expression(self, node) -> tuple:
        return ("block", self.line(node), tuple(("expr", self.line(c), self.e(c)) for c in self.kids(node)))

    e_comma_expression = e_sequence_expression

    def e_sizeof_expression(self, node) -> tuple:
        return ("unknown", self.line(node), self.text(node), ())

    # ---- patterns -----------------------------------------------------------------

    def pattern(self, node) -> tuple:
        """(kind, ...) of what a value is compared with in `match`, `case` or `if let`."""
        if node is None:
            return ("any",)
        t, kids = node.type, self.kids(node)
        if t in ("match_pattern", "case_pattern", "captured_pattern", "ref_pattern", "mut_pattern", "reference_pattern", "pattern", "constant_pattern", "switch_label", "when_condition", "when_entry_condition") and kids:
            return self.pattern(kids[-1] if t in ("mut_pattern", "reference_pattern", "ref_pattern") else kids[0])
        if self.text(node) == "_":
            return ("any",)
        if t in ("or_pattern", "union_pattern"):
            return ("either", tuple(self.pattern(c) for c in kids))
        if t == "tuple_struct_pattern":
            return ("made", self.text(self.f(node, "type")).split("::")[-1], tuple(self.pattern(c) for c in kids[1:]))
        if t in ("tuple_pattern", "list_pattern", "slice_pattern"):
            return ("tuple", tuple(self.pattern(c) for c in kids))
        if t == "range_pattern":
            text = self.text(node)
            return ("within", self.e(kids[0]) if kids else None, self.e(kids[-1]) if len(kids) > 1 else None, "=" in text or "..." in text)
        if t in ("identifier", "simple_identifier", "dotted_name") and re.fullmatch(r"[a-z_]\w*", self.text(node)) and self.language in ("rust", "python", "scala"):
            return ("bind", self.text(node))
        if t in ("identifier", "scoped_identifier") and self.text(node).split("::")[-1] == "None":
            return ("same", ("const", self.line(node), None))
        if t in ("struct_pattern", "class_pattern", "declaration_pattern", "recursive_pattern", "type_pattern", "as_pattern"):
            return ("unknown", " ".join(self.text(node).split()), tuple(sorted(set(re.findall(r"\b[a-z_]\w*\b", self.text(node))))))
        return ("same", self.e(node))

    # ---- statements ---------------------------------------------------------------

    def body(self, node) -> tuple:
        """The statements of a block. In Rust, Kotlin and Ruby the last one is its value."""
        if node is None:
            return ()
        if node.type not in BLOCKS and not node.type.endswith("_block") and node.type not in ("ensure", "rescue", "program", "source_file", "translation_unit", "compilation_unit", "module"):
            return (self.s(node),)
        kids = self.kids(node)
        if node.type == "body_statement" and any(c.type in ("rescue", "ensure") for c in kids):
            return (self.ruby_rescue(node, kids),)
        out = []
        for i, child in enumerate(kids):
            if child.type in BLOCKS and node.type in ("function_body", "constructor_body", "block", "control_structure_body", "block_body") and len(kids) == 1:
                return self.body(child)
            if self.language == "rust" and i == len(kids) - 1 and node.type == "block" and child.type not in ("expression_statement", "let_declaration", "empty_statement", "macro_definition") and child.type not in FUNCTIONS:
                out.append(("value", self.line(child), self.e(child)))
            else:
                out.append(self.s(child))
        return tuple(out)

    def valued(self, body: tuple) -> tuple:
        """An `if` or `match` that stands where a value is wanted: the last expression of each branch is that value."""
        if not body:
            return body
        last = body[-1]
        if last[0] == "expr":
            last = ("value", *last[1:])
        elif last[0] == "if":
            last = (*last[:3], self.valued(last[3]), self.valued(last[4]))
        elif last[0] == "match":
            last = (*last[:3], tuple((p, g, self.valued(b)) for p, g, b in last[3]), last[4])
        elif last[0] in ("scope", "many"):
            last = (*last[:2], self.valued(last[2]))
        elif last[0] == "tryexcept":
            last = (*last[:2], self.valued(last[2]), tuple((k, n, self.valued(b)) for k, n, b in last[3]), *last[4:])
        return (*body[:-1], last)

    def last_value(self, body: tuple) -> tuple:
        """What a body without `return` gives back: its last expression."""
        if not body:
            return body
        last = body[-1]
        if last[0] == "value" or last[0] == "expr" and self.language != "rust":
            return (*body[:-1], ("return", last[1], last[2]))
        if last[0] == "if" and (self.language in ("ruby", "scala", "rust")):
            return (*body[:-1], ("if", last[1], last[2], self.last_value(last[3]), self.last_value(last[4])))
        if last[0] == "match" and self.language in ("ruby", "scala", "rust"):
            return (*body[:-1], ("match", last[1], last[2], tuple((p, g, self.last_value(b)) for p, g, b in last[3]), last[4]))
        if last[0] in ("assign", "aug") and self.language == "ruby":
            return (*body, ("return", last[1], last[2] if last[0] == "assign" else last[3]))
        if last[0] == "tryexcept" and self.language == "ruby":
            return (*body[:-1], (*last[:2], self.last_value(last[2]), tuple((k, n, self.last_value(b)) for k, n, b in last[3]), *last[4:]))
        return body

    def target(self, node) -> tuple:
        if node is None:
            return ("var", 0, "_")
        if node.type in ("object_pattern",):
            names = []
            for child in self.kids(node):
                value = self.f(child, "value", "left") or child
                inner = value if value.type != "assignment_pattern" else self.f(value, "left")
                default = self.f(child, "right") or (self.f(value, "right") if value.type == "assignment_pattern" else None)
                if child.type == "rest_pattern":
                    names.append(("*", self.target(self.kids(child)[0]), None))
                else:
                    names.append((self.text(self.f(child, "key", "left") or child), self.target(inner), self.e(default) if default is not None else None))
            return ("fields", self.line(node), tuple(names))
        if node.type in ("rest_pattern", "list_splat_pattern", "splat_parameter", "rest_assignment"):
            return ("spread", self.line(node), self.target(self.kids(node)[0]))
        if node.type in COLLECTIONS and node.type != "array_creation_expression":
            kids = self.kids(node)
            return self.target(kids[0]) if len(kids) == 1 and node.type in ("expression_list", "left_assignment_list") and self.language != "ruby" else ("list", self.line(node), tuple(self.target(c) for c in kids), "tuple")
        if node.type in ("mut_pattern", "variable_declaration", "reference_pattern", "ref_pattern", "assignment_pattern", "pointer_declarator", "reference_declarator", "array_declarator") and self.kids(node):
            return self.target(self.f(node, "declarator", "left") or self.kids(node)[-1 if node.type != "assignment_pattern" else 0])
        out = self.e(node)
        return out if out[0] in ("var", "attr", "index", "list", "slice") or out[0] == "call" and self.language == "rust" else ("var", self.line(node), self.text(node))

    def assign(self, node) -> tuple:
        left, right, line = self.f(node, "left", "name"), self.f(node, "right", "value"), self.line(node)
        if left is None:
            kids = self.kids(node)
            left, right = kids[0], kids[-1]
        if right is None:
            return ("pass", line)  # `x: int` without a value
        op = self.f(node, "operator")
        op = self.text(op) if op is not None else next((self.text(c) for c in node.children if not c.is_named and self.text(c).endswith("=")), "=")
        if op in ("=", ":="):
            return ("assign", line, self.target(left), self.e(right), node.type == "short_var_declaration")
        return ("aug", line, OPERATORS.get(op[:-1], op[:-1]), self.target(left), self.e(right))

    def declared(self, node) -> tuple:
        """`let a = 1, b`, `int a = 1, b;` and `var a, b = 1, 2`."""
        out, line, kind = [], self.line(node), self.text(self.f(node, "type"))
        for child in self.kids(node):
            if child.type in ("variable_declarator", "init_declarator", "var_spec", "const_spec", "variable_declaration", "declarator"):
                names = child.children_by_field_name("name") or [self.f(child, "declarator", "pattern") or self.kids(child)[0]]
                value = self.f(child, "value")
                if value is None and child.type == "variable_declaration":
                    out.append(self.declared(child))
                    continue
                if value is None and self.language == "csharp" and len(self.kids(child)) > 1:
                    value = self.kids(child)[-1]
                own = self.text(self.f(child, "type")) or kind
                if value is None:
                    first = names[0]
                    size = self.f(first, "size") if first.type == "array_declarator" else None
                    values = ("blank", line, self.e(size) if size is not None else ("const", line, 0), f"[]{own}" if size is not None else own) if not self.script else ("const", line, None)
                    out += [("assign", line, self.target(n), values, True) for n in names]
                elif len(names) > 1:
                    out.append(("assign", line, ("list", line, tuple(self.target(n) for n in names), "tuple"), self.e(value), True))
                elif value.type in ("initializer_list", "argument_list") and own:
                    made = self.arguments(value)[0] if value.type == "argument_list" else ()
                    out.append(("assign", line, self.target(names[0]), ("new", line, re.sub(r"<.*", "", own, flags=re.S).strip(), made, (), self.e(value) if value.type == "initializer_list" else None), True))
                else:
                    given = self.e(value)
                    out.append(("assign", line, self.target(names[0]), ("cast", line, own, given) if self._number_type(own) else given, True))
            elif child.type in ("identifier", "array_declarator", "pointer_declarator") and self.language in ("c", "cpp") and child != self.f(node, "type"):
                size = self.f(child, "size")
                out.append(("assign", line, self.target(child), ("blank", line, self.e(size) if size is not None else ("const", line, 0), f"[]{kind}" if size is not None else kind), True))
            elif child.type in ("var_spec_list",):
                out.append(self.declared(child))
            elif child.type == "function_declarator":
                return ("pass", line)
        return out[0] if len(out) == 1 else ("many", line, tuple(out))

    def _number_type(self, kind: str) -> bool:
        return bool(re.fullmatch(r"(const )?(int|long|short|byte|char|float|double|Integer|Long|Double|int64|int32|float64|float32|long long|size_t|uint|decimal|bool|boolean)", kind.strip()))

    def s(self, node) -> tuple:
        t, line = node.type, self.line(node)
        special = getattr(self, f"s_{t}", None)
        if special:
            return special(node)
        if t in ASSIGNS:
            return self.assign(node)
        if t in ("lexical_declaration", "variable_declaration", "local_variable_declaration", "declaration", "var_declaration", "const_declaration", "local_declaration_statement", "field_declaration", "property_declaration", "let_declaration"):
            if t == "let_declaration":
                value, pattern = self.f(node, "value"), self.f(node, "pattern")
                other = self.f(node, "alternative")
                if other is not None:
                    return ("if", line, ("matches", line, self.e(value), self.pattern(pattern)), (), self.body(other))
                kind = self.text(self.f(node, "type"))
                given = self.e(value) if value is not None else ("const", line, None)
                return ("assign", line, self.target(pattern), ("cast", line, kind, given) if kind and value is not None else given, True)
            if t == "property_declaration" and self.language in ("kotlin", "swift", "scala"):
                kids = self.kids(node)
                name = next((c for c in kids if c.type in ("variable_declaration", "multi_variable_declaration", "pattern", "identifier")), None)
                rest = [c for c in kids if name is not None and c.start_byte >= name.end_byte and c.type not in ("type_annotation", "type")]
                value = self.f(node, "value") or (rest[-1] if rest else None)
                first = self.kids(name)[0] if name is not None and name.type in ("variable_declaration", "pattern") and self.kids(name) else name
                return ("assign", line, self.target(first), self.e(value) if value is not None else ("const", line, None), True)
            return self.declared(node)
        if t in ("expression_statement", "statement_expression") and self.kids(node):
            inner = self.kids(node)[0]
            if inner.type == "string" and self.language == "python":
                return ("pass", line)
            return self.s(inner)
        if t in FUNCTIONS:
            made = self.function(node, "")
            return ("def", line, made) if made else ("pass", line)
        if t in BLOCKS or t.endswith("_block") and t not in ("do_block", "async_block"):
            return ("scope", line, self.body(node)) if self.language != "ruby" else ("many", line, self.body(node))
        if t in ("empty_statement", "pass_statement", "import_statement", "import_from_statement", "use_declaration", "global_statement", "nonlocal_statement", "type_alias_declaration", "interface_declaration", "comment", "using_declaration", "class_definition", "class_declaration", "attribute_item", "php_tag"):
            return ("pass", line) if t not in ("nonlocal_statement", "global_statement") else ("outer", line, tuple(self.text(c) for c in self.kids(node)))
        out = self.e(node)
        if out[0] == "assignx":
            return out[2]
        if out[0] == "block" and len(out[2]) == 1:
            return out[2][0]
        if out[0] == "raise":
            return out
        return ("expr", line, out)

    def branch(self, node) -> tuple:
        test = self.f(node, "condition")
        kids = self.kids(node)
        if test is None:
            test = kids[0]
        yes = self.f(node, "consequence", "body")
        if yes is None:
            yes = next((c for c in kids if c.start_byte >= test.end_byte), None)
        others = node.children_by_field_name("alternative")
        if not others:
            others = [c for c in kids if c.start_byte >= (yes or test).end_byte and c.type not in ("simple_identifier",)]
        no: tuple = ()
        for other in reversed(others):
            if other.type in ("elif_clause", "elsif", "else_if_clause"):
                no = ((("if", self.line(other), self.e(self.f(other, "condition") or self.kids(other)[0]), self.body(self.f(other, "consequence", "body") or self.kids(other)[-1]), no)),)
                more = self.f(other, "alternative")
                if more is not None:
                    no = (self.branch(other),)
            elif other.type in ("else_clause", "else"):
                inner = self.f(other, "body") or (other if other.type == "else" and self.language == "ruby" else self.kids(other)[0] if self.kids(other) else None)
                no = self.body(inner)
            else:
                no = self.body(other)
        start = self.f(node, "initializer")
        out = ("if", self.line(node), self.e(test), self.body(yes), no)
        return ("scope", self.line(node), (self.s(start), out)) if start is not None and self.language in ("go", "cpp") else out

    s_if_statement = s_if_expression = s_if = s_elsif = branch

    def s_unless(self, node) -> tuple:
        _, line, test, yes, no = self.branch(node)
        return ("if", line, ("not", line, test), yes, no)

    def s_if_modifier(self, node) -> tuple:
        return ("if", self.line(node), self.e(self.f(node, "condition")), self.body(self.f(node, "body")), ())

    def s_unless_modifier(self, node) -> tuple:
        return ("if", self.line(node), ("not", self.line(node), self.e(self.f(node, "condition"))), self.body(self.f(node, "body")), ())

    def s_while_statement(self, node) -> tuple:
        other = self.f(node, "alternative")
        return ("while", self.line(node), self.e(self.f(node, "condition") or self.kids(node)[0]), self.body(self.f(node, "body") or self.kids(node)[-1]), self.body(self.f(other, "body")) if other is not None else ())

    s_while_expression = s_while = s_while_modifier = s_while_statement

    def s_until(self, node) -> tuple:
        _, line, test, body, other = self.s_while_statement(node)
        return ("while", line, ("not", line, test), body, other)

    def s_loop_expression(self, node) -> tuple:
        return ("while", self.line(node), ("const", self.line(node), True), self.body(self.f(node, "body")), ())

    def s_do_statement(self, node) -> tuple:
        return ("dowhile", self.line(node), self.e(self.f(node, "condition") or self.kids(node)[-1]), self.body(self.f(node, "body") or self.kids(node)[0]))

    s_do_while_statement = s_do_statement

    def s_for_statement(self, node) -> tuple:
        line, body = self.line(node), self.f(node, "body") or self.kids(node)[-1]
        if self.language == "python":
            other = self.f(node, "alternative")
            return ("for", line, self.target(self.f(node, "left")), self.e(self.f(node, "right")), self.body(body), self.body(self.f(other, "body")) if other is not None else ())
        if self.language == "go":
            head = next((c for c in self.kids(node) if c != body), None)
            if head is None:
                return ("while", line, ("const", line, True), self.body(body), ())
            if head.type == "range_clause":
                left, right = self.f(head, "left"), self.e(self.f(head, "right"))
                names = tuple(self.target(c) for c in self.kids(left)) if left is not None else ()
                return ("for", line, ("list", line, names, "tuple") if len(names) == 2 else names[0] if names else ("var", line, "_"), ("call", line, ("var", line, "#pairs" if len(names) == 2 else "#keys"), (right,), ()), self.body(body), ())
            if head.type != "for_clause":
                return ("while", line, self.e(head), self.body(body), ())
            start, test, step = self.f(head, "initializer"), self.f(head, "condition"), self.f(head, "update")
            starts = [start] if start is not None else []
            steps = [step] if step is not None else []
        else:
            if self.language == "kotlin" or self.language == "swift":
                kids = self.kids(node)
                return ("for", line, self.target(self.kids(kids[0])[0] if kids[0].type == "variable_declaration" else kids[0]), self.e(kids[1]), self.body(body), ())
            starts = node.children_by_field_name("init") or node.children_by_field_name("initializer") or node.children_by_field_name("initialize")
            test = self.f(node, "condition")
            steps = node.children_by_field_name("update") or node.children_by_field_name("increment")
            starts, steps = [c for c in starts if c.is_named], [c for c in steps if c.is_named]
        if test is not None and test.type == "empty_statement":
            test = None
        test_ir = self.e(test) if test is not None else ("const", line, True)
        return ("cfor", line, tuple(self.s(c) for c in starts), test_ir, tuple(self.s(c) for c in steps), self.body(body))

    def s_for_each(self, node) -> tuple:
        line, body = self.line(node), self.f(node, "body") or self.kids(node)[-1]
        left, right = self.f(node, "left", "name", "declarator", "pattern"), self.f(node, "right", "value")
        kids = self.kids(node)
        if self.language == "php":
            value = self.kids(kids[1]) if kids[1].type == "pair" else [kids[1]]
            named = ("list", line, tuple(self.target(c) for c in value), "tuple") if len(value) == 2 else self.target(value[0])
            whole = self.e(kids[0])
            return ("for", line, named, ("call", line, ("var", line, "#pairs"), (whole,), ()) if len(value) == 2 else ("call", line, ("var", line, "#values"), (whole,), ()), self.body(body), ())
        if right is None and len(kids) >= 3:
            left, right = left or kids[-3], kids[-2]
        whole = self.e(right)
        if self.script and any(self.text(c) == "in" for c in node.children):
            whole = ("call", line, ("var", line, "#names"), (whole,), ())
        return ("for", line, self.target(left), whole, self.body(body), ())

    s_for_in_statement = s_enhanced_for_statement = s_for_range_loop = s_foreach_statement = s_for_each

    def s_for_expression(self, node) -> tuple:  # Rust
        return ("for", self.line(node), self.target(self.f(node, "pattern")), self.e(self.f(node, "value")), self.body(self.f(node, "body")), ())

    def s_for(self, node) -> tuple:  # Ruby
        kids = self.kids(self.f(node, "value"))
        return ("for", self.line(node), self.target(self.f(node, "pattern")), self.e(kids[0]), self.body(self.f(node, "body")), ())

    def s_return_statement(self, node) -> tuple:
        kids = self.kids(node)
        if node.type in ("break_expression", "continue_expression"):
            kids = [c for c in kids if c.type != "label"]
        value = self.e(kids[0]) if kids else ("const", self.line(node), None)
        if self.language == "ruby" and kids and kids[0].type == "argument_list":
            inner = self.kids(kids[0])
            value = self.e(inner[0]) if len(inner) == 1 else ("list", self.line(node), tuple(self.e(c) for c in inner), "list")
        return ("return", self.line(node), value)

    s_return_expression = s_return = s_return_statement

    def s_break_statement(self, node) -> tuple:
        label = next((self.text(c) for c in node.named_children if "label" in c.type or c.type == "identifier" and self.language != "rust"), "")
        kids = [c for c in self.kids(node) if "label" not in c.type and c.type != "identifier"] if node.type == "break_expression" else []
        return ("break" if "break" in node.type else "continue", self.line(node), label.strip("':"), self.e(kids[0]) if kids else None) if "break" in node.type else ("continue", self.line(node), label.strip("':"))

    s_continue_statement = s_break_expression = s_continue_expression = s_break_statement

    def s_control_transfer_statement(self, node) -> tuple:  # Swift
        word, line = self.text(node).split()[0], self.line(node)
        kids = self.kids(node)
        if word == "return":
            return ("return", line, self.e(kids[-1]) if kids else ("const", line, None))
        if word == "throw":
            return ("raise", line, self.e(kids[-1]))
        return ("break", line, "", None) if word == "break" else ("continue", line, "")

    def s_break(self, node) -> tuple:
        return ("break", self.line(node), "", None)

    def s_next(self, node) -> tuple:
        inner = self.kids(node)
        return ("return", self.line(node), self.e(self.kids(inner[0])[0])) if inner and self.kids(inner[0]) else ("continue", self.line(node), "")

    def s_labeled_statement(self, node) -> tuple:
        kids = self.kids(node)
        return ("label", self.line(node), self.text(self.f(node, "label") or kids[0]).strip(":'"), self.s(self.f(node, "body") or kids[-1]))

    def s_raise_statement(self, node) -> tuple:
        kids = self.kids(node)
        return ("raise", self.line(node), self.e(kids[0]) if kids else None)

    s_throw_statement = s_throw_expression = s_raise_statement

    def s_assert_statement(self, node) -> tuple:
        return ("assert", self.line(node), self.e(self.kids(node)[0]))

    def s_delete_statement(self, node) -> tuple:
        inner = self.kids(node)[0]
        return ("del", self.line(node), tuple(self.target(c) for c in (self.kids(inner) if inner.type == "expression_list" else [inner])))

    def s_with_statement(self, node) -> tuple:
        starts, body = [], self.body(self.f(node, "body"))
        for item in (x for c in self.kids(node) if c.type == "with_clause" for x in self.kids(c)):
            value = self.f(item, "value") or self.kids(item)[0]
            if value.type == "as_pattern":
                inner = self.kids(value)
                starts.append(("assign", self.line(node), self.target(self.kids(inner[-1])[0] if inner[-1].type == "as_pattern_target" else inner[-1]), ("enter", self.line(node), self.e(inner[0]))))
            else:
                given = self.e(value)
                if given[0] == "call" and given[2][0] in ("var", "attr") and given[2][-1 if given[2][0] == "var" else 3] == "suppress":
                    body = (("tryexcept", self.line(node), body, ((tuple(str(a[2] if a[0] == "var" else a[3]) for a in given[3] if a[0] in ("var", "attr")), "", ()),), (), ()),)
                else:
                    starts.append(("expr", self.line(node), given))
        return ("many", self.line(node), (*starts, *body))

    def s_try_statement(self, node) -> tuple:
        body, handlers, other, last = self.body(self.f(node, "body") or self.kids(node)[0]), [], (), ()
        starts = []
        for child in self.kids(node):
            if child.type == "resource_specification":
                starts = [("assign", self.line(r), self.target(self.f(r, "name")), self.e(self.f(r, "value"))) for r in self.kids(child) if self.f(r, "name") is not None]
            if child.type in ("except_clause", "catch_clause", "except_group_clause"):
                block = self.f(child, "body") or self.kids(child)[-1]
                head = " ".join(self.raw[child.start_byte : block.start_byte].decode("utf-8", "replace").split())
                names = re.findall(r"[A-Z][\w.]*", head)
                bound = re.search(r"\bas (\w+)" if self.language == "python" else r"\bas (\w+)|((?<!\w)\$?[a-z_]\w*)\s*\)?\s*:?$", head)
                name = next(g for g in bound.groups() if g).lstrip("$") if bound and head not in ("except:", "catch") else ""
                handlers.append((tuple(n.split(".")[-1] for n in names), "" if name in ("except", "catch") else name, self.body(block)))
            elif child.type == "else_clause":
                other = self.body(self.f(child, "body") or self.kids(child)[-1])
            elif child.type == "finally_clause":
                last = self.body(self.f(child, "body") or self.kids(child)[-1])
        return ("tryexcept", self.line(node), (*starts, *body), tuple(handlers), other, last)

    s_try_with_resources_statement = s_try_statement

    def ruby_rescue(self, node, kids) -> tuple:
        body = tuple(self.s(c) for c in kids if c.type not in ("rescue", "ensure", "else"))
        handlers, last = [], ()
        for child in kids:
            if child.type == "rescue":
                kinds = self.f(child, "exceptions")
                name = self.f(child, "variable")
                handlers.append((tuple(re.findall(r"[A-Z]\w*", self.text(kinds))) if kinds is not None else (), self.text(name).replace("=>", "").strip() if name is not None else "", self.body(self.f(child, "body"))))
            elif child.type == "ensure":
                last = self.body(child)
        return ("tryexcept", self.line(node), body, tuple(handlers), (), last)

    def s_begin(self, node) -> tuple:
        return self.ruby_rescue(node, self.kids(node))

    def s_switch(self, node) -> tuple:
        """switch, match, case and when: (test, guard, body), in order."""
        line = self.line(node)
        subject = self.f(node, "value", "condition", "subject")
        body = self.f(node, "body") or node
        cases, falls = [], self.language in ("javascript", "typescript", "tsx", "java", "c", "cpp", "php", "csharp")
        for case in self.kids(body):
            t = case.type
            if case == subject:
                continue
            if t in ("switch_case", "expression_case", "switch_default", "default_case", "case_statement", "default_statement", "switch_section", "switch_block_statement_group"):
                values = case.children_by_field_name("value")
                if t in ("switch_block_statement_group", "switch_section"):
                    labels = [c for c in case.named_children if c.type in ("switch_label", "case_switch_label", "default_switch_label", "constant_pattern")]
                    values = [x for c in labels for x in (self.kids(c) if c.type != "constant_pattern" else [c])]
                    inside = [c for c in self.kids(case) if c not in labels]
                elif t == "expression_case" and values:
                    values = self.kids(values[0]) if values[0].type == "expression_list" else values
                    inside = [c for c in self.kids(case) if c.start_byte >= values[-1].end_byte]
                else:
                    inside = [c for c in self.kids(case) if not values or c.start_byte >= values[-1].end_byte]
                rest = tuple(x for c in inside for x in (self.body(c) if c.type == "statement_list" else (self.s(c),)))
                cases.append((("either", tuple(("same", self.e(v)) for v in values)) if values else ("any",), None, rest))
            elif t in ("match_arm", "case_clause", "switch_rule", "switch_expression_arm", "match_conditional_expression", "match_default_expression", "when", "else", "when_entry"):
                falls = False
                pattern, value = self.f(case, "pattern"), self.f(case, "value", "consequence", "body", "return_expression")
                guard = self.f(case, "guard")
                kids = self.kids(case)
                if t == "match_arm":
                    guard = self.f(pattern, "condition")
                    test = self.pattern(self.kids(pattern)[0]) if self.kids(pattern) else ("any",)
                elif t == "when" and self.language == "ruby":
                    test = ("either", tuple(self.pattern(c) for c in case.children_by_field_name("pattern")))
                elif t == "else" or t == "match_default_expression":
                    test, value = ("any",), value or (case if t == "else" else kids[-1])
                elif t == "case_clause":
                    options = [c for c in kids if c.type == "case_pattern"]
                    test = self.pattern(options[0]) if len(options) == 1 else ("tuple", tuple(self.pattern(c) for c in options))
                    guard = self.kids(guard)[0] if guard is not None else None
                elif t == "when_entry":
                    options = [c for c in kids if c.type in ("when_condition",)] or case.children_by_field_name("condition")
                    test, value = ("either", tuple(self.pattern(c) for c in options)) if options else ("any",), kids[-1]
                else:
                    label = kids[0]
                    options = self.kids(label) if label.type in ("switch_label", "match_condition_list") else [label]
                    test, value = ("either", tuple(self.pattern(c) for c in options)) if options else ("any",), value or kids[-1]
                inside = self.body(value) if value is not None and (value.type in BLOCKS or value.type.endswith("_statement") or value.type == "else") else (("value", self.line(case), self.e(value)),) if value is not None else ()
                cases.append((test, self.e(guard) if guard is not None else None, inside))
        return ("match", line, self.e(subject) if subject is not None else None, tuple(cases), falls)

    s_switch_statement = s_expression_switch_statement = s_match_expression = s_match_statement = s_case = s_switch_expression = s_when_expression = s_type_switch_statement = s_switch

    def s_yield_statement(self, node) -> tuple:
        if self.language == "java" or self.language == "csharp":
            return ("value", self.line(node), self.e(self.kids(node)[0])) if self.language == "java" else ("expr", self.line(node), self.e_yield(node))
        return ("expr", self.line(node), self.e(self.kids(node)[0]))

    def s_update_expression(self, node) -> tuple:
        return ("expr", self.line(node), self.update(node))

    s_inc_statement = s_dec_statement = s_update_expression

    def s_defer_statement(self, node) -> tuple:
        return ("expr", self.line(node), ("unknown", self.line(node), "defer", (self.e(self.kids(node)[0]),)))

    # ---- functions and classes --------------------------------------------------------

    def params(self, node) -> List[Param]:
        out: List[Param] = []
        if node is None:
            return out
        if node.type in ("identifier", "implicit_parameter"):
            return [Param(self.text(node))]
        if node.type in ("abstract_function_declarator", "function_declarator"):
            return self.params(self.f(node, "parameters"))
        for child in self.kids(node):
            t = child.type
            kind = self.text(self.f(child, "type")).lstrip(": ") if t != "identifier" else ""
            default = self.f(child, "value", "default_value")
            if t in ("self_parameter", "receiver_parameter", "positional_separator", "keyword_separator"):
                continue
            if t in ("identifier", "simple_identifier", "implicit_parameter", "block_local_variable"):
                out.append(Param(self.text(child)))
            elif t == "typed_parameter":
                inner = self.kids(child)[0]
                out.append(Param(self.text(inner).lstrip("*"), kind, None, "rest" if inner.type == "list_splat_pattern" else "named" if inner.type == "dictionary_splat_pattern" else ""))
            elif t in ("list_splat_pattern", "rest_pattern", "splat_parameter", "variadic_parameter", "variadic_parameter_declaration", "spread_parameter"):
                word = self.f(child, "name") or self.kids(child)[-1]
                out.append(Param(re.findall(r"\w+", self.text(word))[-1] if re.findall(r"\w+", self.text(word)) else "", kind, None, "rest"))
            elif t == "dictionary_splat_pattern":
                out.append(Param(self.text(child).lstrip("*"), "", None, "named"))
            elif self.language == "go" and t == "parameter_declaration":
                names = child.children_by_field_name("name")
                out += [Param(self.text(n), kind) for n in names] or [Param("_", kind)]
            else:
                name = self.f(child, "name", "pattern", "declarator", "left")
                if name is not None and name.type == "rest_pattern":
                    out.append(Param(self.text(self.kids(name)[0]), kind, None, "rest"))
                    continue
                if name is not None and name.type in ("object_pattern", "array_pattern", "tuple_pattern"):
                    out.append(Param(f"#{len(out)}", kind, None, "", self.target(name)))
                    continue
                if t in ("object_pattern", "array_pattern", "tuple_pattern", "destructured_parameter"):
                    out.append(Param(f"#{len(out)}", "", None, "", self.target(child)))
                    continue
                words = re.findall(r"[A-Za-z_]\w*", self.text(name) if name is not None else self.text(child))
                extra = "[]" if name is not None and name.type == "array_declarator" or "dimensions" in [c.type for c in child.named_children] else ""
                if default is None and t in ("assignment_pattern",):
                    default = self.f(child, "right")
                pointer = "*" if name is not None and name.type == "pointer_declarator" else ""
                if words:
                    if name is None and self.language in ("kotlin", "swift", "scala"):
                        words, kind = words[:1], kind or re.sub(r"^[^:]*:\s*", "", self.text(child))
                    out.append(Param(words[-1] if name is not None else words[0], kind + pointer + extra, self.e(default) if default is not None else None))
        return out

    def function(self, node, owner: str) -> Optional[Function]:
        body = self.f(node, "body") or next((c for c in node.named_children if c.type in BLOCKS), None)
        if body is None:
            return None
        declarator = self.f(node, "declarator")
        name_node = self.f(node, "name")
        while declarator is not None and declarator.type != "function_declarator" and self.f(declarator, "declarator") is not None:
            declarator = self.f(declarator, "declarator")
        name = self.text(name_node) if name_node is not None else ""
        listed = self.f(node, "parameters") or next((c for c in node.named_children if c.type in ("function_value_parameters", "formal_parameters")), None)
        if declarator is not None:
            words = [w for w in re.split(r"::", re.sub(r"<.*?>", "", self.text(self.f(declarator, "declarator")))) if w]
            name, listed = (words[-1].strip("*& ") if words else ""), self.f(declarator, "parameters")
            owner = words[-2] if len(words) > 1 else owner
        params, receiver = self.params(listed), ""
        if self.language == "swift" and listed is None:
            for child in (c for c in node.named_children if c.type == "parameter"):
                words = [c for c in child.named_children if c.type == "simple_identifier"]
                kind = next((c for c in child.named_children if c.type != "simple_identifier"), None)
                params.append(Param(self.text(words[-1]) if words else "_", self.text(kind)))
        if self.language == "go" and self.f(node, "receiver") is not None:
            given = self.params(self.f(node, "receiver"))
            owner, receiver = (re.sub(r"\[.*|\*", "", given[0].type), given[0].name) if given else (owner, "")
        elif self.language == "python" and owner and params and params[0].name in ("self", "cls"):
            receiver = params.pop(0).name
        elif self.language == "rust" and listed is not None and any(c.type == "self_parameter" for c in listed.named_children):
            receiver = "self"
        elif self.language in ("ruby", "swift"):
            receiver = "self" if owner else ""
        elif self.language != "python" and self.language != "rust" and owner:
            receiver = "this"
        inside = self.body(body)
        if self.language in ("rust", "ruby", "scala"):
            inside = self.last_value(inside)
        elif body.type == "function_body" and body.named_child_count == 1 and self.kids(body) and self.kids(body)[0].type not in BLOCKS and self.text(body)[:1] == "=":
            inside = self.last_value(inside)  # Kotlin: fun f() = value
        head = self.raw[(node.parent.start_byte if node.parent is not None and node.parent.type == "decorated_definition" else node.start_byte) : body.start_byte].decode("utf-8", "replace")
        returns = self.text(self.f(node, "return_type", "result", "returns") or (self.f(node, "type")))
        return Function(name or "constructor", owner, params, inside, self.line(node), node.end_point[0] + 1, self.language, receiver, returns.lstrip(":-> "), head, self.tokens(node), self.words(node), _yields(inside))


def _at(ir, line: int):
    """The same piece of code, but on another line."""
    if isinstance(ir, tuple) and ir and isinstance(ir[0], str) and len(ir) > 1 and type(ir[1]) is int:
        return (ir[0], line, *(_at(x, line) for x in ir[2:]))
    return tuple(_at(x, line) for x in ir) if isinstance(ir, tuple) else ir


def _format(args: tuple, line: int) -> tuple:
    """Rust: `"{} is {name}"` with its values."""
    if not args or args[0][0] != "const" or not isinstance(args[0][2], str):
        return ("fmt", line, args)
    parts, rest, at = [], list(args[1:]), 0
    text = args[0][2].replace("{{", "\x01").replace("}}", "\x02")
    for m in re.finditer(r"\{(\w*)(?::([^}]*))?\}", text):
        parts.append(("const", line, text[at : m.start()].replace("\x01", "{").replace("\x02", "}")))
        value = rest.pop(0) if not m[1] and rest else args[1 + int(m[1])] if m[1].isdigit() and int(m[1]) + 1 < len(args) else ("var", line, m[1] or "_")
        parts.append(("format", line, value, m[2]) if m[2] else value)
        at = m.end()
    parts.append(("const", line, text[at:].replace("\x01", "{").replace("\x02", "}")))
    return ("fmt", line, tuple(p for p in parts if p[0] != "const" or p[2]))


def _sometimes(node) -> bool:
    """Whether this stands inside an `if` or a `try`, so that it may not happen."""
    while node.parent is not None:
        node = node.parent
        if node.type in ("try_statement", "if_statement", "except_clause", "else_clause", "with_statement", "for_statement"):
            return True
    return False


def _yields(body) -> bool:
    if isinstance(body, tuple):
        if body and body[0] == "yield":
            return True
        return not (body and body[0] in ("lambda", "def")) and any(_yields(x) for x in body)
    return False


def walk(ir):
    """Every piece of code in here, outside in."""
    if isinstance(ir, tuple):
        if ir and isinstance(ir[0], str) and len(ir) > 1 and type(ir[1]) is int:
            yield ir
        for x in ir:
            yield from walk(x)
    elif isinstance(ir, Function):
        yield from walk(ir.body)


def lower(path: str, text: str) -> Optional[Module]:
    """All functions of a file, or None when the language has no grammar here."""
    language = language_of(path)
    if language in ("vue", "svelte", "html"):
        language = "typescript" if language != "html" else "javascript"
    raw = text.encode("utf-8")
    root = syntax_tree(path, raw)
    if root is None or language in ("bash", "r"):
        return None
    low = Lowering(language, raw)
    out = Module(path, language, broken=root.has_error)

    def visit(node, owner: str, depth: int) -> None:
        for child in node.named_children:
            t = child.type
            if t in FUNCTIONS:
                made = _safe(lambda c=child: low.function(c, owner))
                if made:
                    key = made.title
                    if key in out.functions:  # the same name twice: overloads are told apart by what they take
                        key = f"{key}({', '.join(p.type or p.name for p in made.params)})"
                    out.functions[key] = made
                if depth < 6 and low.f(child, "body") is not None and low.language in ("python", "javascript", "typescript", "tsx"):
                    continue
            elif t in CLASSES:
                name = low.text(low.f(child, "name", "type") or next((c for c in child.named_children if "identifier" in c.type), None))
                name = re.sub(r"<.*", "", name, flags=re.S).split("::")[-1]
                visit(child, name, depth + 1)
            elif t in ("variable_declarator", "public_field_definition", "field_definition", "assignment_expression", "pair", "const_item", "static_item", "assignment", "const_spec", "var_spec", "const_element"):
                value, name = low.f(child, "value", "right"), low.f(child, "name", "property", "left", "key")
                word = low.text(name).split(".")[-1].strip("'\"$").lstrip("@")
                inner = value
                while inner is not None and inner.type in ("call_expression", "parenthesized_expression", "arguments", "await_expression") and inner.type not in LAMBDAS:
                    wrapped = [c for c in (low.kids(low.f(inner, "arguments")) if inner.type == "call_expression" and low.f(inner, "arguments") is not None else low.kids(inner)) if c.type in LAMBDAS or c.type == "call_expression"]
                    inner = wrapped[0] if wrapped else None
                if inner is not None and inner.type in LAMBDAS and re.fullmatch(r"[\w$]+", word):
                    made = _safe(lambda i=inner, w=word: _from_lambda(low, i, w, owner))
                    if made and made.title not in out.functions:
                        out.functions[made.title] = made
                elif value is not None and re.fullmatch(r"\w+", word):
                    given = _safe(lambda v=value: low.e(v))
                    if given:
                        (out.fields.setdefault(owner, {}) if owner else out.constants)[word] = given
                        if not owner and (_sometimes(child) or len(re.findall(rf"(?<![\w.]){re.escape(word)}\s*(?:(?:[-+*/|&%^]|\*\*|//|<<|>>|\?\?|:)?=(?![=>])|\+\+|--)|(?m:^\s*global\s.*\b{re.escape(word)}\b)", text)) > 1):
                            out.unsure.add(word)
                    if value.type in ("object", "class"):
                        visit(value, word if not owner else owner, depth + 1)
            elif t == "field_declaration" and owner:
                for one in child.named_children:
                    if one.type == "variable_declarator" and low.f(one, "value") is not None:
                        given = _safe(lambda o=one: low.e(low.f(o, "value")))
                        if given:
                            out.fields.setdefault(owner, {})[low.text(low.f(one, "name"))] = given
            elif depth < 12:
                visit(child, owner, depth + 1)

    visit(root, "", 0)
    return out


def _from_lambda(low: Lowering, node, name: str, owner: str) -> Function:
    _, line, params, body = low.function_value(node)
    start = node.parent if node.parent is not None and node.parent.type == "variable_declarator" else node
    body_node = low.f(node, "body")
    head = low.raw[start.start_byte : body_node.start_byte].decode("utf-8", "replace") if body_node is not None else ""
    return Function(name, owner, list(params), body, low.line(start), node.end_point[0] + 1, low.language, "this" if owner else "", low.text(low.f(node, "return_type")).lstrip(": "), head, low.tokens(node), low.words(node), _yields(body))


def _safe(make):
    try:
        return make()
    except (AttributeError, IndexError, TypeError, ValueError, KeyError, RecursionError):
        return None  # code this translator cannot follow is left out, never guessed
