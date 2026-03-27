"""Fetch papers from DBLP — covers all major conferences and journals.

DBLP search API:  https://dblp.org/search/publ/api
DBLP venue index: https://dblp.org/db/conf/<venue>/<venue><year>.html
                  https://dblp.org/db/journals/<venue>/

We use the search API with venue filter.  DBLP doesn't always have abstracts,
so callers should use Semantic Scholar to backfill.
"""
from __future__ import annotations

import asyncio

import httpx

from backend.models import Paper, PaperSource
from backend.config import ALL_VENUES
from backend.fetchers.base import BaseFetcher

DBLP_SEARCH_URL = "https://dblp.org/search/publ/api"
DBLP_VENUE_URL = "https://dblp.org/search/publ/api"


class DblpFetcher(BaseFetcher):
    """Fetch papers from DBLP."""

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
        for venue_name in venues:
            venue_info = ALL_VENUES.get(venue_name.upper())
            if not venue_info:
                print(f"[dblp] Unknown venue: {venue_name}")
                continue

            dblp_key = venue_info["dblp"]  # e.g. "conf/cvpr" or "journals/tip"
            papers = await self._search_venue(
                dblp_key=dblp_key,
                venue_label=venue_name.upper(),
                query=query,
                venue_year_start=venue_year_start,
                venue_year_end=venue_year_end,
                max_results=max_results,
            )
            all_papers.extend(papers)
            await asyncio.sleep(0.5)  # be polite

        return all_papers

    async def _search_venue(
        self,
        dblp_key: str,
        venue_label: str,
        query: str = "",
        venue_year_start: int | None = None,
        venue_year_end: int | None = None,
        max_results: int = 50,
    ) -> list[Paper]:
        """Search DBLP for papers in a specific venue.

        When year range is specified, we search per-year to ensure sufficient
        results for each year (DBLP doesn't have a native year range filter).
        """
        year_start = venue_year_start
        year_end = venue_year_end

        # If a year range is specified, search per-year for better coverage
        if year_start and year_end and year_start <= year_end:
            all_papers: list[Paper] = []
            for yr in range(year_start, year_end + 1):
                papers = await self._search_venue_single_year(
                    dblp_key=dblp_key,
                    venue_label=venue_label,
                    query=query,
                    year=yr,
                    max_results=max_results,
                )
                all_papers.extend(papers)
                await asyncio.sleep(0.3)
            return all_papers
        elif year_start and not year_end:
            # Single year
            return await self._search_venue_single_year(
                dblp_key=dblp_key,
                venue_label=venue_label, query=query,
                year=year_start, max_results=max_results,
            )
        else:
            # No year filter — fetch all (but warn that results may span many years)
            return await self._search_venue_single_year(
                dblp_key=dblp_key,
                venue_label=venue_label, query=query,
                year=None, max_results=max_results,
            )

    async def _search_venue_single_year(
        self,
        dblp_key: str,
        venue_label: str,
        query: str = "",
        year: int | None = None,
        max_results: int = 50,
    ) -> list[Paper]:
        """Search DBLP for a single venue (optionally for a single year)."""
        # DBLP publ API is more reliable with `venue:<NAME>` queries.
        # When year is provided, include the year token to bias top hits.
        primary_parts = [query] if query else []
        primary_parts.append(f"venue:{venue_label}")
        if year:
            primary_parts.append(str(year))
        primary_q = " ".join(primary_parts).strip()

        fallback_parts = [query] if query else []
        fallback_parts.append(f"venue:{venue_label}")
        fallback_q = " ".join(fallback_parts).strip()

        # When year is specified, request more results then filter,
        # because DBLP search has no native year filter parameter.
        fetch_limit = max_results if not year else max(max_results * 3, 200)

        async def _query_dblp(q: str) -> list[dict]:
            params = {
                "q": q,
                "format": "json",
                "h": fetch_limit,
                "f": 0,
            }
            async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
                resp = await client.get(DBLP_SEARCH_URL, params=params)
                resp.raise_for_status()
                data = resp.json()
            return data.get("result", {}).get("hits", {}).get("hit", [])

        try:
            hits = await _query_dblp(primary_q)
            if not hits and fallback_q != primary_q:
                hits = await _query_dblp(fallback_q)
        except Exception as e:
            print(f"[dblp] Error searching {venue_label}{f' {year}' if year else ''}: {e}")
            return []

        papers: list[Paper] = []

        for hit in hits:
            info = hit.get("info", {})
            title = info.get("title", "").rstrip(".")
            if not title:
                continue

            # Prefer exact DBLP stream key (e.g. conf/icml/*) when available.
            key_full = info.get("key", "")
            if dblp_key and key_full and not key_full.startswith(f"{dblp_key}/"):
                continue

            # Year filtering — strict when year is specified
            year_str = info.get("year", "")
            paper_year = int(year_str) if year_str.isdigit() else None
            if year and paper_year and paper_year != year:
                continue
            if year and not paper_year:
                continue  # skip papers without year info when year filter is active

            # Authors
            authors_data = info.get("authors", {}).get("author", [])
            if isinstance(authors_data, dict):
                authors_data = [authors_data]
            authors = ", ".join(
                a.get("text", a) if isinstance(a, dict) else str(a)
                for a in authors_data
            )

            # Link
            url = info.get("ee", info.get("url", ""))
            if isinstance(url, list):
                url = url[0] if url else ""
            dblp_url = info.get("url", "")
            dblp_key_full = key_full

            # Venue display
            venue_display = info.get("venue", venue_label)
            if isinstance(venue_display, list):
                venue_display = venue_display[0] if venue_display else venue_label
            if paper_year:
                venue_with_year = f"{venue_label} {paper_year}"
            else:
                venue_with_year = venue_label

            papers.append(Paper(
                paper_id=f"dblp:{dblp_key_full}" if dblp_key_full else f"dblp:{title[:50]}",
                title=title,
                authors=authors or "Unknown",
                abstract="",  # DBLP doesn't provide abstracts; backfill with Semantic Scholar
                link=url or dblp_url,
                pdf_link="",
                categories=[],
                venue=venue_with_year,
                year=paper_year,
                source=PaperSource.DBLP,
            ))

        # Trim to max_results after year filtering
        papers = papers[:max_results]
        print(f"[dblp] {venue_label}{f' {year}' if year else ''}: got {len(papers)} papers")
        return papers
