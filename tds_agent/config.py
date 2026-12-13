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
    watch_url: str = "https://exam.sanand.workers.dev/tds-2026-09-ga6"
    watch_interval_seconds: int = 30
    watch_reload_seconds: int = 300
    watch_profile_dir: Path = Path("data/browser-profile")
    watch_auth_state: Path = Path("data/browser-auth.json")
    watch_database_path: Path = Path("data/watcher.sqlite3")
    watch_no_chart_text: str = "No chart currently available."
    watch_chart_selector: str = "canvas, svg, img, [role='img']"
    watch_sandbox_workdir: Path = Path("/var/lib/tds-agent-sandbox/watch")
    watch_github_visibility: str = "public"
    watch_task_max_seconds: int = 360
    watch_vision_model: str = ""

    @classmethod
    def from_env(cls, env_file: str | Path = ".env", *, require_telegram: bool = True) -> "Config":
        load_dotenv(env_file)
        required = ("TELEGRAM_API_ID", "TELEGRAM_API_HASH") if require_telegram else ()
        missing = [key for key in required if not os.getenv(key)]
        if missing:
            raise ValueError(f"Missing required .env settings: {', '.join(missing)}")
        return cls(
            api_id=int(os.getenv("TELEGRAM_API_ID", "0") or "0"),
            api_hash=os.getenv("TELEGRAM_API_HASH", ""),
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
            watch_url=os.getenv("WATCH_URL", "https://exam.sanand.workers.dev/tds-2026-09-ga6"),
            watch_interval_seconds=int(os.getenv("WATCH_INTERVAL_SECONDS", "30")),
            watch_reload_seconds=int(os.getenv("WATCH_RELOAD_SECONDS", "300")),
            watch_profile_dir=Path(os.getenv("WATCH_PROFILE_DIR", "data/browser-profile")),
            watch_auth_state=Path(os.getenv("WATCH_AUTH_STATE", "data/browser-auth.json")),
            watch_database_path=Path(os.getenv("WATCH_DATABASE_PATH", "data/watcher.sqlite3")),
            watch_no_chart_text=os.getenv("WATCH_NO_CHART_TEXT", "No chart currently available."),
            watch_chart_selector=os.getenv(
                "WATCH_CHART_SELECTOR",
                "canvas, svg, img, [role='img']",
            ),
            watch_sandbox_workdir=Path(
                os.getenv("WATCH_SANDBOX_WORKDIR", "/var/lib/tds-agent-sandbox/watch")
            ),
            watch_github_visibility=os.getenv("WATCH_GITHUB_VISIBILITY", "public").lower(),
            watch_task_max_seconds=int(os.getenv("WATCH_TASK_MAX_SECONDS", "360")),
            watch_vision_model=os.getenv("WATCH_VISION_MODEL", ""),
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

    def require_watch_url(self) -> None:
        from urllib.parse import urlparse

        parsed = urlparse(self.watch_url)
        if parsed.scheme != "https" or parsed.hostname != "exam.sanand.workers.dev":
            raise ValueError("WATCH_URL must use HTTPS on exam.sanand.workers.dev.")
        if parsed.username or parsed.password:
            raise ValueError("WATCH_URL must not contain credentials.")
        if parsed.path.rstrip("/") != "/tds-2026-09-ga6":
            raise ValueError("WATCH_URL must point to the GA6 assignment.")
        if not 10 <= self.watch_interval_seconds <= 600:
            raise ValueError("WATCH_INTERVAL_SECONDS must be between 10 and 600.")
        if self.watch_reload_seconds < self.watch_interval_seconds:
            raise ValueError("WATCH_RELOAD_SECONDS must be at least WATCH_INTERVAL_SECONDS.")
        if not self.watch_no_chart_text.strip() or not self.watch_chart_selector.strip():
            raise ValueError("Watcher status text and chart selector must not be empty.")

    def require_watcher(self) -> None:
        self.require_watch_url()
        sandbox_root = Path("/var/lib/tds-agent-sandbox/watch").resolve()
        sandbox_path = self.watch_sandbox_workdir.resolve()
        if sandbox_path != sandbox_root and sandbox_root not in sandbox_path.parents:
            raise ValueError("WATCH_SANDBOX_WORKDIR must be inside /var/lib/tds-agent-sandbox/watch.")
        if not self.api_key or not self.model:
            raise ValueError("The watcher requires OPENAI_API_KEY and OPENAI_MODEL.")
        if not self.github_token:
            raise ValueError("The watcher requires GITHUB_TOKEN to publish the task repository.")
        if self.watch_github_visibility not in {"public", "private"}:
            raise ValueError("WATCH_GITHUB_VISIBILITY must be public or private.")
        if not 30 <= self.watch_task_max_seconds <= 900:
            raise ValueError("WATCH_TASK_MAX_SECONDS must be between 30 and 900.")
