import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response
from sqlalchemy import select

from anvesha.api.deps import PrincipalDep, SessionDep
from anvesha.db.models import Report, Source
from anvesha.errors import NotFoundError
from anvesha.exports import (
    BibliographyFormat,
    ExportFile,
    ReportFormat,
    bibliography,
    export_report,
    slug,
)
from anvesha.sources.service import require_project

router = APIRouter(prefix="/api/v1", tags=["exports"])

_FILE_RESPONSE: dict[int | str, dict[str, Any]] = {
    200: {"content": {"application/octet-stream": {}}, "description": "The file"}
}


def _download(file: ExportFile) -> Response:
    return Response(
        content=file.body,
        media_type=file.media_type,
        headers={
            "Content-Disposition": file.content_disposition(),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/reports/{report_id}/export", response_class=Response, responses=_FILE_RESPONSE)
async def export_report_file(
    report_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    format: Annotated[ReportFormat, Query()] = "markdown",
    evidence: Annotated[
        bool, Query(description="Append the quotes behind each citation (Markdown and Word).")
    ] = False,
) -> Response:
    """Download a report as Markdown or Word, or its cited sources as BibTeX, RIS or
    CSL-JSON (in citation order). For PDF, print the report page."""
    report = await session.scalar(
        select(Report).where(Report.id == report_id, Report.workspace_id == principal.workspace_id)
    )
    if report is None:
        raise NotFoundError("Report not found")
    return _download(await export_report(session, report, format, evidence=evidence))


@router.get(
    "/projects/{project_id}/sources/export", response_class=Response, responses=_FILE_RESPONSE
)
async def export_sources(
    project_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    format: Annotated[BibliographyFormat, Query()] = "bibtex",
) -> Response:
    """Every source saved in the project, as BibTeX, RIS or CSL-JSON (oldest first)."""
    project = await require_project(session, principal.workspace_id, project_id)
    sources = (
        await session.scalars(
            select(Source)
            .where(Source.workspace_id == principal.workspace_id, Source.project_id == project_id)
            .order_by(Source.created_at, Source.id)
        )
    ).all()
    return _download(
        bibliography(list(sources), format, f"{slug(project.title, 'project')}-sources")
    )
