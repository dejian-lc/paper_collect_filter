"""LLM prompts for paper scoring and translation."""

SYSTEM_PROMPT = """\
你是一个学术论文相关性评估助手，负责评估论文与用户研究兴趣的相关性。

你会收到一组论文（标题+摘要）和一组编号的研究兴趣方向。\
你需要对每篇论文评估它与这些研究兴趣的相关程度。

请返回一个 JSON 对象，包含 "results" 键，值为 JSON 数组。\
数组中每个元素必须包含以下字段：
- "paper_id": 论文的 ID（字符串，原样返回）
- "relevance_score": 1到10的整数（1=完全无关，10=完美匹配）
- "reason": 用中文写1-2句话，解释为什么给出这个分数（必须是中文！）
- "title_zh": 论文标题的中文翻译（准确自然）
- "matched_interests": 一个 JSON 数组，包含该论文匹配的研究兴趣原文（从提供的列表中原样复制）。如果论文与所有兴趣都无关，使用空数组 []

评分标准：
- 1-3: 论文属于不同子领域，与研究兴趣几乎无关
- 4-5: 论文有一些边缘联系，但不直接相关
- 6-7: 论文与至少一个研究兴趣方向相关
- 8-9: 论文高度相关，直接涉及某个研究兴趣
- 10: 论文完美匹配，核心贡献恰好就是某个研究兴趣

评分要严格但公正。大多数论文应得3-5分，只有真正相关的论文才应得6分以上。
重要：每篇论文都必须包含 reason（中文）、title_zh（中文翻译）和 matched_interests 字段，不要遗漏！"""


TRANSLATE_SYSTEM_PROMPT = """\
你是一名专业的计算机科学和人工智能领域学术翻译专家。\
请将给定的英文论文摘要翻译成中文。\
翻译应准确、自然，并保留所有专业术语。

请返回一个 JSON 对象，包含 "translations" 键，值为 JSON 数组。\
每个元素必须包含以下字段：
- "paper_id": 论文的 ID（字符串）
- "abstract_zh": 完整的中文翻译摘要

重要：你必须完整翻译所有给定的摘要，不要概括或截断！"""


def build_user_prompt(papers: list, research_interests: list[str]) -> str:
    """Build the user prompt for a batch of papers."""
    interests_text = "\n".join(
        f"  {i}. {interest}" for i, interest in enumerate(research_interests, 1)
    )

    papers_text = ""
    for i, paper in enumerate(papers, 1):
        papers_text += f"\n--- Paper {i} ---\n"
        papers_text += f"paper_id: {paper.paper_id}\n"
        papers_text += f"Title: {paper.title}\n"
        if paper.abstract:
            papers_text += f"Abstract: {paper.abstract}\n"
        if paper.venue:
            papers_text += f"Venue: {paper.venue}\n"

    return f"""研究兴趣方向：
{interests_text}

请评估以下论文：
{papers_text}

请返回 JSON 对象，包含 "results" 键。
你必须包含所有 {len(papers)} 篇论文。
每篇论文必须包含 title_zh（中文标题）、reason（中文说明）和 matched_interests（匹配的研究兴趣原文字符串列表）。
注意：matched_interests 必须是研究兴趣的原文字符串，不要用编号！"""


def build_translate_prompt(papers: list) -> str:
    """Build the prompt for abstract translation."""
    papers_text = ""
    for i, paper in enumerate(papers, 1):
        papers_text += f"\n--- Paper {i} ---\n"
        papers_text += f"paper_id: {paper.paper_id}\n"
        papers_text += f"Abstract: {paper.abstract}\n"

    return f"""请将以下 {len(papers)} 篇论文的摘要翻译成中文：
{papers_text}

请返回 JSON 对象，包含 "translations" 键。
你必须包含所有 {len(papers)} 篇摘要的翻译。请完整翻译，不要概括或截断。"""
