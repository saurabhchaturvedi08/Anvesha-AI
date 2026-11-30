"""Importing references from Zotero (or any reference manager) as project sources.

Two ways in:

* A file exported from Zotero, Mendeley, EndNote or JabRef: CSL-JSON, BibTeX or RIS.
* Zotero's Web API: a user or group library (optionally one collection), read with an API
  key the user creates at zotero.org/settings/keys. The key is used for this one request
  and never stored.

Each reference with a URL or DOI is fetched like a link the user pasted, so its full text
becomes a source the agents can quote. If that fails (paywalls are common) and the
reference has an abstract, the abstract is saved instead, clearly marked, so it can still
be searched and quoted. References with neither are reported as skipped.
"""

import asyncio
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx2

from anvesha.config import Settings
from anvesha.errors import AppError, InvalidInputError, UpstreamError
from anvesha.exports import slug
from anvesha.exports.bibliography import MONTHS
from anvesha.sources.service import SourceMetadata, SourceService

MAX_IMPORT_ITEMS = 50
IMPORT_CONCURRENCY = 4
MAX_IMPORT_FILE_BYTES = 5 * 1024 * 1024
ZOTERO_API = "https://api.zotero.org"
MAX_ABSTRACT_CHARS = 20_000

ImportStatus = Literal["added", "already_saved", "abstract_only", "skipped", "failed"]


@dataclass
class Reference:
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    published: str | None = None
    doi: str | None = None
    url: str | None = None
    venue: str | None = None
    abstract: str | None = None

    def link(self) -> str | None:
        if self.url and re.match(r"^https?://", self.url, re.I):
            return self.url
        if self.doi:
            return f"https://doi.org/{self.doi}"
        return None


@dataclass
class ImportOutcome:
    title: str
    status: ImportStatus
    source_id: str | None = None
    message: str | None = None


class ZoteroError(UpstreamError):
    code = "zotero_failed"


# --- Shared clean-up --------------------------------------------------------------------


def _clean(value: Any, limit: int = 1000) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text[:limit] or None


def _clean_doi(value: Any) -> str | None:
    text = _clean(value, 255)
    if not text:
        return None
    text = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", text, flags=re.I)
    return text.lower() if text.startswith("10.") else None


# --- CSL-JSON (Zotero's own export, and the Web API's format) ---------------------------


def _csl_name(name: Any) -> str | None:
    if not isinstance(name, dict):
        return None
    if name.get("literal"):
        return _clean(name["literal"], 200)
    parts = [name.get("given"), name.get("non-dropping-particle"), name.get("family")]
    return _clean(" ".join(str(p) for p in parts if p), 200)


def _csl_date(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    parts = value.get("date-parts")
    if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
        try:
            numbers = [int(p) for p in parts[0][:3]]
        except (TypeError, ValueError):
            numbers = []
        if numbers:
            return "-".join([f"{numbers[0]:04d}", *(f"{n:02d}" for n in numbers[1:])])
    return _clean(value.get("raw") or value.get("literal"), 32)


def parse_csl_json(data: Any) -> list[Reference]:
    items = data.get("items", []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise InvalidInputError("The CSL-JSON file should contain a list of references.")
    refs: list[Reference] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        # The Web API wraps each item ({"key", "csljson": {...}}) with some parameters.
        item = item.get("csljson", item) if isinstance(item.get("csljson"), dict) else item
        refs.append(
            Reference(
                title=_clean(item.get("title")),
                authors=[n for n in map(_csl_name, item.get("author") or []) if n],
                published=_csl_date(item.get("issued")),
                doi=_clean_doi(item.get("DOI")),
                url=_clean(item.get("URL"), 2048),
                venue=_clean(item.get("container-title"), 255),
                abstract=_clean(item.get("abstract"), MAX_ABSTRACT_CHARS),
            )
        )
    return refs


# --- BibTeX -----------------------------------------------------------------------------

_LATEX_ACCENTS = {
    '"': "\u0308",
    "'": "\u0301",
    "`": "\u0300",
    "^": "\u0302",
    "~": "\u0303",
    "c": "\u0327",
    "=": "\u0304",
    ".": "\u0307",
    "u": "\u0306",
    "v": "\u030c",
}
_LATEX_SYMBOLS = {"ss": "ß", "o": "ø", "O": "Ø", "ae": "æ", "AE": "Æ", "aa": "å", "l": "ł"}


def _latex_to_text(value: str) -> str:
    import unicodedata

    def accent(match: re.Match[str]) -> str:
        return unicodedata.normalize("NFC", match.group(2) + _LATEX_ACCENTS[match.group(1)])

    value = re.sub(r"\\([\"'`^~c=.uv])\s*\{?\s*([A-Za-z])\s*\}?", accent, value)
    value = re.sub(
        r"\\(ss|ae|AE|aa|o|O|l)\b\s*(\{\})?", lambda m: _LATEX_SYMBOLS[m.group(1)], value
    )
    value = re.sub(r"\\([&%$#_{}])", r"\1", value)
    value = re.sub(r"\\(textit|textbf|emph|textsc|url|href)\s*", "", value)
    value = value.replace("--", "\u2013").replace("~", " ")
    return value.replace("{", "").replace("}", "")


def _bibtex_value(text: str, start: int) -> tuple[str, int]:
    """Read one field value at ``start``; returns (raw value, index after it)."""
    while start < len(text) and text[start].isspace():
        start += 1
    if start >= len(text):
        return "", start
    opener = text[start]
    if opener == "{":
        depth, index = 0, start
        while index < len(text):
            if text[index] == "\\":
                index += 2
                continue
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
                if depth == 0:
                    return text[start + 1 : index], index + 1
            index += 1
        return text[start + 1 :], len(text)
    if opener == '"':
        depth, index = 0, start + 1
        while index < len(text):
            char = text[index]
            if char == "\\":
                index += 2
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
            elif char == '"' and depth == 0:
                return text[start + 1 : index], index + 1
            index += 1
        return text[start + 1 :], len(text)
    match = re.compile(r"[^,}\s]+").match(text, start)
    if match is None:
        return "", start
    return match.group(0), match.end()


def parse_bibtex(text: str) -> list[Reference]:
    refs: list[Reference] = []
    for header in re.finditer(r"@\s*(\w+)\s*[{(]", text):
        kind = header.group(1).lower()
        if kind in ("comment", "string", "preamble"):
            continue
        index = header.end()
        key_end = text.find(",", index)
        if key_end == -1:
            continue
        index = key_end + 1
        fields: dict[str, str] = {}
        field_pattern = re.compile(r"\s*([A-Za-z][\w:-]*)\s*=")
        while True:
            match = field_pattern.match(text, index)
            if match is None:
                break
            value, index = _bibtex_value(text, match.end())
            # Concatenations ("a" # "b") are rare in exports; keep the first part.
            fields[match.group(1).lower()] = value
            while index < len(text) and text[index] in " \t\r\n,#":
                if text[index] == "#":
                    _, index = _bibtex_value(text, index + 1)
                    continue
                index += 1
        if not fields:
            continue

        def get(*names: str, limit: int = 1000, _fields: dict[str, str] = fields) -> str | None:
            for name in names:
                if _fields.get(name):
                    return _clean(_latex_to_text(_fields[name]), limit)
            return None

        authors_raw = fields.get("author") or fields.get("editor") or ""
        authors = [
            name
            for name in (
                _clean(_latex_to_text(a), 200) for a in re.split(r"\s+and\s+", authors_raw)
            )
            if name
        ]
        published = get("date", limit=32)
        year = get("year", limit=4)
        if not published and year:
            published = year
            month = get("month", limit=12)
            if month and month[:3].lower() in MONTHS:
                published += f"-{MONTHS.index(month[:3].lower()) + 1:02d}"
            elif month and month.isdigit() and 1 <= int(month) <= 12:
                published += f"-{int(month):02d}"
        url = fields.get("url")
        refs.append(
            Reference(
                title=get("title"),
                authors=authors,
                published=published,
                doi=_clean_doi(fields.get("doi")),
                url=_clean(url, 2048) if url else None,
                venue=get("journal", "journaltitle", "booktitle", limit=255),
                abstract=get("abstract", limit=MAX_ABSTRACT_CHARS),
            )
        )
    return refs


# --- RIS --------------------------------------------------------------------------------

_RIS_LINE = re.compile(r"^([A-Z][A-Z0-9])  -(?: (.*))?$")


def parse_ris(text: str) -> list[Reference]:
    refs: list[Reference] = []
    current: dict[str, list[str]] | None = None
    for raw in text.splitlines():
        match = _RIS_LINE.match(raw.rstrip())
        if match is None:
            continue
        tag, value = match.group(1), (match.group(2) or "").strip()
        if tag == "TY":
            current = {}
        elif tag == "ER":
            if current is not None:
                refs.append(_ris_reference(current))
            current = None
        elif current is not None and value:
            current.setdefault(tag, []).append(value)
    if current:
        refs.append(_ris_reference(current))
    return refs


def _ris_reference(tags: dict[str, list[str]]) -> Reference:
    def first(*names: str, limit: int = 1000) -> str | None:
        for name in names:
            if tags.get(name):
                return _clean(tags[name][0], limit)
        return None

    published = first("DA", "PY", "Y1", limit=32)
    if published:
        parts = [p for p in published.split("/") if p.strip()]
        published = "-".join(parts[:3]) if parts and parts[0].isdigit() else published
    urls = [u for u in tags.get("UR", []) if re.match(r"^https?://", u, re.I)]
    return Reference(
        title=first("TI", "T1", "CT", "BT"),
        authors=[a for a in (_clean(x, 200) for x in tags.get("AU", []) + tags.get("A1", [])) if a],
        published=published,
        doi=_clean_doi(first("DO", limit=255)),
        url=urls[0] if urls else None,
        venue=first("JO", "JF", "T2", "JA", limit=255),
        abstract=first("AB", "N2", limit=MAX_ABSTRACT_CHARS),
    )


def parse_reference_file(filename: str, body: bytes) -> list[Reference]:
    """Detect the format from the content (falling back to the file name) and parse it."""
    if len(body) > MAX_IMPORT_FILE_BYTES:
        raise InvalidInputError(
            f"The file is larger than the {MAX_IMPORT_FILE_BYTES // (1024 * 1024)} MB limit.",
            code="file_too_large",
        )
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = body.decode("latin-1")
    stripped = text.lstrip()
    lower = filename.lower()
    if stripped.startswith(("[", "{")) or lower.endswith(".json"):
        try:
            refs = parse_csl_json(json.loads(text))
        except json.JSONDecodeError as exc:
            raise InvalidInputError("The file isn't valid JSON.", code="invalid_file") from exc
    elif re.search(r"^TY  - ", text, re.M):
        refs = parse_ris(text)
    elif "@" in text:
        refs = parse_bibtex(text)
    else:
        refs = []
    if not refs:
        raise InvalidInputError(
            "No references found. Export from Zotero as CSL JSON, BibTeX or RIS.",
            code="no_references",
        )
    return refs


# --- Zotero Web API ---------------------------------------------------------------------


async def fetch_zotero_library(
    http: httpx2.AsyncClient,
    settings: Settings,
    *,
    library_type: Literal["user", "group"],
    library_id: str,
    api_key: str | None,
    collection_key: str | None,
    limit: int,
) -> list[Reference]:
    path = f"/{library_type}s/{library_id}"
    if collection_key:
        path += f"/collections/{collection_key}"
    headers = {"Zotero-API-Version": "3", "User-Agent": settings.api_user_agent}
    if api_key:
        headers["Zotero-API-Key"] = api_key
    try:
        response = await http.get(
            f"{ZOTERO_API}{path}/items/top",
            params={"format": "csljson", "limit": limit, "sort": "dateAdded", "direction": "desc"},
            headers=headers,
            timeout=settings.search_timeout_seconds,
        )
    except httpx2.HTTPError as exc:
        raise ZoteroError(f"Zotero is unreachable ({exc.__class__.__name__}).") from exc
    if response.status_code == 403:
        raise InvalidInputError(
            "Zotero refused access. Check the library ID and that the API key can read "
            "this library.",
            code="zotero_forbidden",
        )
    if response.status_code == 404:
        raise InvalidInputError(
            "Zotero couldn't find that library or collection.", code="zotero_not_found"
        )
    if response.status_code == 429:
        raise ZoteroError("Zotero's rate limit was reached; try again shortly.", http_status=429)
    if response.status_code >= 300:
        raise ZoteroError(f"Zotero returned HTTP {response.status_code}.")
    try:
        return parse_csl_json(response.json())
    except ValueError as exc:
        raise ZoteroError("Zotero returned a response that isn't JSON.") from exc


# --- Import -----------------------------------------------------------------------------


async def _import_one(
    sources: SourceService,
    workspace_id: Any,
    project_id: Any,
    ref: Reference,
    origin: str,
) -> ImportOutcome:
    title = ref.title or ref.doi or ref.url or "Untitled reference"
    metadata = SourceMetadata(
        title=ref.title,
        authors=tuple(ref.authors),
        published=ref.published,
        doi=ref.doi,
        venue=ref.venue,
    )
    problem: str | None = None
    link = ref.link()
    if link:
        try:
            # The user chose these references, so robots.txt (for crawlers) doesn't apply.
            result = await sources.add_from_url(
                workspace_id, project_id, link, added_by="user", metadata=metadata
            )
            return ImportOutcome(
                title,
                "added" if result.created else "already_saved",
                str(result.source.id),
            )
        except AppError as exc:
            problem = str(exc)
    if not ref.abstract:
        if problem:
            return ImportOutcome(title, "failed", message=problem)
        return ImportOutcome(title, "skipped", message="No URL, DOI or abstract to import.")
    body = f"{ref.title or 'Untitled'}\n\nAbstract\n\n{ref.abstract}\n"
    try:
        result = await sources.add_upload(
            workspace_id,
            project_id,
            filename=f"{slug(title, 'reference')}.txt",
            declared_type="text/plain",
            body=body.encode("utf-8"),
            metadata=metadata,
            details={"imported_from": origin, "content": "abstract", "link": link},
        )
    except AppError as exc:
        return ImportOutcome(title, "failed", message=str(exc))
    note = "Saved the abstract only"
    note += f" (the full text couldn't be fetched: {problem})" if problem else "."
    return ImportOutcome(
        title,
        "abstract_only" if result.created else "already_saved",
        str(result.source.id),
        note,
    )


async def import_references(
    sources: SourceService,
    workspace_id: Any,
    project_id: Any,
    refs: Iterable[Reference],
    *,
    origin: str,
) -> list[ImportOutcome]:
    semaphore = asyncio.Semaphore(IMPORT_CONCURRENCY)

    async def run(ref: Reference) -> ImportOutcome:
        async with semaphore:
            return await _import_one(sources, workspace_id, project_id, ref, origin)

    return list(await asyncio.gather(*(run(ref) for ref in refs)))
