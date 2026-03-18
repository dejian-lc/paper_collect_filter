"""Application configuration loader."""
from __future__ import annotations

import yaml
from pathlib import Path
from dataclasses import dataclass, field


# ── Supported venues ────────────────────────────────────────────────

CONFERENCE_VENUES = {
    # Computer Vision
    "CVPR":  {"dblp": "conf/cvpr",   "full_name": "IEEE/CVF Conf. on Computer Vision and Pattern Recognition"},
    "ICCV":  {"dblp": "conf/iccv",   "full_name": "IEEE/CVF International Conf. on Computer Vision"},
    "ECCV":  {"dblp": "conf/eccv",   "full_name": "European Conf. on Computer Vision"},
    # Machine Learning
    "NeurIPS": {"dblp": "conf/nips",   "full_name": "Advances in Neural Information Processing Systems",
                "openreview": "NeurIPS.cc"},
    "ICML":    {"dblp": "conf/icml",   "full_name": "International Conf. on Machine Learning",
                "openreview": "ICML.cc"},
    "ICLR":    {"dblp": "conf/iclr",   "full_name": "International Conf. on Learning Representations",
                "openreview": "ICLR.cc"},
    # AI General
    "AAAI":  {"dblp": "conf/aaai",   "full_name": "AAAI Conf. on Artificial Intelligence"},
    "IJCAI": {"dblp": "conf/ijcai",  "full_name": "International Joint Conf. on Artificial Intelligence"},
    # Multimedia & Web
    "MM":    {"dblp": "conf/mm",     "full_name": "ACM International Conf. on Multimedia"},
    "WWW":   {"dblp": "conf/www",    "full_name": "The Web Conference"},
    # NLP
    "ACL":   {"dblp": "conf/acl",    "full_name": "Annual Meeting of the Association for Computational Linguistics"},
    "EMNLP": {"dblp": "conf/emnlp",  "full_name": "Conf. on Empirical Methods in Natural Language Processing"},
}

JOURNAL_VENUES = {
    "TIP":   {"dblp": "journals/tip",   "full_name": "IEEE Trans. on Image Processing"},
    "TPAMI": {"dblp": "journals/pami",  "full_name": "IEEE Trans. on Pattern Analysis and Machine Intelligence"},
    "TIFS":  {"dblp": "journals/tifs",  "full_name": "IEEE Trans. on Information Forensics and Security"},
}

ALL_VENUES = {**CONFERENCE_VENUES, **JOURNAL_VENUES}

ARXIV_CATEGORIES = [
    "cs.CV", "cs.AI", "cs.CL", "cs.LG", "cs.RO", "cs.MM", "cs.GR",
    "cs.SD", "cs.CR", "cs.DC", "cs.SE", "cs.IR", "cs.NE",
    "stat.ML", "eess.IV", "eess.AS",
]


@dataclass
class AppConfig:
    # LLM
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    # Search defaults
    categories: list[str] = field(default_factory=lambda: ["cs.CV", "cs.AI", "cs.CL"])
    venues: list[str] = field(default_factory=list)
    research_interests: list[str] = field(default_factory=list)
    relevance_threshold: int = 6
    batch_size: int = 10
    max_results_per_source: int = 50


def load_config(config_path: str | None = None) -> AppConfig:
    """Load and validate configuration from YAML file."""
    if config_path is None:
        config_path = Path(__file__).parent.parent / "config.yaml"
    path = Path(config_path)

    if not path.exists():
        raise FileNotFoundError(
            f"Config file not found: {config_path}. "
            "Please create config.yaml with your API settings."
        )

    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    required = ["api_key", "base_url", "model"]
    for fld in required:
        if fld not in raw or not raw[fld]:
            raise ValueError(f"Missing required config field: {fld}")

    return AppConfig(
        api_key=raw["api_key"],
        base_url=raw["base_url"],
        model=raw["model"],
        categories=raw.get("categories", ["cs.CV", "cs.AI", "cs.CL"]),
        venues=raw.get("venues", []),
        research_interests=raw.get("research_interests", [
            "image generation and synthesis (diffusion models, GANs, etc.)",
            "AI-generated image detection and deepfake detection",
            "video generation and synthesis",
            "AI-generated video detection",
            "world models and world simulators",
        ]),
        relevance_threshold=raw.get("relevance_threshold", 6),
        batch_size=raw.get("batch_size", 10),
        max_results_per_source=raw.get("max_results_per_source", 50),
    )
