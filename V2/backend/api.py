"""FastAPI backend — REST API for the paper filtering system."""
from __future__ import annotations

import csv
import io
import os
import tempfile
from datetime import datetime

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse

from backend.models import (
    SearchRequest,
    SearchResponse,
    TranslateRequest,
    TranslateResponse,
    ExportRequest,
    FilteredPaper,
)
from backend.config import (
    load_config,
    ALL_VENUES,
    CONFERENCE_VENUES,
    JOURNAL_VENUES,
    ARXIV_CATEGORIES,
)
from backend.services.pipeline import run_search_pipeline
from backend.services.llm_service import translate_abstracts

app = FastAPI(
    title="Paper Filter API",
    version="2.0.0",
    description="Arxiv + 会议/期刊论文抓取与 LLM 智能筛选",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health():
    return {"status": "ok"}


@app.get("/api/venues")
async def list_venues():
    """Return all supported venues for the frontend to render."""
    return {
        "conferences": {
            k: v["full_name"] for k, v in CONFERENCE_VENUES.items()
        },
        "journals": {
            k: v["full_name"] for k, v in JOURNAL_VENUES.items()
        },
        "arxiv_categories": ARXIV_CATEGORIES,
    }


@app.get("/api/config")
async def get_config():
    """Return current default config (interests, categories, etc)."""
    try:
        cfg = load_config()
        return {
            "categories": cfg.categories,
            "venues": cfg.venues,
            "research_interests": cfg.research_interests,
            "relevance_threshold": cfg.relevance_threshold,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/search", response_model=SearchResponse)
async def search_papers(request: SearchRequest):
    """Main endpoint: fetch, score, translate papers."""
    try:
        config = load_config()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"配置错误: {e}")

    result = await run_search_pipeline(request, config)
    return result


@app.post("/api/translate", response_model=TranslateResponse)
async def translate_paper_abstracts(request: TranslateRequest):
    """Translate abstracts for specific papers."""
    try:
        config = load_config()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    papers = request.papers
    if not papers:
        return TranslateResponse()

    papers_list = list(papers)
    translate_abstracts(papers_list, config)

    translations = {p.paper_id: p.abstract_zh for p in papers_list if p.abstract_zh}
    return TranslateResponse(translations=translations)


@app.post("/api/export")
async def export_papers(request: ExportRequest):
    """Export papers to CSV or Markdown."""
    if not request.papers:
        raise HTTPException(status_code=400, detail="没有要导出的论文")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    fmt = request.format.lower()

    if fmt == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow([
            "paper_id", "标题(英)", "标题(中)", "作者", "相关度",
            "来源", "会议/期刊", "年份", "分类", "匹配兴趣",
            "相关性分析", "摘要(英)", "摘要(中)", "链接", "PDF",
        ])
        for p in request.papers:
            writer.writerow([
                p.paper_id, p.title, p.title_zh, p.authors,
                p.relevance_score, p.source.value, p.venue, p.year or "",
                "; ".join(p.categories), "; ".join(p.matched_interests),
                p.reason, p.abstract, p.abstract_zh, p.link, p.pdf_link,
            ])
        output.seek(0)
        return StreamingResponse(
            io.BytesIO(output.getvalue().encode("utf-8-sig")),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=papers_{timestamp}.csv"},
        )

    else:  # markdown
        lines = [
            f"# 论文筛选结果\n",
            f"导出时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n",
            f"共 {len(request.papers)} 篇论文\n\n---\n",
        ]
        for i, p in enumerate(request.papers, 1):
            lines.append(f"\n## {i}. {p.title}\n")
            if p.title_zh:
                lines.append(f"**中文标题:** {p.title_zh}\n")
            lines.append(f"- **ID:** {p.paper_id}\n")
            lines.append(f"- **相关度:** {p.relevance_score}/10\n")
            lines.append(f"- **来源:** {p.source.value} | {p.venue}\n")
            lines.append(f"- **作者:** {p.authors}\n")
            if p.categories:
                lines.append(f"- **分类:** {', '.join(p.categories)}\n")
            if p.matched_interests:
                lines.append(f"- **匹配兴趣:** {', '.join(p.matched_interests)}\n")
            lines.append(f"- **链接:** [{p.link}]({p.link})\n")
            if p.pdf_link:
                lines.append(f"- **PDF:** [{p.pdf_link}]({p.pdf_link})\n")
            lines.append(f"\n**相关性分析:** {p.reason}\n")
            if p.abstract:
                lines.append(f"\n**Abstract:**\n{p.abstract}\n")
            if p.abstract_zh:
                lines.append(f"\n**中文摘要:**\n{p.abstract_zh}\n")
            lines.append("\n---\n")

        content = "\n".join(lines)
        return StreamingResponse(
            io.BytesIO(content.encode("utf-8")),
            media_type="text/markdown",
            headers={"Content-Disposition": f"attachment; filename=papers_{timestamp}.md"},
        )
