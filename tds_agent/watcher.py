from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from .config import Config

LOG = logging.getLogger(__name__)
MAX_SNAPSHOT_CHARS = 100_000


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
                status TEXT NOT NULL
            )"""
        )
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
        if await charts.nth(index).is_visible():
            return True, page_text
    return False, page_text


async def run_watcher(config: Config) -> None:
    config.watch_profile_dir.mkdir(parents=True, exist_ok=True)
    store = WatcherStore(config.watch_database_path)
    try:
        async with async_playwright() as playwright:
            context = await playwright.chromium.launch_persistent_context(
                user_data_dir=str(config.watch_profile_dir),
                headless=True,
                args=["--no-sandbox"],
            )
            try:
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto(config.watch_url, wait_until="domcontentloaded", timeout=60_000)
                last_reload = time.monotonic()
                LOG.info(
                    "Watching GA6 at %s every %d seconds; reloading every %d seconds.",
                    config.watch_url,
                    config.watch_interval_seconds,
                    config.watch_reload_seconds,
                )
                while True:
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
                    if time.monotonic() - last_reload >= config.watch_reload_seconds:
                        await page.reload(wait_until="domcontentloaded", timeout=60_000)
                        last_reload = time.monotonic()
                    await asyncio.sleep(config.watch_interval_seconds)
            finally:
                await context.close()
    except PlaywrightError:
        LOG.exception("Browser watcher failed.")
        raise
    finally:
        store.close()
