"""Tests on bibliographies written here, and on what BibTeX files in the wild contain.

Set ``BIBTEX_REFERENCES_REAL`` to .bib files or folders (separated by the OS path separator) to also read real
files and compare them with the ``bibtexparser`` package (2.x).
"""
import importlib
import json
import os
import socket
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

MAIN = r"""Text outside entries is a comment.
@String{ tug = "TeX Users Group" }
@string(acm = {ACM})
@STRING{both = tug # " and " # acm}
@comment{ @article{not-an-entry, title = {hidden}} }
@preamble{ "\newcommand{\noop}[1]{}" }

@Article{knuth:1984,
  author   = {Donald E. Knuth},
  title    = {Literate Programming},
  journal  = {The Computer Journal},
  year     = 1984,
  volume   = "27", number = {2},
  pages    = {97--111},
  month    = may,
  doi      = {10.1093/comjnl/27.2.97},
  keywords = {programming, documentation},
}

@book{goedel,
  author = {G{\"o}del, Kurt and others},
  title = {{\"U}ber formal unentscheidbare S{\"a}tze},
  publisher = both,
  year = {1931},
  note = "a {"}quoted{"} {word}, 50\% off \& more",
  note = {the second note is ignored},
}

@Proceedings{stoc83,
  title = {Proc. Fifteenth Annual ACM Symposium on the Theory of Computing},
  booktitle = {Proc. STOC},
  editor = {David Johnson},
  publisher = acm,
  year = 1983,
  address = {Boston},
}

@InProceedings(oaho:1983,
  author = "Alfred V. Oaho and Jeffrey D. Ullman and Mihalis Yannakakis",
  title = "On Notions of Information Transfer in {VLSI} Circuits",
  pages = "133--139",
  crossref = "stoc83"
)

@misc{empty}

@phdthesis{lowe,
  author = {Charles Louis Xavier Joseph de la Vall{\'e}e Poussin},
  title = {Th\`ese},
  school = {Louvain},
  date = {1891-05},
}
"""

BROKEN = """@article{good1, title = {One}, author = {A. Writer}, journal = {J}, year = 2001}
@article{bad1, title = {Never closed, author = {B}}
@article{good2, title = {Two}, author = {C. Writer}, journal = {J}, year = 2002}
@article{bad2 title = {no comma}}
@article{good3, title = {Three}, author = {D. Writer}, journal = {J}, year = 2003, crossref = {nowhere}}
@article{GOOD1, title = {One again}, author = {E}, journal = {J}, year = 2001, journal = {K}}
@article{dup, title = {Literate {P}rogramming}, author = {Knuth, D. E.}, year = 1984, journal = {Comp. J.},
  doi = {https://doi.org/10.1093/COMJNL/27.2.97}}
@book{nofields, title = {X}, publisher = undefinedmacro}
"""


@pytest.fixture(scope="module")
def plugin():
    sys.path.insert(0, str(ROOT.parent))
    try:
        return importlib.import_module(ROOT.name)
    finally:
        sys.path.remove(str(ROOT.parent))


@pytest.fixture(scope="module")
def bibtex(plugin):
    return sys.modules[f"{ROOT.name}.bibtex"]


@pytest.fixture(scope="module")
def library(plugin):
    return sys.modules[f"{ROOT.name}.library"]


class _Ctx:
    """The slice of Hermes's PluginContext this plugin uses."""

    def __init__(self, settings):
        self.settings, self.tools = settings, {}

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def register_tool(self, **kw):
        self.tools[kw["name"]] = kw


def _tools(plugin, *paths):
    ctx = _Ctx({"paths": [str(p) for p in paths]})
    plugin.register(ctx)
    return {name: (lambda handler: lambda **args: json.loads(handler(args)))(kw["handler"])
            for name, kw in ctx.tools.items()}


def _write(path: Path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return path


@pytest.fixture
def tools(plugin, tmp_path):
    return _tools(plugin, _write(tmp_path / "refs/main.bib", MAIN).parent)


def test_registers_the_declared_tools_only_while_configured(plugin):
    ctx = _Ctx({})
    plugin.register(ctx)
    declared = (ROOT / "plugin.yaml").read_text(encoding="utf-8")
    assert list(ctx.tools) == ["bib_search", "bib_check"]
    assert all(f"  - {name}\n" in declared for name in ctx.tools)
    assert not any(kw["check_fn"]() for kw in ctx.tools.values())
    ctx.settings["paths"] = "/somewhere"
    assert all(kw["check_fn"]() for kw in ctx.tools.values())
    ctx.settings["paths"] = [""]
    assert not any(kw["check_fn"]() for kw in ctx.tools.values())
    assert "error" in json.loads(ctx.tools["bib_search"]["handler"]({}))


# --- Parsing ---------------------------------------------------------------------------------------------

def test_parses_entries_strings_and_delimiters(bibtex):
    parsed = bibtex.parse(MAIN)
    assert [(e.type, e.key) for e in parsed.entries] == [
        ("article", "knuth:1984"), ("book", "goedel"), ("proceedings", "stoc83"), ("inproceedings", "oaho:1983"),
        ("misc", "empty"), ("phdthesis", "lowe")]
    assert (parsed.strings, parsed.preambles) == (3, 1)
    knuth, goedel, _, oaho, empty, _ = parsed.entries
    assert knuth.fields["year"] == "1984" and knuth.fields["number"] == "2" and knuth.fields["month"] == "May"
    assert knuth.line == 8 and empty.fields == {}
    assert goedel.fields["publisher"] == "TeX Users Group and ACM"
    assert goedel.fields["title"] == '{\\"U}ber formal unentscheidbare S{\\"a}tze'
    assert goedel.fields["note"] == 'a {"}quoted{"} {word}, 50\\% off \\& more'
    assert oaho.fields["crossref"] == "stoc83" and oaho.fields["title"].endswith("{VLSI} Circuits")
    assert [(p.kind, p.line) for p in parsed.problems] == [("repeated_field", 26)]


def test_recovers_from_syntax_errors_at_the_next_entry(bibtex):
    parsed = bibtex.parse(BROKEN)
    assert [e.key for e in parsed.entries] == ["good1", "good2", "good3", "GOOD1", "dup", "nofields"]
    kinds = [(p.kind, p.line) for p in parsed.problems]
    # bad1's braces balance, so BibTeX, too, finds the mistake where good2 begins.
    assert ("syntax", 3) in kinds and ("syntax", 4) in kinds
    assert ("repeated_field", 6) in kinds and ("undefined_string", 9) in kinds
    assert parsed.entries[-1].fields["publisher"] == ""


@pytest.mark.parametrize("text", [
    "@article{x, title = {never closed",
    '@article{x, title = "never closed',
    "@article{x, title = }",
    "@article{x, = {no name}}",
    "@article{x, title {no equals}}",
    "@string{= {x}}",
    "@article",
    "@{x}",
    "@article{x, title = {a}} }}}} @",
])
def test_broken_input_is_reported_not_raised(bibtex, text):
    parsed = bibtex.parse(text)
    assert all(e.key == "x" for e in parsed.entries)
    assert parsed.problems or parsed.entries


def test_an_at_sign_between_entries_is_an_error_as_in_bibtex(bibtex):
    parsed = bibtex.parse("mail me@example.org\n@misc{a}\n@{b}\n@misc{c}\n@comment not braced\n@misc{d}")
    assert [e.key for e in parsed.entries] == ["a", "c", "d"]
    assert [(p.kind, p.line) for p in parsed.problems] == [("syntax", 1), ("syntax", 3)]


def test_string_expansion_is_bounded(bibtex):
    # Every @string doubles the one before: 2**60 characters unless expansion is limited.
    text = '@string{s0 = "xxxxxxxxxx"}\n' + "".join(f"@string{{s{i} = s{i-1} # s{i-1}}}\n" for i in range(1, 61))
    text += "@misc{bomb, note = s60 # s60}\n"
    start = time.monotonic()
    parsed = bibtex.parse(text)
    assert time.monotonic() - start < 5
    assert len(parsed.entries[0].fields["note"]) <= bibtex.MAX_VALUE_CHARS
    assert any(p.kind == "long_value" for p in parsed.problems)


def test_all_expansion_in_a_file_is_bounded(bibtex):
    text = '@string{s0 = "xxxxxxxxxx"}\n' + "".join(f"@string{{s{i} = s{i-1} # s{i-1}}}\n" for i in range(1, 20))
    text += "".join(f"@misc{{k{n}, note = s19}}\n" for n in range(300))
    parsed = bibtex.parse(text)
    expanded = sum(len(e.fields["note"]) for e in parsed.entries)
    assert expanded <= bibtex.EXPANSION_FACTOR * len(text) + bibtex.MAX_VALUE_CHARS
    assert len(parsed.entries) == 300 and any(p.kind == "long_value" for p in parsed.problems)


def test_deep_nesting_costs_one_pass(bibtex):
    depth = 200_000
    parsed = bibtex.parse("@misc{deep, note = " + "{" * depth + "x" + "}" * depth + "}")
    assert parsed.entries[0].fields["note"] == "{" * bibtex.MAX_VALUE_CHARS
    assert [p.kind for p in parsed.problems] == ["long_value"]
    parsed = bibtex.parse("@misc{open, note = " + "{" * depth + "}\n@misc{next, note = {ok}}")
    assert [e.key for e in parsed.entries] == ["next"] and parsed.problems[0].kind == "syntax"


def test_decodes_utf8_windows1252_and_utf16(bibtex):
    assert bibtex.decode("Gödel".encode()) == ("Gödel", "utf-8")
    assert bibtex.decode(b"\xef\xbb\xbfG\xc3\xb6del") == ("Gödel", "utf-8")
    assert bibtex.decode("Gödel".encode("cp1252")) == ("Gödel", "windows-1252")
    assert bibtex.decode("Gödel".encode("utf-16")) == ("Gödel", "utf-16")


# --- Plain text and names ----------------------------------------------------------------------------------

@pytest.mark.parametrize("raw, plain", [
    ('{\\"U}ber S{\\"a}tze', "Über Sätze"),
    ("G\\\"{o}del", "Gödel"),
    ("Vall{\\'e}e Poussin", "Vallée Poussin"),
    ("\\'{E}mile \\c{C}a \\v Sedl\\'a\\v{c}ek", "Émile Ça Šedláček"),
    ("Erd\\H{o}s \\L{}ukasiewicz {\\ss} {\\o} {\\aa}", "Erdős Łukasiewicz ß ø å"),
    ("pages 97--111 --- and \\emph{so} on", "pages 97–111 — and so on"),
    ("50\\% off \\& more, \\$5, a\\_b", "50% off & more, $5, a_b"),
    ("Proc.~STOC $O(n^2)$", "Proc. STOC O(n^2)"),
    ("\\TeX{} and \\LaTeX", "TeX and LaTeX"),
    ("{\\relax Ch}ristian  \n  spaces", "Christian spaces"),
    ("Fran\\c cois \\u a {\\ss} x", "François ă ß x"),
    ("Stra\\ss e and \\o re", "Straße and øre"),
])
def test_latex_becomes_plain_text(bibtex, raw, plain):
    assert bibtex.text(raw) == plain


def test_folding_ignores_case_and_accents(bibtex):
    assert bibtex.fold("GÖDEL Émile") == "godel emile"


@pytest.mark.parametrize("field, names", [
    ("Donald E. Knuth", ["Knuth, Donald E."]),
    ("Knuth, Donald E.", ["Knuth, Donald E."]),
    ("Ludwig van Beethoven", ["van Beethoven, Ludwig"]),
    ("van Beethoven, Ludwig", ["van Beethoven, Ludwig"]),
    ("Charles Louis Xavier Joseph de la Vall{\\'e}e Poussin", ["de la Vallée Poussin, Charles Louis Xavier Joseph"]),
    ("Ford, Jr., Henry", ["Ford, Jr., Henry"]),
    ("{Barnes and Noble, Inc.}", ["Barnes and Noble, Inc."]),
    ("A. Writer AND B. Writer and others", ["Writer, A.", "Writer, B.", "others"]),
    ("{\\'E}mile Zola", ["Zola, Émile"]),
    ("Jean de {L}a Fontaine", ["de La Fontaine, Jean"]),
    ("Plato", ["Plato"]),
])
def test_names_follow_bibtex_rules(bibtex, field, names):
    assert [bibtex.display_name(n) for n in bibtex.split_names(field)] == names


def test_name_parts(bibtex):
    assert bibtex.parse_name("Ludwig van Beethoven") == {"first": "Ludwig", "von": "van", "last": "Beethoven",
                                                         "jr": ""}
    assert bibtex.parse_name("de la Fontaine, Jr, Jean") == {"first": "Jean", "von": "de la", "last": "Fontaine",
                                                             "jr": "Jr"}


# --- bib_search ----------------------------------------------------------------------------------------------

def test_newest_first_with_plain_text(tools):
    out = tools["bib_search"](limit=2)
    assert out["files"] == [{"file": "main.bib", "entries": 6, "strings": 3}]
    assert (out["total"], out["next_offset"]) == (6, 2)
    assert out["entries"][1]["key"] == "stoc83" and out["entries"][1]["editor"] == ["Johnson, David"]
    assert out["entries"][0] == {"file": "main.bib", "key": "knuth:1984", "type": "article", "line": 8,
                                 "author": ["Knuth, Donald E."], "title": "Literate Programming", "year": "1984",
                                 "in": "The Computer Journal", "volume": "27", "number": "2", "pages": "97–111",
                                 "doi": "10.1093/comjnl/27.2.97"}
    rest = tools["bib_search"](offset=3)
    assert [e["key"] for e in rest["entries"]] == ["goedel", "lowe", "empty"] and "next_offset" not in rest
    assert rest["entries"][1] == {"file": "main.bib", "key": "lowe", "type": "phdthesis", "line": 47,
                                  "author": ["de la Vallée Poussin, Charles Louis Xavier Joseph"],
                                  "title": "Thèse", "year": "1891", "in": "Louvain"}
    assert rest["entries"][0]["author"] == ["Gödel, Kurt", "others"] and rest["entries"][2] == {
        "file": "main.bib", "key": "empty", "type": "misc", "line": 45}


def test_a_paper_takes_the_title_of_proceedings_without_a_booktitle(plugin, tmp_path):
    tools = _tools(plugin, _write(tmp_path / "p.bib", "@proceedings{p, title = {Proc. Things}, year = 2000}\n"
                                                      "@inproceedings{a, author = {A. B}, title = {T}, crossref = {p}}"))
    assert tools["bib_search"](key="a")["entries"][0]["in"] == "Proc. Things"


def test_urls_and_dois_are_shown_as_written(plugin, tmp_path):
    tools = _tools(plugin, _write(tmp_path / "u.bib", "@misc{u, title = {a--b}, url = {http://example.org/~me/a--b},"
                                                      " doi = {10.1000/x--y}}"))
    entry = tools["bib_search"]()["entries"][0]
    assert (entry["title"], entry["url"], entry["doi"]) == ("a–b", "http://example.org/~me/a--b", "10.1000/x--y")


def test_crossref_entries_take_the_missing_fields(tools):
    oaho = tools["bib_search"](key="oaho*")["entries"][0]
    assert oaho["year"] == "1983" and oaho["fields_from"] == "stoc83"
    assert oaho["in"] == "Proc. STOC"  # the proceedings' booktitle, as BibTeX copies it
    assert oaho["author"] == ["Oaho, Alfred V.", "Ullman, Jeffrey D.", "Yannakakis, Mihalis"]
    full = tools["bib_search"](key="oaho:1983", details=True)["entries"][0]
    assert full["fields"]["address"] == "Boston" and full["as_written"]["pages"] == "133--139"


@pytest.mark.parametrize("filters, keys", [
    ({"author": "godel"}, ["goedel"]), ({"author": "GÖDEL kurt"}, ["goedel"]), ({"author": "johnson"}, ["stoc83", "oaho:1983"]),
    ({"author": "ullman"}, ["oaho:1983"]), ({"author": "poussin vallee"}, ["lowe"]),
    ({"title": "uber satze"}, ["goedel"]), ({"title": "vlsi notions"}, ["oaho:1983"]),
    ({"title": "proc stoc"}, ["stoc83", "oaho:1983"]), ({"keyword": "documentation"}, ["knuth:1984"]),
    ({"key": "KNUTH:*"}, ["knuth:1984"]), ({"key": "*8*"}, ["knuth:1984", "stoc83", "oaho:1983"]),
    ({"key": "knuth"}, []), ({"type": "@Book"}, ["goedel"]), ({"year_from": "1931", "year_to": "1983"},
                                                              ["stoc83", "oaho:1983", "goedel"]),
    ({"year_to": "1900"}, ["lowe"]), ({"text": "users group"}, ["goedel"]), ({"text": "boston"}, ["stoc83",
                                                                                                "oaho:1983"]),
    ({"text": "comjnl"}, ["knuth:1984"]), ({"text": "50% more"}, ["goedel"]), ({"text": "hidden"}, []),
])
def test_filters(tools, filters, keys):
    assert [e["key"] for e in tools["bib_search"](**filters)["entries"]] == keys


def test_many_files_by_name(plugin, tmp_path):
    _write(tmp_path / "a/refs.bib", MAIN)
    _write(tmp_path / "b/refs.bib", "@misc{other, title = {Other}}")
    _write(tmp_path / "b/.hidden/x.bib", "@misc{hidden1}")
    _write(tmp_path / "b/notes.txt", "@misc{text1}")
    _write(tmp_path / "b/.dot.bib", "@misc{dotfile}")
    (tmp_path / "b/link.bib").symlink_to(_write(tmp_path / "elsewhere/secret.bib", "@misc{secret}"))
    tools = _tools(plugin, tmp_path / "a", tmp_path / "b", tmp_path / "missing")
    out = tools["bib_search"]()
    assert [f["file"] for f in out["files"]] == ["refs.bib", "refs (2).bib"]
    assert out["total"] == 7 and out["problems"] == [f"{tmp_path / 'missing'}: no such file or folder"]
    assert [e["key"] for e in tools["bib_search"](file="refs (2).bib")["entries"]] == ["other"]
    assert "no configured file" in tools["bib_search"](file="nope.bib")["error"]


def test_windows1252_files(plugin, tmp_path):
    tools = _tools(plugin, _write(tmp_path / "old.bib", "@book{x, author = {Gödel, K.}, title = {Sätze}}".encode("cp1252")))
    out = tools["bib_search"](author="gödel")
    assert out["files"] == [{"file": "old.bib", "entries": 1, "read_as": "windows-1252"}]
    assert out["entries"][0]["title"] == "Sätze"


@pytest.mark.parametrize("args, message", [
    ({"limit": 0}, "limit"), ({"limit": "5"}, "limit"), ({"offset": -1}, "offset"), ({"details": "yes"}, "details"),
    ({"year_from": "84"}, "year_from"), ({"author": "x" * 201}, "author"), ({"title": 5}, "title"),
])
def test_bad_arguments(tools, args, message):
    assert message in tools["bib_search"](**args)["error"]


def test_bad_check_kinds(tools):
    assert "kinds" in tools["bib_check"](kinds=["nope"])["error"]
    assert "kinds" in tools["bib_check"](kinds="syntax")["error"]


# --- bib_check --------------------------------------------------------------------------------------------

def test_check_finds_each_kind_of_mistake(plugin, tmp_path):
    _write(tmp_path / "refs/broken.bib", BROKEN)
    _write(tmp_path / "refs/main.bib", MAIN)
    tools = _tools(plugin, tmp_path / "refs")
    out = tools["bib_check"](limit=100)
    found = {(p["kind"], p["file"], p["line"]) for p in out["found"]}
    assert out["by_kind"] == {"syntax": 2, "repeated_field": 2, "undefined_string": 1, "repeated_key": 1,
                              "missing_crossref": 1, "missing_field": 3, "same_doi": 1, "same_title": 1}
    assert {("syntax", "broken.bib", 3), ("syntax", "broken.bib", 4), ("repeated_key", "broken.bib", 6),
            ("missing_crossref", "broken.bib", 5), ("undefined_string", "broken.bib", 9),
            ("repeated_field", "main.bib", 26), ("same_doi", "main.bib", 8), ("same_title", "main.bib", 8)} <= found
    # The publisher of nofields is an undefined macro, so it is empty, as in BibTeX. The paper takes booktitle
    # and year from its proceedings, and biblatex's date counts as the year of lowe, so neither lacks anything.
    assert sorted(p["message"] for p in out["found"] if p["kind"] == "missing_field") == [
        "nofields (@book) has no author or editor", "nofields (@book) has no publisher",
        "nofields (@book) has no year"]
    assert out["entries"] == 12 and out["problems_total"] == 12


def test_check_kinds_and_paging(plugin, tmp_path):
    tools = _tools(plugin, _write(tmp_path / "broken.bib", BROKEN))
    out = tools["bib_check"](kinds=["syntax"], limit=1)
    assert out["by_kind"] == {"syntax": 2} and len(out["found"]) == 1 and out["next_offset"] == 1
    assert tools["bib_check"](kinds=["syntax"], offset=1)["found"][0]["line"] == 4


def test_columns_in_every_issue_are_not_the_same_work(plugin, tmp_path):
    text = "".join(f"@article{{col{n}, author = {{A. Editor}}, title = {{From the Editor}}, journal = {{J}}, "
                   f"year = 2001, number = {n}}}\n" for n in range(1, 4))
    tools = _tools(plugin, _write(tmp_path / "j.bib", text))
    assert tools["bib_check"]()["problems_total"] == 0


def test_types_without_rules_are_listed(plugin, tmp_path):
    tools = _tools(plugin, _write(tmp_path / "x.bib", "@online{a, title = {A}}\n@online{b}\n@misc{c}"))
    assert tools["bib_check"]()["types_not_checked_for_fields"] == {"online": 2}


# --- Safety and limits ----------------------------------------------------------------------------------

def test_reads_nothing_but_bib_files_and_writes_nothing(plugin, tmp_path, monkeypatch):
    folder = _write(tmp_path / "refs/main.bib", MAIN).parent
    _write(folder / "broken.bib", BROKEN)
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.rglob("*")}

    def no_network(*args, **kwargs):
        raise AssertionError("network used")
    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    tools = _tools(plugin, folder)
    assert tools["bib_search"](text="knuth")["total"] == 2
    assert tools["bib_check"]()["problems_total"] > 0
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.rglob("*")} == before
    assert sorted(p.name for p in folder.iterdir()) == ["broken.bib", "main.bib"]


def test_large_files_are_skipped(plugin, library, tmp_path, monkeypatch):
    monkeypatch.setattr(library, "MAX_FILE_BYTES", 100)
    tools = _tools(plugin, _write(tmp_path / "big.bib", MAIN))
    out = tools["bib_search"]()
    assert out["total"] == 0 and "larger than" in out["problems"][0]


def test_long_answers_are_shortened(plugin, library, tmp_path):
    text = "".join(f"@misc{{k{n}, title = {{{'word ' * 300}}}, author = {{"
                   + " and ".join(f"Author{i} Person" for i in range(40)) + "}}\n" for n in range(100))
    tools = _tools(plugin, _write(tmp_path / "long.bib", text))
    out = tools["bib_search"](limit=100)
    assert len(json.dumps(out, ensure_ascii=False)) <= library.MAX_RESULT
    assert "shortened" in out
    assert tools["bib_search"](limit=1)["entries"][0]["author"][-1] == "and 20 more"


def test_hostile_files_stay_fast(plugin, tmp_path):
    hostile = {
        "ats.bib": "@" * 2_000_000,
        "braces.bib": "@misc{x, note = " + "{" * 1_000_000,
        "quotes.bib": '@misc{x, note = "' + "{}" * 500_000,
        "hashes.bib": "@misc{x, note = " + "a # " * 300_000 + "a}",
        "fields.bib": "@misc{x, " + "".join(f"f{i} = {{v}}, " for i in range(200_000)) + "}",
        "names.bib": "@misc{x, author = {" + " and ".join(["A"] * 200_000) + "}}",
        "nul.bib": "\x00" * 1_000_000,
        "keys.bib": "@misc{" + "k" * 2_000_000 + "}",
        "lines.bib": "\n" * 2_000_000 + "@misc{late, title = {x}",
    }
    folder = tmp_path / "hostile"
    for name, text in hostile.items():
        _write(folder / name, text)
    tools = _tools(plugin, folder)
    start = time.monotonic()
    out = tools["bib_search"](limit=5)
    check = tools["bib_check"](limit=5)
    assert time.monotonic() - start < 60
    assert "error" not in out and "error" not in check
    assert len(out["files"]) == len(hostile)


# --- Real files -------------------------------------------------------------------------------------------

def _real_files():
    roots = [Path(p) for p in os.environ.get("BIBTEX_REFERENCES_REAL", "").split(os.pathsep) if p]
    return sorted({p for root in roots for p in ([root] if root.is_file() else root.rglob("*.bib"))})


@pytest.mark.skipif(not _real_files(), reason="set BIBTEX_REFERENCES_REAL to compare real files with bibtexparser")
def test_real_files_agree_with_bibtexparser(bibtex):
    bibtexparser = pytest.importorskip("bibtexparser")
    import re
    for path in _real_files():
        text, _ = bibtex.decode(path.read_bytes())
        ours = bibtex.parse(text)
        theirs = bibtexparser.parse_string(text)
        assert [e.key for e in ours.entries] == [e.key for e in theirs.entries], path
        for mine, other in zip(ours.entries, theirs.entries):
            assert mine.type == other.entry_type.lower(), (path, mine.key)
            for field in other.fields:
                written = field.value
                if not isinstance(written, str) or field.key.lower() not in mine.fields:
                    continue
                # bibtexparser leaves # concatenations and month macros unresolved; BibTeX resolves them.
                if re.search(r"(^|\s)#(\s|$)", written) or written.lower() in bibtex.MONTHS:
                    continue
                if written in {m for m in re.findall(r"[^\s\"#%'(),={}]+", written)} and not mine.fields[field.key.lower()]:
                    continue  # an undefined @string: BibTeX makes it empty, bibtexparser keeps its name
                assert bibtex.text(mine.fields[field.key.lower()]) == bibtex.text(written), (path, mine.key, field.key)
