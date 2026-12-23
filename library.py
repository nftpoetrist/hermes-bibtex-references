"""What the tools answer: finding references, and checking a bibliography for mistakes."""
from __future__ import annotations

import json
import os
import re
import time as clock
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from . import bibtex
from .bibtex import Entry

SUFFIXES = (".bib",)
MAX_FILES = 200
WALK_BUDGET = 20_000
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_CALL_BYTES = 256 * 1024 * 1024  # of all files one call reads
MAX_SECONDS = 60  # for reading the files in one call
MAX_AUTHORS = 20  # names shown for one entry
MAX_VALUE = 2_000  # characters of one field in a result
MAX_RESULT = 120_000  # characters of one answer

# Fields that are not prose: shown as written, never turned into plain text.
VERBATIM = {"url", "doi", "eprint", "file", "pdf", "isbn", "issn", "urldate", "crossref", "xref", "keywords",
            "eprinttype", "archiveprefix", "primaryclass", "bibsource", "biburl", "timestamp"}

# Required fields of the standard BibTeX styles (btxdoc), alternatives joined by |.
REQUIRED = {
    "article": ("author", "title", "journal", "year"),
    "book": ("author|editor", "title", "publisher", "year"),
    "booklet": ("title",),
    "inbook": ("author|editor", "title", "chapter|pages", "publisher", "year"),
    "incollection": ("author", "title", "booktitle", "publisher", "year"),
    "inproceedings": ("author", "title", "booktitle", "year"),
    "conference": ("author", "title", "booktitle", "year"),
    "manual": ("title",),
    "mastersthesis": ("author", "title", "school", "year"),
    "misc": (),
    "phdthesis": ("author", "title", "school", "year"),
    "proceedings": ("title", "year"),
    "techreport": ("author", "title", "institution", "year"),
    "unpublished": ("author", "title", "note"),
}
# biblatex's names for the same fields; a file written for biblatex is not wrong for using them.
ALIASES = {"year": ("date",), "journal": ("journaltitle",), "school": ("institution",), "address": ("location",)}


class SettingsError(ValueError):
    """The plugin settings are unusable."""


class LookupFailed(ValueError):
    """A file asked for does not exist."""


def configured_paths(value: Any) -> list[Path]:
    if value in (None, ""):
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(p, str) and p.strip() for p in value):
        raise SettingsError("settings.paths must be a list of .bib files or folders holding them")
    return [Path(p.strip()).expanduser() for p in value]


def discover(paths: list[Path], problems: list[str]) -> dict[str, Path]:
    """The files under *paths* by the name the tools use: the file name, numbered when it repeats."""
    found: dict[str, Path] = {}
    seen: set[str] = set()
    for root in paths:
        if root.is_file():
            files: Iterator[Path] = iter([root])
        elif root.is_dir():
            files = _walk(root, problems)
        else:
            problems.append(f"{root}: no such file or folder")
            continue
        for path in files:
            real = os.path.realpath(path)
            if real in seen:
                continue
            seen.add(real)
            if len(found) >= MAX_FILES:
                problems.append(f"only the first {MAX_FILES} files are used")
                return found
            name, number = path.name, 2
            while name in found:
                name, number = f"{path.stem} ({number}){path.suffix}", number + 1
            found[name] = path
    return found


def _walk(root: Path, problems: list[str]) -> Iterator[Path]:
    looked = 0
    for folder, names, files in os.walk(root, onerror=lambda exc: problems.append(str(exc))):
        looked += 1
        if looked > WALK_BUDGET:
            problems.append(f"{root}: stopped looking after {WALK_BUDGET} folders")
            return
        names[:] = sorted(n for n in names if not n.startswith("."))
        for name in sorted(files):
            path = Path(folder, name)
            if name.lower().endswith(SUFFIXES) and not name.startswith(".") and not path.is_symlink():
                yield path


# --- What an entry says -----------------------------------------------------------------------------------

def value(entry: Entry, name: str) -> str:
    """A field in plain text, or as written for URLs, DOIs and the like."""
    raw = entry.fields.get(name, "")
    return " ".join(raw.replace("{", "").replace("}", "").split()) if name in VERBATIM else bibtex.text(raw)


def year(entry: Entry) -> str:
    """The year of ``year``, or of biblatex's ``date`` (2001-02-03, 2001/2002)."""
    for name in ("year", "date"):
        found = re.search(r"(?<![0-9])[0-9]{4}(?![0-9])", entry.fields.get(name, ""))
        if found:
            return found.group()
    return ""


def names(entry: Entry, field: str) -> list[str]:
    return [bibtex.display_name(name) for name in bibtex.split_names(entry.fields.get(field, ""))]


def venue(entry: Entry) -> str:
    for name in ("journal", "journaltitle", "booktitle", "school", "institution", "organization", "publisher",
                 "howpublished"):
        if entry.fields.get(name):
            return value(entry, name)
    return ""


def glob(pattern: str, text: str) -> bool:
    """``*`` stands for anything. Each part is looked for once, so this takes one pass."""
    first, *rest = pattern.split("*")
    if not rest:
        return text == pattern
    if not text.startswith(first) or len(text) < len(first) + len(rest[-1]) or not text.endswith(rest[-1]):
        return False
    position, end = len(first), len(text) - len(rest[-1])
    for part in rest[:-1]:
        at = text.find(part, position, end)
        if at < 0:
            return False
        position = at + len(part)
    return True


def _words(text: str) -> list[str]:
    return bibtex.fold(text).split()


def matcher(wanted: dict[str, str]) -> Callable[[Entry], bool]:
    """A test for one entry from the filters given. Words are matched without regard to case or accents."""
    tests: list[Callable[[Entry], bool]] = []
    if key := wanted.get("key", "").casefold():
        tests.append(lambda entry: glob(key, entry.key.casefold()))
    if kind := wanted.get("type", "").lower().lstrip("@"):
        tests.append(lambda entry: entry.type == kind)
    for name, fields in (("author", ("author", "editor")), ("title", ("title", "subtitle", "booktitle")),
                         ("keyword", ("keywords",))):
        if words := _words(wanted.get(name, "")):
            def has(entry: Entry, words=words, fields=fields) -> bool:
                found = bibtex.fold(" ".join(value(entry, field) for field in fields))
                return all(word in found for word in words)
            tests.append(has)
    if words := _words(wanted.get("text", "")):
        def anywhere(entry: Entry) -> bool:
            found = bibtex.fold(" ".join([entry.key, *(value(entry, field) for field in entry.fields)]))
            return all(word in found for word in words)
        tests.append(anywhere)
    if first := wanted.get("year_from"):
        tests.append(lambda entry: year(entry) >= first)
    if last := wanted.get("year_to"):
        tests.append(lambda entry: "" < year(entry) <= last)
    return lambda entry: all(test(entry) for test in tests)


# --- The tools -------------------------------------------------------------------------------------------

class Library:
    """The configured files for one call."""

    def __init__(self, paths: list[Path], wanted: str | None):
        self.problems: list[str] = []
        self.files_read: list[dict[str, Any]] = []
        self.syntax: list[dict[str, Any]] = []
        self.files = discover(paths, self.problems)
        if wanted is not None:
            if wanted not in self.files:
                raise LookupFailed(f"no configured file is named {wanted!r}; the files are: "
                                   + (", ".join(list(self.files)[:20]) or "none"))
            self.files = {wanted: self.files[wanted]}

    def read(self) -> Iterator[tuple[str, bibtex.Bibliography]]:
        left = MAX_CALL_BYTES
        end = clock.monotonic() + MAX_SECONDS
        for name, path in self.files.items():
            if clock.monotonic() > end:
                self.problems.append(f"{name} and the files after it were not read: more than {MAX_SECONDS} s")
                return
            try:
                size = path.stat().st_size
                if size > MAX_FILE_BYTES:
                    self.problems.append(f"{name}: larger than {MAX_FILE_BYTES // 2**20} MB, not read")
                    continue
                left -= size
                if left < 0:
                    self.problems.append(f"{name} and the files after it were not read: more than "
                                         f"{MAX_CALL_BYTES // 2**20} MB in all; pass file")
                    return
                with open(path, "rb") as handle:
                    data = handle.read(MAX_FILE_BYTES + 1)
            except OSError as exc:
                self.problems.append(f"{name}: {exc.strerror or exc}")
                continue
            text, encoding = bibtex.decode(data)
            parsed = bibtex.parse(text, encoding)
            row: dict[str, Any] = {"file": name, "entries": len(parsed.entries)}
            if parsed.strings:
                row["strings"] = parsed.strings
            if encoding != "utf-8":
                row["read_as"] = encoding
            self.files_read.append(row)
            yield name, parsed

    def entries(self) -> list[tuple[str, Entry]]:
        return [(name, entry) for name, parsed in self.read() for entry in parsed.entries]

    def finish(self, out: dict[str, Any]) -> dict[str, Any]:
        out = {"files": self.files_read, **out}
        if self.problems:
            out["problems"] = self.problems[:50]
        for most in (100, 50, 20, 10, 5, 2):
            if len(json.dumps(out, ensure_ascii=False)) <= MAX_RESULT:
                break
            out = _shorten(out, most)
            out["shortened"] = f"too long: only the first {most} entries of each list, and long texts are cut"
        return out


def resolve(entries: list[tuple[str, Entry]]) -> list[tuple[str, Entry, str]]:
    """Each entry with the fields it takes over from its crossref entry, as BibTeX and biber do, and the key it
    took them from. A paper in a proceedings without a booktitle takes the proceedings' title."""
    by_key: dict[str, Entry] = {}
    for _, entry in entries:
        by_key.setdefault(entry.key.casefold(), entry)
    out: list[tuple[str, Entry, str]] = []
    for name, entry in entries:
        parent = by_key.get(entry.fields.get("crossref", "").strip().casefold())
        if parent is None or parent is entry:
            out.append((name, entry, ""))
            continue
        fields = dict(entry.fields)
        for key, item in parent.fields.items():
            if key not in ("crossref", "ids"):
                fields.setdefault(key, item)
        if entry.type.startswith("in") and "booktitle" not in fields and "title" in parent.fields:
            fields["booktitle"] = parent.fields["title"]
        changed = fields != entry.fields
        out.append((name, Entry(entry.type, entry.key, entry.line, fields) if changed else entry,
                    parent.key if changed else ""))
    return out


def _shorten(value: Any, most: int) -> Any:
    if isinstance(value, dict):
        return {key: _shorten(item, most) for key, item in list(value.items())[:most]}
    if isinstance(value, list):
        return [_shorten(item, most) for item in value[:most]]
    return value[:most * 10] + "…" if isinstance(value, str) and len(value) > most * 10 else value


def _cut(text: str) -> str:
    return text if len(text) <= MAX_VALUE else text[:MAX_VALUE] + "…"


def _people(entry: Entry, field: str) -> list[str]:
    found = names(entry, field)
    if len(found) > MAX_AUTHORS:
        found = found[:MAX_AUTHORS] + [f"and {len(found) - MAX_AUTHORS} more"]
    return [_cut(name) for name in found]


def _row(name: str, entry: Entry, parent: str, details: bool) -> dict[str, Any]:
    row: dict[str, Any] = {"file": name, "key": entry.key, "type": entry.type, "line": entry.line}
    if details:
        row["fields"] = {field[:100]: _cut(value(entry, field)) for field in entry.fields}
        row["as_written"] = {field[:100]: _cut(raw) for field, raw in entry.fields.items()}
    else:
        row["author"] = _people(entry, "author")
        if not row["author"]:
            row["editor"] = _people(entry, "editor")
        row["title"] = _cut(value(entry, "title"))
        row["year"] = year(entry)
        row["in"] = _cut(venue(entry))
        for field in ("volume", "number", "pages", "doi", "url"):
            row[field] = _cut(value(entry, field))
    if parent:
        row["fields_from"] = parent
    return {key: item for key, item in row.items() if item}


def search(library: Library, wanted: dict[str, str], details: bool, limit: int, offset: int) -> dict[str, Any]:
    matches = matcher(wanted)
    found = [row for row in resolve(library.entries()) if matches(row[1])]
    # Newest first; entries of the same year in the order of the files.
    found.sort(key=lambda row: year(row[1]) or "0000", reverse=True)
    out: dict[str, Any] = {"total": len(found),
                           "entries": [_row(*row[:2], row[2], details) for row in found[offset:offset + limit]]}
    if len(found) > offset + limit:
        out["next_offset"] = offset + limit
    return library.finish(out)


def _alnum(text: str) -> str:
    return "".join(char for char in bibtex.fold(text) if char.isalnum())


def _doi(entry: Entry) -> str:
    doi = value(entry, "doi").casefold()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "http://dx.doi.org/", "doi:"):
        doi = doi.removeprefix(prefix)
    return doi.strip()


def _work(entry: Entry) -> str:
    """Title, year and the authors' (or editors') last names: two entries alike in all three are one work."""
    title = _alnum(value(entry, "title"))
    people = bibtex.split_names(entry.fields.get("author") or entry.fields.get("editor", ""))
    last = ",".join(_alnum(bibtex.text(bibtex.parse_name(name)["last"])) for name in people)
    return f"{title}|{year(entry)}|{last}" if title else ""


def check(library: Library, kinds: set[str], limit: int, offset: int) -> dict[str, Any]:
    """Mistakes a bibliography can have, each with its file and line."""
    found: list[dict[str, Any]] = []

    def add(kind: str, name: str, line: int, message: str) -> None:
        if kind in kinds:
            found.append({"kind": kind, "file": name, "line": line, "message": _cut(message)})

    entries: list[tuple[str, Entry]] = []
    for name, parsed in library.read():
        for problem in parsed.problems:
            add(problem.kind, name, problem.line, problem.message)
        entries.extend((name, entry) for entry in parsed.entries)
    by_key: dict[str, list[tuple[str, Entry]]] = {}
    for name, entry in entries:
        by_key.setdefault(entry.key.casefold(), []).append((name, entry))
    for same in by_key.values():
        for name, entry in same[1:]:
            first_name, first = same[0]
            add("repeated_key", name, entry.line, f"the key {entry.key} is also used in {first_name} line "
                                                  f"{first.line}; BibTeX keeps the first and ignores this one")
    for name, entry in entries:
        crossref = entry.fields.get("crossref", "").strip()
        if crossref and crossref.casefold() not in by_key:
            add("missing_crossref", name, entry.line, f"{entry.key}: crossref {crossref} is not an entry")
    unchecked: dict[str, int] = {}
    for name, entry, _ in resolve(entries):
        rules = REQUIRED.get(entry.type)
        if rules is None:
            unchecked[entry.type] = unchecked.get(entry.type, 0) + 1
            continue
        fields = entry.fields
        for rule in rules:
            choices = rule.split("|")
            if not any(fields.get(c, "").strip() or any(fields.get(a, "").strip() for a in ALIASES.get(c, ()))
                       for c in choices):
                add("missing_field", name, entry.line, f"{entry.key} (@{entry.type}) has no {' or '.join(choices)}")
    for kind, key_of, what in (("same_doi", _doi, "DOI"), ("same_title", _work, "title, year and authors")):
        seen: dict[str, tuple[str, Entry]] = {}
        for name, entry in entries:
            key = key_of(entry)
            if not key:
                continue
            if key in seen and seen[key][1].key.casefold() != entry.key.casefold():
                first_name, first = seen[key]
                if kind == "same_title" and any(
                        value(first, f) and value(entry, f) and value(first, f) != value(entry, f)
                        for f in ("volume", "number", "pages")):
                    continue  # a column that appears in every issue
                add(kind, name, entry.line, f"{entry.key} has the same {what} as {first.key} "
                                            f"({first_name} line {first.line}): perhaps the same work twice")
            seen.setdefault(key, (name, entry))
    counts: dict[str, int] = {}
    for problem in found:
        counts[problem["kind"]] = counts.get(problem["kind"], 0) + 1
    out: dict[str, Any] = {"entries": len(entries), "problems_total": len(found), "by_kind": counts,
                           "found": found[offset:offset + limit]}
    if unchecked:
        out["types_not_checked_for_fields"] = dict(sorted(unchecked.items(), key=lambda item: -item[1])[:50])
    if len(found) > offset + limit:
        out["next_offset"] = offset + limit
    return library.finish(out)


CHECKS = ("syntax", "undefined_string", "repeated_field", "long_value", "repeated_key", "missing_crossref",
          "missing_field", "same_doi", "same_title")
