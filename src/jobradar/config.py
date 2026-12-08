"""Settings from environment variables, with an optional .env file.

No third-party dependency: .env is parsed as simple KEY=VALUE lines.
Real environment variables win over .env values.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


@dataclass(frozen=True)
class Settings:
    db_path: Path
    log_dir: Path
    reed_api_key: str | None
    llm_api_key: str | None = None       # OpenAI-compatible chat API, for the optional rerank
    rerank: bool = False

    @classmethod
    def load(cls, env_file: Path | None = Path(".env")) -> "Settings":
        file_values = load_dotenv(env_file) if env_file else {}

        def get(key: str, default: str | None = None) -> str | None:
            value = os.environ.get(key) or file_values.get(key) or default
            return value or None

        return cls(
            db_path=Path(get("JOBRADAR_DB", "data/jobradar.db")),
            log_dir=Path(get("JOBRADAR_LOG_DIR", "logs")),
            reed_api_key=get("REED_API_KEY"),
            llm_api_key=get("LLM_API_KEY"),
            rerank=get("JOBRADAR_RERANK", "0") == "1",
        )
