from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    api_id: int
    api_hash: str
    bot_username: str
    group_id: int
    base_url: str
    api_key: str
    model: str
    reviewer_model: str
    session_path: Path
    database_path: Path
    sandbox_backend: str
    docker_image: str
    sandbox_workdir: Path
    github_token: str = ""
    github_visibility: str = "private"
    task_max_seconds: int = 540
    max_tool_calls: int = 30
    max_review_rejections: int = 3
    max_corrections: int = 2

    @classmethod
    def from_env(cls, env_file: str | Path = ".env") -> "Config":
        load_dotenv(env_file)
        required = ("TELEGRAM_API_ID", "TELEGRAM_API_HASH")
        missing = [key for key in required if not os.getenv(key)]
        if missing:
            raise ValueError(f"Missing required .env settings: {', '.join(missing)}")
        return cls(
            api_id=int(os.environ["TELEGRAM_API_ID"]),
            api_hash=os.environ["TELEGRAM_API_HASH"],
            bot_username=os.getenv("TELEGRAM_BOT_USERNAME", "tdsiitmbot").lstrip("@"),
            group_id=int(os.getenv("TELEGRAM_GROUP_ID", "0") or "0"),
            base_url=os.getenv("OPENAI_BASE_URL", "https://aipipe.org/openrouter/v1"),
            api_key=os.getenv("OPENAI_API_KEY", ""),
            model=os.getenv("OPENAI_MODEL", ""),
            reviewer_model=os.getenv("REVIEWER_MODEL", ""),
            session_path=Path(os.getenv("TELEGRAM_SESSION", "data/telegram")),
            database_path=Path(os.getenv("DATABASE_PATH", "data/tasks.sqlite3")),
            sandbox_backend=os.getenv("SANDBOX_BACKEND", "auto"),
            docker_image=os.getenv("SANDBOX_DOCKER_IMAGE", "tds-agent-sandbox:local"),
            sandbox_workdir=Path(os.getenv("SANDBOX_WORKDIR", "/var/lib/tds-agent-sandbox/work")),
            github_token=os.getenv("GITHUB_TOKEN", ""),
            github_visibility=os.getenv("GITHUB_REPOSITORY_VISIBILITY", "private").lower(),
            task_max_seconds=int(os.getenv("TASK_MAX_SECONDS", "540")),
            max_tool_calls=int(os.getenv("MAX_TOOL_CALLS", "30")),
            max_review_rejections=int(os.getenv("MAX_REVIEW_REJECTIONS", "3")),
            max_corrections=int(os.getenv("MAX_CORRECTIONS", "2")),
        )

    def require_runtime(self) -> None:
        if self.github_visibility not in {"private", "public"}:
            raise ValueError("GITHUB_REPOSITORY_VISIBILITY must be private or public")
        missing = []
        if not self.group_id:
            missing.append("TELEGRAM_GROUP_ID")
        if not self.api_key:
            missing.append("OPENAI_API_KEY")
        if not self.model:
            missing.append("OPENAI_MODEL")
        if not self.reviewer_model:
            missing.append("REVIEWER_MODEL")
        if missing:
            raise ValueError(f"Missing required .env settings: {', '.join(missing)}")
