from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

from .browser_agent import run_browser_task
from .config import Config
from .github import GitHubPublisher
from .model import Model
from .sandbox import Sandbox

LOG = logging.getLogger(__name__)
MAX_SNAPSHOT_CHARS = 100_000
AUTHENTICATED_JS = """() => {
    try {
        const user = JSON.parse(localStorage.getItem("user") || "null");
        return Boolean(user && user.email && user.quizSign);
    } catch {
        return false;
    }
}"""


class WatcherStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        os.chmod(path, 0o600)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS watcher_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )"""
        )
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS watcher_events (
                event_id TEXT PRIMARY KEY,
                detected_at REAL NOT NULL,
                url TEXT NOT NULL,
                title TEXT NOT NULL,
                page_text TEXT NOT NULL,
                status TEXT NOT NULL,
                repo_url TEXT,
                error TEXT
            )"""
        )
        columns = {
            row[1] for row in self.connection.execute("PRAGMA table_info(watcher_events)")
        }
        if "repo_url" not in columns:
            self.connection.execute("ALTER TABLE watcher_events ADD COLUMN repo_url TEXT")
        if "error" not in columns:
            self.connection.execute("ALTER TABLE watcher_events ADD COLUMN error TEXT")
        self.connection.commit()

    def observe(
        self, *, is_open: bool, url: str, title: str = "", page_text: str = "", now: float | None = None
    ) -> str | None:
        row = self.connection.execute(
            "SELECT value FROM watcher_state WHERE key='is_open'"
        ).fetchone()
        was_open = row is not None and row[0] == "1"
        self.connection.execute(
            "INSERT OR REPLACE INTO watcher_state(key,value) VALUES('is_open',?)",
            ("1" if is_open else "0",),
        )
        if not is_open:
            self.connection.execute(
                "UPDATE watcher_events SET status='expired',error='chart closed before processing' "
                "WHERE status='detected'"
            )
        event_id = None
        if is_open and not was_open:
            event_id = uuid.uuid4().hex
            self.connection.execute(
                """INSERT INTO watcher_events(event_id,detected_at,url,title,page_text,status)
                   VALUES(?,?,?,?,?,'detected')""",
                (event_id, time.time() if now is None else now, url, title[:500], page_text[:MAX_SNAPSHOT_CHARS]),
            )
        self.connection.commit()
        return event_id

    def pending_event(self, max_age_seconds: int, now: float | None = None) -> tuple[str, str] | None:
        current = time.time() if now is None else now
        self.connection.execute(
            "UPDATE watcher_events SET status='expired',error='event exceeded processing age limit' "
            "WHERE status='detected' AND detected_at<?",
            (current - max_age_seconds,),
        )
        self.connection.commit()
        row = self.connection.execute(
            "SELECT event_id,page_text FROM watcher_events WHERE status='detected' ORDER BY detected_at LIMIT 1"
        ).fetchone()
        return (str(row[0]), str(row[1])) if row else None

    def claim_event(self, event_id: str) -> bool:
        cursor = self.connection.execute(
            "UPDATE watcher_events SET status='processing' WHERE event_id=? AND status='detected'",
            (event_id,),
        )
        self.connection.commit()
        return cursor.rowcount == 1

    def set_repository(self, event_id: str, url: str) -> None:
        self.connection.execute(
            "UPDATE watcher_events SET repo_url=? WHERE event_id=? AND status='processing'",
            (url, event_id),
        )
        self.connection.commit()

    def finish_event(self, event_id: str) -> None:
        self.connection.execute(
            "UPDATE watcher_events SET status='done',error=NULL WHERE event_id=? AND status='processing'",
            (event_id,),
        )
        self.connection.commit()

    def fail_event(self, event_id: str, reason: str) -> None:
        self.connection.execute(
            "UPDATE watcher_events SET status='failed',error=? WHERE event_id=? AND status='processing'",
            (reason[:200], event_id),
        )
        self.connection.commit()

    def mark_interrupted(self) -> int:
        cursor = self.connection.execute(
            "UPDATE watcher_events SET status='interrupted',error='watcher restarted during task' "
            "WHERE status='processing'"
        )
        self.connection.commit()
        return cursor.rowcount

    def close(self) -> None:
        self.connection.close()


async def chart_is_available(page: Any, unavailable_text: str, chart_selector: str) -> tuple[bool, str]:
    body = page.locator("body")
    page_text = await body.inner_text(timeout=15_000)
    if unavailable_text.casefold() in page_text.casefold():
        return False, page_text

    if await body.get_attribute("data-status") not in {"running", "admin"}:
        return False, page_text

    exam_form = page.locator("#exam-form")
    questions = page.locator("#questions")
    if not await exam_form.is_visible() or not await questions.is_visible():
        return False, page_text
    question_text = await questions.inner_text(timeout=15_000)
    if not question_text.strip() or unavailable_text.casefold() in question_text.casefold():
        return False, page_text

    charts = questions.locator(chart_selector)
    for index in range(await charts.count()):
        chart = charts.nth(index)
        if not await chart.is_visible():
            continue
        bounds = await chart.bounding_box()
        if bounds and bounds["width"] >= 120 and bounds["height"] >= 80:
            return True, page_text
    return False, page_text


async def browser_is_authenticated(page: Any) -> bool:
    return bool(await page.evaluate(AUTHENTICATED_JS))


async def run_watch_login(config: Config) -> None:
    config.watch_auth_state.parent.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=False)
        context = await browser.new_context()
        try:
            page = await context.new_page()
            await page.goto(config.watch_url, wait_until="domcontentloaded", timeout=60_000)
            print("Complete the GA6 Google/email sign-in in the opened browser window.")
            print("The auth state will be saved locally after sign-in; do not commit or share it.")
            try:
                await page.wait_for_function(
                    """() => {
                        try {
                            const user = JSON.parse(localStorage.getItem("user") || "null");
                            return Boolean(user && user.email && user.quizSign);
                        } catch {
                            return false;
                        }
                    }""",
                    timeout=300_000,
                )
            except PlaywrightTimeoutError as exc:
                raise RuntimeError("GA6 sign-in was not completed within five minutes.") from exc
            await context.storage_state(path=str(config.watch_auth_state))
            if os.name != "nt":
                config.watch_auth_state.chmod(0o600)
            LOG.info("GA6 auth state saved to %s.", config.watch_auth_state)
        finally:
            await context.close()
            await browser.close()


async def run_watcher(config: Config, sandbox_factory: Callable[[Path], Sandbox]) -> None:
    config.watch_profile_dir.mkdir(parents=True, exist_ok=True)
    config.watch_auth_state.parent.mkdir(parents=True, exist_ok=True)
    store = WatcherStore(config.watch_database_path)
    model = Model(config.base_url, config.api_key, config.model, config.reviewer_model)
    publisher = GitHubPublisher(config.github_token, config.watch_github_visibility)
    interrupted = store.mark_interrupted()
    if interrupted:
        LOG.error("Marked %d interrupted GA6 task(s); review their saved page events before retrying.", interrupted)
    try:
        async with async_playwright() as playwright:
            browser = None
            if config.watch_auth_state.is_file():
                browser = await playwright.chromium.launch(headless=True, args=["--no-sandbox"])
                context = await browser.new_context(storage_state=str(config.watch_auth_state))
            else:
                context = await playwright.chromium.launch_persistent_context(
                    user_data_dir=str(config.watch_profile_dir),
                    headless=True,
                    args=["--no-sandbox"],
                )
            try:
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto(config.watch_url, wait_until="domcontentloaded", timeout=60_000)
                if not await browser_is_authenticated(page):
                    raise RuntimeError(
                        "The GA6 browser state is not authenticated. Run `tds-agent watch-login` "
                        "and install its auth-state file before starting the watcher."
                    )
                last_reload = time.monotonic()
                LOG.info(
                    "Watching GA6 at %s every %d seconds; reloading every %d seconds.",
                    config.watch_url,
                    config.watch_interval_seconds,
                    config.watch_reload_seconds,
                )
                while True:
                    if not await browser_is_authenticated(page):
                        raise RuntimeError("The GA6 browser session expired; refresh the auth state.")
                    is_open, page_text = await chart_is_available(
                        page, config.watch_no_chart_text, config.watch_chart_selector
                    )
                    event_id = store.observe(
                        is_open=is_open,
                        url=page.url,
                        title=await page.title(),
                        page_text=page_text,
                    )
                    if event_id:
                        LOG.warning("GA6 chart availability detected; event_id=%s", event_id)
                    if is_open:
                        pending = store.pending_event(config.watch_task_max_seconds)
                        if pending and store.claim_event(pending[0]):
                            pending_id, task_text = pending
                            sandbox: Sandbox | None = None

                            async def save_repository(url: str) -> None:
                                store.set_repository(pending_id, url)

                            try:
                                sandbox = sandbox_factory(config.watch_sandbox_workdir / pending_id)
                                LOG.info("Starting GA6 task workflow; event_id=%s", pending_id)
                                await asyncio.wait_for(
                                    run_browser_task(
                                        config,
                                        page,
                                        model,
                                        sandbox,
                                        publisher,
                                        task_text,
                                        save_repository,
                                    ),
                                    timeout=config.watch_task_max_seconds,
                                )
                                store.finish_event(pending_id)
                                LOG.info("GA6 submission confirmed; event_id=%s", pending_id)
                            except Exception as exc:
                                reason = f"{type(exc).__name__}: {exc}"
                                store.fail_event(pending_id, reason)
                                LOG.error(
                                    "GA6 task failed; event_id=%s error=%s",
                                    pending_id,
                                    reason[:300],
                                )
                            finally:
                                if sandbox is not None:
                                    await sandbox.close()
                    if time.monotonic() - last_reload >= config.watch_reload_seconds:
                        await page.reload(wait_until="domcontentloaded", timeout=60_000)
                        last_reload = time.monotonic()
                        await context.storage_state(path=str(config.watch_auth_state))
                        if os.name != "nt":
                            config.watch_auth_state.chmod(0o600)
                    await asyncio.sleep(config.watch_interval_seconds)
            finally:
                await context.close()
                if browser is not None:
                    await browser.close()
    except PlaywrightError:
        LOG.exception("Browser watcher failed.")
        raise
    finally:
        await model.close()
        store.close()
