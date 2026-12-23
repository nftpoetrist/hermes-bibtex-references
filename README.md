# hermes-bibtex-references

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin for **BibTeX bibliographies**: the
`.bib` files that LaTeX papers, theses and books cite from. The agent can find a reference and its citation
key, and check a bibliography for the mistakes that break a LaTeX build or a reference list.

Everything is read on your machine, read-only, with Python's standard library. This plugin is not affiliated
with the BibTeX, biber or biblatex developers, or with any reference manager.

## Tools

| Tool | What it does |
|---|---|
| `bib_search` | References by words anywhere, author or editor, title, keywords, citation key (`*` stands for anything), entry type and years, newest first. `details` shows every field, as plain text and as written. |
| `bib_check` | Syntax errors, undefined `@string` macros, citation keys used twice, crossrefs to missing entries, fields the standard BibTeX styles require but an entry lacks, fields given twice, values cut for length, and entries that look like the same work. Each with its file and line. |

Questions they answer: "What is the key of Knuth's literate programming paper?", "Which of my references
from 2019 on are about transformers?", "Why does BibTeX warn about my thesis bibliography?", "Do I cite the
same paper under two keys?"

They are offered to the model only while at least one path is configured.

## Install

```bash
hermes plugins install bibtex-references --enable
```

## Configure

```yaml
plugins:
  entries:
    bibtex-references:
      settings:
        paths:                  # .bib files, or folders to look for them in
          - ~/papers/thesis/references.bib
          - ~/Zotero/exports
```

Subfolders are searched. Hidden folders and symbolic links are skipped. Reference managers such as Zotero
(with Better BibTeX), JabRef and Mendeley can keep a `.bib` export up to date for you.

## How it reads a .bib file

As BibTeX does:

- `@string` macros, including the month names `jan` to `dec`, and `#` concatenation. A macro must be defined
  before it is used; an undefined one is empty and reported.
- `@comment` and `@preamble` blocks, entries in braces or parentheses, values in braces, in quotes, as
  numbers or as macros. Text between entries is a comment, but an `@` in it starts an entry, so BibTeX and
  this plugin both report a stray e-mail address there.
- A field given twice keeps the first value. A citation key used twice counts once, by the first entry, and
  keys match regardless of case.
- An entry with `crossref` takes the fields it lacks from the entry it names. A paper in a proceedings
  without a `booktitle` takes the proceedings' title, as biber does.
- After a syntax error, reading goes on at the next line that starts with `@`.
- Files are read as UTF-8, or as Windows-1252 when they are not valid UTF-8 (the result says so). UTF-16
  with a byte-order mark works too.

Results show LaTeX as plain text: `G{\"o}del` is Gödel, `--` is an en dash, `\emph{x}` is x. URLs, DOIs,
keywords and similar fields are shown as written. Words in a search match regardless of case and accents,
so `godel` finds Gödel. Names are split into first, von, last and Jr parts by BibTeX's rules and shown as
`von Last, Jr, First`.

## What `bib_check` checks

| Kind | Meaning |
|---|---|
| `syntax` | Something BibTeX cannot read, such as an unclosed brace or a missing comma. |
| `undefined_string` | A macro used without an `@string` before it. |
| `repeated_key` | A citation key used by an earlier entry, in the same or another file. |
| `missing_crossref` | A `crossref` that names no entry. |
| `missing_field` | A field the standard styles require for the entry type, after crossref: for example an `@article` needs author, title, journal and year. biblatex's `date`, `journaltitle` and `location` count for `year`, `journal` and `address`. Types without such rules (`@online` and other biblatex types) are listed, not checked. |
| `repeated_field` | A field given twice in one entry; the first one counts. |
| `long_value` | A value longer than 100,000 characters, cut. |
| `same_doi` | Two entries with the same DOI. |
| `same_title` | Two entries with the same title, year and authors' last names, unless their volume, number or pages differ (a column in every issue is not one work). |

## Limits

Each call reads at most 200 files, 64 MB per file and 256 MB in all, for at most 60 seconds, and answers
with at most about 120,000 characters; anything left out is reported. `@string` expansion is limited to four
times the size of the file, so a file whose macros double at every step stays small. Braces are counted, not
recursed into, so deep nesting costs one pass. Nothing is kept between calls.

## Tests

```bash
python -m pytest -c tests/pytest.ini tests
```

Set `BIBTEX_REFERENCES_REAL` to `.bib` files or folders to also read real files and compare every entry and
field with the [`bibtexparser`](https://pypi.org/project/bibtexparser/) package (2.x). On CTAN's `xampl.bib`,
the biblatex examples, the TUGboat and Unicode bibliographies from the University of Utah's TeX archive and a
Zotero Better BibTeX export (7,531 entries, 116,423 fields), all entries agree, and all fields agree once the
macros and concatenations that `bibtexparser` leaves unresolved are set aside, except three that use an
undefined macro (`bibtexparser` keeps its name, BibTeX makes it empty). Of 9,561 names, all but 5 are split
alike; in those 5, `bibtexparser` drops the `\r` of `and \rlap` and the `\T` of `and \Thanh`.

## License

MIT
