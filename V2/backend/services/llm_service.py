"""LLM-based paper scoring and translation service.

Migrated from the original llm_filter.py, adapted to new models.
"""
from __future__ import annotations

import json
import re

from openai import OpenAI

from backend.models import Paper, FilterResult, FilteredPaper
from backend.config import AppConfig
from backend.services.prompts import (
    SYSTEM_PROMPT,
    TRANSLATE_SYSTEM_PROMPT,
    build_user_prompt,
    build_translate_prompt,
)


def generate_query_terms(
    seed_query: str,
    research_interests: list[str],
    config: AppConfig,
    max_terms: int = 5,
) -> list[str]:
    """Use LLM to expand user intent into retrieval-friendly keyword terms."""
    max_terms = max(2, min(int(max_terms or 5), 12))
    seed = (seed_query or "").strip()
    interests = [i.strip() for i in (research_interests or []) if i and i.strip()]

    # If user provided no seed and no interests, keep empty behavior.
    if not seed and not interests:
        return []

    client = OpenAI(api_key=config.api_key, base_url=config.base_url)
    prompt = (
        "You are helping with academic paper retrieval. "
        "Generate concise English search terms for paper databases.\n"
        f"Return 3-{max_terms} terms as JSON object: {{\"terms\": [\"...\"]}}.\n"
        "Rules:\n"
        "1) Terms should be short phrases (1-5 words).\n"
        "2) Prefer technical terms and synonyms, avoid full sentences.\n"
        "3) No numbering, no explanations.\n"
        "4) Keep terms non-redundant.\n\n"
        f"Seed query: {seed or '(empty)'}\n"
        f"Research interests:\n- " + "\n- ".join(interests[:20])
    )

    try:
        response = client.chat.completions.create(
            model=config.model,
            messages=[
                {"role": "system", "content": "You output valid JSON only."},
                {"role": "user", "content": prompt},
            ],
            response_format={"type": "json_object"},
            temperature=0.2,
            timeout=30,
        )
        content = response.choices[0].message.content.strip()
        data = json.loads(content)
        terms = data.get("terms", []) if isinstance(data, dict) else []
    except Exception:
        terms = []

    cleaned: list[str] = []
    seen = set()

    # Always keep the user input as strongest term when provided.
    if seed:
        s = seed.lower()
        seen.add(s)
        cleaned.append(seed)

    for t in terms:
        if not isinstance(t, str):
            continue
        tt = t.strip()
        if not tt:
            continue
        key = tt.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(tt)
        if len(cleaned) >= max_terms:
            break

    return cleaned


def score_papers(
    papers: list[Paper],
    config: AppConfig,
    progress_callback=None,
) -> list[FilteredPaper]:
    """Score papers with LLM, return ALL as FilteredPaper (threshold=1)."""
    if not papers:
        return []

    # Skip papers without abstracts — LLM can't score them well
    scorable = [p for p in papers if p.abstract.strip()]
    no_abstract = [p for p in papers if not p.abstract.strip()]

    client = OpenAI(api_key=config.api_key, base_url=config.base_url)
    batch_size = config.batch_size
    batches = [scorable[i:i + batch_size] for i in range(0, len(scorable), batch_size)]
    total_batches = len(batches)

    all_results: dict[str, FilterResult] = {}

    for i, batch in enumerate(batches):
        if progress_callback:
            pct = (i + 1) / total_batches
            progress_callback(pct, f"正在筛选第 {i + 1}/{total_batches} 批...")

        try:
            results = _call_llm(client, batch, config)
            for r in results:
                all_results[r.paper_id] = r
        except Exception as e:
            print(f"[llm] batch {i + 1} error: {e}")
            for p in batch:
                all_results[p.paper_id] = FilterResult(
                    paper_id=p.paper_id,
                    relevance_score=1,
                    reason=f"LLM 评分失败: {e}",
                )

    # Merge into FilteredPaper
    filtered: list[FilteredPaper] = []
    for p in papers:
        r = all_results.get(p.paper_id)
        filtered.append(FilteredPaper(
            paper_id=p.paper_id,
            title=p.title,
            title_zh=r.title_zh if r else "",
            authors=p.authors,
            abstract=p.abstract,
            link=p.link,
            pdf_link=p.pdf_link,
            categories=p.categories,
            venue=p.venue,
            year=p.year,
            source=p.source,
            relevance_score=r.relevance_score if r else 1,
            reason=r.reason if r else ("无摘要，无法评分" if not p.abstract.strip() else ""),
            matched_interests=r.matched_interests if r else [],
        ))

    filtered.sort(key=lambda p: p.relevance_score, reverse=True)
    return filtered


def translate_abstracts(
    papers: list[FilteredPaper],
    config: AppConfig,
    progress_callback=None,
) -> list[FilteredPaper]:
    """Translate abstracts of papers to Chinese via LLM."""
    to_translate = [p for p in papers if p.abstract.strip() and not p.abstract_zh]
    if not to_translate:
        return papers

    client = OpenAI(api_key=config.api_key, base_url=config.base_url)
    batches = [to_translate[i:i + 5] for i in range(0, len(to_translate), 5)]
    total = len(batches)
    translations: dict[str, str] = {}

    for i, batch in enumerate(batches):
        if progress_callback:
            progress_callback((i + 1) / total, f"正在翻译摘要 {i + 1}/{total} 批...")
        try:
            result = _call_translate(client, batch, config)
            translations.update(result)
        except Exception as e:
            print(f"[llm] translate batch {i + 1}: {e}")

    for p in papers:
        if p.paper_id in translations:
            p.abstract_zh = translations[p.paper_id]

    return papers


# ── Internal helpers ────────────────────────────────────────────────

def _call_llm(client: OpenAI, batch: list[Paper], config: AppConfig) -> list[FilterResult]:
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


def _parse_llm_response(
    content: str, batch: list[Paper], research_interests: list[str] | None = None,
) -> list[FilterResult]:
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        json_match = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", content, re.DOTALL)
        if json_match:
            data = json.loads(json_match.group(1))
        else:
            arr = re.search(r"\[.*\]", content, re.DOTALL)
            if arr:
                data = json.loads(arr.group(0))
            else:
                raise ValueError(f"Cannot parse LLM JSON: {content[:200]}")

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
        raise ValueError(f"Expected JSON array, got {type(data)}")

    batch_ids = {p.paper_id for p in batch}
    interests = research_interests or []
    results: list[FilterResult] = []

    for item in data:
        try:
            raw_mi = item.get("matched_interests", [])
            converted = []
            for mi in raw_mi:
                if isinstance(mi, int):
                    if 1 <= mi <= len(interests):
                        converted.append(interests[mi - 1])
                    elif 0 <= mi < len(interests):
                        converted.append(interests[mi])
                elif isinstance(mi, str):
                    converted.append(mi)

            pid = str(item.get("paper_id", item.get("arxiv_id", "")))
            r = FilterResult(
                paper_id=pid,
                relevance_score=int(item.get("relevance_score", 1)),
                reason=str(item.get("reason", "未提供原因")),
                title_zh=str(item.get("title_zh", "")),
                matched_interests=converted,
            )
            if r.paper_id in batch_ids:
                results.append(r)
        except (ValueError, TypeError) as e:
            print(f"[llm] skip malformed: {item} -- {e}")

    return results


def _call_translate(client: OpenAI, batch: list[FilteredPaper], config: AppConfig) -> dict[str, str]:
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
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", content, re.DOTALL)
        if m:
            data = json.loads(m.group(1))
        else:
            raise ValueError(f"Cannot parse translate JSON: {content[:200]}")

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
        raise ValueError(f"Expected JSON array, got {type(data)}")

    batch_ids = {p.paper_id for p in batch}
    out: dict[str, str] = {}
    for item in data:
        pid = str(item.get("paper_id", item.get("arxiv_id", "")))
        zh = str(item.get("abstract_zh", ""))
        if pid in batch_ids and zh:
            out[pid] = zh
    return out
