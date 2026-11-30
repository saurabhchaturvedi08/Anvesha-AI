import uuid
from collections import Counter
from typing import Annotated

from fastapi import APIRouter, File, UploadFile

from anvesha.api.deps import (
    HttpDep,
    PrincipalDep,
    SessionDep,
    SettingsDep,
    SourceServiceDep,
    rate_limit,
)
from anvesha.api.schemas.sources import ImportItemRead, ImportResponse, ZoteroImportRequest
from anvesha.errors import InvalidInputError
from anvesha.sources.service import SourceService, require_project
from anvesha.zotero import (
    MAX_IMPORT_FILE_BYTES,
    MAX_IMPORT_ITEMS,
    Reference,
    fetch_zotero_library,
    import_references,
    parse_reference_file,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}/sources/import", tags=["sources"])


async def _import(
    sources: SourceService,
    principal: PrincipalDep,
    project_id: uuid.UUID,
    refs: list[Reference],
    origin: str,
) -> ImportResponse:
    outcomes = await import_references(
        sources, principal.workspace_id, project_id, refs[:MAX_IMPORT_ITEMS], origin=origin
    )
    return ImportResponse(
        found=len(refs),
        truncated=len(refs) > MAX_IMPORT_ITEMS,
        counts=dict(Counter(o.status for o in outcomes)),
        items=[
            ImportItemRead(
                title=o.title,
                status=o.status,
                source_id=uuid.UUID(o.source_id) if o.source_id else None,
                message=o.message,
            )
            for o in outcomes
        ],
    )


@router.post("/file", response_model=ImportResponse, dependencies=[rate_limit("tools")])
async def import_reference_file(
    project_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    sources: SourceServiceDep,
    file: Annotated[
        UploadFile, File(description="A Zotero (or other) export: CSL JSON, BibTeX or RIS")
    ],
) -> ImportResponse:
    """Import references from a file. Each one with a URL or DOI is fetched and saved;
    if that fails, its abstract is saved instead. At most 50 references per import."""
    await require_project(session, principal.workspace_id, project_id)
    await session.close()  # importing can take a while; don't hold a connection
    body = await file.read(MAX_IMPORT_FILE_BYTES + 1)
    if not body:
        raise InvalidInputError("The file is empty.", code="empty_file")
    refs = parse_reference_file(file.filename or "references", body)
    return await _import(sources, principal, project_id, refs, "file")


@router.post("/zotero", response_model=ImportResponse, dependencies=[rate_limit("tools")])
async def import_from_zotero(
    project_id: uuid.UUID,
    payload: ZoteroImportRequest,
    session: SessionDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    http: HttpDep,
    sources: SourceServiceDep,
) -> ImportResponse:
    """Import the newest references from a Zotero library or collection (Web API)."""
    await require_project(session, principal.workspace_id, project_id)
    await session.close()
    refs = await fetch_zotero_library(
        http,
        settings,
        library_type=payload.library_type,
        library_id=payload.library_id,
        api_key=payload.api_key.get_secret_value() if payload.api_key else None,
        collection_key=payload.collection_key,
        limit=payload.limit,
    )
    if not refs:
        raise InvalidInputError(
            "That library or collection has no references.", code="no_references"
        )
    return await _import(sources, principal, project_id, refs, "zotero")
