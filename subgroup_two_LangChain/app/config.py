from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(PROJECT_ROOT.parent / "database"))
import campus_dataset


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(slots=True)
class Settings:
    db_path: Path
    enable_llm: bool = False
    model: str = "openai:gpt-4.1-mini"
    max_input_chars: int = 1200
    max_tool_calls: int = 16
    max_recoveries: int = 2
    action_ttl_minutes: int = 20

    @classmethod
    def from_env(cls, db_path: Path | None = None) -> "Settings":
        raw_path = db_path or Path(os.getenv("AGENT_DB_PATH") or os.getenv("CAMPUS_DB") or campus_dataset.DEFAULT_DB)
        if not raw_path.is_absolute():
            raw_path = PROJECT_ROOT / raw_path
        return cls(
            db_path=raw_path,
            enable_llm=_as_bool(os.getenv("AGENT_ENABLE_LLM")),
            model=os.getenv("AGENT_MODEL", "openai:gpt-4.1-mini"),
            max_input_chars=int(os.getenv("AGENT_MAX_INPUT_CHARS", "1200")),
            max_tool_calls=int(os.getenv("AGENT_MAX_TOOL_CALLS", "16")),
            max_recoveries=int(os.getenv("AGENT_MAX_RECOVERIES", "2")),
            action_ttl_minutes=int(os.getenv("AGENT_ACTION_TTL_MINUTES", "20")),
        )

