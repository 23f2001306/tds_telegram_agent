from __future__ import annotations

from pathlib import Path

import pytest

from tds_agent.config import Config
from tds_agent.watcher import WatcherStore, chart_is_available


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


def test_watcher_configuration_is_restricted_to_ga6_url(tmp_path: Path):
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
