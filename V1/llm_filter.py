import json
import re

from openai import OpenAI

from models import Paper, FilterResult, FilteredPaper
from prompts import SYSTEM_PROMPT, TRANSLATE_SYSTEM_PROMPT, build_user_prompt, build_translate_prompt
from config_loader import AppConfig


def filter_papers(
    papers: list[Paper],
    config: AppConfig,
    progress_callback=None,
) -> list[FilteredPaper]:
    """
    Send papers to the LLM in batches, get relevance scores,
    return papers that meet the threshold.
    """
    if not papers:
        return []

    client = OpenAI(api_key=config.api_key, base_url=config.base_url)

    batches = _make_batches(papers, config.batch_size)
    total_batches = len(batches)

    all_results: dict[str, FilterResult] = {}

    for i, batch in enumerate(batches):
        if progress_callback:
            progress_callback(
                (i + 1) / total_batches,
                desc=f"正在筛选第 {i + 1}/{total_batches} 批...",
            )

        try:
            batch_results = _call_llm(client, batch, config)
            for result in batch_results:
                all_results[result.arxiv_id] = result
        except Exception as e:
            print(f"Error in batch {i + 1}: {e}")
            for paper in batch:
                all_results[paper.arxiv_id] = FilterResult(
                    arxiv_id=paper.arxiv_id,
                    relevance_score=1,
                    reason=f"LLM 评分失败: {e}",
                )

    # Merge papers with filter results
    filtered = []
    paper_map = {p.arxiv_id: p for p in papers}
    for arxiv_id, result in all_results.items():
        if arxiv_id not in paper_map:
            continue
        paper = paper_map[arxiv_id]
        if result.relevance_score >= config.relevance_threshold:
            filtered.append(FilteredPaper(
                arxiv_id=paper.arxiv_id,
                title=paper.title,
                title_zh=result.title_zh,
                authors=paper.authors,
                abstract=paper.abstract,
                link=paper.link,
                categories=paper.categories,
                relevance_score=result.relevance_score,
                reason=result.reason,
                matched_interests=result.matched_interests,
            ))

    filtered.sort(key=lambda p: p.relevance_score, reverse=True)
    return filtered


def translate_abstracts(
    papers: list[FilteredPaper],
    config: AppConfig,
    progress_callback=None,
) -> list[FilteredPaper]:
    """
    Translate abstracts of filtered papers to Chinese in a separate LLM call.
    Only called for papers that passed the relevance threshold.
    """
    if not papers:
        return papers

    client = OpenAI(api_key=config.api_key, base_url=config.base_url)
    batches = [papers[i:i + 5] for i in range(0, len(papers), 5)]
    total_batches = len(batches)
    translations: dict[str, str] = {}

    for i, batch in enumerate(batches):
        if progress_callback:
            progress_callback(
                (i + 1) / total_batches,
                desc=f"正在翻译摘要 {i + 1}/{total_batches} 批...",
            )

        try:
            batch_translations = _call_translate(client, batch, config)
            translations.update(batch_translations)
        except Exception as e:
            print(f"Translation batch {i + 1} error: {e}")

    # Update papers with translations
    for paper in papers:
        if paper.arxiv_id in translations:
            paper.abstract_zh = translations[paper.arxiv_id]

    return papers


def _call_translate(
    client: OpenAI,
    batch: list[FilteredPaper],
    config: AppConfig,
) -> dict[str, str]:
    """Call LLM to translate abstracts, returns {arxiv_id: abstract_zh}."""
    user_prompt = build_translate_prompt(batch)

    try:
        response = client.chat.completions.create(
            model=config.model,
            messages=[
                {"role": "system", "content": TRANSLATE_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_object"},
            temperature=0.1,
            timeout=90,
        )
    except Exception:
        response = client.chat.completions.create(
            model=config.model,
            messages=[
                {"role": "system", "content": TRANSLATE_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            timeout=90,
        )

    content = response.choices[0].message.content.strip()
    return _parse_translate_response(content, batch)


def _parse_translate_response(content: str, batch: list[FilteredPaper]) -> dict[str, str]:
    """Parse translation response into {arxiv_id: abstract_zh}."""
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        json_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", content, re.DOTALL)
        if json_match:
            data = json.loads(json_match.group(1))
        else:
            raise ValueError(f"Could not parse translation response: {content[:200]}")

    if isinstance(data, dict):
        for key in ["translations", "results"]:
            if key in data and isinstance(data[key], list):
                data = data[key]
                break
        else:
            for v in data.values():
                if isinstance(v, list):
                    data = v
                    break

    if not isinstance(data, list):
        raise ValueError(f"Expected a JSON array for translations, got {type(data)}")

    batch_ids = {p.arxiv_id for p in batch}
    result = {}
    for item in data:
        arxiv_id = str(item.get("arxiv_id", ""))
        abstract_zh = str(item.get("abstract_zh", ""))
        if arxiv_id in batch_ids and abstract_zh:
            result[arxiv_id] = abstract_zh

    return result


def _make_batches(papers: list[Paper], batch_size: int) -> list[list[Paper]]:
    return [papers[i:i + batch_size] for i in range(0, len(papers), batch_size)]


def _call_llm(
    client: OpenAI,
    batch: list[Paper],
    config: AppConfig,
) -> list[FilterResult]:
    """Call the LLM for a single batch and parse the response."""
    user_prompt = build_user_prompt(batch, config.research_interests)

    try:
        response = client.chat.completions.create(
            model=config.model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_object"},
            temperature=0.1,
            timeout=60,
        )
    except Exception:
        # Some endpoints don't support response_format; retry without it
        response = client.chat.completions.create(
            model=config.model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            timeout=60,
        )

    content = response.choices[0].message.content.strip()
    return _parse_llm_response(content, batch, config.research_interests)


def _parse_llm_response(content: str, batch: list[Paper], research_interests: list[str] = None) -> list[FilterResult]:
    """Parse the LLM's JSON response into FilterResult objects."""
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        # Try to extract JSON from markdown code blocks
        json_match = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", content, re.DOTALL)
        if json_match:
            data = json.loads(json_match.group(1))
        else:
            array_match = re.search(r"\[.*\]", content, re.DOTALL)
            if array_match:
                data = json.loads(array_match.group(0))
            else:
                raise ValueError(f"Could not parse LLM response as JSON: {content[:200]}")

    # Handle wrapper object like {"results": [...]}
    if isinstance(data, dict):
        for key in ["results", "papers", "assessments", "evaluations"]:
            if key in data and isinstance(data[key], list):
                data = data[key]
                break
        else:
            for v in data.values():
                if isinstance(v, list):
                    data = v
                    break

    if not isinstance(data, list):
        raise ValueError(f"Expected a JSON array, got {type(data)}")

    results = []
    batch_ids = {p.arxiv_id for p in batch}
    interests_list = research_interests or []

    for item in data:
        try:
            # Convert matched_interests: handle int indices -> string
            raw_interests = item.get("matched_interests", [])
            converted_interests = []
            for mi in raw_interests:
                if isinstance(mi, int):
                    # LLM sometimes returns 1-based index
                    if 1 <= mi <= len(interests_list):
                        converted_interests.append(interests_list[mi - 1])
                    elif 0 <= mi < len(interests_list):
                        converted_interests.append(interests_list[mi])
                elif isinstance(mi, str):
                    converted_interests.append(mi)

            result = FilterResult(
                arxiv_id=str(item.get("arxiv_id", "")),
                relevance_score=int(item.get("relevance_score", 1)),
                reason=str(item.get("reason", "未提供原因")),
                title_zh=str(item.get("title_zh", "")),
                matched_interests=converted_interests,
            )
            if result.arxiv_id in batch_ids:
                results.append(result)
        except (ValueError, TypeError) as e:
            print(f"Skipping malformed result: {item} -- {e}")
            continue

    return results
