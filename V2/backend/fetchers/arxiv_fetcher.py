"""Fetch papers from arxiv (RSS + API).

Migrated from the original arxiv_fetcher.py with async support.
"""
from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

import httpx

from backend.models import Paper, PaperSource
from backend.fetchers.base import BaseFetcher

ARXIV_RSS_BASE = "https://rss.arxiv.org/rss/{category}"
ARXIV_API_BASE = "http://export.arxiv.org/api/query"


class ArxivFetcher(BaseFetcher):
    """Fetch latest papers from arxiv via RSS or API."""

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
        cats = categories or ["cs.CV"]

        if start_date and end_date:
            return await self._fetch_api(cats, start_date, end_date, max_results)

        # Try RSS first (fastest for "today's papers")
        papers = await self._fetch_rss(cats)
        if not papers:
            end = datetime.utcnow().strftime("%Y-%m-%d")
            start = (datetime.utcnow() - timedelta(days=3)).strftime("%Y-%m-%d")
            papers = await self._fetch_api(cats, start, end, max_results)
        return papers

    # ── RSS ──────────────────────────────────────────────────────────

    async def _fetch_rss(self, categories: list[str]) -> list[Paper]:
        seen: dict[str, Paper] = {}
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            for cat in categories:
                url = ARXIV_RSS_BASE.format(category=cat)
                try:
                    resp = await client.get(url)
                    resp.raise_for_status()
                    self._parse_rss_xml(resp.text, cat, seen)
                except Exception as e:
                    print(f"[arxiv-rss] {cat}: {e}")
                if len(categories) > 1:
                    await asyncio.sleep(0.3)
        return list(seen.values())

    def _parse_rss_xml(self, xml_text: str, category: str, seen: dict[str, Paper]) -> None:
        """Parse RSS XML (feedparser-free for async compat)."""
        import feedparser
        feed = feedparser.parse(xml_text)
        for entry in feed.entries:
            link = entry.get("link", "")
            pid = self._extract_id(link)
            if not pid:
                continue
            if pid in seen:
                if category not in seen[pid].categories:
                    seen[pid].categories.append(category)
                continue

            title = entry.get("title", "")
            title = re.sub(r"\s*\(arXiv:\d+\.\d+v?\d*.*?\)\s*$", "", title)
            abstract = re.sub(r"<[^>]+>", "", entry.get("summary", "")).strip()
            authors = entry.get("author", "Unknown")
            if hasattr(entry, "authors") and entry.authors:
                authors = ", ".join(a.get("name", "") for a in entry.authors)

            seen[pid] = Paper(
                paper_id=pid, title=title.strip(), authors=authors.strip(),
                abstract=abstract, link=link,
                pdf_link=link.replace("/abs/", "/pdf/") + ".pdf",
                categories=[category], venue="arxiv",
                source=PaperSource.ARXIV,
            )

    # ── API ──────────────────────────────────────────────────────────

    async def _fetch_api(
        self, categories: list[str], start_date: str, end_date: str, max_results: int,
    ) -> list[Paper]:
        seen: dict[str, Paper] = {}
        s = start_date.replace("-", "")
        e = end_date.replace("-", "")
        date_range = f"[{s}0000 TO {e}2359]"

        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            for cat in categories:
                q = f"cat:{cat} AND submittedDate:{date_range}"
                params = {
                    "search_query": q,
                    "start": 0,
                    "max_results": max_results,
                    "sortBy": "submittedDate",
                    "sortOrder": "descending",
                }
                try:
                    resp = await client.get(ARXIV_API_BASE, params=params)
                    resp.raise_for_status()
                    self._parse_api_xml(resp.text, cat, seen)
                except Exception as exc:
                    print(f"[arxiv-api] {cat}: {exc}")
                if len(categories) > 1:
                    await asyncio.sleep(1)  # rate limit
        return list(seen.values())

    def _parse_api_xml(self, xml_text: str, default_cat: str, seen: dict[str, Paper]) -> None:
        root = ET.fromstring(xml_text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("atom:entry", ns):
            id_el = entry.find("atom:id", ns)
            if id_el is None or not id_el.text:
                continue
            pid = self._extract_id(id_el.text)
            if not pid:
                continue
            if pid in seen:
                if default_cat not in seen[pid].categories:
                    seen[pid].categories.append(default_cat)
                continue

            title_el = entry.find("atom:title", ns)
            title = title_el.text.strip().replace("\n", " ") if title_el is not None and title_el.text else ""
            summary_el = entry.find("atom:summary", ns)
            abstract = summary_el.text.strip().replace("\n", " ") if summary_el is not None and summary_el.text else ""

            authors = []
            for a in entry.findall("atom:author", ns):
                n = a.find("atom:name", ns)
                if n is not None and n.text:
                    authors.append(n.text.strip())
            cats = [c.get("term", "") for c in entry.findall("atom:category", ns) if c.get("term")]
            if not cats:
                cats = [default_cat]

            link = f"https://arxiv.org/abs/{pid}"
            seen[pid] = Paper(
                paper_id=pid, title=title, authors=", ".join(authors) or "Unknown",
                abstract=abstract, link=link,
                pdf_link=f"https://arxiv.org/pdf/{pid}.pdf",
                categories=cats, venue="arxiv",
                source=PaperSource.ARXIV,
            )

    @staticmethod
    def _extract_id(text: str) -> str | None:
        m = re.search(r"(\d{4}\.\d{4,5})(v\d+)?", text)
        return m.group(1) if m else None
