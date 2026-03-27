"""Unified data models for the paper filtering system."""
from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, Field


class PaperSource(str, Enum):
    """Where the paper was fetched from."""
    ARXIV = "arxiv"
    DBLP = "dblp"
    SEMANTIC_SCHOLAR = "semantic_scholar"
    OPENREVIEW = "openreview"


class Paper(BaseModel):
    """A paper fetched from any source, before LLM scoring."""
    paper_id: str                         # unique id (arxiv_id, dblp key, etc.)
    title: str
    authors: str
    abstract: str = ""
    link: str = ""
    pdf_link: str = ""
    categories: list[str] = []
    venue: str = ""                       # e.g. "CVPR 2025", "TIP", "arxiv"
    year: int | None = None
    source: PaperSource = PaperSource.ARXIV


class FilterResult(BaseModel):
    """LLM's assessment of a single paper."""
    paper_id: str
    relevance_score: int = Field(ge=1, le=10)
    reason: str = ""
    title_zh: str = ""
    matched_interests: list[str] = []


class FilteredPaper(BaseModel):
    """A Paper merged with its LLM filter result."""
    paper_id: str
    title: str
    title_zh: str = ""
    authors: str
    abstract: str = ""
    abstract_zh: str = ""
    link: str = ""
    pdf_link: str = ""
    categories: list[str] = []
    venue: str = ""
    year: int | None = None
    source: PaperSource = PaperSource.ARXIV
    relevance_score: int = 1
    reason: str = ""
    matched_interests: list[str] = []


# ── Request / Response schemas for the API ──────────────────────────

class SearchRequest(BaseModel):
    """The frontend sends this to trigger a search + LLM filter pipeline."""
    sources: list[str] = ["arxiv"]        # "arxiv", "dblp", "openreview"
    categories: list[str] = ["cs.CV"]     # arxiv categories
    venues: list[str] = []                # conference/journal names for DBLP
    query: str = ""                       # keyword query for DBLP / Semantic Scholar
    query_terms: list[str] = []           # expanded query terms for DBLP retrieval
    use_query_expansion: bool = True
    query_expand_max_terms: int = 5
    start_date: str = ""                  # YYYY-MM-DD  (for arxiv)
    end_date: str = ""                    # YYYY-MM-DD  (for arxiv)
    venue_year_start: int | None = None   # 会议/期刊起始年份 (e.g. 2024)
    venue_year_end: int | None = None     # 会议/期刊结束年份 (e.g. 2025)
    research_interests: list[str] = []
    relevance_threshold: int = 6
    max_results_per_source: int = 50


class SearchResponse(BaseModel):
    """Returned by the backend after the pipeline completes."""
    total_fetched: int = 0
    total_filtered: int = 0
    papers: list[FilteredPaper] = []
    errors: list[str] = []


class TranslateRequest(BaseModel):
    """Request to translate abstracts of specific papers."""
    paper_ids: list[str] = []
    papers: list[FilteredPaper] = []


class TranslateResponse(BaseModel):
    translations: dict[str, str] = {}     # paper_id -> abstract_zh


class ExportRequest(BaseModel):
    format: str = "csv"                   # "csv" or "markdown"
    papers: list[FilteredPaper] = []
