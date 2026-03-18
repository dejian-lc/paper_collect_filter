import gradio as gr
import csv
import io
import json
import tempfile
import os
from collections import Counter
from datetime import datetime, timedelta

from config_loader import load_config
from arxiv_fetcher import fetch_papers
from llm_filter import filter_papers, translate_abstracts
from models import FilteredPaper


ARXIV_CATEGORIES = [
    "cs.CV",   # 计算机视觉
    "cs.AI",   # 人工智能
    "cs.CL",   # 计算语言学/NLP
    "cs.LG",   # 机器学习
    "cs.RO",   # 机器人学
    "cs.MM",   # 多媒体
    "cs.GR",   # 图形学
    "cs.SD",   # 声音处理
    "cs.CR",   # 密码学与安全
    "cs.DC",   # 分布式计算
    "cs.SE",   # 软件工程
    "cs.IR",   # 信息检索
    "cs.NE",   # 神经与进化计算
    "stat.ML", # 统计机器学习
    "eess.IV", # 图像与视频处理
    "eess.AS", # 音频与语音处理
]


def run_pipeline(
    selected_categories: list[str],
    relevance_threshold: int,
    selected_interests: list[str],
    start_date: str,
    end_date: str,
    progress=gr.Progress(),
) -> tuple:
    """Main pipeline: fetch -> filter -> translate -> render.
    
    Stores ALL scored papers in cache (threshold=1 internally).
    Threshold filtering is done client-side from the cache.
    Returns: (results_html, stats_html, all_papers_cache, interest_filter_update, total_fetched)
    """
    try:
        config = load_config()
    except (FileNotFoundError, ValueError) as e:
        err = f"<div style='color:red; padding:20px;'>配置错误: {e}</div>"
        return err, "", [], gr.update(choices=[], value=[]), 0

    if selected_categories:
        config.categories = selected_categories
    # Use threshold=1 internally so we cache ALL scored papers
    config.relevance_threshold = 1

    interests = selected_interests if selected_interests else config.research_interests
    config.research_interests = interests

    # Validate dates
    sd = start_date.strip() if start_date else None
    ed = end_date.strip() if end_date else None
    if sd and ed:
        try:
            datetime.strptime(sd, "%Y-%m-%d")
            datetime.strptime(ed, "%Y-%m-%d")
        except ValueError:
            err = "<div style='color:red; padding:20px;'>日期格式错误，请使用 YYYY-MM-DD 格式。</div>"
            return err, "", [], gr.update(choices=[], value=[]), 0
    else:
        sd, ed = None, None

    # Step 1: Fetch papers (0-5%)
    progress(0, desc="正在从 arxiv 抓取论文...")
    papers = fetch_papers(config.categories, start_date=sd, end_date=ed)
    if not papers:
        msg = (
            "<div style='color:orange; padding:20px;'>"
            "未找到论文。arxiv 仅在美东时间工作日更新，请尝试扩大日期范围或更换分类。</div>"
        )
        return msg, "", [], gr.update(choices=[], value=[]), 0

    total_fetched = len(papers)
    progress(0.05, desc=f"共抓取到 {total_fetched} 篇论文，准备 LLM 筛选...")

    # Step 2: LLM scoring (5-65%) — score ALL papers (threshold=1)
    progress(0.05, desc=f"正在用 LLM 筛选 {total_fetched} 篇论文...")
    all_scored = filter_papers(
        papers, config,
        progress_callback=lambda frac, desc: progress(0.05 + frac * 0.60, desc=desc),
    )

    if not all_scored:
        msg = (
            f"<div style='color:orange; padding:20px;'>"
            f"共抓取 {total_fetched} 篇论文，LLM 评分失败。</div>"
        )
        stats_html = _render_stats([], total_fetched=total_fetched)
        return msg, stats_html, [], gr.update(choices=[], value=[]), total_fetched

    # Step 3: Translate abstracts for papers above user threshold (65-95%)
    papers_to_translate = [p for p in all_scored if p.relevance_score >= relevance_threshold]
    if papers_to_translate:
        progress(0.65, desc=f"正在翻译 {len(papers_to_translate)} 篇论文的摘要...")
        papers_to_translate = translate_abstracts(
            papers_to_translate, config,
            progress_callback=lambda frac, desc: progress(0.65 + frac * 0.30, desc=desc),
        )
        # Merge translations back into all_scored
        translated_map = {p.arxiv_id: p for p in papers_to_translate}
        for i, p in enumerate(all_scored):
            if p.arxiv_id in translated_map:
                all_scored[i] = translated_map[p.arxiv_id]

    # Step 4: Render results (95-100%)
    progress(0.95, desc="正在渲染结果...")
    display_papers = [p for p in all_scored if p.relevance_score >= relevance_threshold]
    results_html = _render_results(display_papers, total_fetched=total_fetched)
    stats_html = _render_stats(display_papers, total_fetched=total_fetched)

    # Cache ALL scored papers for client-side re-filtering
    all_papers_cache = [p.model_dump() for p in all_scored]

    # Prepare interest filter choices
    interest_choices = interests

    progress(1.0, desc="完成！")
    return results_html, stats_html, all_papers_cache, gr.update(choices=interest_choices, value=[]), total_fetched


def refilter_papers(threshold: int, selected_interests: list[str], papers_cache: list, total_fetched: int) -> tuple:
    """Re-filter cached papers by threshold and interests without re-calling LLM."""
    if not papers_cache:
        empty = "<div style='color:#999; text-align:center; padding:40px;'>暂无数据，请先抓取论文。</div>"
        return empty, "", None

    all_papers = [FilteredPaper(**p) for p in papers_cache]
    total = total_fetched if total_fetched else len(papers_cache)

    # Filter by threshold
    papers = [p for p in all_papers if p.relevance_score >= threshold]

    # Filter by interests (if any selected; empty means show all)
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
        msg = "<div style='color:orange; padding:20px;'>当前筛选条件下暂无匹配论文，请尝试降低阈值或减少兴趣筛选。</div>"
        stats_html = _render_stats([], total_fetched=total)
        return msg, stats_html, None

    results_html = _render_results(papers, total_fetched=total)
    stats_html = _render_stats(papers, total_fetched=total)
    return results_html, stats_html, None


def export_all_papers(threshold: int, selected_interests: list[str], papers_cache: list, total_fetched: int, fmt: str) -> str | None:
    """Export displayed papers (respecting current filters) to CSV or Markdown file."""
    if not papers_cache:
        return None

    all_papers = [FilteredPaper(**p) for p in papers_cache]
    papers = [p for p in all_papers if p.relevance_score >= threshold]

    # Apply interest filter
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
        return None

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    if fmt == "CSV":
        filepath = os.path.join(tempfile.gettempdir(), f"arxiv_papers_{timestamp}.csv")
        with open(filepath, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                "arxiv_id", "标题(英)", "标题(中)", "作者", "相关度",
                "分类", "匹配兴趣", "相关性分析", "摘要(英)", "摘要(中)", "链接", "PDF"
            ])
            for p in papers:
                pdf = p.link.replace("/abs/", "/pdf/") + ".pdf"
                writer.writerow([
                    p.arxiv_id, p.title, p.title_zh, p.authors,
                    p.relevance_score, "; ".join(p.categories),
                    "; ".join(p.matched_interests), p.reason,
                    p.abstract, p.abstract_zh, p.link, pdf,
                ])
        return filepath
    else:  # Markdown
        filepath = os.path.join(tempfile.gettempdir(), f"arxiv_papers_{timestamp}.md")
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(f"# Arxiv 论文筛选结果\n\n")
            f.write(f"导出时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
            f.write(f"共 {len(papers)} 篇论文（阈值 ≥ {threshold}）\n\n---\n\n")
            for i, p in enumerate(papers, 1):
                pdf = p.link.replace("/abs/", "/pdf/") + ".pdf"
                f.write(f"## {i}. {p.title}\n\n")
                if p.title_zh:
                    f.write(f"**中文标题:** {p.title_zh}\n\n")
                f.write(f"- **arXiv ID:** {p.arxiv_id}\n")
                f.write(f"- **相关度:** {p.relevance_score}/10\n")
                f.write(f"- **作者:** {p.authors}\n")
                f.write(f"- **分类:** {', '.join(p.categories)}\n")
                if p.matched_interests:
                    f.write(f"- **匹配兴趣:** {', '.join(p.matched_interests)}\n")
                f.write(f"- **链接:** [{p.link}]({p.link})\n")
                f.write(f"- **PDF:** [{pdf}]({pdf})\n\n")
                f.write(f"**相关性分析:** {p.reason}\n\n")
                f.write(f"**Abstract:**\n{p.abstract}\n\n")
                if p.abstract_zh:
                    f.write(f"**中文摘要:**\n{p.abstract_zh}\n\n")
                f.write("---\n\n")
        return filepath


def export_single_paper(arxiv_id: str, papers_cache: list) -> str | None:
    """Export a single paper to Markdown file."""
    if not papers_cache or not arxiv_id:
        return None
    for pd_item in papers_cache:
        if pd_item.get("arxiv_id") == arxiv_id:
            p = FilteredPaper(**pd_item)
            pdf = p.link.replace("/abs/", "/pdf/") + ".pdf"
            filepath = os.path.join(tempfile.gettempdir(), f"paper_{p.arxiv_id.replace('/', '_')}.md")
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(f"# {p.title}\n\n")
                if p.title_zh:
                    f.write(f"**中文标题:** {p.title_zh}\n\n")
                f.write(f"- **arXiv ID:** {p.arxiv_id}\n")
                f.write(f"- **相关度:** {p.relevance_score}/10\n")
                f.write(f"- **作者:** {p.authors}\n")
                f.write(f"- **分类:** {', '.join(p.categories)}\n")
                if p.matched_interests:
                    f.write(f"- **匹配兴趣:** {', '.join(p.matched_interests)}\n")
                f.write(f"- **链接:** [{p.link}]({p.link})\n")
                f.write(f"- **PDF:** [{pdf}]({pdf})\n\n")
                f.write(f"**相关性分析:** {p.reason}\n\n")
                f.write(f"**Abstract:**\n{p.abstract}\n\n")
                if p.abstract_zh:
                    f.write(f"**中文摘要:**\n{p.abstract_zh}\n\n")
            return filepath
    return None


def add_interest(new_text, all_interests, selected_interests):
    """Add a new research interest."""
    new_text = (new_text or "").strip()
    if not new_text or new_text in all_interests:
        return gr.update(), all_interests, gr.update(), ""
    new_all = all_interests + [new_text]
    new_selected = selected_interests + [new_text]
    return (
        gr.update(choices=new_all, value=new_selected),
        new_all,
        gr.update(choices=new_all),
        "",
    )


def delete_interest(to_delete, all_interests, selected_interests):
    """Delete a research interest."""
    if not to_delete or to_delete not in all_interests:
        return gr.update(), all_interests, gr.update(), gr.update()
    new_all = [i for i in all_interests if i != to_delete]
    new_selected = [i for i in selected_interests if i != to_delete]
    return (
        gr.update(choices=new_all, value=new_selected),
        new_all,
        gr.update(choices=new_all, value=None),
        gr.update(value=""),
    )


def edit_interest(old_text, new_text, all_interests, selected_interests):
    """Edit an existing research interest."""
    old_text = (old_text or "").strip()
    new_text = (new_text or "").strip()
    if not old_text or not new_text or old_text not in all_interests:
        return gr.update(), all_interests, gr.update(), ""
    new_all = [new_text if i == old_text else i for i in all_interests]
    new_selected = [new_text if i == old_text else i for i in selected_interests]
    return (
        gr.update(choices=new_all, value=new_selected),
        new_all,
        gr.update(choices=new_all, value=new_text),
        "",
    )


def on_select_manage_interest(selected):
    """Pre-fill edit textbox when selecting an interest from dropdown."""
    return selected or ""


def _render_stats(papers: list[FilteredPaper], total_fetched: int) -> str:
    """Render statistics as HTML."""
    if not papers:
        return (
            f"<div style='padding:16px;'>"
            f"<h3 style='margin-top:0;'>📊 统计概览</h3>"
            f"<p>共抓取 <b>{total_fetched}</b> 篇论文，筛选出 <b>0</b> 篇相关论文。</p>"
            f"</div>"
        )

    # Score distribution
    score_counts = Counter()
    for p in papers:
        if p.relevance_score >= 8:
            score_counts["⭐ 高度相关 (8-10)"] += 1
        elif p.relevance_score >= 6:
            score_counts["✅ 相关 (6-7)"] += 1
        else:
            score_counts["➖ 一般 (<6)"] += 1

    # Category distribution
    cat_counts = Counter()
    for p in papers:
        for cat in p.categories:
            cat_counts[cat] += 1

    # Interest distribution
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
                <div style="font-size:1.8em; font-weight:bold; color:#7b1fa2;">{len(papers)/total_fetched*100:.1f}%</div>
                <div style="font-size:0.85em; color:#666;">命中率</div>
            </div>
        </div>

        <div style="display:flex; gap:24px; flex-wrap:wrap;">
            <div style="flex:1; min-width:200px;">
                <h4 style="margin:0 0 8px 0;">📈 相关度分布</h4>
                <table style="width:100%; font-size:0.9em; border-collapse:collapse;">
    """
    for label, count in sorted(score_counts.items(), reverse=True):
        bar_width = int(count / len(papers) * 100)
        stats += f"""
                    <tr>
                        <td style="padding:4px 8px; white-space:nowrap;">{label}</td>
                        <td style="padding:4px; width:100%;">
                            <div style="background:#1565c0; height:18px; border-radius:4px; width:{bar_width}%;
                                        display:inline-block; min-width:20px; text-align:center;">
                                <span style="color:white; font-size:0.75em; line-height:18px;">{count}</span>
                            </div>
                        </td>
                    </tr>"""
    stats += """
                </table>
            </div>
            <div style="flex:1; min-width:200px;">
                <h4 style="margin:0 0 8px 0;">🏷️ 分类分布 (Top 8)</h4>
                <table style="width:100%; font-size:0.9em; border-collapse:collapse;">
    """
    for cat, count in cat_counts.most_common(8):
        bar_width = int(count / len(papers) * 100)
        stats += f"""
                    <tr>
                        <td style="padding:4px 8px; white-space:nowrap; font-family:monospace;">{cat}</td>
                        <td style="padding:4px; width:100%;">
                            <div style="background:#7b1fa2; height:18px; border-radius:4px; width:{max(bar_width, 5)}%;
                                        display:inline-block; min-width:20px; text-align:center;">
                                <span style="color:white; font-size:0.75em; line-height:18px;">{count}</span>
                            </div>
                        </td>
                    </tr>"""
    stats += """
                </table>
            </div>
        </div>
    """

    # Interest distribution
    if interest_counts:
        stats += """
        <div style="margin-top:16px;">
            <h4 style="margin:0 0 8px 0;">🎯 研究兴趣命中分布</h4>
            <table style="width:100%; font-size:0.9em; border-collapse:collapse;">
        """
        max_interest_count = max(interest_counts.values()) if interest_counts else 1
        for interest, count in interest_counts.most_common(10):
            bar_width = int(count / max_interest_count * 100)
            short_interest = interest[:40] + "..." if len(interest) > 40 else interest
            stats += f"""
                    <tr>
                        <td style="padding:4px 8px; white-space:nowrap; max-width:250px; overflow:hidden; text-overflow:ellipsis;"
                            title="{interest}">{short_interest}</td>
                        <td style="padding:4px; width:100%;">
                            <div style="background:#00897b; height:18px; border-radius:4px; width:{max(bar_width, 5)}%;
                                        display:inline-block; min-width:20px; text-align:center;">
                                <span style="color:white; font-size:0.75em; line-height:18px;">{count}</span>
                            </div>
                        </td>
                    </tr>"""
        stats += """
            </table>
        </div>
        """

    stats += "</div>"
    return stats


def _render_results(papers: list[FilteredPaper], total_fetched: int) -> str:
    """Render filtered papers as HTML cards with bilingual titles, abstracts, and PDF links."""
    html_parts = [
        f"<div style='margin-bottom:12px; color:#555; font-size:0.95em;'>"
        f"共 <b>{total_fetched}</b> 篇论文中，"
        f"展示 <b>{len(papers)}</b> 篇相关论文。</div>"
    ]

    for idx, paper in enumerate(papers):
        categories_badges = " ".join(
            f"<span style='background:#e3f2fd; color:#1565c0; padding:2px 8px; "
            f"border-radius:4px; font-size:0.8em; margin-right:4px;'>{cat}</span>"
            for cat in paper.categories
        )

        # Matched interest badges
        interest_badges = ""
        if paper.matched_interests:
            interest_badges = " ".join(
                f"<span style='background:#e8f5e9; color:#2e7d32; padding:2px 8px; "
                f"border-radius:4px; font-size:0.75em; margin-right:4px;'>🎯 {mi[:30]}</span>"
                for mi in paper.matched_interests
            )

        if paper.relevance_score >= 8:
            score_color = "#2e7d32"
        elif paper.relevance_score >= 6:
            score_color = "#f57f17"
        else:
            score_color = "#c62828"

        # PDF link
        pdf_link = paper.link.replace("/abs/", "/pdf/") + ".pdf"

        # Bilingual title
        title_display = f"""<a href="{paper.link}" target="_blank"
                           style="color:#1565c0; text-decoration:none; font-weight:600;">
                        {paper.title}
                    </a>"""
        if paper.title_zh:
            title_display += f"""<div style="color:#555; font-size:0.9em; margin-top:3px;">
                        📝 {paper.title_zh}
                    </div>"""

        # Bilingual abstract
        abstract_en = paper.abstract
        if len(abstract_en) > 600:
            abstract_en = abstract_en[:600] + "..."

        abstract_section = f"""<p style="margin:8px 0 4px 0; color:#333; font-size:0.9em; line-height:1.6;">
                <b>Abstract:</b> {abstract_en}
            </p>"""
        if paper.abstract_zh:
            abstract_zh_display = paper.abstract_zh
            if len(abstract_zh_display) > 400:
                abstract_zh_display = abstract_zh_display[:400] + "..."
            abstract_section += f"""<p style="margin:4px 0 8px 0; color:#555; font-size:0.88em; line-height:1.6;
                        background:#fafafa; padding:8px 12px; border-radius:6px; border-left:3px solid #1565c0;">
                <b>中文摘要:</b> {abstract_zh_display}
            </p>"""

        card = f"""
        <div style="border:1px solid #e0e0e0; border-radius:8px; padding:16px;
                    margin-bottom:14px; background:white; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
            <div style="display:flex; justify-content:space-between; align-items:start;">
                <h3 style="margin:0; flex:1; font-size:1.05em; line-height:1.4;">
                    {title_display}
                </h3>
                <div style="display:flex; flex-direction:column; align-items:flex-end; gap:6px; margin-left:12px;">
                    <span style="background:{score_color}; color:white; padding:4px 12px;
                                 border-radius:12px; font-weight:bold;
                                 white-space:nowrap; font-size:0.9em;">
                        {paper.relevance_score}/10
                    </span>
                    <a href="{pdf_link}" target="_blank"
                       style="background:#d32f2f; color:white; padding:4px 12px;
                              border-radius:12px; font-size:0.8em; text-decoration:none;
                              white-space:nowrap; font-weight:bold;">
                        📄 PDF
                    </a>
                </div>
            </div>
            <div style="color:#777; margin:6px 0; font-size:0.85em;">
                {paper.authors}
            </div>
            <div style="margin:6px 0;">
                {categories_badges}
            </div>
            <div style="margin:4px 0;">
                {interest_badges}
            </div>
            {abstract_section}
            <div style="background:#f5f5f5; padding:8px 12px; border-radius:6px;
                        margin-top:8px; font-size:0.88em; color:#444;">
                <b>🔍 相关性分析：</b> {paper.reason}
            </div>
            <div style="margin-top:6px; font-size:0.8em; color:#999; display:flex; align-items:center; justify-content:space-between;">
                <span>
                    arXiv: {paper.arxiv_id}
                    &nbsp;|&nbsp;
                    <a href="{paper.link}" target="_blank" style="color:#999;">论文主页</a>
                    &nbsp;|&nbsp;
                    <a href="{pdf_link}" target="_blank" style="color:#999;">下载PDF</a>
                </span>
            </div>
        </div>
        """
        html_parts.append(card)

    return "\n".join(html_parts)


def build_ui() -> gr.Blocks:
    """Build the Gradio Blocks UI."""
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

    with gr.Blocks(
        title="Arxiv 论文筛选器",
        theme=gr.themes.Soft(),
    ) as app:
        # State: cache ALL scored papers from LLM
        papers_cache = gr.State([])
        # State: total papers fetched from arxiv
        total_fetched_state = gr.State(0)
        interests_state = gr.State(default_interests.copy())

        gr.Markdown(
            "# 📄 Arxiv 论文筛选器\n"
            "自动抓取 arxiv 论文，基于 LLM 智能筛选，提供中英文对照、摘要翻译和相关性分析。"
        )

        with gr.Row():
            with gr.Column(scale=1):
                categories_input = gr.CheckboxGroup(
                    choices=ARXIV_CATEGORIES,
                    value=default_categories,
                    label="Arxiv 分类方向",
                )
                with gr.Row():
                    start_date_input = gr.Textbox(
                        value=default_start,
                        label="开始日期",
                        placeholder="YYYY-MM-DD",
                        max_lines=1,
                    )
                    end_date_input = gr.Textbox(
                        value=default_end,
                        label="结束日期",
                        placeholder="YYYY-MM-DD",
                        max_lines=1,
                    )
                threshold_slider = gr.Slider(
                    minimum=1, maximum=10, step=1,
                    value=default_threshold,
                    label="相关性阈值（低于此分数的论文不展示）",
                )
                gr.Markdown("### 🎯 研究兴趣管理")
                interests_checkbox = gr.CheckboxGroup(
                    choices=default_interests,
                    value=default_interests,
                    label="勾选要用于筛选的研究方向",
                )
                with gr.Row():
                    new_interest_input = gr.Textbox(
                        label="新增兴趣",
                        placeholder="输入新的研究方向...",
                        scale=4,
                        max_lines=1,
                    )
                    add_interest_btn = gr.Button("➕ 添加", scale=1)
                with gr.Row():
                    manage_dropdown = gr.Dropdown(
                        choices=default_interests,
                        label="选择要操作的兴趣",
                        scale=2,
                        allow_custom_value=False,
                    )
                    edit_text_input = gr.Textbox(
                        label="修改为",
                        placeholder="输入修改后的内容...",
                        scale=2,
                        max_lines=1,
                    )
                with gr.Row():
                    edit_interest_btn = gr.Button("✏️ 修改", scale=1)
                    delete_interest_btn = gr.Button("🗑️ 删除", scale=1, variant="stop")
                fetch_button = gr.Button(
                    "🔍 抓取并筛选论文",
                    variant="primary",
                    size="lg",
                )

        with gr.Row():
            with gr.Column(scale=3):
                # Interest filter — CheckboxGroup for multi-select
                interest_filter = gr.CheckboxGroup(
                    choices=[],
                    value=[],
                    label="🎯 按研究兴趣筛选展示（不勾选=展示全部，勾选=仅展示匹配项）",
                    interactive=True,
                )
            with gr.Column(scale=1):
                refilter_btn = gr.Button("🔄 应用筛选", variant="secondary")
                gr.Markdown("<small>修改阈值或兴趣筛选后，点击此按钮从缓存中重新过滤，无需重新调用 LLM。</small>")

        with gr.Row():
            with gr.Column(scale=1):
                export_fmt = gr.Radio(
                    choices=["CSV", "Markdown"],
                    value="CSV",
                    label="导出格式",
                )
            with gr.Column(scale=1):
                export_all_btn = gr.Button("📥 一键导出全部论文", variant="secondary")
            with gr.Column(scale=1):
                single_export_id = gr.Textbox(
                    label="单篇导出 (输入 arxiv_id)",
                    placeholder="例如: 2602.12345",
                    max_lines=1,
                )
            with gr.Column(scale=1):
                single_export_btn = gr.Button("📥 导出该论文")
        export_file_output = gr.File(label="下载导出文件", visible=True)

        with gr.Tabs():
            with gr.Tab("📋 筛选结果"):
                results_output = gr.HTML(
                    value="<div style='color:#999; text-align:center; padding:40px;'>"
                          "点击「抓取并筛选论文」按钮开始。</div>"
                )
            with gr.Tab("📊 统计分析"):
                stats_output = gr.HTML(
                    value="<div style='color:#999; text-align:center; padding:40px;'>"
                          "运行筛选后查看统计。</div>"
                )

        # Main fetch button
        fetch_button.click(
            fn=run_pipeline,
            inputs=[categories_input, threshold_slider, interests_checkbox, start_date_input, end_date_input],
            outputs=[results_output, stats_output, papers_cache, interest_filter, total_fetched_state],
        )

        # Re-filter from cache (threshold / interests changed)
        refilter_btn.click(
            fn=refilter_papers,
            inputs=[threshold_slider, interest_filter, papers_cache, total_fetched_state],
            outputs=[results_output, stats_output, export_file_output],
        )

        # Export buttons
        export_all_btn.click(
            fn=export_all_papers,
            inputs=[threshold_slider, interest_filter, papers_cache, total_fetched_state, export_fmt],
            outputs=[export_file_output],
        )
        single_export_btn.click(
            fn=export_single_paper,
            inputs=[single_export_id, papers_cache],
            outputs=[export_file_output],
        )

        # Interest management events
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
            fn=on_select_manage_interest,
            inputs=[manage_dropdown],
            outputs=[edit_text_input],
        )

    return app


if __name__ == "__main__":
    app = build_ui()
    app.launch(server_name="0.0.0.0", server_port=7860)
