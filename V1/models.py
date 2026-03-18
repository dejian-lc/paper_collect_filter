from pydantic import BaseModel, Field


class Paper(BaseModel):
    """A paper as parsed from the arxiv RSS feed."""
    arxiv_id: str
    title: str
    authors: str
    abstract: str
    link: str
    categories: list[str] = []


class FilterResult(BaseModel):
    """LLM's assessment of a single paper."""
    arxiv_id: str
    relevance_score: int = Field(ge=1, le=10)
    reason: str
    title_zh: str = ""
    matched_interests: list[str] = []


class FilteredPaper(BaseModel):
    """A Paper combined with its LLM filter result."""
    arxiv_id: str
    title: str
    title_zh: str = ""
    authors: str
    abstract: str
    abstract_zh: str = ""
    link: str
    categories: list[str] = []
    relevance_score: int
    reason: str
    matched_interests: list[str] = []
