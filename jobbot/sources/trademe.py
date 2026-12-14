"""New Zealand: Trade Me Jobs, through Trade Me's official API.

Needs an application registered with Trade Me (free with a Trade Me account,
at https://developer.trademe.co.nz/), which gives a consumer key and secret.
Requests are made as the application itself, with no user login: OAuth 1.0a
PLAINTEXT, the key and secret in the Authorization header.

Written from Trade Me's API reference for "Jobs search"; it has not yet been
run against the live API, because that needs your key.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timezone
from typing import Any

from ..http import HttpError
from ..models import Job, clean_line, clean_text, first, to_iso
from .base import FetchContext, Source, join

API_URL = "https://api.trademe.co.nz/v1/Search/Jobs.json"
LISTING_URL = "https://www.trademe.co.nz/a/jobs/listing/{id}"
PAGE_SIZE = 500  # the most Trade Me returns per page to an authenticated app
_JOB_TYPES = {"FT": "full-time", "PT": "part-time", "CT": "contract"}


def oauth_header(key: str, secret: str) -> str:
    """Application-only OAuth 1.0a with the PLAINTEXT method."""
    return f'OAuth oauth_consumer_key="{key}", oauth_signature_method="PLAINTEXT", oauth_signature="{secret}&"'


class TradeMe(Source):
    name = "trademe"
    label = "Trade Me Jobs"
    coverage = "every listing on Trade Me Jobs, one of New Zealand's biggest job boards"
    countries = frozenset({"NZ"})
    env_vars = ("TRADEME_CONSUMER_KEY", "TRADEME_CONSUMER_SECRET")
    signup = "https://developer.trademe.co.nz/ (register an application, free)"
    min_interval = 1.0
    incremental = True
    full_refresh_days = 7  # the search can't report removed listings

    def fetch(self, country: str, ctx: FetchContext) -> Iterator[Job]:
        headers = {"Authorization": oauth_header(ctx.env["TRADEME_CONSUMER_KEY"], ctx.env["TRADEME_CONSUMER_SECRET"])}
        params: dict[str, Any] = {"rows": PAGE_SIZE, "page": 1}
        if ctx.since is not None:
            # "Excludes listings starting before this date". Trade Me may read it
            # as New Zealand time, which only widens the window.
            params["date_from"] = ctx.since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
            ctx.incremental = True

        read = 0
        while True:
            try:
                data = ctx.http.get_json(API_URL, params=params, headers=headers)
            except HttpError as exc:
                if params["page"] > 1 and exc.status in (400, 404):
                    ctx.incomplete(f"Trade Me stopped paging at page {params['page']} (HTTP {exc.status})")
                    return
                raise
            items = data.get("List") or []
            total = int(data.get("TotalCount") or 0)
            if params["page"] == 1:
                ctx.note(f"{total:,} listings match")
                if data.get("TotalCountTruncated"):
                    ctx.incomplete("Trade Me capped the number of results this search can return")
            for item in items:
                job = to_job(item)
                if job:
                    yield job
            read += len(items)
            if not items or read >= total:
                return
            params["page"] += 1


def to_job(item: dict[str, Any]) -> Job | None:
    listing_id = item.get("ListingId")
    if not listing_id:
        return None
    place = first(item.get("JobLocation"), join(item.get("Suburb"), item.get("Region")))
    parts = [p.strip() for p in (place or "").split(",") if p.strip()]
    agency = item.get("Agency") or {}
    pay = item.get("JobsSalaryTransparency") or {}
    return Job(
        source="trademe",
        source_id=str(listing_id),
        country="NZ",
        title=clean_line(item.get("Title")) or "(untitled)",
        company=clean_line(first(item.get("Company"), agency.get("Name"))),
        location=clean_line(place),
        city=parts[0] if parts else None,
        region=parts[-1] if len(parts) > 1 else item.get("Region"),
        employment_type=join(
            _JOB_TYPES.get(item.get("JobType"), item.get("JobType")),
            item.get("ContractLength"),
        ),
        category=join(item.get("JobCategory"), item.get("JobSubcategory"), sep=" / "),
        salary_text=clean_line(first(item.get("PayBenefits"), pay.get("ApproximatePayRangeDisplay"))),
        description=clean_text(
            first(item.get("ExtendedBody"), item.get("Listed"), item.get("Body"), item.get("ShortDescription"))
        ),
        url=LISTING_URL.format(id=listing_id),
        posted_at=to_iso(item.get("StartDate")),
        expires_at=to_iso(item.get("EndDate")),
    )
