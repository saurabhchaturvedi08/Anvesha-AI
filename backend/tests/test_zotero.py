"""Importing references from Zotero exports (CSL-JSON, BibTeX, RIS) and the Zotero Web API."""

import json
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from anvesha.errors import InvalidInputError
from anvesha.zotero import parse_bibtex, parse_csl_json, parse_reference_file, parse_ris
from tests.conftest import FakeProviderAPI, FakeWeb

CSL = [
    {
        "id": "1",
        "type": "article-journal",
        "title": "Heat pumps in   cold climates",
        "author": [{"family": "Lovelace", "given": "Ada"}, {"literal": "IEA"}],
        "issued": {"date-parts": [[2024, 3]]},
        "DOI": "https://doi.org/10.1000/ABC",
        "URL": "https://journal.example/heat",
        "container-title": "Energy Journal",
        "abstract": "We studied heat pumps.",
    },
    {"type": "book", "title": "No links here"},
]

BIBTEX = r"""
@comment{exported by Zotero}
@string{ej = "Energy Journal"}
@article{lovelace2024,
  title = {Heat Pumps in {Cold} Climates: a {\"u}ber-study},
  author = {Lovelace, Ada and Hopper, Grace},
  journal = "Energy Journal",
  year = 2024, month = mar,
  doi = {10.1000/abc},
  abstract = {Efficiency stays {above} 2.},
}
@misc{page, title={A page}, url={https://example.org/page}, date={2021-05-02}}
"""

RIS = """TY  - JOUR
TI  - Heat pumps in cold climates
AU  - Lovelace, Ada
AU  - Hopper, Grace
PY  - 2024
DA  - 2024/03/05/
JO  - Energy Journal
DO  - 10.1000/abc
UR  - https://journal.example/heat
AB  - We studied heat pumps.
ER  -

TY  - ELEC
TI  - A page
UR  - https://example.org/page
ER  -
"""


def test_csl_json() -> None:
    refs = parse_csl_json(CSL)
    assert refs[0].title == "Heat pumps in cold climates"
    assert refs[0].authors == ["Ada Lovelace", "IEA"]
    assert refs[0].published == "2024-03"
    assert refs[0].doi == "10.1000/abc"
    assert refs[0].venue == "Energy Journal"
    assert refs[0].link() == "https://journal.example/heat"
    assert refs[1].link() is None
    # The Web API's wrapped shape works too.
    assert parse_csl_json({"items": CSL})[0].title == refs[0].title


def test_bibtex() -> None:
    refs = parse_bibtex(BIBTEX)
    assert len(refs) == 2
    article, page = refs
    assert article.title == "Heat Pumps in Cold Climates: a über-study"
    assert article.authors == ["Lovelace, Ada", "Hopper, Grace"]
    assert article.published == "2024-03"
    assert article.venue == "Energy Journal"
    assert article.abstract == "Efficiency stays above 2."
    assert article.link() == "https://doi.org/10.1000/abc"  # no URL: the DOI resolves
    assert page.url == "https://example.org/page" and page.published == "2021-05-02"


def test_ris() -> None:
    refs = parse_ris(RIS)
    assert len(refs) == 2
    assert refs[0].authors == ["Lovelace, Ada", "Hopper, Grace"]
    assert refs[0].published == "2024-03-05"
    assert refs[0].doi == "10.1000/abc" and refs[0].venue == "Energy Journal"
    assert refs[1].title == "A page" and refs[1].url == "https://example.org/page"


def test_format_detection() -> None:
    assert len(parse_reference_file("x.json", json.dumps(CSL).encode())) == 2
    assert len(parse_reference_file("export.txt", RIS.encode())) == 2
    assert len(parse_reference_file("library.bib", ("﻿" + BIBTEX).encode())) == 2
    with pytest.raises(InvalidInputError):
        parse_reference_file("notes.txt", b"just some text")
    with pytest.raises(InvalidInputError):
        parse_reference_file("broken.json", b"[{")


# --- API --------------------------------------------------------------------------------

PAGE = """<html><head><title>Heat pumps in cold climates</title></head><body><article>
<p>Field trials found that modern heat pumps kept a seasonal efficiency above 2.5 even in
the coldest months, which is well beyond what earlier models achieved.</p>
</article></body></html>"""


async def _project(client: AsyncClient) -> str:
    response = await client.post(
        "/api/v1/projects", json={"title": "Heat", "objective": "Do heat pumps work?"}
    )
    return str(response.json()["id"])


async def test_importing_a_file(app: FastAPI, client: AsyncClient, fake_web: FakeWeb) -> None:
    fake_web.page("https://journal.example/heat", PAGE)  # the other links fail
    items: list[dict[str, Any]] = [
        CSL[0],
        {
            "title": "Paywalled study",
            "author": [{"family": "Hopper", "given": "Grace"}],
            "DOI": "10.1000/paywall",
            "abstract": "Heat pumps cut heating emissions by half in this sample.",
        },
        {"title": "Broken link", "URL": "https://gone.example/x"},
        {"title": "No links here"},
    ]
    project_id = await _project(client)
    response = await client.post(
        f"/api/v1/projects/{project_id}/sources/import/file",
        files={"file": ("library.json", json.dumps(items).encode(), "application/json")},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["found"] == 4 and not result["truncated"]
    assert [i["status"] for i in result["items"]] == ["added", "abstract_only", "failed", "skipped"]
    assert result["counts"] == {"added": 1, "abstract_only": 1, "failed": 1, "skipped": 1}
    assert "couldn't be fetched" in result["items"][1]["message"]

    sources = {
        s["title"]: s for s in (await client.get(f"/api/v1/projects/{project_id}/sources")).json()
    }
    fetched = sources["Heat pumps in cold climates"]
    assert fetched["doi"] == "10.1000/abc" and fetched["authors"] == ["Ada Lovelace", "IEA"]
    abstract = sources["Paywalled study"]
    assert abstract["origin"] == "upload" and abstract["doi"] == "10.1000/paywall"
    assert abstract["authors"] == ["Grace Hopper"]
    text = (
        await client.get(f"/api/v1/projects/{project_id}/sources/{abstract['id']}/text")
    ).json()["text"]
    assert "cut heating emissions by half" in text

    # Importing again finds everything already saved.
    again = await client.post(
        f"/api/v1/projects/{project_id}/sources/import/file",
        files={"file": ("library.json", json.dumps(items[:2]).encode(), "application/json")},
    )
    assert again.json()["counts"] == {"already_saved": 2}

    bad = await client.post(
        f"/api/v1/projects/{project_id}/sources/import/file",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad.status_code == 422 and bad.json()["code"] == "no_references"


async def test_importing_from_the_zotero_api(
    app: FastAPI, client: AsyncClient, fake_web: FakeWeb, provider_api: FakeProviderAPI
) -> None:
    fake_web.page("https://journal.example/heat", PAGE)
    provider_api.add(
        "https://api.zotero.org/users/123/collections/ABCD1234/items/top", 200, CSL[:1]
    )
    provider_api.add("https://api.zotero.org/users/999/", 403, {"error": "forbidden"})
    project_id = await _project(client)
    url = f"/api/v1/projects/{project_id}/sources/import/zotero"

    response = await client.post(
        url,
        json={"library_id": "123", "api_key": "secret-key", "collection_key": "ABCD1234"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["counts"] == {"added": 1}
    request = provider_api.requests[-1]
    assert request.headers["zotero-api-key"] == "secret-key"
    assert request.headers["zotero-api-version"] == "3"
    assert request.url.params["format"] == "csljson"

    denied = await client.post(url, json={"library_id": "999", "api_key": "wrong"})
    assert denied.status_code == 422 and denied.json()["code"] == "zotero_forbidden"
    invalid = await client.post(url, json={"library_id": "abc"})
    assert invalid.status_code == 422
