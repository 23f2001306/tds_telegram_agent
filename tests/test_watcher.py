from __future__ import annotations

from pathlib import Path

import pytest

from tds_agent.config import Config
from tds_agent import watcher
from tds_agent.watcher import WatcherStore, browser_is_authenticated, chart_is_available


class FakeLocator:
    def __init__(self, text="", visible=False, attribute=None):
        self.text = text
        self.visible = visible
        self.attribute = attribute

    async def inner_text(self, timeout=None):
        return self.text

    async def get_attribute(self, name):
        return self.attribute if name == "data-status" else None

    async def count(self):
        return int(self.visible)

    def nth(self, index):
        return self

    async def is_visible(self):
        return self.visible

    async def bounding_box(self):
        return {"width": 320, "height": 200} if self.visible else None

    def locator(self, selector):
        return self.chart if selector else self


class FakePage:
    def __init__(
        self,
        text,
        chart_visible,
        *,
        status="running",
        questions_text="Question content",
        form_visible=True,
    ):
        self.body = FakeLocator(text=text, attribute=status)
        self.form = FakeLocator(visible=form_visible)
        self.questions = FakeLocator(text=questions_text, visible=form_visible)
        self.chart = FakeLocator(visible=chart_visible)
        self.questions.chart = self.chart

    def locator(self, selector):
        return {
            "body": self.body,
            "#exam-form": self.form,
            "#questions": self.questions,
        }.get(selector, self.chart)


class FakeAuthPage:
    async def evaluate(self, script):
        assert "quizSign" in script
        return True


class FakeLoginPage:
    async def goto(self, url, **kwargs):
        assert url.endswith("/tds-2026-09-ga6")

    async def wait_for_function(self, script, **kwargs):
        assert "quizSign" in script


class FakeLoginContext:
    def __init__(self):
        self.page = FakeLoginPage()
        self.closed = False

    async def new_page(self):
        return self.page

    async def storage_state(self, path):
        Path(path).write_text("{}")

    async def close(self):
        self.closed = True


class FakeLoginBrowser:
    def __init__(self):
        self.context = FakeLoginContext()
        self.closed = False

    async def new_context(self):
        return self.context

    async def close(self):
        self.closed = True


class FakePlaywrightManager:
    def __init__(self):
        self.browser = FakeLoginBrowser()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    @property
    def chromium(self):
        return self

    async def launch(self, **kwargs):
        assert kwargs["headless"] is False
        return self.browser


@pytest.mark.asyncio
async def test_watch_login_exports_browser_auth_state(tmp_path: Path, monkeypatch, caplog):
    caplog.set_level("INFO")
    manager = FakePlaywrightManager()
    monkeypatch.setattr(watcher, "async_playwright", lambda: manager)
    config = Config(
        api_id=0,
        api_hash="",
        bot_username="",
        group_id=0,
        base_url="",
        api_key="",
        model="",
        reviewer_model="",
        session_path=tmp_path / "session",
        database_path=tmp_path / "tasks.sqlite3",
        sandbox_backend="user",
        docker_image="test-image",
        sandbox_workdir=tmp_path / "sandbox",
        watch_auth_state=tmp_path / "data" / "browser-auth.json",
    )

    await watcher.run_watch_login(config)

    assert config.watch_auth_state.read_text() == "{}"
    assert manager.browser.context.closed
    assert manager.browser.closed
    assert "auth state saved" in caplog.text


@pytest.mark.asyncio
async def test_browser_authentication_check_reads_only_boolean():
    assert await browser_is_authenticated(FakeAuthPage())


@pytest.mark.asyncio
async def test_chart_detection_requires_chart_and_absence_of_closed_message():
    closed, _ = await chart_is_available(
        FakePage(
            "No chart currently available.",
            chart_visible=True,
            questions_text="No chart currently available.",
        ),
        "No chart currently available.",
        "canvas, svg",
    )
    absent, _ = await chart_is_available(
        FakePage("The task page is ready.", chart_visible=False),
        "No chart currently available.",
        "canvas, svg",
    )
    opened, text = await chart_is_available(
        FakePage("The task page is ready.", chart_visible=True),
        "No chart currently available.",
        "canvas, svg",
    )
    assert not closed
    assert not absent
    assert opened and text == "The task page is ready."


@pytest.mark.asyncio
async def test_chart_detection_rejects_loading_or_inactive_exam_page():
    loading, _ = await chart_is_available(
        FakePage(
            "Loading questions...",
            chart_visible=True,
            status=None,
            questions_text="",
        ),
        "No chart currently available.",
        "svg",
    )
    inactive, _ = await chart_is_available(
        FakePage("No chart text", chart_visible=True, status="pending"),
        "No chart currently available.",
        "svg",
    )
    assert not loading
    assert not inactive


def test_watcher_store_records_only_closed_to_open_transitions(tmp_path: Path):
    database = tmp_path / "watcher.sqlite3"
    store = WatcherStore(database)
    try:
        first = store.observe(is_open=False, url="https://exam.sanand.workers.dev/tds-2026-09-ga6", now=1)
        opened = store.observe(
            is_open=True,
            url="https://exam.sanand.workers.dev/tds-2026-09-ga6",
            title="GA6",
            page_text="Chart prompt",
            now=2,
        )
    finally:
        store.close()

    store = WatcherStore(database)
    try:
        still_open = store.observe(is_open=True, url="https://exam.sanand.workers.dev/tds-2026-09-ga6", now=3)
        store.observe(is_open=False, url="https://exam.sanand.workers.dev/tds-2026-09-ga6", now=4)
        reopened = store.observe(is_open=True, url="https://exam.sanand.workers.dev/tds-2026-09-ga6", now=5)

        assert first is None
        assert opened is not None
        assert still_open is None
        assert reopened is not None and reopened != opened
        assert store.connection.execute("SELECT COUNT(*) FROM watcher_events").fetchone()[0] == 2
    finally:
        store.close()


def test_watcher_event_claim_and_completion_are_single_use(tmp_path: Path):
    store = WatcherStore(tmp_path / "watcher.sqlite3")
    try:
        event_id = store.observe(
            is_open=True,
            url="https://exam.sanand.workers.dev/tds-2026-09-ga6",
            page_text="Question",
        )
        assert event_id is not None
        assert store.pending_event(360) == (event_id, "Question")
        assert store.claim_event(event_id)
        assert not store.claim_event(event_id)
        store.set_repository(event_id, "https://github.com/student/ga6-answer")
        store.finish_event(event_id)
        assert store.pending_event(360) is None
        row = store.connection.execute(
            "SELECT status,repo_url FROM watcher_events WHERE event_id=?", (event_id,)
        ).fetchone()
        assert row == ("done", "https://github.com/student/ga6-answer")
    finally:
        store.close()


def test_stale_unclaimed_events_expire(tmp_path: Path):
    store = WatcherStore(tmp_path / "watcher.sqlite3")
    try:
        event_id = store.observe(
            is_open=True,
            url="https://exam.sanand.workers.dev/tds-2026-09-ga6",
            page_text="Old event",
            now=100,
        )
        assert event_id is not None
        assert store.pending_event(60, now=200) is None
        assert store.connection.execute(
            "SELECT status FROM watcher_events WHERE event_id=?", (event_id,)
        ).fetchone()[0] == "expired"
    finally:
        store.close()


def test_closed_chart_expires_unclaimed_events(tmp_path: Path):
    store = WatcherStore(tmp_path / "watcher.sqlite3")
    try:
        event_id = store.observe(
            is_open=True,
            url="https://exam.sanand.workers.dev/tds-2026-09-ga6",
            page_text="Question",
        )
        assert event_id is not None
        store.observe(is_open=False, url="https://exam.sanand.workers.dev/tds-2026-09-ga6")
        assert store.pending_event(360) is None
        assert store.connection.execute(
            "SELECT status FROM watcher_events WHERE event_id=?", (event_id,)
        ).fetchone()[0] == "expired"
    finally:
        store.close()


def test_watcher_store_migrates_existing_event_table(tmp_path: Path):
    import sqlite3

    database = tmp_path / "watcher.sqlite3"
    connection = sqlite3.connect(database)
    connection.execute(
        """CREATE TABLE watcher_events (
            event_id TEXT PRIMARY KEY,
            detected_at REAL NOT NULL,
            url TEXT NOT NULL,
            title TEXT NOT NULL,
            page_text TEXT NOT NULL,
            status TEXT NOT NULL
        )"""
    )
    connection.commit()
    connection.close()

    store = WatcherStore(database)
    try:
        columns = {row[1] for row in store.connection.execute("PRAGMA table_info(watcher_events)")}
        assert {"repo_url", "error"} <= columns
    finally:
        store.close()


def test_watcher_configuration_is_restricted_to_ga6_url(tmp_path: Path):
    config = Config(
        api_id=0,
        api_hash="",
        bot_username="",
        group_id=0,
        base_url="",
        api_key="test-key",
        model="test-model",
        reviewer_model="",
        session_path=tmp_path / "session",
        database_path=tmp_path / "tasks.sqlite3",
        sandbox_backend="user",
        docker_image="test-image",
        sandbox_workdir=tmp_path / "sandbox",
        github_token="test-token",
    )
    config.require_watcher()
    invalid = Config(
        **{
            **config.__dict__,
            "watch_url": "https://example.com/",
        }
    )
    with pytest.raises(ValueError, match="exam.sanand.workers.dev"):
        invalid.require_watcher()
    invalid_path = Config(**{**config.__dict__, "watch_url": "https://exam.sanand.workers.dev/tds-2026-09-ga6-extra"})
    with pytest.raises(ValueError, match="GA6 assignment"):
        invalid_path.require_watcher()
