"""Fetch papers from OpenReview (ICLR, NeurIPS, ICML).

API docs: https://docs.openreview.net/reference/api-v2

OpenReview has the best data for ML conferences — includes reviews, scores, etc.
"""
from __future__ import annotations

import asyncio
from datetime import datetime

import httpx

from backend.models import Paper, PaperSource
from backend.config import CONFERENCE_VENUES
from backend.fetchers.base import BaseFetcher
from backend.fetchers.dblp_fetcher import DblpFetcher

OPENREVIEW_API = "https://api.openreview.net"


class OpenReviewFetcher(BaseFetcher):
    """Fetch accepted papers from OpenReview (ICLR, NeurIPS, ICML)."""

    async def fetch(
        self,
        *,
        query: str = "",
        categories: list[str] | None = None,
        venues: list[str] | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        venue_year_start: int | None = None,
        venue_year_end: int | None = None,
        max_results: int = 50,
    ) -> list[Paper]:
        if not venues:
            return []

        all_papers: list[Paper] = []

        # Determine year range
        yr_end = venue_year_end or (int(end_date[:4]) if end_date else datetime.now().year)
        yr_start = venue_year_start or yr_end  # default: single year

        for venue_name in venues:
            venue_info = CONFERENCE_VENUES.get(venue_name.upper(), {})
            or_id = venue_info.get("openreview")
            if not or_id:
                continue  # Venue not on OpenReview

            for yr in range(yr_start, yr_end + 1):
                papers = await self._fetch_venue(or_id, venue_name.upper(), yr, query, max_results)
                all_papers.extend(papers)
                await asyncio.sleep(0.5)

        return all_papers

    async def _fetch_venue(
        self, or_venue_id: str, venue_label: str, year: int, query: str, max_results: int,
    ) -> list[Paper]:
        """Fetch from a single OpenReview venue."""
        # OpenReview v2 API venue id format: ICLR.cc/2025/Conference
        venue_id = f"{or_venue_id}/{year}/Conference"

        params: dict = {
            "content.venue": venue_id,
            "limit": min(max_results, 200),
            "offset": 0,
        }

        # Query notes endpoint; OpenReview API behavior varies by venue/year.
        url = f"{OPENREVIEW_API}/notes"
        headers = {
            "Accept": "application/json",
            "User-Agent": "paper-collect-filter/2.0 (+https://github.com)",
        }

        try:
            async with httpx.AsyncClient(timeout=60, follow_redirects=True, headers=headers) as client:
                resp = await client.get(url, params=params)

                # Fallbacks for endpoint or permission strategy differences.
                if resp.status_code in (400, 403, 404):
                    fallback_params_list = [
                        {
                            "invitation": f"{or_venue_id}/{year}/Conference/-/Blind_Submission",
                            "limit": min(max_results, 200),
                            "offset": 0,
                        },
                        {
                            "invitation": f"{or_venue_id}/{year}/Conference/-/Submission",
                            "limit": min(max_results, 200),
                            "offset": 0,
                        },
                    ]

                    for fallback_params in fallback_params_list:
                        resp = await client.get(url, params=fallback_params)
                        if resp.status_code == 200:
                            break

                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPStatusError as e:
            code = e.response.status_code if e.response is not None else None
            print(f"[openreview] {venue_label} {year}: HTTP {code}, fallback to DBLP")
            if code == 403:
                return await self._fallback_via_dblp(venue_label, year, query, max_results)
            return []
        except Exception as e:
            print(f"[openreview] {venue_label} {year}: {e}")
            return []

        notes = data.get("notes", [])
        papers: list[Paper] = []

        for note in notes:
            content = note.get("content", {})

            # Handle OpenReview v2 format (nested value objects)
            title = content.get("title", {})
            if isinstance(title, dict):
                title = title.get("value", "")
            abstract = content.get("abstract", {})
            if isinstance(abstract, dict):
                abstract = abstract.get("value", "")

            if not title:
                continue

            # Filter by keyword if provided
            if query and query.lower() not in title.lower() and query.lower() not in (abstract or "").lower():
                continue

            authors_data = content.get("authors", {})
            if isinstance(authors_data, dict):
                authors_data = authors_data.get("value", [])
            if isinstance(authors_data, list):
                authors = ", ".join(authors_data)
            else:
                authors = str(authors_data)

            note_id = note.get("id", "")
            forum = note.get("forum", note_id)
            link = f"https://openreview.net/forum?id={forum}"
            pdf_link = f"https://openreview.net/pdf?id={forum}"

            # Keywords as categories
            keywords = content.get("keywords", {})
            if isinstance(keywords, dict):
                keywords = keywords.get("value", [])
            if not isinstance(keywords, list):
                keywords = []

            papers.append(Paper(
                paper_id=f"or:{note_id}",
                title=title.strip(),
                authors=authors or "Unknown",
                abstract=(abstract or "").strip(),
                link=link,
                pdf_link=pdf_link,
                categories=keywords[:5],  # use keywords as categories
                venue=f"{venue_label} {year}",
                year=year,
                source=PaperSource.OPENREVIEW,
            ))

        print(f"[openreview] {venue_label} {year}: got {len(papers)} papers")
        return papers

    async def _fallback_via_dblp(
        self,
        venue_label: str,
        year: int,
        query: str,
        max_results: int,
    ) -> list[Paper]:
        """Fallback when OpenReview is forbidden from current network/IP."""
        venue_info = CONFERENCE_VENUES.get(venue_label.upper(), {})
        dblp_key = venue_info.get("dblp")
        if not dblp_key:
            return []

        dblp = DblpFetcher()
        papers = await dblp._search_venue_single_year(
            dblp_key=dblp_key,
            venue_label=venue_label,
            query=query,
            year=year,
            max_results=max_results,
        )

        # Keep source semantics explicit for UI and logs.
        for p in papers:
            p.source = PaperSource.OPENREVIEW
            if not p.venue:
                p.venue = f"{venue_label} {year}"

        print(f"[openreview->dblp] {venue_label} {year}: got {len(papers)} papers")
        return papers
