"""Reading BibTeX files: entries, @string macros, names, and LaTeX turned into plain text.

The parser follows what BibTeX and biber accept, and never recurses: braces are counted, so a deeply nested or
unbalanced value costs one pass over the text. Macro expansion has a budget, because ``@string`` values can be
concatenations of other macros and double in size at every step.
"""
from __future__ import annotations

import bisect
import re
import unicodedata
from dataclasses import dataclass, field

MAX_VALUE_CHARS = 100_000  # of one field after its macros are expanded
EXPANSION_FACTOR = 4  # expanded text may be this many times the file, plus the value limit

MONTHS = {name: full for name, full in zip(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"),
    ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
     "November", "December"))}

_IDENTIFIER = re.compile(r"[^\s\"#%'(),={}]+")
_NUMBER = re.compile(r"[0-9]+")
_SPACE = re.compile(r"\s*")
_BRACE = re.compile(r"[{}]")
_QUOTED = re.compile(r'[{}"]')
_ENTRY_START = re.compile(r"^[ \t]*@", re.MULTILINE)


@dataclass
class Entry:
    type: str  # lower case
    key: str
    line: int
    fields: dict[str, str] = field(default_factory=dict)  # lower-case name -> value without its outer delimiters


@dataclass
class Problem:
    kind: str  # syntax, undefined_string, repeated_field, long_value
    line: int
    message: str


@dataclass
class Bibliography:
    entries: list[Entry] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    strings: int = 0
    preambles: int = 0
    encoding: str = "utf-8"


class _Syntax(Exception):
    def __init__(self, position: int, message: str):
        super().__init__(message)
        self.position = position


def decode(data: bytes) -> tuple[str, str]:
    """The text of a file, and the encoding it was read in: UTF-8 if it is valid, else Windows-1252."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace"), "utf-16"
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace"), "windows-1252"


class _Parser:
    def __init__(self, text: str, out: Bibliography):
        self.text, self.out = text, out
        self.macros: dict[str, str] = dict(MONTHS)
        self.budget = EXPANSION_FACTOR * len(text) + MAX_VALUE_CHARS
        self._lines = [m.start() for m in re.finditer("\n", text)]

    def line(self, position: int) -> int:
        return bisect.bisect_right(self._lines, position - 1) + 1

    def problem(self, kind: str, position: int, message: str) -> None:
        self.out.problems.append(Problem(kind, self.line(position), message))

    def space(self, position: int) -> int:
        return _SPACE.match(self.text, position).end()

    def run(self) -> None:
        text, position = self.text, 0
        while (at := text.find("@", position)) >= 0:
            try:
                position = self.block(at + 1)
            except _Syntax as exc:
                self.problem("syntax", exc.position, str(exc))
                # Go on at the next line that starts with @, as BibTeX and biber do.
                found = _ENTRY_START.search(text, max(exc.position, at + 1))
                position = found.end() - 1 if found else len(text)

    def block(self, position: int) -> int:
        text = self.text
        position = self.space(position)
        found = _IDENTIFIER.match(text, position)
        if not found:
            if text[position:position + 1] in ("{", "("):
                raise _Syntax(position, "@ without an entry type")
            return position  # an @ in the text between entries
        kind = found.group().lower()
        position = self.space(found.end())
        if position >= len(text) or text[position] not in "{(":
            if kind == "comment":
                return position
            raise _Syntax(found.start(), f"@{found.group()} is not followed by {{ or (")
        close = "}" if text[position] == "{" else ")"
        start = position
        position += 1
        if kind == "comment":
            return self.skip_braces(start) if close == "}" else self.skip_to(start, ")")
        if kind == "preamble":
            self.out.preambles += 1
            _, position = self.value(position, start)
            return self.close(position, close)
        if kind == "string":
            position = self.space(position)
            name = _IDENTIFIER.match(text, position)
            if not name:
                raise _Syntax(position, "@string without a name")
            position = self.space(name.end())
            if text[position:position + 1] != "=":
                raise _Syntax(position, f"@string {name.group()} has no =")
            value, position = self.value(position + 1, start)
            self.macros[name.group().lower()] = value
            self.out.strings += 1
            return self.close(position, close)
        return self.entry(kind, start, position, close)

    def entry(self, kind: str, start: int, position: int, close: str) -> int:
        text = self.text
        position = self.space(position)
        stops = ",}" if close == "}" else ",)"
        end = position
        while end < len(text) and text[end] not in stops and not text[end].isspace():
            end += 1
        key = text[position:end]
        entry = Entry(kind, key, self.line(start))
        position = self.space(end)
        while True:
            if position >= len(text):
                raise _Syntax(start, f"@{kind}{{{key} is not closed")
            if text[position] == close:
                self.out.entries.append(entry)
                return position + 1
            if text[position] != ",":
                raise _Syntax(position, f"expected , or {close} in @{kind}{{{key}")
            position = self.space(position + 1)
            if text[position:position + 1] == close:
                continue
            name = _IDENTIFIER.match(text, position)
            if not name:
                raise _Syntax(position, f"expected a field name in @{kind}{{{key}")
            position = self.space(name.end())
            if text[position:position + 1] != "=":
                raise _Syntax(position, f"field {name.group()} of @{kind}{{{key} has no =")
            value, position = self.value(position + 1, start)
            field_name = name.group().lower()
            if field_name in entry.fields:
                self.problem("repeated_field", name.start(),
                             f"{key}: the field {field_name} is given twice; the first one counts")
            else:
                entry.fields[field_name] = value

    def value(self, position: int, start: int) -> tuple[str, int]:
        """A field value: parts joined by #, each in braces, in quotes, a number or a macro name."""
        text = self.text
        parts: list[str] = []
        size = 0
        while True:
            position = self.space(position)
            if position >= len(text):
                raise _Syntax(start, "the file ends inside an entry")
            char = text[position]
            if char == "{":
                end = self.skip_braces(position)
                part = text[position + 1:end - 1]
            elif char == '"':
                end = self.skip_quoted(position)
                part = text[position + 1:end - 1]
            elif number := _NUMBER.match(text, position):
                end, part = number.end(), number.group()
            elif name := _IDENTIFIER.match(text, position):
                end = name.end()
                part = self.macros.get(name.group().lower(), "")
                if name.group().lower() not in self.macros:
                    self.problem("undefined_string", position, f"the @string {name.group()} is not defined")
            else:
                raise _Syntax(position, "expected a value")
            if size + len(part) > MAX_VALUE_CHARS or len(part) > self.budget:
                part = part[:max(0, min(MAX_VALUE_CHARS - size, self.budget))]
                self.problem("long_value", position, f"a value longer than {MAX_VALUE_CHARS} characters was cut")
            self.budget -= len(part)
            size += len(part)
            parts.append(part)
            position = self.space(end)
            if text[position:position + 1] != "#":
                return "".join(parts), position
            position += 1

    def skip_braces(self, position: int) -> int:
        """The position after the brace that closes the one at *position*."""
        depth = 0
        for found in _BRACE.finditer(self.text, position):
            depth += 1 if found.group() == "{" else -1
            if not depth:
                return found.end()
        raise _Syntax(position, "a { is never closed")

    def skip_quoted(self, position: int) -> int:
        depth = 0
        for found in _QUOTED.finditer(self.text, position + 1):
            char = found.group()
            if char == '"' and not depth:
                return found.end()
            if char != '"':
                depth += 1 if char == "{" else -1
                if depth < 0:
                    break
        raise _Syntax(position, 'a " is never closed')

    def skip_to(self, position: int, char: str) -> int:
        end = self.text.find(char, position)
        if end < 0:
            raise _Syntax(position, f"no closing {char}")
        return end + 1

    def close(self, position: int, close: str) -> int:
        position = self.space(position)
        if self.text[position:position + 1] != close:
            raise _Syntax(position, f"expected {close}")
        return position + 1


def parse(text: str, encoding: str = "utf-8") -> Bibliography:
    out = Bibliography(encoding=encoding)
    _Parser(text, out).run()
    return out


# --- LaTeX to plain text -----------------------------------------------------------------------------------

_ACCENTS = {"'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303", "=": "\u0304",
            ".": "\u0307", "u": "\u0306", "v": "\u030c", "H": "\u030b", "c": "\u0327", "k": "\u0328",
            "r": "\u030a", "d": "\u0323", "b": "\u0331"}
_SYMBOLS = {"ss": "ß", "o": "ø", "O": "Ø", "aa": "å", "AA": "Å", "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ",
            "l": "ł", "L": "Ł", "i": "ı", "j": "ȷ", "dh": "ð", "DH": "Ð", "th": "þ", "TH": "Þ", "ng": "ŋ",
            "NG": "Ŋ", "S": "§", "P": "¶", "copyright": "©", "pounds": "£", "dag": "†", "ddag": "‡",
            "textendash": "–", "textemdash": "—", "ldots": "…", "dots": "…", "textellipsis": "…",
            "TeX": "TeX", "LaTeX": "LaTeX", "BibTeX": "BibTeX", "LaTeXe": "LaTeX2e", "slash": "/",
            "textquoteleft": "‘", "textquoteright": "’", "textquotedblleft": "“", "textquotedblright": "”",
            "guillemotleft": "«", "guillemotright": "»", "euro": "€", "textregistered": "®",
            "texttrademark": "™", "textdegree": "°", "textbackslash": "\\"}
_LETTER = re.compile(r"[A-Za-z]+|.", re.DOTALL)


def text(value: str) -> str:
    """A field as it reads: accents and special letters as Unicode, without braces and formatting commands."""
    out: list[str] = []
    pending: list[str] = []  # combining accents for the next letter
    i, n = 0, len(value)

    def emit(chars: str) -> None:
        if pending and chars:
            out.append(chars[0] + "".join(reversed(pending)) + chars[1:])
            pending.clear()
        else:
            out.append(chars)

    while i < n:
        char = value[i]
        if char == "\\" and i + 1 < n:
            name = _LETTER.match(value, i + 1).group()
            i += 1 + len(name)
            if name in _ACCENTS:
                pending.append(_ACCENTS[name])  # a space before its letter is skipped below
            elif name in _SYMBOLS:
                emit(_SYMBOLS[name])
                if name.isalpha():  # Stra\ss e: the space after a letter command is not text
                    while i < n and value[i] == " ":
                        i += 1
            elif not name.isalpha():
                emit(name)  # \& \% \$ \# \_ \{ \} and \\ (as a line break: a space)
                if name == "\\":
                    out[-1] = " "
            # any other command (\emph, \textit, \url, \mbox ...) is dropped and its argument kept
            continue
        if char in "{}":
            i += 1
            continue
        if char == "$":
            i += 1
            continue
        if char == "~":
            emit(" ")
        elif value.startswith("---", i):
            emit("—")
            i += 2
        elif value.startswith("--", i):
            emit("–")
            i += 1
        elif char.isspace():
            if pending:  # \' e: the accent still waits for its letter
                i += 1
                continue
            emit(" ")
        else:
            emit(char)
        i += 1
    if pending:
        out.append("".join(pending))
    return " ".join(unicodedata.normalize("NFC", "".join(out)).split())


def fold(value: str) -> str:
    """For comparing: case and accents ignored, so that Gödel finds Godel."""
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


# --- Names ----------------------------------------------------------------------------------------------

def _split_level0(value: str, separator: re.Pattern[str]) -> list[str]:
    """*value* split where *separator* matches outside braces."""
    parts, depth, start = [], 0, 0
    position = 0
    while position < len(value):
        char = value[position]
        if char == "{":
            depth += 1
        elif char == "}":
            depth = max(0, depth - 1)
        elif not depth and (found := separator.match(value, position)):
            parts.append(value[start:position])
            position = start = found.end()
            continue
        position += 1
    parts.append(value[start:])
    return parts


_AND = re.compile(r"\s+and\s+", re.IGNORECASE)
_COMMA = re.compile(r",")
_BLANK = re.compile(r"[\s~]+")


def split_names(value: str) -> list[str]:
    """The names of an author or editor field: ``A and B and others``."""
    return [name.strip() for name in _split_level0(value.strip(), _AND) if name.strip()]


def _lower(word: str) -> bool | None:
    """Whether a name word starts in lower case, as BibTeX decides: a special character like {\\'e} counts by its
    letter, other brace groups and non-letters are skipped. None when it has no letter at all."""
    depth = 0
    position = 0
    while position < len(word):
        char = word[position]
        if char == "{":
            if not depth and word[position + 1:position + 2] == "\\":
                command = _LETTER.match(word, position + 2).group()
                if command in _SYMBOLS:
                    return command[0].islower()
                rest = word[position + 2 + len(command):]
                letter = next((c for c in rest if c.isalpha()), "")
                return letter.islower() if letter else None
            depth += 1
        elif char == "}":
            depth = max(0, depth - 1)
        elif not depth and char.isalpha():
            return char.islower()
        position += 1
    return None


def parse_name(name: str) -> dict[str, str]:
    """first, von, last and jr parts, by BibTeX's rules for ``First von Last``, ``von Last, First`` and
    ``von Last, Jr, First``."""
    pieces = [piece.strip() for piece in _split_level0(name, _COMMA)]
    words = lambda part: [w for w in _split_level0(part, _BLANK) if w]  # noqa: E731
    first: list[str] = []
    jr: list[str] = []
    if len(pieces) == 1:
        tokens = words(pieces[0])
        von_at = next((i for i, w in enumerate(tokens[:-1]) if _lower(w)), None)
        if von_at is None:
            first, rest = tokens[:-1], tokens[-1:]
        else:
            first, rest = tokens[:von_at], tokens[von_at:]
    else:
        rest = words(pieces[0])
        if len(pieces) == 2:
            first = words(pieces[1])
        else:
            jr, first = words(pieces[1]), words(", ".join(pieces[2:]))
    # In "von Last" the von part is the longest run of lower-case words that leaves a last name.
    last_von = max((i for i, w in enumerate(rest[:-1]) if _lower(w)), default=-1)
    von, last = rest[:last_von + 1], rest[last_von + 1:]
    return {"first": " ".join(first), "von": " ".join(von), "last": " ".join(last), "jr": " ".join(jr)}


def display_name(name: str) -> str:
    """``von Last, Jr, First`` in plain text; ``others`` is "others"."""
    if name.strip().lower() == "others":
        return "others"
    parts = {key: text(value) for key, value in parse_name(name).items()}
    last = " ".join(x for x in (parts["von"], parts["last"]) if x)
    return ", ".join(x for x in (last, parts["jr"], parts["first"]) if x)
