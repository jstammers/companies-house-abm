"""Reading a company's accounts from the Companies House API."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

import polars as pl

from companies_house.ingest.accounts import FilingName, read_document
from companies_house.ingest.pdf import DEFAULT_MODEL, ingest_pdf_bytes
from companies_house.schema import COMPANIES_HOUSE_SCHEMA
from uk_data.api.filings import document_types, download_document

if TYPE_CHECKING:
    from uk_data.api.client import CompaniesHouseClient
    from uk_data.api.models import Filing

_TAGGED = "application/xhtml+xml"


def read_filing(
    client: CompaniesHouseClient,
    company_number: str,
    filing: Filing,
    *,
    model: str | None = None,
) -> pl.DataFrame:
    """Download one set of accounts and return rows laid out as in bulk data.

    Uses the tagged version if there is one. Otherwise a language model reads
    the PDF, so check those figures before relying on them.
    """
    document = filing.document_id
    if document is None:
        msg = "This filing has no document"
        raise ValueError(msg)
    if _TAGGED not in document_types(client, document):
        content = download_document(client, document)
        return ingest_pdf_bytes(content, company_number, model=model or DEFAULT_MODEL)

    # The date the accounts are for, which is what bulk file names give.
    made_up = (filing.description_values or {}).get("made_up_date")
    date = datetime.date.fromisoformat(made_up) if made_up else filing.date
    name = FilingName("API", company_number, date or datetime.date.min, "html", "")
    content = download_document(client, document, content_type=_TAGGED)
    rows = read_document(name, content, f"document/{document}")
    return pl.DataFrame(rows, orient="row", schema=COMPANIES_HOUSE_SCHEMA)
