"""Gradio frontend — calls the FastAPI backend via HTTP.

Can also be run standalone (imports backend directly if API unavailable).
"""
from __future__ import annotations

import csv
import io
import json
import os
import tempfile
from collections import Counter
from datetime import datetime, timedelta

import gradio as gr
import httpx

from backend.models import FilteredPaper, SearchRequest, PaperSource
from backend.config import (
    load_config,
    CONFERENCE_VENUES,
    JOURNAL_VENUES,
    ARXIV_CATEGORIES,
    ALL_VENUES,
)

BACKEND_URL = os.environ.get("BACKEND_URL", "http://127.0.0.1:8000")


# ════════════════════════════════════════════════════════════════════
#  Core pipeline — calls backend API or falls back to direct import
# ════════════════════════════════════════════════════════════════════

def run_pipeline(
    selected_categories: list[str],
    selected_conferences: list[str],
    selected_journals: list[str],
    enable_openreview: bool,
    enable_query_expansion: bool,
    relevance_threshold: int,
    selected_interests: list[str],
    start_date: str,
    end_date: str,
    keyword_query: str,
    venue_year_start: int,
    venue_year_end: int,
    progress=gr.Progress(),
) -> tuple:
    """Fetch + score + translate papers via backend API.

    Returns: (results_html, stats_html, papers_cache, interest_filter, total_fetched)
    """
    venues = list(selected_conferences) + list(selected_journals)

    # Determine sources
    sources = []
    if selected_categories:
        sources.append("arxiv")
    if venues:
        sources.append("dblp")
        # OpenReview is optional and disabled by default for stability.
        or_venues = [v for v in venues if CONFERENCE_VENUES.get(v, {}).get("openreview")]
        if enable_openreview and or_venues:
            sources.append("openreview")

    if not sources:
        err = "<div style='color:red; padding:20px;'>请至少选择一个数据源（arxiv 分类或会议/期刊）。</div>"
        return err, "", [], gr.update(choices=[], value=[]), 0

    # Convert year values (Gradio slider returns float)
    yr_start = int(venue_year_start) if venue_year_start else None
    yr_end = int(venue_year_end) if venue_year_end else None

    request_data = {
        "sources": sources,
        "categories": selected_categories,
        "venues": venues,
        "query": keyword_query.strip(),
        "query_terms": [],
        "use_query_expansion": bool(enable_query_expansion),
        "query_expand_max_terms": 5,
        "start_date": start_date.strip() if start_date else "",
        "end_date": end_date.strip() if end_date else "",
        "venue_year_start": yr_start,
        "venue_year_end": yr_end,
        "research_interests": selected_interests,
        "relevance_threshold": relevance_threshold,
        "max_results_per_source": 50,
    }

    progress(0.02, desc="正在启动搜索流程...")

    # Use direct mode (in-process) for Gradio — enables real-time progress
    # The HTTP API is available at /api/search for external consumers
    return _run_direct(request_data, selected_interests, relevance_threshold, progress)


def _run_direct(request_data: dict, interests: list[str], threshold: int, progress):
    """Fallback: run pipeline directly without the backend API server."""
    import asyncio
    from backend.services.pipeline import run_search_pipeline
    from backend.models import SearchRequest

    req = SearchRequest(**request_data)
    config = load_config()

    loop = asyncio.new_event_loop()
    try:
        result = loop.run_until_complete(
            run_search_pipeline(
                req, config,
                progress_callback=lambda pct, msg: progress(pct, desc=msg),
            )
        )
    finally:
        loop.close()

    all_papers = result.papers
    total_fetched = result.total_fetched

    if not all_papers:
        msg = "<div style='color:orange; padding:20px;'>未找到论文。"
        if result.errors:
            msg += "<br>".join(result.errors)
        msg += "</div>"
        return msg, "", [], gr.update(choices=[], value=[]), 0

    display = [p for p in all_papers if p.relevance_score >= threshold]
    results_html = _render_results(display, total_fetched)
    stats_html = _render_stats(display, total_fetched)
    cache = [p.model_dump() for p in all_papers]
    for item in cache:
        if isinstance(item.get("source"), PaperSource):
            item["source"] = item["source"].value

    progress(1.0, desc="完成！")
    return results_html, stats_html, cache, gr.update(choices=interests, value=[]), total_fetched


# ════════════════════════════════════════════════════════════════════
#  Re-filter from cache (no LLM call)
# ════════════════════════════════════════════════════════════════════

def refilter_papers(threshold: int, selected_interests: list[str], cache: list, total_fetched: int) -> tuple:
    if not cache:
        empty = "<div style='color:#999; text-align:center; padding:40px;'>暂无数据，请先搜索论文。</div>"
        return empty, "", None

    all_papers = [FilteredPaper(**p) for p in cache]
    total = total_fetched or len(cache)
    papers = [p for p in all_papers if p.relevance_score >= threshold]

    if selected_interests:
        matched = []
        for p in papers:
            for mi in p.matched_interests:
                for si in selected_interests:
                    if si.lower() in mi.lower() or mi.lower() in si.lower():
                        matched.append(p)
                        break
                else:
                    continue
                break
        papers = matched

    if not papers:
        return "<div style='color:orange; padding:20px;'>当前筛选条件下无匹配论文。</div>", "", None

    return _render_results(papers, total), _render_stats(papers, total), None


# ════════════════════════════════════════════════════════════════════
#  Export
# ════════════════════════════════════════════════════════════════════

def export_all_papers(threshold, selected_interests, cache, total_fetched, fmt):
    if not cache:
        return None
    papers = _apply_filters(cache, threshold, selected_interests)
    if not papers:
        return None

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    if fmt == "CSV":
        filepath = os.path.join(tempfile.gettempdir(), f"papers_{timestamp}.csv")
        with open(filepath, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                "paper_id", "标题(英)", "标题(中)", "作者", "相关度", "来源",
                "会议/期刊", "年份", "分类", "匹配兴趣", "相关性分析",
                "摘要(英)", "摘要(中)", "链接", "PDF",
            ])
            for p in papers:
                writer.writerow([
                    p.paper_id, p.title, p.title_zh, p.authors, p.relevance_score,
                    p.source.value if isinstance(p.source, PaperSource) else p.source,
                    p.venue, p.year or "", "; ".join(p.categories),
                    "; ".join(p.matched_interests), p.reason,
                    p.abstract, p.abstract_zh, p.link, p.pdf_link,
                ])
        return filepath
    else:
        filepath = os.path.join(tempfile.gettempdir(), f"papers_{timestamp}.md")
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(f"# 论文筛选结果\n\n导出时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"共 {len(papers)} 篇论文（阈值 ≥ {threshold}）\n\n---\n\n")
            for i, p in enumerate(papers, 1):
                f.write(f"## {i}. {p.title}\n\n")
                if p.title_zh:
                    f.write(f"**中文标题:** {p.title_zh}\n\n")
                src = p.source.value if isinstance(p.source, PaperSource) else p.source
                f.write(f"- **ID:** {p.paper_id}\n- **相关度:** {p.relevance_score}/10\n")
                f.write(f"- **来源:** {src} | {p.venue}\n- **作者:** {p.authors}\n")
                if p.matched_interests:
                    f.write(f"- **匹配兴趣:** {', '.join(p.matched_interests)}\n")
                f.write(f"- **链接:** [{p.link}]({p.link})\n")
                if p.pdf_link:
                    f.write(f"- **PDF:** [{p.pdf_link}]({p.pdf_link})\n\n")
                f.write(f"**相关性分析:** {p.reason}\n\n")
                if p.abstract:
                    f.write(f"**Abstract:**\n{p.abstract}\n\n")
                if p.abstract_zh:
                    f.write(f"**中文摘要:**\n{p.abstract_zh}\n\n")
                f.write("---\n\n")
        return filepath


def export_single_paper(paper_id, cache):
    if not cache or not paper_id:
        return None
    for item in cache:
        if item.get("paper_id") == paper_id:
            p = FilteredPaper(**item)
            filepath = os.path.join(
                tempfile.gettempdir(),
                f"paper_{p.paper_id.replace('/', '_').replace(':', '_')}.md",
            )
            src = p.source.value if isinstance(p.source, PaperSource) else p.source
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(f"# {p.title}\n\n")
                if p.title_zh:
                    f.write(f"**中文标题:** {p.title_zh}\n\n")
                f.write(f"- **ID:** {p.paper_id}\n- **相关度:** {p.relevance_score}/10\n")
                f.write(f"- **来源:** {src} | {p.venue}\n- **作者:** {p.authors}\n")
                if p.matched_interests:
                    f.write(f"- **匹配兴趣:** {', '.join(p.matched_interests)}\n")
                f.write(f"- **链接:** [{p.link}]({p.link})\n")
                if p.pdf_link:
                    f.write(f"- **PDF:** [{p.pdf_link}]({p.pdf_link})\n\n")
                f.write(f"**相关性分析:** {p.reason}\n\n")
                if p.abstract:
                    f.write(f"**Abstract:**\n{p.abstract}\n\n")
                if p.abstract_zh:
                    f.write(f"**中文摘要:**\n{p.abstract_zh}\n\n")
            return filepath
    return None


def _apply_filters(cache, threshold, selected_interests):
    papers = [FilteredPaper(**p) for p in cache if p.get("relevance_score", 0) >= threshold]
    if selected_interests:
        matched = []
        for p in papers:
            for mi in p.matched_interests:
                for si in selected_interests:
                    if si.lower() in mi.lower() or mi.lower() in si.lower():
                        matched.append(p)
                        break
                else:
                    continue
                break
        papers = matched
    return papers


# ════════════════════════════════════════════════════════════════════
#  Interest management
# ════════════════════════════════════════════════════════════════════

def add_interest(new_text, all_interests, selected):
    new_text = (new_text or "").strip()
    if not new_text or new_text in all_interests:
        return gr.update(), all_interests, gr.update(), ""
    new_all = all_interests + [new_text]
    new_sel = selected + [new_text]
    return gr.update(choices=new_all, value=new_sel), new_all, gr.update(choices=new_all), ""


def delete_interest(to_del, all_interests, selected):
    if not to_del or to_del not in all_interests:
        return gr.update(), all_interests, gr.update(), gr.update()
    new_all = [i for i in all_interests if i != to_del]
    new_sel = [i for i in selected if i != to_del]
    return gr.update(choices=new_all, value=new_sel), new_all, gr.update(choices=new_all, value=None), gr.update(value="")


def edit_interest(old, new, all_interests, selected):
    old = (old or "").strip()
    new = (new or "").strip()
    if not old or not new or old not in all_interests:
        return gr.update(), all_interests, gr.update(), ""
    new_all = [new if i == old else i for i in all_interests]
    new_sel = [new if i == old else i for i in selected]
    return gr.update(choices=new_all, value=new_sel), new_all, gr.update(choices=new_all, value=new), ""


def on_select_manage(sel):
    return sel or ""


# ════════════════════════════════════════════════════════════════════
#  HTML rendering
# ════════════════════════════════════════════════════════════════════

def _render_results(papers: list[FilteredPaper], total_fetched: int) -> str:
    parts = [
        f"<div style='margin-bottom:12px; color:#555; font-size:0.95em;'>"
        f"共 <b>{total_fetched}</b> 篇论文中，展示 <b>{len(papers)}</b> 篇相关论文。</div>"
    ]
    for paper in papers:
        cat_badges = " ".join(
            f"<span style='background:#e3f2fd; color:#1565c0; padding:2px 8px; "
            f"border-radius:4px; font-size:0.8em; margin-right:4px;'>{c}</span>"
            for c in paper.categories[:5]
        )
        interest_badges = ""
        if paper.matched_interests:
            interest_badges = " ".join(
                f"<span style='background:#e8f5e9; color:#2e7d32; padding:2px 8px; "
                f"border-radius:4px; font-size:0.75em; margin-right:4px;'>🎯 {mi[:30]}</span>"
                for mi in paper.matched_interests
            )

        sc = paper.relevance_score
        score_color = "#2e7d32" if sc >= 8 else "#f57f17" if sc >= 6 else "#c62828"
        source_label = paper.source.value if isinstance(paper.source, PaperSource) else paper.source
        venue_badge = ""
        if paper.venue:
            venue_badge = (
                f"<span style='background:#fff3e0; color:#e65100; padding:2px 8px; "
                f"border-radius:4px; font-size:0.8em; margin-right:4px;'>📍 {paper.venue}</span>"
            )
        source_badge = (
            f"<span style='background:#f3e5f5; color:#7b1fa2; padding:2px 8px; "
            f"border-radius:4px; font-size:0.8em; margin-right:4px;'>🔗 {source_label}</span>"
        )

        title_display = f"""<a href="{paper.link}" target="_blank"
                           style="color:#1565c0; text-decoration:none; font-weight:600;">{paper.title}</a>"""
        if paper.title_zh:
            title_display += f"""<div style="color:#555; font-size:0.9em; margin-top:3px;">📝 {paper.title_zh}</div>"""

        abstract_en = paper.abstract[:600] + "..." if len(paper.abstract) > 600 else paper.abstract
        abstract_section = ""
        if abstract_en:
            abstract_section = f"""<p style="margin:8px 0 4px 0; color:#333; font-size:0.9em; line-height:1.6;">
                <b>Abstract:</b> {abstract_en}</p>"""
        if paper.abstract_zh:
            zh = paper.abstract_zh[:400] + "..." if len(paper.abstract_zh) > 400 else paper.abstract_zh
            abstract_section += f"""<p style="margin:4px 0 8px 0; color:#555; font-size:0.88em; line-height:1.6;
                        background:#fafafa; padding:8px 12px; border-radius:6px; border-left:3px solid #1565c0;">
                <b>中文摘要:</b> {zh}</p>"""

        pdf_btn = ""
        if paper.pdf_link:
            pdf_btn = f"""<a href="{paper.pdf_link}" target="_blank"
                       style="background:#d32f2f; color:white; padding:4px 12px;
                              border-radius:12px; font-size:0.8em; text-decoration:none;
                              white-space:nowrap; font-weight:bold;">📄 PDF</a>"""

        card = f"""
        <div style="border:1px solid #e0e0e0; border-radius:8px; padding:16px;
                    margin-bottom:14px; background:white; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
            <div style="display:flex; justify-content:space-between; align-items:start;">
                <h3 style="margin:0; flex:1; font-size:1.05em; line-height:1.4;">{title_display}</h3>
                <div style="display:flex; flex-direction:column; align-items:flex-end; gap:6px; margin-left:12px;">
                    <span style="background:{score_color}; color:white; padding:4px 12px;
                                 border-radius:12px; font-weight:bold; white-space:nowrap; font-size:0.9em;">
                        {sc}/10</span>
                    {pdf_btn}
                </div>
            </div>
            <div style="color:#777; margin:6px 0; font-size:0.85em;">{paper.authors}</div>
            <div style="margin:6px 0;">{source_badge} {venue_badge} {cat_badges}</div>
            <div style="margin:4px 0;">{interest_badges}</div>
            {abstract_section}
            <div style="background:#f5f5f5; padding:8px 12px; border-radius:6px;
                        margin-top:8px; font-size:0.88em; color:#444;">
                <b>🔍 相关性分析：</b> {paper.reason}
            </div>
            <div style="margin-top:6px; font-size:0.8em; color:#999;">
                ID: {paper.paper_id}
                {f'&nbsp;|&nbsp; <a href="{paper.link}" target="_blank" style="color:#999;">论文主页</a>' if paper.link else ''}
                {f'&nbsp;|&nbsp; <a href="{paper.pdf_link}" target="_blank" style="color:#999;">下载PDF</a>' if paper.pdf_link else ''}
            </div>
        </div>"""
        parts.append(card)
    return "\n".join(parts)


def _render_stats(papers: list[FilteredPaper], total_fetched: int) -> str:
    if not papers:
        return f"<div style='padding:16px;'><h3>📊 统计概览</h3><p>共抓取 <b>{total_fetched}</b> 篇论文，筛选出 <b>0</b> 篇。</p></div>"

    score_counts = Counter()
    for p in papers:
        if p.relevance_score >= 8:
            score_counts["⭐ 高度相关 (8-10)"] += 1
        elif p.relevance_score >= 6:
            score_counts["✅ 相关 (6-7)"] += 1
        else:
            score_counts["➖ 一般 (<6)"] += 1

    source_counts = Counter()
    for p in papers:
        src = p.source.value if isinstance(p.source, PaperSource) else p.source
        source_counts[src] += 1

    venue_counts = Counter(p.venue for p in papers if p.venue)
    interest_counts = Counter()
    for p in papers:
        for mi in p.matched_interests:
            interest_counts[mi] += 1

    avg_score = sum(p.relevance_score for p in papers) / len(papers)

    stats = f"""
    <div style="padding:16px;">
        <h3 style="margin-top:0;">📊 统计概览</h3>
        <div style="display:grid; grid-template-columns:repeat(auto-fit,minmax(140px,1fr)); gap:12px; margin-bottom:16px;">
            <div style="background:#e3f2fd; padding:12px; border-radius:8px; text-align:center;">
                <div style="font-size:1.8em; font-weight:bold; color:#1565c0;">{total_fetched}</div>
                <div style="font-size:0.85em; color:#666;">抓取总数</div>
            </div>
            <div style="background:#e8f5e9; padding:12px; border-radius:8px; text-align:center;">
                <div style="font-size:1.8em; font-weight:bold; color:#2e7d32;">{len(papers)}</div>
                <div style="font-size:0.85em; color:#666;">筛选命中</div>
            </div>
            <div style="background:#fff3e0; padding:12px; border-radius:8px; text-align:center;">
                <div style="font-size:1.8em; font-weight:bold; color:#e65100;">{avg_score:.1f}</div>
                <div style="font-size:0.85em; color:#666;">平均相关度</div>
            </div>
            <div style="background:#f3e5f5; padding:12px; border-radius:8px; text-align:center;">
                <div style="font-size:1.8em; font-weight:bold; color:#7b1fa2;">{len(papers)/max(total_fetched,1)*100:.1f}%</div>
                <div style="font-size:0.85em; color:#666;">命中率</div>
            </div>
        </div>

        <div style="display:flex; gap:24px; flex-wrap:wrap;">
            <div style="flex:1; min-width:200px;">
                <h4 style="margin:0 0 8px 0;">📈 相关度分布</h4>
                <table style="width:100%; font-size:0.9em; border-collapse:collapse;">"""

    for label, count in sorted(score_counts.items(), reverse=True):
        bw = int(count / len(papers) * 100)
        stats += f"""<tr><td style="padding:4px 8px; white-space:nowrap;">{label}</td>
            <td style="padding:4px; width:100%;"><div style="background:#1565c0; height:18px; border-radius:4px; width:{bw}%;
            display:inline-block; min-width:20px; text-align:center;"><span style="color:white; font-size:0.75em; line-height:18px;">{count}</span></div></td></tr>"""

    stats += """</table></div>
            <div style="flex:1; min-width:200px;">
                <h4 style="margin:0 0 8px 0;">🔗 数据来源分布</h4>
                <table style="width:100%; font-size:0.9em; border-collapse:collapse;">"""

    for src, count in source_counts.most_common(5):
        bw = int(count / len(papers) * 100)
        stats += f"""<tr><td style="padding:4px 8px; white-space:nowrap;">{src}</td>
            <td style="padding:4px; width:100%;"><div style="background:#7b1fa2; height:18px; border-radius:4px; width:{max(bw,5)}%;
            display:inline-block; min-width:20px; text-align:center;"><span style="color:white; font-size:0.75em; line-height:18px;">{count}</span></div></td></tr>"""

    stats += """</table></div></div>"""

    # Venue distribution
    if venue_counts:
        stats += """<div style="margin-top:16px;"><h4 style="margin:0 0 8px 0;">📍 会议/期刊分布 (Top 10)</h4>
            <table style="width:100%; font-size:0.9em; border-collapse:collapse;">"""
        max_vc = max(venue_counts.values())
        for v, count in venue_counts.most_common(10):
            bw = int(count / max_vc * 100)
            stats += f"""<tr><td style="padding:4px 8px; white-space:nowrap;">{v}</td>
                <td style="padding:4px; width:100%;"><div style="background:#e65100; height:18px; border-radius:4px; width:{max(bw,5)}%;
                display:inline-block; min-width:20px; text-align:center;"><span style="color:white; font-size:0.75em; line-height:18px;">{count}</span></div></td></tr>"""
        stats += "</table></div>"

    if interest_counts:
        stats += """<div style="margin-top:16px;"><h4 style="margin:0 0 8px 0;">🎯 研究兴趣命中分布</h4>
            <table style="width:100%; font-size:0.9em; border-collapse:collapse;">"""
        max_ic = max(interest_counts.values())
        for interest, count in interest_counts.most_common(10):
            bw = int(count / max_ic * 100)
            short = interest[:40] + "..." if len(interest) > 40 else interest
            stats += f"""<tr><td style="padding:4px 8px; white-space:nowrap;" title="{interest}">{short}</td>
                <td style="padding:4px; width:100%;"><div style="background:#00897b; height:18px; border-radius:4px; width:{max(bw,5)}%;
                display:inline-block; min-width:20px; text-align:center;"><span style="color:white; font-size:0.75em; line-height:18px;">{count}</span></div></td></tr>"""
        stats += "</table></div>"

    stats += "</div>"
    return stats


# ════════════════════════════════════════════════════════════════════
#  Build Gradio UI
# ════════════════════════════════════════════════════════════════════

def build_ui() -> gr.Blocks:
    try:
        default_config = load_config()
        default_interests = list(default_config.research_interests)
        default_categories = default_config.categories
        default_threshold = default_config.relevance_threshold
    except Exception:
        default_interests = [
            "image generation and synthesis (diffusion models, GANs, etc.)",
            "AI-generated image detection and deepfake detection",
            "video generation and synthesis",
            "AI-generated video detection",
            "world models and world simulators",
        ]
        default_categories = ["cs.CV", "cs.AI", "cs.CL"]
        default_threshold = 6

    today = datetime.now()
    default_end = today.strftime("%Y-%m-%d")
    default_start = (today - timedelta(days=3)).strftime("%Y-%m-%d")
    current_year = today.year
    # Default to previous year — current year's conference data is usually not yet on DBLP
    default_venue_year = str(current_year - 1)

    conference_names = list(CONFERENCE_VENUES.keys())
    journal_names = list(JOURNAL_VENUES.keys())
    year_choices = [str(y) for y in range(current_year, current_year - 10, -1)]

    with gr.Blocks(
        title="📄 学术论文智能筛选器",
        theme=gr.themes.Soft(),
    ) as app:
        papers_cache = gr.State([])
        total_fetched_state = gr.State(0)
        interests_state = gr.State(default_interests.copy())

        gr.Markdown(
            "# 📄 学术论文智能筛选器\n"
            "<span style='color:#666;'>多源学术论文检索 · LLM 智能评分 · 中英文对照</span>"
        )

        # ═══════════════════════════════════════════════════════
        #  数据源配置 — 三列并排
        # ═══════════════════════════════════════════════════════
        gr.Markdown(
            "### 📡 选择数据源 "
            "<small style='color:#999; font-weight:normal;'>（勾选即启用，可同时选择多个来源）</small>"
        )

        with gr.Row(equal_height=False):
            # ── Column 1: Arxiv ──
            with gr.Column(scale=1, min_width=260):
                gr.Markdown(
                    "#### 📚 Arxiv 预印本\n"
                    "<small style='color:#888;'>获取最新预印本，按日期范围过滤</small>"
                )
                categories_input = gr.CheckboxGroup(
                    choices=ARXIV_CATEGORIES,
                    value=default_categories,
                    label="Arxiv 分类",
                )
                with gr.Row():
                    start_date_input = gr.Textbox(
                        value=default_start, label="开始日期",
                        placeholder="YYYY-MM-DD", max_lines=1,
                    )
                    end_date_input = gr.Textbox(
                        value=default_end, label="结束日期",
                        placeholder="YYYY-MM-DD", max_lines=1,
                    )

            # ── Column 2: Conferences ──
            with gr.Column(scale=1, min_width=260):
                gr.Markdown(
                    "#### 🏆 会议论文\n"
                    "<small style='color:#888;'>默认从 DBLP 检索；OpenReview 可手动开启</small>"
                )
                conferences_input = gr.CheckboxGroup(
                    choices=conference_names,
                    value=[],
                    label="选择会议",
                )
                enable_openreview_input = gr.Checkbox(
                    value=False,
                    label="启用 OpenReview（可选，默认关闭）",
                    info="仅对 ICLR / NeurIPS / ICML 生效；在部分网络环境可能 403。",
                )
                gr.Markdown(
                    "<small style='color:#aaa;'>"
                    "🔵 CV: CVPR / ICCV / ECCV　"
                    "🟢 ML: NeurIPS / ICML / ICLR<br>"
                    "🟡 AI: AAAI / IJCAI　"
                    "🟣 NLP: ACL / EMNLP　"
                    "🔴 MM/Web: MM / WWW</small>"
                )

            # ── Column 3: Journals ──
            with gr.Column(scale=1, min_width=260):
                gr.Markdown(
                    "#### 📰 期刊论文\n"
                    "<small style='color:#888;'>从 DBLP 检索顶刊论文</small>"
                )
                journals_input = gr.CheckboxGroup(
                    choices=journal_names,
                    value=[],
                    label="选择期刊",
                )
                gr.Markdown(
                    "<small style='color:#aaa;'>"
                    "TIP — IEEE Trans. Image Processing<br>"
                    "TPAMI — IEEE Trans. PAMI<br>"
                    "TIFS — IEEE Trans. Info. Forensics & Security</small>"
                )

        # ═══════════════════════════════════════════════════════
        #  会议/期刊参数 + 搜索
        # ═══════════════════════════════════════════════════════
        with gr.Row():
            venue_year_start_input = gr.Dropdown(
                choices=year_choices, value=default_venue_year,
                label="📅 会议/期刊 起始年份",
                allow_custom_value=True, scale=1,
            )
            venue_year_end_input = gr.Dropdown(
                choices=year_choices, value=default_venue_year,
                label="📅 会议/期刊 结束年份",
                allow_custom_value=True, scale=1,
            )
            keyword_input = gr.Textbox(
                value="",
                label="🔑 关键词（可选，用于会议/期刊检索）",
                placeholder="例如: deepfake detection, diffusion model",
                max_lines=1, scale=2,
            )
            query_expand_input = gr.Checkbox(
                value=True,
                label="🧠 LLM 扩展关键词",
                info="基于研究兴趣自动扩展同义技术词，提升召回。",
                scale=1,
            )
            threshold_slider = gr.Slider(
                minimum=1, maximum=10, step=1, value=default_threshold,
                label="⚙️ 相关度阈值", scale=2,
            )

        # ═══════════════════════════════════════════════════════
        #  研究兴趣 + 搜索按钮
        # ═══════════════════════════════════════════════════════
        with gr.Accordion("🎯 研究兴趣管理（点击展开/收起）", open=False):
            interests_checkbox = gr.CheckboxGroup(
                choices=default_interests, value=default_interests,
                label="勾选用于筛选的研究方向",
            )
            with gr.Row():
                new_interest_input = gr.Textbox(
                    label="新增兴趣", placeholder="输入新的研究方向...",
                    scale=3, max_lines=1,
                )
                add_interest_btn = gr.Button("➕ 添加", scale=1)
            with gr.Row():
                manage_dropdown = gr.Dropdown(
                    choices=default_interests, label="选择要操作的兴趣",
                    scale=2, allow_custom_value=False,
                )
                edit_text_input = gr.Textbox(
                    label="修改为", placeholder="输入修改后的内容...",
                    scale=2, max_lines=1,
                )
            with gr.Row():
                edit_interest_btn = gr.Button("✏️ 修改", scale=1)
                delete_interest_btn = gr.Button("🗑️ 删除", scale=1, variant="stop")

        fetch_button = gr.Button(
            "🔍 搜索并筛选论文", variant="primary", size="lg",
        )

        # ═══════════════════════════════════════════════════════
        #  二次筛选 + 导出
        # ═══════════════════════════════════════════════════════
        with gr.Row():
            interest_filter = gr.CheckboxGroup(
                choices=[], value=[],
                label="🎯 按研究兴趣二次筛选（不勾选 = 展示全部）",
                interactive=True, scale=3,
            )
            refilter_btn = gr.Button("🔄 应用筛选", variant="secondary", scale=1)

        with gr.Accordion("📥 导出结果", open=False):
            with gr.Row():
                export_fmt = gr.Radio(
                    choices=["CSV", "Markdown"], value="CSV",
                    label="导出格式", scale=1,
                )
                export_all_btn = gr.Button("📥 一键导出全部", variant="secondary", scale=1)
                single_export_id = gr.Textbox(
                    label="单篇导出 (paper_id)", placeholder="例如: 2602.12345",
                    max_lines=1, scale=1,
                )
                single_export_btn = gr.Button("📥 导出该论文", scale=1)
            export_file = gr.File(label="下载导出文件", visible=True)

        # ═══════════════════════════════════════════════════════
        #  结果展示
        # ═══════════════════════════════════════════════════════
        with gr.Tabs():
            with gr.Tab("📋 筛选结果"):
                results_output = gr.HTML(
                    value=(
                        "<div style='text-align:center; padding:60px 20px; color:#999;'>"
                        "<div style='font-size:3em; margin-bottom:16px;'>📄</div>"
                        "<p style='font-size:1.1em; margin-bottom:12px;'>配置上方数据源，点击「🔍 搜索并筛选论文」开始</p>"
                        "<div style='font-size:0.9em; text-align:left; display:inline-block; line-height:2;'>"
                        "📚 <b>Arxiv</b>：按日期获取最新预印本<br>"
                        "🏆 <b>会议</b>：默认按年份从 DBLP 检索；OpenReview 可手动开启（关键词可选）<br>"
                        "📰 <b>期刊</b>：按年份从 DBLP 检索顶刊论文（关键词可选）</div></div>"
                    )
                )
            with gr.Tab("📊 统计分析"):
                stats_output = gr.HTML(
                    value="<div style='color:#999; text-align:center; padding:40px;'>运行筛选后查看统计。</div>"
                )

        # ═══════════════════════════════════════════════════════
        #  Event bindings
        # ═══════════════════════════════════════════════════════
        fetch_button.click(
            fn=run_pipeline,
            inputs=[
                categories_input, conferences_input, journals_input,
                enable_openreview_input, query_expand_input,
                threshold_slider, interests_checkbox,
                start_date_input, end_date_input, keyword_input,
                venue_year_start_input, venue_year_end_input,
            ],
            outputs=[results_output, stats_output, papers_cache, interest_filter, total_fetched_state],
        )

        refilter_btn.click(
            fn=refilter_papers,
            inputs=[threshold_slider, interest_filter, papers_cache, total_fetched_state],
            outputs=[results_output, stats_output, export_file],
        )

        export_all_btn.click(
            fn=export_all_papers,
            inputs=[threshold_slider, interest_filter, papers_cache, total_fetched_state, export_fmt],
            outputs=[export_file],
        )
        single_export_btn.click(
            fn=export_single_paper,
            inputs=[single_export_id, papers_cache],
            outputs=[export_file],
        )

        add_interest_btn.click(
            fn=add_interest,
            inputs=[new_interest_input, interests_state, interests_checkbox],
            outputs=[interests_checkbox, interests_state, manage_dropdown, new_interest_input],
        )
        delete_interest_btn.click(
            fn=delete_interest,
            inputs=[manage_dropdown, interests_state, interests_checkbox],
            outputs=[interests_checkbox, interests_state, manage_dropdown, edit_text_input],
        )
        edit_interest_btn.click(
            fn=edit_interest,
            inputs=[manage_dropdown, edit_text_input, interests_state, interests_checkbox],
            outputs=[interests_checkbox, interests_state, manage_dropdown, edit_text_input],
        )
        manage_dropdown.change(
            fn=on_select_manage,
            inputs=[manage_dropdown],
            outputs=[edit_text_input],
        )

    return app
