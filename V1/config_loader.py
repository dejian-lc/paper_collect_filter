import yaml
from pathlib import Path
from dataclasses import dataclass


@dataclass
class AppConfig:
    api_key: str
    base_url: str
    model: str
    categories: list[str]
    research_interests: list[str]
    relevance_threshold: int
    batch_size: int


def load_config(config_path: str = None) -> AppConfig:
    """Load and validate configuration from YAML file."""
    if config_path is None:
        config_path = Path(__file__).parent / "config.yaml"
    path = Path(config_path)

    if not path.exists():
        raise FileNotFoundError(
            f"Config file not found: {config_path}. "
            f"Please create config.yaml with your API settings."
        )

    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    required_fields = ["api_key", "base_url", "model"]
    for field in required_fields:
        if field not in raw or not raw[field]:
            raise ValueError(f"Missing required config field: {field}")

    return AppConfig(
        api_key=raw["api_key"],
        base_url=raw["base_url"],
        model=raw["model"],
        categories=raw.get("categories", ["cs.CV", "cs.AI", "cs.CL"]),
        research_interests=raw.get("research_interests", [
            "image generation and synthesis",
            "AI-generated image detection and deepfake detection",
            "video generation and synthesis",
            "AI-generated video detection",
            "world models and world simulators",
        ]),
        relevance_threshold=raw.get("relevance_threshold", 6),
        batch_size=raw.get("batch_size", 10),
    )
