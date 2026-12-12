import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    root_dir: Path = ROOT_DIR
    database_url: str = os.getenv("DATABASE_URL", f"sqlite:///{ROOT_DIR / 'backend' / 'data' / 'aegisops.db'}")
    sandbox_db_path: Path = Path(os.getenv("SANDBOX_DB_PATH", str(ROOT_DIR / "sandbox_app" / "data" / "sandbox.db")))
    sandbox_root: Path = ROOT_DIR / "sandbox_app"
    llm_provider: str = os.getenv("LLM_PROVIDER", "auto").lower()

    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_fast_model: str = os.getenv("GEMINI_FAST_MODEL", "gemini-2.5-flash")
    gemini_reasoning_model: str = os.getenv("GEMINI_REASONING_MODEL", "gemini-2.5-pro")

    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    openai_base_url: str = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    openai_fast_model: str = os.getenv("OPENAI_FAST_MODEL", "gpt-4o-mini")
    openai_reasoning_model: str = os.getenv("OPENAI_REASONING_MODEL", "gpt-4o")

    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    anthropic_fast_model: str = os.getenv("ANTHROPIC_FAST_MODEL", "claude-3-5-haiku-latest")
    anthropic_reasoning_model: str = os.getenv("ANTHROPIC_REASONING_MODEL", "claude-3-7-sonnet-latest")

    max_agent_steps: int = int(os.getenv("MAX_AGENT_STEPS", "10"))
    max_run_cost_usd: float = float(os.getenv("MAX_RUN_COST_USD", "0.25"))

    def active_provider(self) -> str:
        if self.llm_provider in {"gemini", "openai", "anthropic", "simulator"}:
            if self.llm_provider == "gemini" and self.gemini_api_key:
                return "gemini"
            if self.llm_provider == "openai" and self.openai_api_key:
                return "openai"
            if self.llm_provider == "anthropic" and self.anthropic_api_key:
                return "anthropic"
            if self.llm_provider == "simulator":
                return "simulator"
        if self.gemini_api_key:
            return "gemini"
        if self.openai_api_key:
            return "openai"
        if self.anthropic_api_key:
            return "anthropic"
        return "simulator"


settings = Settings()
