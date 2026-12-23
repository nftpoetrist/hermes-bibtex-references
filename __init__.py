"""BibTeX bibliographies for Hermes: find references and check .bib files, offline and read-only.

Configure ``plugins.entries.bibtex-references.settings.paths`` with .bib files or folders holding them (see
README.md). The plugin registers two fixed tools, offered to the model only while a path is configured.
Everything is read locally with the standard library; nothing is written and nothing goes over the network.
"""
from __future__ import annotations

import json
import logging
import re

from . import library, schemas

logger = logging.getLogger(__name__)

TOOLSET = "bibtex_references"
MAX_ARGUMENT_CHARS = 200


class _BadArgument(ValueError):
    pass


def _text(args: dict, keys: tuple[str, ...]) -> dict[str, str]:
    out = {}
    for key in keys:
        value = args.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if not isinstance(value, str) or len(value) > MAX_ARGUMENT_CHARS:
            raise _BadArgument(f"{key} must be text of at most {MAX_ARGUMENT_CHARS} characters")
        out[key] = value.strip()
        if key.startswith("year_") and not re.fullmatch(r"[0-9]{4}", out[key]):
            raise _BadArgument(f"{key} must be a year like 2019")
    return out


def _number(args: dict, key: str, default: int, low: int, high: int) -> int:
    value = args.get(key)
    if value is None:
        return default
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise _BadArgument(f"{key} must be an integer from {low} to {high}")
    return value


def register(ctx):
    def paths():
        return library.configured_paths(ctx.get_config("paths", default=[]))

    def common(args):
        chosen = paths()
        if not chosen:
            raise library.SettingsError("no paths are configured (plugins.entries.bibtex-references.settings.paths)")
        wanted = _text(args, ("file",))
        page = _number(args, "limit", 20, 1, 100), _number(args, "offset", 0, 0, 1_000_000)
        return library.Library(chosen, wanted.get("file")), page

    def search(args):
        details = args.get("details")
        if details not in (None, True, False):
            raise _BadArgument("details must be true or false")
        wanted = _text(args, ("text", "author", "title", "keyword", "key", "type", "year_from", "year_to"))
        book, page = common(args)
        return library.search(book, wanted, bool(details), *page)

    def check(args):
        kinds = args.get("kinds")
        if kinds in (None, []):
            kinds = list(library.CHECKS)
        if not isinstance(kinds, list) or not all(kind in library.CHECKS for kind in kinds):
            raise _BadArgument("kinds must be a list of: " + ", ".join(library.CHECKS))
        book, page = common(args)
        return library.check(book, set(kinds), *page)

    def handler(name, work):
        def handle(args: dict, **kwargs) -> str:
            try:
                result = work(args or {})
            except (_BadArgument, library.SettingsError, library.LookupFailed) as exc:
                result = {"error": str(exc)}
            except Exception as exc:
                logger.warning("%s failed: %s", name, exc)
                result = {"error": f"{name} failed: {exc}"}
            return json.dumps(result, ensure_ascii=False)
        return handle

    def available() -> bool:
        try:
            return bool(paths())
        except library.SettingsError:
            return False

    for name, schema, work, description in (
        ("bib_search", schemas.BIB_SEARCH, search, "Find references in BibTeX bibliographies"),
        ("bib_check", schemas.BIB_CHECK, check, "Check .bib files for mistakes"),
    ):
        ctx.register_tool(name=name, toolset=TOOLSET, schema=schema, handler=handler(name, work),
                          check_fn=available, description=description)
