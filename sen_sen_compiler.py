#!/usr/bin/env python3
"""
সেন (Sen) প্রোগ্রামিং ভাষা কম্পাইলার — সংস্করণ ১.০
Bengali-First Ultra-High-Level Programming Language Transpiled to ISO C11.

ব্যবহার:
  python3 sen_compiler.py run <file.sen>
  python3 sen_compiler.py emit-c <file.sen>
  python3 sen_compiler.py build <file.sen> [-o output_binary]
"""

import os
import re
import sys
import shutil
import tempfile
import subprocess
import unicodedata
from dataclasses import dataclass
from typing import List, Optional, Tuple, Any

# ============================================================================
# ১. লেক্সার এবং টোকেন সংজ্ঞা (Lexer & Tokenizer with Full Bengali Support)
# ============================================================================

BENGALI_TO_ASCII_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

KEYWORDS = {
    "ধরি": "LET",
    "স্থির": "CONST",
    "কাজ": "FN",
    "ফেরত": "RETURN",
    "যদি": "IF",
    "নতুবা_যদি": "ELIF",
    "নতুবা": "ELSE",
    "যতক্ষণ": "WHILE",
    "প্রতিটি": "FOR",
    "মধ্যে": "IN",
    "মিলন": "MATCH",
    "ক্ষেত্র": "CASE",
    "অন্যথা": "DEFAULT",
    "গঠন": "STRUCT",
    "সত্য": "TRUE",
    "মিথ্যা": "FALSE",
    "শূন্য": "NULL",
    "এবং": "AND",
    "অথবা": "OR",
    "নয়": "NOT",
    "বিরতি": "BREAK",
    "চলুক": "CONTINUE",
    "সি_যুক্ত": "C_INCLUDE",
    "সি_কোড": "C_CODE",
}

TYPE_MAP = {
    "পূর্ণসংখ্যা": "int64_t",
    "দশমিক": "double",
    "বাক্য": "const char*",
    "যুক্তি": "bool",
    "শূন্য": "void",
    "তালিকা": "SenList*",
}


def is_ident_start(ch: str) -> bool:
    return ch == "_" or ch.isalpha()


def is_ident_continue(ch: str) -> bool:
    if ch == "_" or ch.isalnum():
        return True
    # বাংলা কার-চিহ্ন, হসন্ত, অনুস্বার, বিসর্গ, চন্দ্রবিন্দু সমর্থন
    return unicodedata.category(ch).startswith("M")


def is_digit_char(ch: str) -> bool:
    return ("0" <= ch <= "9") or ("০" <= ch <= "৯")


def encode_c_ident(name: str) -> str:
    """বিশুদ্ধ ASCII আইডেন্টিফায়ার অপরিবর্তিত রাখে (C stdlib ইন্টারঅপের জন্য),
    এবং বাংলা আইডেন্টিফায়ারকে পোর্টেবল ISO C আইডেন্টিফায়ারে রূপান্তর করে।"""
    if name == "দেখাও":
        return "sen_print"
    if name == "দৈর্ঘ্য":
        return "sen_list_len"
    if name == "সংযোজন":
        return "sen_list_push"
    if all(ord(c) < 128 for c in name):
        return name
    hex_repr = name.encode("utf-8").hex()
    return f"_sen_{hex_repr} /* {name} */"


def encode_c_ident_clean(name: str) -> str:
    """কমেন্ট ছাড়া বিশুদ্ধ C আইডেন্টিফায়ার রিটার্ন করে।"""
    if all(ord(c) < 128 for c in name):
        return name
    return f"_sen_{name.encode('utf-8').hex()}"


@dataclass
class Token:
    kind: str
    value: str
    line: int
    col: int


class SenSyntaxError(Exception):
    pass


class Lexer:
    def __init__(self, source: str):
        self.src = source
        self.pos = 0
        self.line = 1
        self.col = 1
        self.length = len(source)

    def peek(self, offset: int = 0) -> str:
        idx = self.pos + offset
        return self.src[idx] if idx < self.length else "\0"

    def advance(self) -> str:
        ch = self.peek()
        self.pos += 1
        if ch == "\n":
            self.line += 1
            self.col = 1
        else:
            self.col += 1
        return ch

    def tokenize(self) -> List[Token]:
        tokens: List[Token] = []
        while self.pos < self.length:
            ch = self.peek()

            # হোয়াইটস্পেস ও নিউলাইন
            if ch in " \t\r\n":
                self.advance()
                continue

            # এক-লাইনের কমেন্ট (//)
            if ch == "/" and self.peek(1) == "/":
                while self.peek() not in ("\n", "\0"):
                    self.advance()
                continue

            # বহু-লাইনের কমেন্ট (/* ... */)
            if ch == "/" and self.peek(1) == "*":
                self.advance()
                self.advance()
                while not (self.peek() == "*" and self.peek(1) == "/") and self.peek() != "\0":
                    self.advance()
                if self.peek() != "\0":
                    self.advance()
                    self.advance()
                continue

            line, col = self.line, self.col

            # স্ট্রিং লিটারেল "..."
            if ch == '"':
                self.advance()
                buf = []
                while self.peek() != '"' and self.peek() != "\0":
                    c = self.advance()
                    if c == "\\":
                        nxt = self.advance()
                        escape_map = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "{": "{", "}": "}"}
                        buf.append(escape_map.get(nxt, "\\" + nxt))
                    else:
                        buf.append(c)
                if self.peek() != '"':
                    raise SenSyntaxError(f"[লাইন {line}, কলাম {col}] অসমাপ্ত বাক্য (Unterminated string literal)")
                self.advance()
                tokens.append(Token("STRING", "".join(buf), line, col))
                continue

            # সংখ্যা (বাংলা ও ইংরেজি উভয় অঙ্ক সমর্থিত)
            if is_digit_char(ch):
                num_chars = []
                is_float = False
                while is_digit_char(self.peek()):
                    num_chars.append(self.advance())
                if self.peek() == "." and is_digit_char(self.peek(1)):
                    is_float = True
                    num_chars.append(self.advance())
                    while is_digit_char(self.peek()):
                        num_chars.append(self.advance())
                ascii_num = "".join(num_chars).translate(BENGALI_TO_ASCII_DIGITS)
                tokens.append(Token("FLOAT" if is_float else "INT", ascii_num, line, col))
                continue

            # আইডেন্টিফায়ার এবং বাংলা কীওয়ার্ড
            if is_ident_start(ch):
                ident_chars = []
                while is_ident_continue(self.peek()):
                    ident_chars.append(self.advance())
                word = "".join(ident_chars)

                # সি_কোড { ... } ব্লক বিশেষভাবে সংগ্রহ করা
                if word == "সি_কোড":
                    while self.peek() in " \t\r\n":
                        self.advance()
                    if self.peek() != "{":
                        raise SenSyntaxError(f"[লাইন {line}] 'সি_কোড'-এর পর '{{' আবশ্যক")
                    self.advance()
                    depth = 1
                    raw_c = []
                    while depth > 0 and self.peek() != "\0":
                        c = self.advance()
                        if c == "{":
                            depth += 1
                            raw_c.append(c)
                        elif c == "}":
                            depth -= 1
                            if depth > 0:
                                raw_c.append(c)
                        else:
                            raw_c.append(c)
                    tokens.append(Token("RAW_C", "".join(raw_c), line, col))
                    continue

                # সি_যুক্ত <header.h> বা "header.h"
                if word == "সি_যুক্ত":
                    while self.peek() in " \t":
                        self.advance()
                    inc_chars = []
                    while self.peek() not in ("\n", "\r", "\0", ";"):
                        inc_chars.append(self.advance())
                    tokens.append(Token("C_INCLUDE", "".join(inc_chars).strip(), line, col))
                    continue

                kind = KEYWORDS.get(word, "IDENT")
                tokens.append(Token(kind, word, line, col))
                continue

            # দুই অক্ষরের অপারেটরসমূহ
            two_char = ch + self.peek(1)
            two_char_ops = {
                "->": "ARROW",
                "=>": "FAT_ARROW",
                "|>": "PIPE",
                "..": "RANGE",
                "==": "EQ",
                "!=": "NEQ",
                "<=": "LTE",
                ">=": "GTE",
                "&&": "AND",
                "||": "OR",
            }
            if two_char in two_char_ops:
                self.advance()
                self.advance()
                tokens.append(Token(two_char_ops[two_char], two_char, line, col))
                continue

            # এক অক্ষরের অপারেটর ও বিরামচিহ্ন
            single_chars = {
                "(": "LPAREN",
                ")": "RPAREN",
                "{": "LBRACE",
                "}": "RBRACE",
                "[": "LBRACKET",
                "]": "RBRACKET",
                ",": "COMMA",
                ":": "COLON",
                ";": "SEMI",
                ".": "DOT",
                "+": "PLUS",
                "-": "MINUS",
                "*": "STAR",
                "/": "SLASH",
                "%": "MOD",
                "=": "ASSIGN",
                "<": "LT",
                ">": "GT",
                "!": "NOT",
            }
            if ch in single_chars:
                self.advance()
                tokens.append(Token(single_chars[ch], ch, line, col))
                continue

            raise SenSyntaxError(f"[লাইন {line}, কলাম {col}] অজানা প্রতীক: '{ch}'")

        tokens.append(Token("EOF", "", self.line, self.col))
        return tokens


# ============================================================================
# ২. অ্যাবস্ট্রাক্ট সিনট্যাক্স ট্রি নোডসমূহ (AST Nodes)
# ============================================================================

@dataclass
class Program:
    includes: List[str]
    structs: List[Any]
    functions: List[Any]
    top_stmts: List[Any]


@dataclass
class StructDecl:
    name: str
    fields: List[Tuple[str, str]]


@dataclass
class FnDecl:
    name: str
    params: List[Tuple[str, str]]
    ret_type: str
    body: List[Any]


@dataclass
class VarDecl:
    name: str
    is_const: bool
    type_hint: Optional[str]
    expr: Any


@dataclass
class AssignStmt:
    target: Any
    expr: Any


@dataclass
class ReturnStmt:
    expr: Optional[Any]


@dataclass
class IfStmt:
    branches: List[Tuple[Any, List[Any]]]
    else_branch: Optional[List[Any]]


@dataclass
class WhileStmt:
    cond: Any
    body: List[Any]


@dataclass
class ForRangeStmt:
    var_name: str
    start: Any
    end: Any
    body: List[Any]


@dataclass
class ForEachStmt:
    var_name: str
    iterable: Any
    body: List[Any]


@dataclass
class MatchStmt:
    target: Any
    cases: List[Tuple[Any, List[Any]]]
    default_body: Optional[List[Any]]


@dataclass
class RawCStmt:
    code: str


@dataclass
class BreakStmt:
    pass


@dataclass
class ContinueStmt:
    pass


@dataclass
class ExprStmt:
    expr: Any


@dataclass
class IntLit:
    val: str


@dataclass
class FloatLit:
    val: str


@dataclass
class BoolLit:
    val: bool


@dataclass
class NullLit:
    pass


@dataclass
class StringLit:
    val: str


@dataclass
class IdentExpr:
    name: str


@dataclass
class ListLit:
    items: List[Any]


@dataclass
class StructLit:
    name: str
    fields: List[Tuple[str, Any]]


@dataclass
class BinaryExpr:
    op: str
    left: Any
    right: Any


@dataclass
class RangeExpr:
    start: Any
    end: Any


@dataclass
class UnaryExpr:
    op: str
    operand: Any


@dataclass
class CallExpr:
    callee: Any
    args: List[Any]


@dataclass
class IndexExpr:
    target: Any
    index: Any


@dataclass
class MemberExpr:
    target: Any
    member: str


# ============================================================================
# ৩. রিকার্সিভ ডিসেন্ট পার্সার (Recursive Descent Parser)
# ============================================================================

class Parser:
    def __init__(self, tokens: List[Token]):
        self.tokens = tokens
        self.pos = 0

    def current(self) -> Token:
        return self.tokens[self.pos]

    def peek(self, offset: int = 1) -> Token:
        idx = self.pos + offset
        return self.tokens[idx] if idx < len(self.tokens) else self.tokens[-1]

    def match(self, *kinds: str) -> Optional[Token]:
        if self.current().kind in kinds:
            tok = self.current()
            self.pos += 1
            return tok
        return None

    def expect(self, kind: str, msg: str = "") -> Token:
        tok = self.current()
        if tok.kind != kind:
            detail = msg or f"প্রত্যাশিত '{kind}', কিন্তু পাওয়া গেছে '{tok.value}' ({tok.kind})"
            raise SenSyntaxError(f"[লাইন {tok.line}, কলাম {tok.col}] {detail}")
        self.pos += 1
        return tok

    def parse_program(self) -> Program:
        includes: List[str] = []
        structs: List[StructDecl] = []
        functions: List[FnDecl] = []
        top_stmts: List[Any] = []

        while self.current().kind != "EOF":
            if self.current().kind == "SEMI":
                self.pos += 1
                continue
            if self.current().kind == "C_INCLUDE":
                includes.append(self.current().value)
                self.pos += 1
            elif self.current().kind == "STRUCT":
                structs.append(self.parse_struct())
            elif self.current().kind == "FN":
                functions.append(self.parse_fn())
            else:
                top_stmts.append(self.parse_stmt())

        return Program(includes, structs, functions, top_stmts)

    def parse_type(self) -> str:
        tok = self.expect("IDENT", "ডেটা টাইপ প্রত্যাশিত (যেমন: পূর্ণসংখ্যা, দশমিক, বাক্য, যুক্তি)")
        if tok.value in TYPE_MAP:
            return TYPE_MAP[tok.value]
        return encode_c_ident_clean(tok.value)

    def parse_struct(self) -> StructDecl:
        self.expect("STRUCT")
        name = self.expect("IDENT", "গঠনের নাম প্রত্যাশিত").value
        self.expect("LBRACE")
        fields: List[Tuple[str, str]] = []
        while self.current().kind not in ("RBRACE", "EOF"):
            f_name = self.expect("IDENT", "ক্ষেত্রের নাম প্রত্যাশিত").value
            self.expect("COLON")
            f_type = self.parse_type()
            fields.append((f_name, f_type))
            self.match("COMMA", "SEMI")
        self.expect("RBRACE")
        return StructDecl(name, fields)

    def parse_fn(self) -> FnDecl:
        self.expect("FN")
        name = self.expect("IDENT", "ফাংশনের নাম প্রত্যাশিত").value
        self.expect("LPAREN")
        params: List[Tuple[str, str]] = []
        while self.current().kind not in ("RPAREN", "EOF"):
            p_name = self.expect("IDENT", "প্যারামিটারের নাম প্রত্যাশিত").value
            if self.match("COLON"):
                p_type = self.parse_type()
            else:
                p_type = "int64_t"
            params.append((p_name, p_type))
            if not self.match("COMMA"):
                break
        self.expect("RPAREN")

        ret_type = "void"
        if self.match("ARROW"):
            if self.current().kind == "NULL":
                self.pos += 1
                ret_type = "void"
            else:
                ret_type = self.parse_type()

        body = self.parse_block()
        return FnDecl(name, params, ret_type, body)

    def parse_block(self) -> List[Any]:
        self.expect("LBRACE", "'{' প্রত্যাশিত")
        stmts: List[Any] = []
        while self.current().kind not in ("RBRACE", "EOF"):
            if self.match("SEMI"):
                continue
            stmts.append(self.parse_stmt())
        self.expect("RBRACE", "'}' প্রত্যাশিত")
        return stmts

    def parse_stmt(self) -> Any:
        tok = self.current()

        if tok.kind in ("LET", "CONST"):
            is_const = tok.kind == "CONST"
            self.pos += 1
            name = self.expect("IDENT", "চলকের নাম প্রত্যাশিত").value
            type_hint = None
            if self.match("COLON"):
                type_hint = self.parse_type()
            self.expect("ASSIGN", "'=' প্রত্যাশিত")
            expr = self.parse_expr(allow_struct=True)
            self.match("SEMI")
            return VarDecl(name, is_const, type_hint, expr)

        if tok.kind == "RETURN":
            self.pos += 1
            if self.current().kind in ("RBRACE", "SEMI", "EOF"):
                self.match("SEMI")
                return ReturnStmt(None)
            expr = self.parse_expr(allow_struct=True)
            self.match("SEMI")
            return ReturnStmt(expr)

        if tok.kind == "IF":
            self.pos += 1
            branches: List[Tuple[Any, List[Any]]] = []
            cond = self.parse_expr(allow_struct=False)
            body = self.parse_block()
            branches.append((cond, body))
            while self.match("ELIF"):
                c = self.parse_expr(allow_struct=False)
                b = self.parse_block()
                branches.append((c, b))
            else_branch = None
            if self.match("ELSE"):
                else_branch = self.parse_block()
            return IfStmt(branches, else_branch)

        if tok.kind == "WHILE":
            self.pos += 1
            cond = self.parse_expr(allow_struct=False)
            body = self.parse_block()
            return WhileStmt(cond, body)

        if tok.kind == "FOR":
            self.pos += 1
            var_name = self.expect("IDENT", "লুপ চলকের নাম প্রত্যাশিত").value
            self.expect("IN", "'মধ্যে' কীওয়ার্ড প্রত্যাশিত")
            iterable_or_start = self.parse_expr(allow_struct=False)
            if isinstance(iterable_or_start, RangeExpr):
                body = self.parse_block()
                return ForRangeStmt(var_name, iterable_or_start.start, iterable_or_start.end, body)
            body = self.parse_block()
            return ForEachStmt(var_name, iterable_or_start, body)

        if tok.kind == "MATCH":
            self.pos += 1
            target = self.parse_expr(allow_struct=False)
            self.expect("LBRACE")
            cases: List[Tuple[Any, List[Any]]] = []
            default_body: Optional[List[Any]] = None
            while self.current().kind not in ("RBRACE", "EOF"):
                if self.match("CASE"):
                    pat = self.parse_expr(allow_struct=False)
                    self.expect("FAT_ARROW", "'=>' প্রত্যাশিত")
                    if self.current().kind == "LBRACE":
                        c_body = self.parse_block()
                    else:
                        c_body = [self.parse_stmt()]
                    cases.append((pat, c_body))
                    self.match("COMMA")
                elif self.match("DEFAULT"):
                    self.expect("FAT_ARROW", "'=>' প্রত্যাশিত")
                    if self.current().kind == "LBRACE":
                        default_body = self.parse_block()
                    else:
                        default_body = [self.parse_stmt()]
                    self.match("COMMA")
                else:
                    raise SenSyntaxError(f"[লাইন {self.current().line}] মিলন ব্লকে 'ক্ষেত্র' বা 'অন্যথা' প্রত্যাশিত")
            self.expect("RBRACE")
            return MatchStmt(target, cases, default_body)

        if tok.kind == "RAW_C":
            self.pos += 1
            return RawCStmt(tok.value)

        if tok.kind == "BREAK":
            self.pos += 1
            self.match("SEMI")
            return BreakStmt()

        if tok.kind == "CONTINUE":
            self.pos += 1
            self.match("SEMI")
            return ContinueStmt()

        # এক্সপ্রেশন অথবা অ্যাসাইনমেন্ট স্টেটমেন্ট
        expr = self.parse_expr(allow_struct=True)
        if self.match("ASSIGN"):
            rhs = self.parse_expr(allow_struct=True)
            self.match("SEMI")
            return AssignStmt(expr, rhs)
        self.match("SEMI")
        return ExprStmt(expr)

    # এক্সপ্রেশন পার্সিং (Precedence Climbing)
    def parse_expr(self, allow_struct: bool = True) -> Any:
        return self.parse_pipeline(allow_struct)

    def parse_pipeline(self, allow_struct: bool) -> Any:
        left = self.parse_or(allow_struct)
        while self.match("PIPE"):
            right = self.parse_postfix(allow_struct)
            if isinstance(right, CallExpr):
                left = CallExpr(right.callee, [left] + right.args)
            else:
                left = CallExpr(right, [left])
        return left

    def parse_or(self, allow_struct: bool) -> Any:
        left = self.parse_and(allow_struct)
        while self.match("OR"):
            right = self.parse_and(allow_struct)
            left = BinaryExpr("||", left, right)
        return left

    def parse_and(self, allow_struct: bool) -> Any:
        left = self.parse_equality(allow_struct)
        while self.match("AND"):
            right = self.parse_equality(allow_struct)
            left = BinaryExpr("&&", left, right)
        return left

    def parse_equality(self, allow_struct: bool) -> Any:
        left = self.parse_comparison(allow_struct)
        while self.current().kind in ("EQ", "NEQ"):
            op = self.current().value
            self.pos += 1
            right = self.parse_comparison(allow_struct)
            left = BinaryExpr(op, left, right)
        return left

    def parse_comparison(self, allow_struct: bool) -> Any:
        left = self.parse_range(allow_struct)
        while self.current().kind in ("LT", "LTE", "GT", "GTE"):
            op = self.current().value
            self.pos += 1
            right = self.parse_range(allow_struct)
            left = BinaryExpr(op, left, right)
        return left

    def parse_range(self, allow_struct: bool) -> Any:
        left = self.parse_term(allow_struct)
        if self.match("RANGE"):
            right = self.parse_term(allow_struct)
            return RangeExpr(left, right)
        return left

    def parse_term(self, allow_struct: bool) -> Any:
        left = self.parse_factor(allow_struct)
        while self.current().kind in ("PLUS", "MINUS"):
            op = self.current().value
            self.pos += 1
            right = self.parse_factor(allow_struct)
            left = BinaryExpr(op, left, right)
        return left

    def parse_factor(self, allow_struct: bool) -> Any:
        left = self.parse_unary(allow_struct)
        while self.current().kind in ("STAR", "SLASH", "MOD"):
            op = self.current().value
            self.pos += 1
            right = self.parse_unary(allow_struct)
            left = BinaryExpr(op, left, right)
        return left

    def parse_unary(self, allow_struct: bool) -> Any:
        if self.current().kind in ("NOT", "MINUS"):
            tok = self.current()
            self.pos += 1
            op = "!" if tok.kind == "NOT" else "-"
            return UnaryExpr(op, self.parse_unary(allow_struct))
        return self.parse_postfix(allow_struct)

    def parse_postfix(self, allow_struct: bool) -> Any:
        expr = self.parse_primary(allow_struct)
        while True:
            if self.match("LPAREN"):
                args: List[Any] = []
                while self.current().kind not in ("RPAREN", "EOF"):
                    args.append(self.parse_expr(allow_struct=True))
                    if not self.match("COMMA"):
                        break
                self.expect("RPAREN")
                expr = CallExpr(expr, args)
            elif self.match("LBRACKET"):
                idx = self.parse_expr(allow_struct=True)
                self.expect("RBRACKET")
                expr = IndexExpr(expr, idx)
            elif self.match("DOT"):
                mem = self.expect("IDENT", "সদস্যের নাম প্রত্যাশিত").value
                expr = MemberExpr(expr, mem)
            else:
                break
        return expr

    def parse_primary(self, allow_struct: bool) -> Any:
        tok = self.current()

        if self.match("INT"):
            return IntLit(tok.value)
        if self.match("FLOAT"):
            return FloatLit(tok.value)
        if self.match("STRING"):
            return StringLit(tok.value)
        if self.match("TRUE"):
            return BoolLit(True)
        if self.match("FALSE"):
            return BoolLit(False)
        if self.match("NULL"):
            return NullLit()

        if self.match("LPAREN"):
            expr = self.parse_expr(allow_struct=True)
            self.expect("RPAREN")
            return expr

        if self.match("LBRACKET"):
            items: List[Any] = []
            while self.current().kind not in ("RBRACKET", "EOF"):
                items.append(self.parse_expr(allow_struct=True))
                if not self.match("COMMA"):
                    break
            self.expect("RBRACKET")
            return ListLit(items)

        if self.match("IDENT"):
            if allow_struct and self.current().kind == "LBRACE":
                self.pos += 1
                fields: List[Tuple[str, Any]] = []
                while self.current().kind not in ("RBRACE", "EOF"):
                    f_name = self.expect("IDENT", "ক্ষেত্রের নাম প্রত্যাশিত").value
                    self.expect("COLON")
                    f_val = self.parse_expr(allow_struct=True)
                    fields.append((f_name, f_val))
                    self.match("COMMA")
                self.expect("RBRACE")
                return StructLit(tok.value, fields)
            return IdentExpr(tok.value)

        raise SenSyntaxError(f"[লাইন {tok.line}, কলাম {tok.col}] অপ্রত্যাশিত টোকেন: '{tok.value}' ({tok.kind})")


# ============================================================================
# ৪. সি (C11) কোড জেনারেটর এবং এরিনা রানটাইম (C11 Code Generator & Runtime)
# ============================================================================

C_RUNTIME_HEADER = r"""/* ============================================================================
 * সেন (Sen) প্রোগ্রামিং ভাষা — স্বয়ংক্রিয়ভাবে উৎপন্ন ISO C11 কোড
 * Arena Memory Management + C11 _Generic Polymorphic Runtime
 * ============================================================================ */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <math.h>

/* ১. এরিনা মেমোরি অ্যালোকেটর (Zero-GC-Pause Arena Allocator) */
typedef struct SenArenaBlock {
    uint8_t* data;
    size_t used;
    size_t cap;
    struct SenArenaBlock* next;
} SenArenaBlock;

static SenArenaBlock* sen_global_arena = NULL;

static void* sen_alloc(size_t size) {
    size = (size + 7) & ~((size_t)7);
    if (!sen_global_arena || sen_global_arena->used + size > sen_global_arena->cap) {
        size_t cap = size > 65536 ? size * 2 : 65536;
        SenArenaBlock* blk = (SenArenaBlock*)malloc(sizeof(SenArenaBlock));
        blk->data = (uint8_t*)malloc(cap);
        blk->used = 0;
        blk->cap = cap;
        blk->next = sen_global_arena;
        sen_global_arena = blk;
    }
    void* ptr = sen_global_arena->data + sen_global_arena->used;
    sen_global_arena->used += size;
    return ptr;
}

static void sen_arena_free_all(void) {
    SenArenaBlock* cur = sen_global_arena;
    while (cur) {
        SenArenaBlock* nxt = cur->next;
        free(cur->data);
        free(cur);
        cur = nxt;
    }
    sen_global_arena = NULL;
}

/* ২. পলিমরফিক স্ট্রিং রূপান্তর ও ইন্টারপোলেশন */
static inline const char* sen_int_to_str(int64_t v) {
    char* buf = (char*)sen_alloc(32);
    snprintf(buf, 32, "%lld", (long long)v);
    return buf;
}

static inline const char* sen_uint_to_str(uint64_t v) {
    char* buf = (char*)sen_alloc(32);
    snprintf(buf, 32, "%llu", (unsigned long long)v);
    return buf;
}

static inline const char* sen_double_to_str(double v) {
    char* buf = (char*)sen_alloc(48);
    snprintf(buf, 48, "%g", v);
    return buf;
}

static inline const char* sen_bool_to_str(bool v) {
    return v ? "সত্য" : "মিথ্যা";
}

static inline const char* sen_cstr_to_str(const char* v) {
    return v ? v : "শূন্য";
}

#define sen_to_str(x) _Generic((x), \
    int: sen_int_to_str, \
    long: sen_int_to_str, \
    long long: sen_int_to_str, \
    unsigned int: sen_uint_to_str, \
    unsigned long: sen_uint_to_str, \
    unsigned long long: sen_uint_to_str, \
    double: sen_double_to_str, \
    float: sen_double_to_str, \
    bool: sen_bool_to_str, \
    char*: sen_cstr_to_str, \
    const char*: sen_cstr_to_str, \
    default: sen_cstr_to_str \
)(x)

static inline const char* sen_str_cat(const char* a, const char* b) {
    const char* sa = a ? a : "";
    const char* sb = b ? b : "";
    size_t la = strlen(sa);
    size_t lb = strlen(sb);
    char* out = (char*)sen_alloc(la + lb + 1);
    memcpy(out, sa, la);
    memcpy(out + la, sb, lb);
    out[la + lb] = '\0';
    return out;
}

static inline bool sen_str_eq(const char* a, const char* b) {
    if (!a || !b) return a == b;
    return strcmp(a, b) == 0;
}

static inline bool sen_num_eq(double a, double b) {
    return a == b;
}

#define sen_eq(a, b) _Generic((a), \
    char*: sen_str_eq, \
    const char*: sen_str_eq, \
    default: sen_num_eq \
)((a), (b))

/* ৩. ডায়নামিক তালিকা (SenList) */
typedef struct SenList {
    int64_t* data;
    int64_t len;
    int64_t cap;
} SenList;

static SenList* sen_list_new(int64_t cap) {
    SenList* list = (SenList*)sen_alloc(sizeof(SenList));
    list->cap = cap > 4 ? cap : 4;
    list->len = 0;
    list->data = (int64_t*)sen_alloc(sizeof(int64_t) * (size_t)list->cap);
    return list;
}

static SenList* sen_list_from(int64_t count, const int64_t* items) {
    SenList* list = sen_list_new(count);
    for (int64_t i = 0; i < count; i++) {
        list->data[i] = items[i];
    }
    list->len = count;
    return list;
}

static void sen_list_push(SenList* list, int64_t val) {
    if (list->len >= list->cap) {
        int64_t new_cap = list->cap * 2;
        int64_t* new_data = (int64_t*)sen_alloc(sizeof(int64_t) * (size_t)new_cap);
        memcpy(new_data, list->data, sizeof(int64_t) * (size_t)list->len);
        list->data = new_data;
        list->cap = new_cap;
    }
    list->data[list->len++] = val;
}

static int64_t sen_list_get(SenList* list, int64_t idx) {
    if (idx < 0 || idx >= list->len) {
        fprintf(stderr, "রানটাইম ত্রুটি: তালিকার সীমা অতিক্রম করেছে (সূচক: %lld, দৈর্ঘ্য: %lld)\n",
                (long long)idx, (long long)list->len);
        exit(1);
    }
    return list->data[idx];
}

static void sen_list_set(SenList* list, int64_t idx, int64_t val) {
    if (idx < 0 || idx >= list->len) {
        fprintf(stderr, "রানটাইম ত্রুটি: তালিকার সীমা অতিক্রম করেছে (সূচক: %lld, দৈর্ঘ্য: %lld)\n",
                (long long)idx, (long long)list->len);
        exit(1);
    }
    list->data[idx] = val;
}

static inline int64_t sen_list_len(SenList* list) {
    return list ? list->len : 0;
}
"""


class CCodeGen:
    def __init__(self):
        self.temp_counter = 0

    def next_temp(self, prefix: str = "_sen_tmp") -> str:
        self.temp_counter += 1
        return f"{prefix}_{self.temp_counter}"

    def escape_c_string(self, s: str) -> str:
        out = []
        for ch in s:
            if ch == "\\":
                out.append("\\\\")
            elif ch == '"':
                out.append('\\"')
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\t":
                out.append("\\t")
            else:
                out.append(ch)
        return '"' + "".join(out) + '"'

    def compile_interpolated_string(self, raw: str) -> str:
        """বাক্যের ভেতরে {expr} ইন্টারপোলেশন পার্স করে সি কোডে রূপান্তর করে।"""
        if "{" not in raw:
            return self.escape_c_string(raw)

        parts: List[str] = []
        i = 0
        n = len(raw)
        buf = []
        while i < n:
            if raw[i] == "{":
                end = raw.find("}", i + 1)
                if end != -1:
                    if buf:
                        parts.append(self.escape_c_string("".join(buf)))
                        buf = []
                    inner_code = raw[i + 1 : end].strip()
                    if inner_code:
                        sub_tokens = Lexer(inner_code).tokenize()
                        sub_expr = Parser(sub_tokens).parse_expr(allow_struct=True)
                        parts.append(f"sen_to_str({self.gen_expr(sub_expr)})")
                    i = end + 1
                    continue
            buf.append(raw[i])
            i += 1
        if buf:
            parts.append(self.escape_c_string("".join(buf)))

        if not parts:
            return '""'
        acc = parts[0]
        for p in parts[1:]:
            acc = f"sen_str_cat({acc}, {p})"
        return acc

    def gen_program(self, prog: Program) -> str:
        lines: List[str] = [C_RUNTIME_HEADER]

        # কাস্টম সি হেডার যুক্ত করা
        if prog.includes:
            lines.append("/* ব্যবহারকারীর সি হেডার ফাইলসমূহ */")
            for inc in prog.includes:
                lines.append(f"#include {inc}")
            lines.append("")

        # গঠন (Struct) ডিক্লারেশন
        for st in prog.structs:
            c_name = encode_c_ident_clean(st.name)
            lines.append(f"typedef struct {c_name} /* {st.name} */ {{")
            for f_name, f_type in st.fields:
                lines.append(f"    {f_type} {encode_c_ident(f_name)};")
            lines.append(f"}} {c_name};\n")

        # ফাংশন প্রোটোটাইপ (Forward Declarations)
        user_main_fn: Optional[FnDecl] = None
        other_fns: List[FnDecl] = []
        for fn in prog.functions:
            if fn.name == "প্রধান":
                user_main_fn = fn
            else:
                other_fns.append(fn)

        if other_fns:
            lines.append("/* ফাংশন প্রোটোটাইপ */")
            for fn in other_fns:
                params_str = ", ".join(f"{ptype} {encode_c_ident(pname)}" for pname, ptype in fn.params) or "void"
                lines.append(f"{fn.ret_type} {encode_c_ident(fn.name)}({params_str});")
            lines.append("")

        # ফাংশন বডি
        for fn in other_fns:
            params_str = ", ".join(f"{ptype} {encode_c_ident(pname)}" for pname, ptype in fn.params) or "void"
            lines.append(f"{fn.ret_type} {encode_c_ident(fn.name)}({params_str}) {{")
            for stmt in fn.body:
                lines.append(self.gen_stmt(stmt, indent=1))
            lines.append("}\n")

        # প্রধান এন্ট্রি পয়েন্ট (int main)
        lines.append("int main(int argc, char** argv) {")
        lines.append("    (void)argc; (void)argv;")
        for stmt in prog.top_stmts:
            lines.append(self.gen_stmt(stmt, indent=1))
        if user_main_fn:
            for stmt in user_main_fn.body:
                lines.append(self.gen_stmt(stmt, indent=1))
        lines.append("    sen_arena_free_all();")
        lines.append("    return 0;")
        lines.append("}")

        return "\n".join(lines)

    def gen_stmt(self, stmt: Any, indent: int = 1) -> str:
        pad = "    " * indent

        if isinstance(stmt, VarDecl):
            c_name = encode_c_ident(stmt.name)
            expr_c = self.gen_expr(stmt.expr)
            if stmt.type_hint:
                qual = "const " if stmt.is_const else ""
                return f"{pad}{qual}{stmt.type_hint} {c_name} = {expr_c};"
            qual = "const __auto_type" if stmt.is_const else "__auto_type"
            return f"{pad}{qual} {c_name} = {expr_c};"

        if isinstance(stmt, AssignStmt):
            if isinstance(stmt.target, IndexExpr):
                arr_c = self.gen_expr(stmt.target.target)
                idx_c = self.gen_expr(stmt.target.index)
                val_c = self.gen_expr(stmt.expr)
                return f"{pad}sen_list_set({arr_c}, {idx_c}, {val_c});"
            return f"{pad}{self.gen_expr(stmt.target)} = {self.gen_expr(stmt.expr)};"

        if isinstance(stmt, ReturnStmt):
            if stmt.expr is None:
                return f"{pad}return;"
            return f"{pad}return {self.gen_expr(stmt.expr)};"

        if isinstance(stmt, IfStmt):
            out = []
            for i, (cond, body) in enumerate(stmt.branches):
                kw = "if" if i == 0 else "} else if"
                out.append(f"{pad}{kw} ({self.gen_expr(cond)}) {{")
                for s in body:
                    out.append(self.gen_stmt(s, indent + 1))
            if stmt.else_branch is not None:
                out.append(f"{pad}}} else {{")
                for s in stmt.else_branch:
                    out.append(self.gen_stmt(s, indent + 1))
            out.append(f"{pad}}}")
            return "\n".join(out)

        if isinstance(stmt, WhileStmt):
            out = [f"{pad}while ({self.gen_expr(stmt.cond)}) {{"]
            for s in stmt.body:
                out.append(self.gen_stmt(s, indent + 1))
            out.append(f"{pad}}}")
            return "\n".join(out)

        if isinstance(stmt, ForRangeStmt):
            v = encode_c_ident(stmt.var_name)
            s_expr = self.gen_expr(stmt.start)
            e_expr = self.gen_expr(stmt.end)
            out = [f"{pad}for (int64_t {v} = {s_expr}; {v} <= {e_expr}; {v}++) {{"]
            for s in stmt.body:
                out.append(self.gen_stmt(s, indent + 1))
            out.append(f"{pad}}}")
            return "\n".join(out)

        if isinstance(stmt, ForEachStmt):
            v = encode_c_ident(stmt.var_name)
            list_tmp = self.next_temp("_sen_list")
            idx_tmp = self.next_temp("_sen_idx")
            iter_c = self.gen_expr(stmt.iterable)
            out = [
                f"{pad}{{",
                f"{pad}    SenList* {list_tmp} = {iter_c};",
                f"{pad}    for (int64_t {idx_tmp} = 0; {idx_tmp} < {list_tmp}->len; {idx_tmp}++) {{",
                f"{pad}        int64_t {v} = {list_tmp}->data[{idx_tmp}];",
            ]
            for s in stmt.body:
                out.append(self.gen_stmt(s, indent + 2))
            out.append(f"{pad}    }}")
            out.append(f"{pad}}}")
            return "\n".join(out)

        if isinstance(stmt, MatchStmt):
            m_var = self.next_temp("_sen_match")
            out = [
                f"{pad}{{",
                f"{pad}    __auto_type {m_var} = {self.gen_expr(stmt.target)};",
            ]
            for i, (pat, body) in enumerate(stmt.cases):
                kw = "if" if i == 0 else "} else if"
                if isinstance(pat, RangeExpr):
                    cond_c = f"({m_var} >= {self.gen_expr(pat.start)} && {m_var} <= {self.gen_expr(pat.end)})"
                else:
                    cond_c = f"sen_eq({m_var}, {self.gen_expr(pat)})"
                out.append(f"{pad}    {kw} ({cond_c}) {{")
                for s in body:
                    out.append(self.gen_stmt(s, indent + 2))
            if stmt.default_body is not None:
                if stmt.cases:
                    out.append(f"{pad}    }} else {{")
                else:
                    out.append(f"{pad}    {{")
                for s in stmt.default_body:
                    out.append(self.gen_stmt(s, indent + 2))
            if stmt.cases or stmt.default_body is not None:
                out.append(f"{pad}    }}")
            out.append(f"{pad}}}")
            return "\n".join(out)

        if isinstance(stmt, RawCStmt):
            return f"{pad}/* সরাসরি সি_কোড */\n{pad}{stmt.code.strip()}"

        if isinstance(stmt, BreakStmt):
            return f"{pad}break;"

        if isinstance(stmt, ContinueStmt):
            return f"{pad}continue;"

        if isinstance(stmt, ExprStmt):
            return f"{pad}{self.gen_expr(stmt.expr)};"

        raise SenSyntaxError(f"অজানা স্টেটমেন্ট নোড: {stmt}")

    def gen_expr(self, expr: Any) -> str:
        if isinstance(expr, IntLit):
            return f"((int64_t){expr.val}LL)"
        if isinstance(expr, FloatLit):
            return f"((double){expr.val})"
        if isinstance(expr, BoolLit):
            return "true" if expr.val else "false"
        if isinstance(expr, NullLit):
            return "NULL"
        if isinstance(expr, StringLit):
            return self.compile_interpolated_string(expr.val)
        if isinstance(expr, IdentExpr):
            return encode_c_ident(expr.name)

        if isinstance(expr, ListLit):
            if not expr.items:
                return "sen_list_new(4)"
            items_c = ", ".join(self.gen_expr(it) for it in expr.items)
            return f"sen_list_from({len(expr.items)}, (int64_t[]){{{items_c}}})"

        if isinstance(expr, StructLit):
            c_name = encode_c_ident_clean(expr.name)
            fields_c = ", ".join(f".{encode_c_ident_clean(k)} = {self.gen_expr(v)}" for k, v in expr.fields)
            return f"(({c_name}){{{fields_c}}})"

        if isinstance(expr, UnaryExpr):
            return f"({expr.op}{self.gen_expr(expr.operand)})"

        if isinstance(expr, BinaryExpr):
            return f"({self.gen_expr(expr.left)} {expr.op} {self.gen_expr(expr.right)})"

        if isinstance(expr, IndexExpr):
            return f"sen_list_get({self.gen_expr(expr.target)}, {self.gen_expr(expr.index)})"

        if isinstance(expr, MemberExpr):
            return f"({self.gen_expr(expr.target)}.{encode_c_ident_clean(expr.member)})"

        if isinstance(expr, CallExpr):
            # বিশেষ বিল্ট-ইন: দেখাও(...)
            if isinstance(expr.callee, IdentExpr) and expr.callee.name == "দেখাও":
                if not expr.args:
                    return '({ printf("\\n"); })'
                stmts = []
                for idx, arg in enumerate(expr.args):
                    sep = "" if idx == 0 else " "
                    stmts.append(f'printf("{sep}%s", sen_to_str({self.gen_expr(arg)}));')
                stmts.append('printf("\\n");')
                return "({ " + " ".join(stmts) + " })"

            callee_c = self.gen_expr(expr.callee)
            args_c = ", ".join(self.gen_expr(a) for a in expr.args)
            return f"{callee_c}({args_c})"

        raise SenSyntaxError(f"অজানা এক্সপ্রেশন নোড: {expr}")


# ============================================================================
# ৫. কম্পাইলার ড্রাইভার ও সিএলআই (Compiler Driver & CLI)
# ============================================================================

def transpile_source(source: str) -> str:
    tokens = Lexer(source).tokenize()
    ast = Parser(tokens).parse_program()
    return CCodeGen().gen_program(ast)


def find_c_compiler() -> str:
    for cc in ("gcc", "clang", "cc"):
        path = shutil.which(cc)
        if path:
            return path
    raise RuntimeError("সিস্টেমে কোনো সি (C) কম্পাইলার (gcc বা clang) পাওয়া যায়নি!")


def compile_to_binary(c_code: str, output_path: str) -> None:
    cc = find_c_compiler()
    with tempfile.NamedTemporaryFile("w", suffix=".c", delete=False, encoding="utf-8") as tmp_c:
        tmp_c.write(c_code)
        tmp_c_path = tmp_c.name

    try:
        cmd = [cc, "-std=c11", "-O3", "-Wall", "-Wno-unused-value", tmp_c_path, "-lm", "-o", output_path]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"সি (C) কম্পাইলেশন ত্রুটি:\n{proc.stderr}")
    finally:
        if os.path.exists(tmp_c_path):
            os.remove(tmp_c_path)


def main() -> None:
    if len(sys.argv) < 2:
        print("সেন (Sen) কম্পাইলার v1.0")
        print("ব্যবহার:")
        print("  python3 sen_compiler.py run <program.sen>")
        print("  python3 sen_compiler.py emit-c <program.sen>")
        print("  python3 sen_compiler.py build <program.sen> [-o output]")
        sys.exit(0)

    mode = sys.argv[1]
    if len(sys.argv) < 3:
        print("ত্রুটি: .sen ফাইলের নাম দিন।", file=sys.stderr)
        sys.exit(1)

    sen_file = sys.argv[2]
    if not os.path.exists(sen_file):
        print(f"ত্রুটি: '{sen_file}' ফাইলটি খুঁজে পাওয়া যায়নি।", file=sys.stderr)
        sys.exit(1)

    with open(sen_file, "r", encoding="utf-8") as f:
        source = f.read()

    try:
        c_code = transpile_source(source)

        if mode == "emit-c":
            print(c_code)
        elif mode == "build":
            out_bin = "sen_app"
            if "-o" in sys.argv:
                idx = sys.argv.index("-o")
                if idx + 1 < len(sys.argv):
                    out_bin = sys.argv[idx + 1]
            compile_to_binary(c_code, out_bin)
            print(f"সফলভাবে নেটিভ বাইনারি তৈরি হয়েছে: {out_bin}")
        elif mode == "run":
            with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as tmp_bin:
                bin_path = tmp_bin.name
            try:
                compile_to_binary(c_code, bin_path)
                run_proc = subprocess.run([bin_path])
                sys.exit(run_proc.returncode)
            finally:
                if os.path.exists(bin_path):
                    os.remove(bin_path)
        else:
            print(f"অজানা কমান্ড: {mode}", file=sys.stderr)
            sys.exit(1)
    except Exception as exc:
        print(f"সেন কম্পাইলার ত্রুটি: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()