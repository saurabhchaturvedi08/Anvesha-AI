"""Bibliographies of saved sources, as BibTeX, RIS and CSL-JSON.

These formats import into Zotero, Mendeley, EndNote, JabRef and LaTeX. Entries use what
Anvesha knows about each source: title, authors, date, venue, DOI and URL. A source with
a venue or DOI is treated as a journal article; anything else as a web page or document.
"""

import json
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from anvesha.db.models import Source

_YEAR = re.compile(r"\b(1[5-9]\d{2}|2\d{3})\b")
_DATE = re.compile(r"^(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?")
_BIBTEX_SPECIAL = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_STOP_WORDS = frozenset({"a", "an", "the", "of", "on", "in", "and", "for", "to", "how", "what"})
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


@dataclass(frozen=True)
class BibEntry:
    """One source, in the shape every format below needs."""

    key: str
    kind: str  # "article", "webpage" or "document"
    title: str
    authors: tuple[str, ...]
    year: str | None
    month: int | None
    day: int | None
    venue: str | None
    site_name: str | None
    doi: str | None
    url: str | None
    accessed: datetime | None
    filename: str | None
    note: str | None = None


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def _ascii_word(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", _fold(text))


def _family_name(author: str) -> str:
    """'Ada Lovelace' -> 'Lovelace'; 'Lovelace, Ada' -> 'Lovelace'."""
    author = author.strip()
    if "," in author:
        return author.split(",", 1)[0].strip()
    parts = author.split()
    return parts[-1] if parts else ""


def _key_base(source: Source, year: str | None) -> str:
    family = _ascii_word(_family_name(source.authors[0])) if source.authors else ""
    if not family:
        family = _ascii_word((source.site_name or "").split()[0]) if source.site_name else ""
    words = re.findall(r"[A-Za-z0-9]+", _fold(source.title or source.filename or ""))
    word = next((w for w in words if w.casefold() not in _STOP_WORDS), "")
    base = f"{family.lower()}{year or ''}{word.lower()}"
    return base or "source"


def _date_parts(published: str | None) -> tuple[str | None, int | None, int | None]:
    if not published:
        return None, None, None
    match = _DATE.match(published.strip())
    if match:
        month = int(match.group(2)) if match.group(2) else None
        day = int(match.group(3)) if match.group(3) else None
        if month is not None and not 1 <= month <= 12:
            month = day = None
        return match.group(1), month, day
    year = _YEAR.search(published)
    return (year.group(1) if year else None), None, None


def build_entries(
    sources: Iterable[Source], *, keys: Sequence[str] | None = None
) -> list[BibEntry]:
    """Entries in the given order. ``keys`` overrides the generated citation keys."""
    entries: list[BibEntry] = []
    used: set[str] = set()
    for index, source in enumerate(sources):
        year, month, day = _date_parts(source.published)
        venue = (source.details or {}).get("venue")
        kind = "article" if venue or source.doi else "webpage" if source.url else "document"
        if keys is not None:
            key = keys[index]
        else:
            base = _key_base(source, year)
            key, suffix = base, 0
            while key in used:
                suffix += 1
                key = f"{base}{chr(ord('a') + suffix - 1) if suffix <= 26 else suffix}"
        used.add(key)
        entries.append(
            BibEntry(
                key=key,
                kind=kind,
                title=(source.title or source.filename or source.url or "Untitled").strip(),
                authors=tuple(a.strip() for a in source.authors if a and a.strip()),
                year=year,
                month=month,
                day=day,
                venue=str(venue) if venue else None,
                site_name=source.site_name,
                doi=source.doi,
                url=source.url,
                accessed=source.fetched_at,
                filename=source.filename if source.origin == "upload" else None,
            )
        )
    return entries


# --- BibTeX ----------------------------------------------------------------------------


def _bibtex_value(text: str) -> str:
    text = " ".join(text.split())
    return "".join(_BIBTEX_SPECIAL.get(char, char) for char in text)


def _bibtex_url(url: str) -> str:
    # URLs are typeset verbatim (url/hyperref packages); only braces and spaces break them.
    return re.sub(r"[{}\s]", lambda m: "%" + format(ord(m.group(0)), "02X"), url)


def to_bibtex(entries: Sequence[BibEntry]) -> str:
    out: list[str] = []
    for entry in entries:
        kind = {"article": "article", "webpage": "online", "document": "misc"}[entry.kind]
        fields: list[tuple[str, str]] = [("title", _bibtex_value(entry.title))]
        if entry.authors:
            fields.append(("author", " and ".join(_bibtex_value(a) for a in entry.authors)))
        if entry.year:
            fields.append(("year", entry.year))
        if entry.month:
            fields.append(("month", MONTHS[entry.month - 1]))
        if entry.kind == "article" and entry.venue:
            fields.append(("journal", _bibtex_value(entry.venue)))
        elif entry.site_name:
            fields.append(("organization", _bibtex_value(entry.site_name)))
        if entry.doi:
            fields.append(("doi", _bibtex_url(entry.doi)))
        if entry.url:
            fields.append(("url", _bibtex_url(entry.url)))
            if entry.accessed:
                fields.append(("urldate", entry.accessed.date().isoformat()))
        if entry.filename:
            fields.append(("note", _bibtex_value(f"Uploaded file: {entry.filename}")))
        body = ",\n".join(
            f"  {name} = {value if name in ('year', 'month') else '{' + value + '}'}"
            for name, value in fields
        )
        out.append(f"@{kind}{{{entry.key},\n{body}\n}}")
    return "\n\n".join(out) + ("\n" if out else "")


# --- RIS -------------------------------------------------------------------------------


def _ris_line(tag: str, value: str) -> str:
    return f"{tag}  - {' '.join(value.split())}"


def to_ris(entries: Sequence[BibEntry]) -> str:
    out: list[str] = []
    for entry in entries:
        kind = {"article": "JOUR", "webpage": "ELEC", "document": "GEN"}[entry.kind]
        lines = [_ris_line("TY", kind), _ris_line("ID", entry.key), _ris_line("TI", entry.title)]
        lines += [_ris_line("AU", author) for author in entry.authors]
        if entry.year:
            lines.append(_ris_line("PY", entry.year))
            date = entry.year
            date += f"/{entry.month:02d}" if entry.month else "/"
            date += f"/{entry.day:02d}" if entry.day else "/"
            lines.append(_ris_line("DA", date))
        if entry.kind == "article" and entry.venue:
            lines.append(_ris_line("JO", entry.venue))
        elif entry.site_name:
            lines.append(_ris_line("PB", entry.site_name))
        if entry.doi:
            lines.append(_ris_line("DO", entry.doi))
        if entry.url:
            lines.append(_ris_line("UR", entry.url))
            if entry.accessed:
                lines.append(_ris_line("Y2", entry.accessed.date().isoformat()))
        if entry.filename:
            lines.append(_ris_line("N1", f"Uploaded file: {entry.filename}"))
        lines.append("ER  - ")
        out.append("\n".join(lines))
    return "\n\n".join(out) + ("\n" if out else "")


# --- CSL-JSON --------------------------------------------------------------------------


def _csl_name(author: str) -> dict[str, str]:
    if "," in author:
        family, given = (part.strip() for part in author.split(",", 1))
        return {"family": family, "given": given}
    parts = author.split()
    if len(parts) == 1:
        return {"literal": author}
    return {"family": parts[-1], "given": " ".join(parts[:-1])}


def to_csl_json(entries: Sequence[BibEntry]) -> str:
    items: list[dict[str, Any]] = []
    for entry in entries:
        kind = {"article": "article-journal", "webpage": "webpage", "document": "document"}
        item: dict[str, Any] = {
            "id": entry.key,
            "type": kind[entry.kind],
            "title": entry.title,
        }
        if entry.authors:
            item["author"] = [_csl_name(a) for a in entry.authors]
        if entry.year:
            parts = [int(entry.year)] + ([entry.month] if entry.month else [])
            if entry.month and entry.day:
                parts.append(entry.day)
            item["issued"] = {"date-parts": [parts]}
        if entry.kind == "article" and entry.venue:
            item["container-title"] = entry.venue
        elif entry.site_name:
            item["container-title"] = entry.site_name
        if entry.doi:
            item["DOI"] = entry.doi
        if entry.url:
            item["URL"] = entry.url
            if entry.accessed:
                d = entry.accessed.date()
                item["accessed"] = {"date-parts": [[d.year, d.month, d.day]]}
        if entry.filename:
            item["note"] = f"Uploaded file: {entry.filename}"
        items.append(item)
    return json.dumps(items, ensure_ascii=False, indent=2) + "\n"
