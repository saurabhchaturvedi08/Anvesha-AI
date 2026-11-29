"""Exporting reports (Markdown, Word) and source lists (BibTeX, RIS, CSL-JSON)."""

import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from anvesha.db.models import Finding, Report, Source
from anvesha.exports.bibliography import build_entries, to_bibtex, to_csl_json, to_ris
from anvesha.exports.docx import MEDIA_TYPE as DOCX_MEDIA_TYPE
from anvesha.exports.docx import markdown_to_docx

ReportFormat = Literal["markdown", "docx", "bibtex", "ris", "csljson"]
BibliographyFormat = Literal["bibtex", "ris", "csljson"]

_BIBLIOGRAPHY: dict[str, tuple[str, str]] = {
    # format -> (media type, file extension)
    "bibtex": ("application/x-bibtex; charset=utf-8", "bib"),
    "ris": ("application/x-research-info-systems; charset=utf-8", "ris"),
    "csljson": ("application/vnd.citationstyles.csl+json; charset=utf-8", "json"),
}
QUOTE_LIMIT = 1200


@dataclass(frozen=True)
class ExportFile:
    body: bytes
    media_type: str
    filename: str

    def content_disposition(self) -> str:
        """``attachment`` with an ASCII fallback name and the full UTF-8 name (RFC 6266)."""
        fallback = self.filename.encode("ascii", "ignore").decode() or "export"
        fallback = fallback.replace('"', "").replace("\\", "")
        return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(self.filename)}"


def slug(text: str, fallback: str = "report") -> str:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", folded).strip("-")[:60].strip("-") or fallback


def bibliography(sources: list[Source], fmt: BibliographyFormat, stem: str) -> ExportFile:
    entries = build_entries(sources)
    writer = {"bibtex": to_bibtex, "ris": to_ris, "csljson": to_csl_json}[fmt]
    media_type, extension = _BIBLIOGRAPHY[fmt]
    return ExportFile(writer(entries).encode("utf-8"), media_type, f"{stem}.{extension}")


def _quote_block(text: str) -> str:
    text = " ".join(text.split())
    if len(text) > QUOTE_LIMIT:
        text = text[: QUOTE_LIMIT - 1] + "…"
    return f"> “{text}”"


def evidence_appendix(report: Report, findings: dict[str, Finding]) -> str:
    """The quotes behind each citation, so a reader can check the report offline."""
    lines = [
        "## Evidence",
        "",
        "The quotes behind each citation. Every quote was matched word for word against "
        "the saved source.",
    ]
    for citation in report.citations:
        cited = [findings[i] for i in citation.get("finding_ids", []) if i in findings]
        if not cited:
            continue
        title = citation.get("title") or citation.get("url") or "Untitled source"
        heading = f"### [{citation.get('number')}] {title}"
        lines += ["", heading]
        if citation.get("url"):
            lines += ["", f"<{citation['url']}>"]
        for finding in cited:
            where = f" (page {finding.page})" if finding.page else ""
            lines += ["", _quote_block(finding.quote), "", f"Supports: {finding.statement}{where}"]
    return "\n".join(lines) + "\n"


async def export_report(
    session: AsyncSession, report: Report, fmt: ReportFormat, *, evidence: bool
) -> ExportFile:
    stem = f"{slug(report.title)}-v{report.version}"
    if fmt in _BIBLIOGRAPHY:
        source_ids = [uuid.UUID(c["source_id"]) for c in report.citations if c.get("source_id")]
        by_id = {
            s.id: s
            for s in await session.scalars(
                select(Source).where(
                    Source.workspace_id == report.workspace_id, Source.id.in_(source_ids)
                )
            )
        }
        # In citation order, so [1] is the first entry.
        ordered = [by_id[i] for i in source_ids if i in by_id]
        return bibliography(ordered, fmt, f"{stem}-sources")  # type: ignore[arg-type]

    markdown = report.markdown
    if evidence:
        finding_ids = [uuid.UUID(i) for c in report.citations for i in c.get("finding_ids", [])]
        findings = {
            str(f.id): f
            for f in await session.scalars(
                select(Finding).where(
                    Finding.workspace_id == report.workspace_id, Finding.id.in_(finding_ids)
                )
            )
        }
        markdown = markdown.rstrip() + "\n\n" + evidence_appendix(report, findings)
    if fmt == "docx":
        body = markdown_to_docx(markdown, title=report.title, created=report.created_at)
        return ExportFile(body, DOCX_MEDIA_TYPE, f"{stem}.docx")
    return ExportFile(markdown.encode("utf-8"), "text/markdown; charset=utf-8", f"{stem}.md")
