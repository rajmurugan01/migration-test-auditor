"""The fault catalogue: where each Oracle-to-PostgreSQL conversion bug can be planted.

Each mutator looks at a routine body and returns edits (start, end, replacement).
Matching runs on a masked copy in which comments are blank and the insides of string
literals, quoted identifiers and dollar-quoted strings are underscores, so none of
that text is changed. These are pattern rules, not a PL/pgSQL parser.

Seven classes are Oracle-to-PostgreSQL differences. The five in GENERAL are ordinary
boundary and arithmetic slips that any rewrite can introduce; they are reported
separately.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

FAULTS = {
    "F01": "NULL concatenation",
    "F02": "Empty string vs NULL",
    "F03": "Integer division",
    "F04": "ROUND vs TRUNC",
    "F05": "Numeric scale",
    "F06": "Time lost from dates",
    "F07": "SYSDATE vs session time zone",
    "F08": "Text sort order",
    "F09": "Row limit off by one",
    "F10": "NO_DATA_FOUND",
    "F11": "Swallowed exception",
    "F12": "Range boundary",
}

GENERAL = frozenset({"F04", "F05", "F09", "F11", "F12"})


@dataclass(frozen=True)
class Edit:
    fault: str
    start: int
    end: int
    replacement: str


_DOLLAR = re.compile(r"\$(?:[A-Za-z_]\w*)?\$")


def _skip_block_comment(body: str, i: int) -> int:
    depth = 0
    while i < len(body):
        if body.startswith("/*", i):
            depth, i = depth + 1, i + 2
        elif body.startswith("*/", i):
            depth, i = depth - 1, i + 2
            if depth == 0:
                break
        else:
            i += 1
    return i


def _quoted_end(body: str, i: int, quote: str, backslashes: bool) -> int:
    """Index just past the closing quote of the text opened at i."""
    j = i + 1
    while j < len(body):
        if backslashes and body[j] == "\\":
            j += 2
        elif body[j] == quote:
            if body.startswith(quote * 2, j):
                j += 2
            else:
                return j + 1
        else:
            j += 1
    return len(body)


def mask(body: str) -> str:
    """Same length as body; comments become spaces, quoted contents become underscores."""
    out = list(body)

    def cover(a: int, b: int, char: str) -> None:
        out[a:b] = ["\n" if c == "\n" else char for c in body[a:b]]

    i = 0
    while i < len(body):
        ch = body[i]
        dollar = _DOLLAR.match(body, i) if ch == "$" else None
        if body.startswith("--", i):
            end = body.find("\n", i)
            end = len(body) if end < 0 else end
            cover(i, end, " ")
        elif body.startswith("/*", i):
            end = _skip_block_comment(body, i)
            cover(i, end, " ")
        elif ch in "'\"":
            # E'...' allows backslash escapes
            escapes = ch == "'" and i > 0 and body[i - 1] in "eE" and \
                (i < 2 or not (body[i - 2].isalnum() or body[i - 2] == "_"))
            end = _quoted_end(body, i, ch, escapes)
            cover(i + 1, end - 1, "_")
        elif dollar and not (i > 0 and (body[i - 1].isalnum() or body[i - 1] == "_")):
            tag = dollar.group()
            close = body.find(tag, dollar.end())
            end = len(body) if close < 0 else close + len(tag)
            cover(dollar.end(), end - len(tag), "_")
        else:
            end = i + 1
        i = end
    return "".join(out)


def _closing(text: str, opening: int) -> int:
    depth = 0
    for i in range(opening, len(text)):
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        if depth == 0:
            return i
    return -1


def _calls(masked: str, name: str):
    """(start, end, [argument spans]) for every call of the named function."""
    for found in re.finditer(rf"\b{name}\s*\(", masked, re.I):
        opening = found.end() - 1
        closing = _closing(masked, opening)
        if closing < 0:
            continue
        args, depth, last = [], 0, opening + 1
        for i in range(opening + 1, closing):
            depth += {"(": 1, ")": -1}.get(masked[i], 0)
            if masked[i] == "," and depth == 0:
                args.append((last, i))
                last = i + 1
        args.append((last, closing))
        yield found.start(), closing + 1, args


def _trimmed(masked: str, a: int, b: int) -> tuple[int, int]:
    """The span without surrounding whitespace and comments."""
    while a < b and masked[a].isspace():
        a += 1
    while b > a and masked[b - 1].isspace():
        b -= 1
    return a, b


def _text(body: str, masked: str, span: tuple[int, int]) -> str:
    a, b = _trimmed(masked, *span)
    return body[a:b]


def _empty_defaults(body, masked, name):
    """Every name(x, '') with the edit span and x."""
    for start, end, args in _calls(masked, name):
        if len(args) == 2 and _text(body, masked, args[1]) == "''":
            yield start, end, _text(body, masked, args[0])


def _concatenated(masked: str, start: int, end: int) -> bool:
    return masked[:start].rstrip().endswith("||") or masked[end:].lstrip().startswith("||")


def f01(body, masked, ts_names):
    for start, end, inner in _empty_defaults(body, masked, "coalesce"):
        if _concatenated(masked, start, end):
            yield Edit("F01", start, end, inner)
    for start, end, args in _calls(masked, "concat"):
        joined = " || ".join(_text(body, masked, a) for a in args)
        yield Edit("F01", start, end, f"({joined})")


def f02(body, masked, ts_names):
    for start, end, inner in _empty_defaults(body, masked, "nullif"):
        yield Edit("F02", start, end, inner)
    for start, end, inner in _empty_defaults(body, masked, "coalesce"):
        if not _concatenated(masked, start, end):  # compared or returned, not joined
            yield Edit("F02", start, end, inner)
    widened = re.compile(r"\b([\w.]+)\s+IS\s+NULL\s+OR\s+\1\s*=\s*''", re.I)
    for m in widened.finditer(masked):
        yield Edit("F02", m.start(), m.end(), f"{body[m.start(1):m.end(1)]} IS NULL")


def f03(body, masked, ts_names):
    cast = r"::\s*(?:numeric|decimal)(?:\s*\(\s*\d+(?:\s*,\s*\d+)?\s*\))?"
    paired = []
    # Both sides cast: one bug must remove both, since either one alone changes nothing.
    for m in re.finditer(rf"({cast})(\s*/\s*[\w.]+)({cast})", masked, re.I):
        paired.append(m.span())
        yield Edit("F03", m.start(), m.end(), body[m.start(2):m.end(2)])
    for m in re.finditer(rf"{cast}(?=\s*/)|(?<=/)(\s*[\w.]+){cast}", masked, re.I):
        start = m.end(1) if m.group(1) else m.start()
        if not any(a <= start < b for a, b in paired):
            yield Edit("F03", start, m.end(), "")


def f04(body, masked, ts_names):
    for m in re.finditer(r"\b(round|trunc)(?=\s*\()", masked, re.I):
        other = "trunc" if m.group(1).lower() == "round" else "round"
        yield Edit("F04", m.start(), m.end(), other)


def f05(body, masked, ts_names):
    for _, _, args in _calls(masked, "(?:round|trunc)"):
        if len(args) == 2:
            a, b = _trimmed(masked, *args[1])
            if re.fullmatch(r"\d+", body[a:b]):
                scale = int(body[a:b])
                yield Edit("F05", a, b, str(scale - 1 if scale else 1))


def f06(body, masked, ts_names):
    """Truncate a place where a timestamp column or parameter is read."""
    if not ts_names:
        return
    skipped = [m.span(1) for m in re.finditer(
        r"\bINSERT\s+INTO\s+[\w.]+\s*(\([^)]*\))", masked, re.I)]
    skipped += [m.span(1) for m in re.finditer(r"\bDECLARE\b(.*?)\bBEGIN\b", masked, re.I | re.S)]
    skipped += [m.span(1) for m in re.finditer(
        r"\bINTO\s+(?:STRICT\s+)?([\w.]+(?:\s*,\s*[\w.]+)*)", masked, re.I)]
    skipped += [(a, b) for a, b, _ in _calls(masked, "date_trunc")]  # already truncated
    # A local variable of another type hides the column or parameter of the same name.
    declared = r"(?:\bDECLARE\b|;)\s*(\w+)\s+(?:CONSTANT\s+)?(?!timestamp)[\w.%]+"
    local = {found.lower()
             for block in re.findall(r"(\bDECLARE\b.*?)\bBEGIN\b", masked, re.I | re.S)
             for found in re.findall(declared, block, re.I)}
    ts_names = {n for n in ts_names if n.lower() not in local}
    if not ts_names:
        return
    names = "|".join(map(re.escape, sorted(ts_names)))
    pattern = rf"(?<![\w.%])(?:\w+\.)?(?:{names})\b(?!\s*(?::=|\(|%|\.))"
    for m in re.finditer(pattern, masked, re.I):
        before, after = masked[:m.start()], masked[m.end():]
        if any(a <= m.start() < b for a, b in skipped):
            continue
        if re.search(r"\bAS\s+$", before, re.I):  # a column alias
            continue
        target = re.search(r"(?:;|\bBEGIN|\bTHEN|\bELSE|\bLOOP|\bSET|,)\s*$", before, re.I)
        if target and re.match(r"\s*=(?!=)", after):  # assigned to, not compared
            continue
        yield Edit("F06", m.start(), m.end(), f"date_trunc('day', {body[m.start():m.end()]})")


def f07(body, masked, ts_names):
    clock = (r"(?:\b(?:clock|statement|transaction)_timestamp\s*\(\s*\)|\bnow\s*\(\s*\)|"
             r"\bcurrent_timestamp\b)\s+AT\s+TIME\s+ZONE\s+'_*'")
    for m in re.finditer(clock, masked, re.I):
        yield Edit("F07", m.start(), m.end(), "localtimestamp")


def f08(body, masked, ts_names):
    for m in re.finditer(r'\s+COLLATE\s+"_"', masked, re.I):
        if body[m.end() - 2] == "C":
            yield Edit("F08", m.start(), m.end(), "")


def f09(body, masked, ts_names):
    for m in re.finditer(r"\bLIMIT\s+", masked, re.I):
        depth, end = 0, len(masked)
        for i in range(m.end(), len(masked)):
            ch = masked[i]
            if depth == 0 and (ch in ");" or re.match(r"\s(OFFSET|FOR|FETCH|LOOP|INTO|UNION|INTERSECT|EXCEPT)\b",
                                                  masked[i:], re.I)):
                end = i
                break
            depth += {"(": 1, ")": -1}.get(ch, 0)
        a, b = _trimmed(masked, m.end(), end)
        limit = body[a:b]
        if limit and limit.upper() != "ALL":
            yield Edit("F09", a, b, f"({limit}) + 1")
            yield Edit("F09", a, b, f"greatest(({limit}) - 1, 0)")


def f10(body, masked, ts_names):
    for m in re.finditer(r"(?<=\bINTO)\s+STRICT\b", masked, re.I):
        yield Edit("F10", m.start(), m.end(), "")


def f11(body, masked, ts_names):
    for m in re.finditer(r"\bRAISE\s*;", masked, re.I):
        yield Edit("F11", m.start(), m.end(), "NULL;")


def f12(body, masked, ts_names):
    swap = {"<": "<=", "<=": "<", ">": ">=", ">=": ">"}
    # Only a comparison standing alone: not part of <>, <<, ->, @>, <->, ~>~ and the like.
    operator = r"[<>=!~@#^&|?+*/%\-]"
    for m in re.finditer(rf"(?<!{operator[:-1]}:])(<=|>=|<|>)(?![<>=!~@#^&|?]|->)", masked):
        yield Edit("F12", m.start(), m.end(), swap[m.group()])


MUTATORS = (f01, f02, f03, f04, f05, f06, f07, f08, f09, f10, f11, f12)


def edits(body: str, ts_names: set[str] = frozenset()) -> list[Edit]:
    masked = mask(body)
    return [edit for mutator in MUTATORS for edit in mutator(body, masked, ts_names)]
