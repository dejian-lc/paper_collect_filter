"""Fetch paper metadata (especially abstracts) from Semantic Scholar.

API docs: https://api.semanticscholar.org/api-docs/graph

Used for:
1. Backfilling abstracts for DBLP papers that lack them.
2. Keyword-based paper search across all indexed venues.
"""
from __future__ import annotations

import asyncio

import httpx

from backend.models import Paper, PaperSource
from backend.fetchers.base import BaseFetcher

S2_SEARCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
S2_BATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/batch"
S2_PAPER_URL = "https://api.semanticscholar.org/graph/v1/paper"

FIELDS = "paperId,title,abstract,authors,year,venue,externalIds,url,openAccessPdf"


class SemanticScholarFetcher(BaseFetcher):
    """Keyword-based search via Semantic Scholar."""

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
        if not query:
            return []

        # Prefer venue_year_start/end, fall back to date strings
        year_range = ""
        yr_s = venue_year_start or (int(start_date[:4]) if start_date else None)
        yr_e = venue_year_end or (int(end_date[:4]) if end_date else None)
        if yr_s and yr_e:
            year_range = f"{yr_s}-{yr_e}"
        elif yr_s:
            year_range = str(yr_s)
        elif yr_e:
            year_range = str(yr_e)

        params: dict = {
            "query": query,
            "limit": min(max_results, 100),
            "fields": FIELDS,
        }
        if year_range:
            params["year"] = year_range
        if venues:
            params["venue"] = ",".join(venues)

        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
                resp = await client.get(S2_SEARCH_URL, params=params)
                resp.raise_for_status()
                data = resp.json()
        except Exception as e:
            print(f"[s2] search error: {e}")
            return []

        return self._parse_results(data.get("data", []))

    async def backfill_abstracts(self, papers: list[Paper]) -> list[Paper]:
        """For papers missing abstracts, look them up on Semantic Scholar by title."""
        need_abstract = [p for p in papers if not p.abstract.strip()]
        if not need_abstract:
            return papers

        print(f"[s2] Backfilling abstracts for {len(need_abstract)} papers...")

        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            for i, paper in enumerate(need_abstract):
                try:
                    # Search by title
                    params = {
                        "query": paper.title,
                        "limit": 1,
                        "fields": "paperId,abstract,openAccessPdf,externalIds",
                    }
                    resp = await client.get(S2_SEARCH_URL, params=params)
                    resp.raise_for_status()
                    data = resp.json()
                    results = data.get("data", [])
                    if results:
                        hit = results[0]
                        if hit.get("abstract"):
                            paper.abstract = hit["abstract"]
                        # Grab PDF link: prefer openAccessPdf, fallback to arxiv
                        oap = hit.get("openAccessPdf")
                        ext_ids = hit.get("externalIds") or {}
                        arxiv_id = ext_ids.get("ArXiv", "")
                        if not paper.pdf_link:
                            if oap and oap.get("url"):
                                paper.pdf_link = oap["url"]
                            elif arxiv_id:
                                paper.pdf_link = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
                        # Also set a better link if we have arxiv_id
                        if arxiv_id and not paper.link:
                            paper.link = f"https://arxiv.org/abs/{arxiv_id}"
                except Exception as e:
                    print(f"[s2] backfill error for '{paper.title[:40]}': {e}")

                # Rate limit: ~10 req/sec for unauthenticated
                if (i + 1) % 8 == 0:
                    await asyncio.sleep(1.0)
                else:
                    await asyncio.sleep(0.15)

        filled = sum(1 for p in need_abstract if p.abstract.strip())
        print(f"[s2] Backfilled {filled}/{len(need_abstract)} abstracts")
        return papers

    def _parse_results(self, items: list[dict]) -> list[Paper]:
        papers: list[Paper] = []
        for item in items:
            pid = item.get("paperId", "")
            title = item.get("title", "")
            if not title:
                continue

            abstract = item.get("abstract", "") or ""
            authors_list = item.get("authors", [])
            authors = ", ".join(a.get("name", "") for a in authors_list)
            year = item.get("year")
            venue = item.get("venue", "")

            ext_ids = item.get("externalIds", {}) or {}
            arxiv_id = ext_ids.get("ArXiv", "")

            url = item.get("url", "")
            if arxiv_id:
                url = url or f"https://arxiv.org/abs/{arxiv_id}"

            pdf_url = ""
            oap = item.get("openAccessPdf")
            if oap:
                pdf_url = oap.get("url", "")
            elif arxiv_id:
                pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"

            papers.append(Paper(
                paper_id=f"s2:{pid}" if pid else f"s2:{title[:50]}",
                title=title,
                authors=authors or "Unknown",
                abstract=abstract,
                link=url,
                pdf_link=pdf_url,
                venue=f"{venue} {year}" if venue and year else (venue or ""),
                year=year,
                source=PaperSource.SEMANTIC_SCHOLAR,
            ))
        return papers
