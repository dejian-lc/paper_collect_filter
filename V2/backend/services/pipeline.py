"""Pipeline service — orchestrates fetching, dedup, scoring, translation."""
from __future__ import annotations

import asyncio

from backend.models import Paper, FilteredPaper, SearchRequest, SearchResponse
from backend.config import AppConfig, load_config
from backend.fetchers.arxiv_fetcher import ArxivFetcher
from backend.fetchers.dblp_fetcher import DblpFetcher
from backend.fetchers.s2_fetcher import SemanticScholarFetcher
from backend.fetchers.openreview_fetcher import OpenReviewFetcher
from backend.services.llm_service import score_papers, translate_abstracts, generate_query_terms


async def run_search_pipeline(
    request: SearchRequest,
    config: AppConfig | None = None,
    progress_callback=None,
) -> SearchResponse:
    """Full pipeline: fetch from sources → deduplicate → LLM score → translate."""
    if config is None:
        config = load_config()

    # Override config with request params
    config.research_interests = request.research_interests or config.research_interests
    config.relevance_threshold = 1  # cache all

    errors: list[str] = []

    # Build retrieval query terms for venue-based sources.
    query_terms = [q.strip() for q in request.query_terms if isinstance(q, str) and q.strip()]
    if not query_terms and (request.query or "").strip():
        query_terms = [request.query.strip()]
    if request.use_query_expansion and request.venues:
        try:
            expanded = generate_query_terms(
                seed_query=(request.query or "").strip(),
                research_interests=config.research_interests,
                config=config,
                max_terms=request.query_expand_max_terms,
            )
            if expanded:
                # Keep stable order and uniqueness.
                seen = set()
                merged = []
                for q in (query_terms + expanded):
                    key = q.lower().strip()
                    if not key or key in seen:
                        continue
                    seen.add(key)
                    merged.append(q)
                query_terms = merged
        except Exception as e:
            errors.append(f"关键词扩展失败: {e}")

    # In expansion mode, keep one broad venue/year recall as safety net.
    if request.use_query_expansion and request.venues and "" not in query_terms:
        query_terms.append("")

    if not query_terms:
        query_terms = [""]

    # ── Step 1: Fetch from all requested sources concurrently ────────
    if progress_callback:
        progress_callback(0.0, "正在从各数据源抓取论文...")

    fetch_tasks = []
    sources = [s.lower() for s in request.sources]

    if "arxiv" in sources:
        fetcher = ArxivFetcher()
        fetch_tasks.append(
            fetcher.fetch(
                categories=request.categories or None,
                start_date=request.start_date or None,
                end_date=request.end_date or None,
                max_results=request.max_results_per_source,
            )
        )

    if "dblp" in sources and request.venues:
        fetcher = DblpFetcher()
        for q in query_terms:
            fetch_tasks.append(
                fetcher.fetch(
                    query=q,
                    venues=request.venues,
                    start_date=request.start_date or None,
                    end_date=request.end_date or None,
                    venue_year_start=request.venue_year_start,
                    venue_year_end=request.venue_year_end,
                    max_results=request.max_results_per_source,
                )
            )

    if "openreview" in sources and request.venues:
        fetcher = OpenReviewFetcher()
        # OpenReview title/abstract filter is strict substring match; use seed query only.
        seed_query = (request.query or "").strip()
        fetch_tasks.append(
            fetcher.fetch(
                query=seed_query,
                venues=request.venues,
                start_date=request.start_date or None,
                end_date=request.end_date or None,
                venue_year_start=request.venue_year_start,
                venue_year_end=request.venue_year_end,
                max_results=request.max_results_per_source,
            )
        )

    if not fetch_tasks:
        return SearchResponse(errors=["未选择任何有效数据源。"])

    results = await asyncio.gather(*fetch_tasks, return_exceptions=True)

    all_papers: list[Paper] = []
    for r in results:
        if isinstance(r, Exception):
            errors.append(str(r))
        elif isinstance(r, list):
            all_papers.extend(r)

    if not all_papers:
        return SearchResponse(
            total_fetched=0,
            errors=errors or ["未找到论文，请尝试调整搜索参数。"],
        )

    # ── Step 2: Backfill abstracts for DBLP papers ──────────────────
    need_backfill = any(not p.abstract.strip() for p in all_papers)
    if need_backfill:
        if progress_callback:
            progress_callback(0.1, "正在补全摘要信息...")
        try:
            s2 = SemanticScholarFetcher()
            all_papers = await s2.backfill_abstracts(all_papers)
        except Exception as e:
            errors.append(f"摘要补全失败: {e}")

    # ── Step 2.5: Arxiv PDF fallback for papers still missing PDF ──
    need_pdf = [p for p in all_papers if not p.pdf_link.strip()]
    if need_pdf:
        if progress_callback:
            progress_callback(0.12, f"正在为 {len(need_pdf)} 篇论文检索 arxiv PDF...")
        try:
            arxiv_fallback = ArxivFetcher()
            await _backfill_pdf_from_arxiv(arxiv_fallback, need_pdf)
        except Exception as e:
            errors.append(f"PDF 回退检索失败: {e}")

    # ── Step 3: Deduplicate by title similarity ─────────────────────
    all_papers = _deduplicate(all_papers)
    total_fetched = len(all_papers)

    if progress_callback:
        progress_callback(0.15, f"共 {total_fetched} 篇论文，开始 LLM 评分...")

    # ── Step 4: LLM scoring ─────────────────────────────────────────
    def score_progress(pct, msg):
        if progress_callback:
            progress_callback(0.15 + pct * 0.55, msg)

    scored = score_papers(all_papers, config, progress_callback=score_progress)

    # ── Step 5: Translate abstracts for high-score papers ───────────
    threshold = request.relevance_threshold
    to_translate = [p for p in scored if p.relevance_score >= threshold]
    if to_translate:
        if progress_callback:
            progress_callback(0.70, f"正在翻译 {len(to_translate)} 篇论文摘要...")

        def translate_progress(pct, msg):
            if progress_callback:
                progress_callback(0.70 + pct * 0.25, msg)

        translate_abstracts(to_translate, config, progress_callback=translate_progress)
        # Merge translations back
        translated_map = {p.paper_id: p for p in to_translate}
        for i, p in enumerate(scored):
            if p.paper_id in translated_map:
                scored[i] = translated_map[p.paper_id]

    if progress_callback:
        progress_callback(1.0, "完成！")

    return SearchResponse(
        total_fetched=total_fetched,
        total_filtered=len([p for p in scored if p.relevance_score >= threshold]),
        papers=scored,
        errors=errors,
    )


def _deduplicate(papers: list[Paper]) -> list[Paper]:
    """Remove duplicate papers (same title, case-insensitive)."""
    seen: dict[str, Paper] = {}
    for p in papers:
        key = p.title.lower().strip().rstrip(".")
        if key not in seen:
            seen[key] = p
        else:
            # Prefer the one with an abstract
            existing = seen[key]
            if not existing.abstract and p.abstract:
                seen[key] = p
    return list(seen.values())


async def _backfill_pdf_from_arxiv(arxiv_fetcher: ArxivFetcher, papers: list[Paper]) -> None:
    """For papers with no PDF link, search arxiv by title and fill in the arxiv PDF.

    This is common for DBLP papers where the conference site doesn't expose a
    direct PDF URL but the authors have also uploaded to arxiv.
    """
    import httpx
    import xml.etree.ElementTree as ET
    import re

    ARXIV_API = "http://export.arxiv.org/api/query"

    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        for i, paper in enumerate(papers):
            if paper.pdf_link.strip():
                continue  # already has PDF
            try:
                # Search arxiv by exact title
                q = f'ti:"{paper.title}"'
                params = {
                    "search_query": q,
                    "start": 0,
                    "max_results": 1,
                    "sortBy": "relevance",
                }
                resp = await client.get(ARXIV_API, params=params)
                resp.raise_for_status()

                # Parse response
                ns = {"atom": "http://www.w3.org/2005/Atom"}
                root = ET.fromstring(resp.text)
                entries = root.findall("atom:entry", ns)
                if entries:
                    entry = entries[0]
                    id_el = entry.find("atom:id", ns)
                    if id_el is not None and id_el.text:
                        m = re.search(r"(\d{4}\.\d{4,5})", id_el.text)
                        if m:
                            arxiv_id = m.group(1)
                            paper.pdf_link = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
                            if not paper.link or "dblp" in paper.link:
                                paper.link = f"https://arxiv.org/abs/{arxiv_id}"
                            print(f"[arxiv-fallback] {paper.title[:50]}... -> {arxiv_id}")
            except Exception as e:
                print(f"[arxiv-fallback] error for '{paper.title[:40]}': {e}")

            # Rate limit: 1 req/sec for arxiv API
            if (i + 1) % 3 == 0:
                await asyncio.sleep(1.0)
            else:
                await asyncio.sleep(0.4)
