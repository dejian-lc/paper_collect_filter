"""Base class for all paper fetchers."""
from __future__ import annotations

from abc import ABC, abstractmethod

from backend.models import Paper


class BaseFetcher(ABC):
    """Every data source must implement this interface."""

    @abstractmethod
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
        """Return a list of Paper objects from the source."""
        ...
