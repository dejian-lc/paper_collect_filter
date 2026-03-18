import feedparser
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

from models import Paper


ARXIV_RSS_BASE = "https://rss.arxiv.org/rss/{category}"
ARXIV_API_BASE = "http://export.arxiv.org/api/query"


def fetch_papers(categories: list[str], start_date: str = None, end_date: str = None) -> list[Paper]:
    """
    Fetch papers from arxiv.
    If start_date/end_date provided (YYYY-MM-DD format), use arxiv API directly.
    Otherwise try RSS first, fall back to API with 3-day range.
    """
    if start_date and end_date:
        print(f"使用 arxiv API 抓取 {start_date} ~ {end_date} 的论文...")
        return _fetch_from_api(categories, start_date=start_date, end_date=end_date)

    papers = _fetch_from_rss(categories)
    if not papers:
        print("RSS 无结果，切换到 arxiv API 抓取近期论文...")
        end = datetime.utcnow().strftime("%Y-%m-%d")
        start = (datetime.utcnow() - timedelta(days=3)).strftime("%Y-%m-%d")
        papers = _fetch_from_api(categories, start_date=start, end_date=end)
    return papers


def _fetch_from_rss(categories: list[str]) -> list[Paper]:
    """Fetch papers from arxiv RSS feeds."""
    seen_ids: dict[str, Paper] = {}

    for category in categories:
        url = ARXIV_RSS_BASE.format(category=category)
        try:
            feed = feedparser.parse(url)

            if feed.bozo and not feed.entries:
                print(f"Warning: Failed to parse feed for {category}: {feed.bozo_exception}")
                continue

            for entry in feed.entries:
                paper = _parse_rss_entry(entry, category)
                if paper is None:
                    continue

                if paper.arxiv_id in seen_ids:
                    existing = seen_ids[paper.arxiv_id]
                    if category not in existing.categories:
                        existing.categories.append(category)
                else:
                    seen_ids[paper.arxiv_id] = paper

        except Exception as e:
            print(f"Error fetching RSS {category}: {e}")
            continue

        if len(categories) > 1:
            time.sleep(0.5)

    return list(seen_ids.values())


def _fetch_from_api(categories: list[str], max_results_per_cat: int = 50, start_date: str = None, end_date: str = None) -> list[Paper]:
    """
    Fetch papers using the arxiv API with date range.
    start_date/end_date in YYYY-MM-DD format.
    """
    seen_ids: dict[str, Paper] = {}

    # Build date range
    if start_date and end_date:
        s = start_date.replace("-", "")
        e = end_date.replace("-", "")
    else:
        end_dt = datetime.utcnow()
        start_dt = end_dt - timedelta(days=3)
        s = start_dt.strftime('%Y%m%d')
        e = end_dt.strftime('%Y%m%d')
    date_range = f"[{s}0000 TO {e}2359]"

    for category in categories:
        query = f"cat:{category} AND submittedDate:{date_range}"
        params = urllib.parse.urlencode({
            "search_query": query,
            "start": 0,
            "max_results": max_results_per_cat,
            "sortBy": "submittedDate",
            "sortOrder": "descending",
        })
        url = f"{ARXIV_API_BASE}?{params}"

        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ArxivPaperFilter/1.0"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                xml_data = resp.read().decode("utf-8")

            root = ET.fromstring(xml_data)
            ns = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}

            for entry in root.findall("atom:entry", ns):
                paper = _parse_api_entry(entry, ns, category)
                if paper is None:
                    continue

                if paper.arxiv_id in seen_ids:
                    existing = seen_ids[paper.arxiv_id]
                    if category not in existing.categories:
                        existing.categories.append(category)
                else:
                    seen_ids[paper.arxiv_id] = paper

        except Exception as e:
            print(f"Error fetching API {category}: {e}")
            continue

        if len(categories) > 1:
            time.sleep(1)  # arxiv API rate limit: 1 req/sec

    return list(seen_ids.values())


def _parse_rss_entry(entry, category: str) -> Paper | None:
    """Parse a single feedparser entry into a Paper object."""
    link = entry.get("link", "")
    arxiv_id = _extract_arxiv_id(link)
    if not arxiv_id:
        return None

    title = entry.get("title", "No title")
    title = re.sub(r"\s*\(arXiv:\d+\.\d+v?\d*.*?\)\s*$", "", title)

    abstract = entry.get("summary", entry.get("description", "No abstract available"))
    abstract = re.sub(r"<[^>]+>", "", abstract).strip()

    authors = entry.get("author", "Unknown")
    if hasattr(entry, "authors") and entry.authors:
        authors = ", ".join(a.get("name", "") for a in entry.authors)

    return Paper(
        arxiv_id=arxiv_id,
        title=title.strip(),
        authors=authors.strip(),
        abstract=abstract,
        link=link,
        categories=[category],
    )


def _parse_api_entry(entry, ns: dict, default_category: str) -> Paper | None:
    """Parse a single arxiv API XML entry into a Paper object."""
    id_elem = entry.find("atom:id", ns)
    if id_elem is None or id_elem.text is None:
        return None

    arxiv_id = _extract_arxiv_id(id_elem.text)
    if not arxiv_id:
        return None

    title_elem = entry.find("atom:title", ns)
    title = title_elem.text.strip().replace("\n", " ") if title_elem is not None and title_elem.text else "No title"

    summary_elem = entry.find("atom:summary", ns)
    abstract = summary_elem.text.strip().replace("\n", " ") if summary_elem is not None and summary_elem.text else "No abstract"

    authors = []
    for author in entry.findall("atom:author", ns):
        name_elem = author.find("atom:name", ns)
        if name_elem is not None and name_elem.text:
            authors.append(name_elem.text.strip())
    authors_str = ", ".join(authors) if authors else "Unknown"

    # Get categories from the entry
    categories = []
    for cat in entry.findall("atom:category", ns):
        term = cat.get("term", "")
        if term:
            categories.append(term)
    if not categories:
        categories = [default_category]

    link = f"https://arxiv.org/abs/{arxiv_id}"

    return Paper(
        arxiv_id=arxiv_id,
        title=title,
        authors=authors_str,
        abstract=abstract,
        link=link,
        categories=categories,
    )


def _extract_arxiv_id(link: str) -> str | None:
    """Extract arxiv ID from a URL like http://arxiv.org/abs/2402.12345"""
    match = re.search(r"(\d{4}\.\d{4,5})(v\d+)?", link)
    return match.group(1) if match else None
