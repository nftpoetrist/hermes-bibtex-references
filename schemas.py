"""Tool schemas the model reads."""

from .library import CHECKS

_PAGE = {
    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Default 20."},
    "offset": {"type": "integer", "minimum": 0, "description": "Pass next_offset back to read on."},
}
_FILE = {"file": {"type": "string", "description": "Only this .bib file, named as the results list it."}}

BIB_SEARCH = {
    "name": "bib_search",
    "description": (
        "Find references in the user's BibTeX bibliographies (.bib files), newest first, with their citation keys. "
        "All filters given must match; words match regardless of case and accents, so Godel finds G\u00f6del. "
        "LaTeX is shown as plain text, and an entry shows the fields it takes from its crossref entry."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "Words that must all appear somewhere in the entry."},
            "author": {"type": "string", "description": "Words of an author's or editor's name."},
            "title": {"type": "string", "description": "Words of the title (or subtitle or booktitle)."},
            "keyword": {"type": "string", "description": "Words of the keywords field."},
            "key": {"type": "string", "description": "Citation key; * stands for anything (knuth*)."},
            "type": {"type": "string", "description": "Entry type, e.g. article, book, inproceedings."},
            "year_from": {"type": "string", "description": "Year, included."},
            "year_to": {"type": "string", "description": "Year, included."},
            "details": {"type": "boolean",
                        "description": "Every field, as plain text and as written, instead of the usual ones."},
            **_FILE,
            **_PAGE,
        },
    },
}

BIB_CHECK = {
    "name": "bib_check",
    "description": (
        "Check the user's .bib files for mistakes, each with its file and line: syntax errors, undefined @string "
        "macros, citation keys used twice, crossrefs to missing entries, fields the standard BibTeX styles "
        "require but the entry lacks, fields given twice, and entries that look like the same work (same DOI, or "
        "same title and year)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "kinds": {"type": "array", "items": {"type": "string", "enum": list(CHECKS)},
                      "description": "Only these kinds of problem. Default: all."},
            **_FILE,
            **_PAGE,
        },
    },
}
