"""Report and bibliography exports: the Markdown reader, Word files, BibTeX/RIS/CSL-JSON."""

import io
import json
import uuid
import zipfile
from datetime import UTC, datetime
from typing import Any

from defusedxml import ElementTree
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from anvesha.db.models import Finding, Report, Run, Source
from anvesha.exports import ExportFile, slug
from anvesha.exports.bibliography import build_entries, to_bibtex, to_csl_json, to_ris
from anvesha.exports.docx import markdown_to_docx
from anvesha.exports.markdown import (
    Code,
    Heading,
    ListBlock,
    Paragraph,
    Quote,
    Rule,
    Span,
    Table,
    parse,
    parse_inline,
    plain_text,
)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

REPORT_MD = """# Heat pumps in cold climates

## Summary

Modern heat pumps work well down to **-15 °C** [1], and *most* owners are satisfied [2, 3].
See <https://example.org/study> or [the agency](https://energy.example.gov/report?a=1&b=2).

## Findings

### Efficiency

- Efficiency falls as it gets colder [1].
  It stays above 2 at -10 °C.
    - Nested detail with `code`.
- Second point.

1. First step
2. Second step

| Model | COP at -10 °C |
|---|---|
| A [1] | 2.4 |
| B \\| C | 2.1 |

> A quoted passage.

---

```
raw <code> & stuff
```

## Sources

1. Study <https://example.org/study>
"""


def _source(**overrides: Any) -> Source:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "workspace_id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "source_type": "html",
        "origin": "web",
        "url": "https://example.org/a",
        "title": "A study of things",
        "authors": [],
        "published": None,
        "site_name": None,
        "doi": None,
        "filename": None,
        "details": {},
        "fetched_at": None,
    }
    values.update(overrides)
    return Source(**values)


# --- Markdown reader --------------------------------------------------------------------


def test_markdown_blocks() -> None:
    blocks = parse(REPORT_MD)
    kinds = [type(b) for b in blocks]
    assert kinds[:3] == [Heading, Heading, Paragraph]
    assert Table in kinds and Quote in kinds and Rule in kinds and Code in kinds

    lists = [b for b in blocks if isinstance(b, ListBlock)]
    bullets, numbered = lists[0], lists[1]
    assert [(i.level, i.ordered) for i in bullets.items] == [(0, False), (1, False), (0, False)]
    # The continuation line joins its item.
    assert plain_text(bullets.items[0].content).endswith("[1]. It stays above 2 at -10 °C.")
    assert [i.ordered for i in numbered.items] == [True, True]

    table = next(b for b in blocks if isinstance(b, Table))
    assert [plain_text(c) for c in table.header] == ["Model", "COP at -10 °C"]
    assert [plain_text(c) for c in table.rows[1]] == ["B | C", "2.1"]
    code = next(b for b in blocks if isinstance(b, Code))
    assert code.text == "raw <code> & stuff"


def test_inline_styles_and_links() -> None:
    spans = parse_inline("a **bold _both_** and `x*y` [link](https://e.org) <https://f.org> 2*3*4")
    assert Span("bold ", bold=True) in spans
    assert Span("both", bold=True, italic=True) in spans
    assert Span("x*y", code=True) in spans
    assert Span("link", link="https://e.org") in spans
    assert Span("https://f.org", link="https://f.org") in spans
    # Arithmetic isn't emphasis.
    assert plain_text(spans).endswith("2*3*4")
    assert plain_text(parse_inline(r"not \*emphasis\*")) == "not *emphasis*"


# --- Word -------------------------------------------------------------------------------


def _docx_parts(body: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        assert archive.testzip() is None
        return {name: archive.read(name) for name in archive.namelist()}


def test_docx_is_a_valid_word_package() -> None:
    body = markdown_to_docx(
        REPORT_MD + "\nControl \x07 chars vanish.\n",
        title="Heat pumps & you",
        created=datetime(2026, 11, 29, tzinfo=UTC),
    )
    parts = _docx_parts(body)
    for name in (
        "[Content_Types].xml",
        "_rels/.rels",
        "docProps/core.xml",
        "word/document.xml",
        "word/styles.xml",
        "word/numbering.xml",
        "word/_rels/document.xml.rels",
    ):
        ElementTree.fromstring(parts[name])  # every part is well-formed XML

    document = ElementTree.fromstring(parts["word/document.xml"])
    styles = [s.get(f"{W}val") for s in document.iter(f"{W}pStyle")]
    assert styles[0] == "Title"  # the first H1 becomes the document title
    assert {"Heading2", "Heading3", "ListBullet", "ListNumber", "Quote", "CodeBlock"} <= set(styles)
    text = "".join(t.text or "" for t in document.iter(f"{W}t"))
    assert "-15 °C" in text and "raw <code> & stuff" in text and "Control  chars" in text
    assert len(list(document.iter(f"{W}tbl"))) == 1
    assert len(list(document.iter(f"{W}hyperlink"))) == 3  # one per link (two to /study)

    rels = parts["word/_rels/document.xml.rels"].decode()
    assert 'Target="https://energy.example.gov/report?a=1&amp;b=2"' in rels
    assert rels.count('TargetMode="External"') == 2  # links to the same URL share one
    assert b"Heat pumps &amp; you" in parts["docProps/core.xml"]


def test_docx_only_links_to_web_and_mail_addresses() -> None:
    parts = _docx_parts(markdown_to_docx("[x](javascript:alert(1)) [y](file:///etc)", title="t"))
    assert b"hyperlink" not in parts["word/document.xml"]
    assert b"javascript" not in parts["word/_rels/document.xml.rels"]


def test_each_numbered_list_restarts_at_one() -> None:
    parts = _docx_parts(markdown_to_docx("1. a\n2. b\n\ntext\n\n1. c\n", title="t"))
    numbering = ElementTree.fromstring(parts["word/numbering.xml"])
    assert len(list(numbering.iter(f"{W}startOverride"))) == 2


# --- Bibliographies ---------------------------------------------------------------------


def test_bibtex_ris_and_csl() -> None:
    article = _source(
        title="Cold-climate heat pumps: 50% better & cheaper_now",
        authors=["Ada Lovelace", "Grace Hopper"],
        published="2024-03-05",
        doi="10.1000/xyz{1}",
        details={"venue": "Energy Journal"},
        fetched_at=datetime(2026, 1, 2, tzinfo=UTC),
    )
    twin = _source(title="Cold weather results", authors=["Ada Lovelace"], published="2024")
    page = _source(
        url="https://example.org/page", title="The page", site_name="Example", published="May 2021"
    )
    upload = _source(origin="upload", url=None, title=None, filename="notes.pdf")
    entries = build_entries([article, twin, page, upload])
    assert [e.key for e in entries] == [
        "lovelace2024cold",
        "lovelace2024colda",
        "example2021page",
        "notes",
    ]
    assert [e.kind for e in entries] == ["article", "webpage", "webpage", "document"]
    assert entries[3].title == "notes.pdf"

    bib = to_bibtex(entries)
    assert "@article{lovelace2024cold," in bib
    assert r"title = {Cold-climate heat pumps: 50\% better \& cheaper\_now}" in bib
    assert "author = {Ada Lovelace and Grace Hopper}" in bib
    assert "year = 2024" in bib and "month = mar" in bib
    assert "journal = {Energy Journal}" in bib
    assert "doi = {10.1000/xyz%7B1%7D}" in bib  # braces would break the field
    assert "urldate = {2026-01-02}" in bib
    assert "@online{example2021page," in bib and "year = 2021" in bib
    assert "note = {Uploaded file: notes.pdf}" in bib
    assert bib.count("{") == bib.count("}")

    ris = to_ris(entries)
    assert ris.count("ER  - ") == 4
    assert "TY  - JOUR\nID  - lovelace2024cold" in ris
    assert "AU  - Ada Lovelace\nAU  - Grace Hopper" in ris
    assert "DA  - 2024/03/05" in ris and "JO  - Energy Journal" in ris
    assert "TY  - ELEC" in ris and "TY  - GEN" in ris

    csl = json.loads(to_csl_json(entries))
    assert csl[0]["type"] == "article-journal"
    assert csl[0]["author"][0] == {"family": "Lovelace", "given": "Ada"}
    assert csl[0]["issued"] == {"date-parts": [[2024, 3, 5]]}
    assert csl[2]["container-title"] == "Example"


def test_file_names() -> None:
    assert slug("Héat pumps: a review!") == "heat-pumps-a-review"
    assert slug("日本語") == "report"
    header = ExportFile(b"", "text/plain", 'résumé "x".md').content_disposition()
    assert header.startswith('attachment; filename="rsum x.md"')
    assert "filename*=UTF-8''r%C3%A9sum%C3%A9%20%22x%22.md" in header


# --- API --------------------------------------------------------------------------------

STUDY = (
    "Field trials in Norway found that heat pumps kept a seasonal efficiency above 2.5 "
    "even through the coldest months of the year."
)


async def _report(app: FastAPI, client: AsyncClient) -> tuple[str, str]:
    project = (
        await client.post(
            "/api/v1/projects", json={"title": "Heat pumps", "objective": "Do heat pumps work?"}
        )
    ).json()
    upload = await client.post(
        f"/api/v1/projects/{project['id']}/sources/upload",
        files={"file": ("norway-trials.txt", STUDY.encode(), "text/plain")},
    )
    assert upload.status_code == 201, upload.text
    workspace_id = app.state.local_principal.workspace_id
    async with app.state.db.session() as session:
        source = await session.scalar(
            select(Source).where(Source.id == uuid.UUID(upload.json()["id"]))
        )
        assert source is not None
        run = Run(
            workspace_id=workspace_id,
            project_id=source.project_id,
            question="Do heat pumps work?",
            depth="quick",
            status="completed",
        )
        session.add(run)
        await session.flush()
        finding = Finding(
            workspace_id=workspace_id,
            project_id=source.project_id,
            run_id=run.id,
            source_id=source.id,
            statement="Heat pumps stayed efficient through Norwegian winters.",
            quote=STUDY,
            quote_hash="h",
            spans=[[0, len(STUDY)]],
            page=None,
            status="verified",
        )
        session.add(finding)
        await session.flush()
        report = Report(
            workspace_id=workspace_id,
            project_id=source.project_id,
            run_id=run.id,
            version=2,
            status="complete",
            title="Heat pumps in the cold",
            markdown="# Heat pumps in the cold\n\nThey work [1].\n\n## Sources\n\n1. norway-trials\n",
            citations=[
                {
                    "number": 1,
                    "source_id": str(source.id),
                    "title": source.title,
                    "url": None,
                    "finding_ids": [str(finding.id)],
                }
            ],
        )
        session.add(report)
        await session.commit()
    return project["id"], str(report.id)


async def test_export_endpoints(app: FastAPI, client: AsyncClient) -> None:
    project_id, report_id = await _report(app, client)

    md = await client.get(f"/api/v1/reports/{report_id}/export")
    assert md.status_code == 200
    assert md.headers["content-type"].startswith("text/markdown")
    assert 'filename="heat-pumps-in-the-cold-v2.md"' in md.headers["content-disposition"]
    assert "## Evidence" not in md.text

    with_evidence = await client.get(
        f"/api/v1/reports/{report_id}/export", params={"format": "markdown", "evidence": "true"}
    )
    assert "## Evidence" in with_evidence.text
    assert "### [1] " in with_evidence.text
    assert "Supports: Heat pumps stayed efficient" in with_evidence.text

    docx = await client.get(
        f"/api/v1/reports/{report_id}/export", params={"format": "docx", "evidence": "true"}
    )
    assert docx.status_code == 200 and docx.content[:2] == b"PK"
    assert "heat-pumps-in-the-cold-v2.docx" in docx.headers["content-disposition"]
    assert b"Field trials in Norway" in _docx_parts(docx.content)["word/document.xml"]

    bib = await client.get(f"/api/v1/reports/{report_id}/export", params={"format": "bibtex"})
    assert bib.headers["content-type"].startswith("application/x-bibtex")
    assert "@misc{" in bib.text and "Uploaded file: norway-trials.txt" in bib.text

    sources = await client.get(
        f"/api/v1/projects/{project_id}/sources/export", params={"format": "ris"}
    )
    assert sources.status_code == 200
    assert 'filename="heat-pumps-sources.ris"' in sources.headers["content-disposition"]
    assert sources.text.count("ER  - ") == 1

    assert (
        await client.get(f"/api/v1/reports/{report_id}/export", params={"format": "pdf"})
    ).status_code == 422
    assert (await client.get(f"/api/v1/reports/{uuid.uuid4()}/export")).status_code == 404
    missing = await client.get(f"/api/v1/projects/{uuid.uuid4()}/sources/export")
    assert missing.status_code == 404
