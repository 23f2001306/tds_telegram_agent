from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tds_agent.browser_agent import _selector, run_browser_task
from tds_agent.config import Config
from tds_agent.sandbox import FakeSandbox


class FakeField:
    def __init__(self):
        self.value = ""

    async def is_visible(self):
        return True

    async def get_attribute(self, name):
        return {"type": "text", "name": "answer", "id": "answer"}.get(name)

    async def evaluate(self, _script):
        return "textarea"

    async def fill(self, value, timeout=None):
        self.value = value

    async def input_value(self):
        return self.value

    async def inner_text(self):
        return self.value

    async def count(self):
        return 1

    def nth(self, _index):
        return self


class FakeCollection:
    def __init__(self, field):
        self.field = field

    async def count(self):
        return 1

    def nth(self, _index):
        return self.field


class FakeStatusHeading:
    async def wait_for(self, state, timeout):
        assert state == "visible"


class FakeStatus:
    async def inner_text(self):
        return "Saved: 1 / 1"

    def locator(self, selector):
        assert selector == ".alert-heading"
        return FakeStatusHeading()


class FakeSaveButton:
    async def count(self):
        return 1

    async def is_visible(self):
        return True

    async def is_enabled(self):
        return True

    async def click(self, timeout=None):
        return None

    def once(self, *_args):
        raise AssertionError("dialog handler belongs to the page")


class FakeQuestions:
    def __init__(self, field):
        self.field = field

    def locator(self, selector):
        if selector == "textarea[name='answer']":
            return self.field
        return FakeCollection(self.field)


class FakePage:
    url = "https://exam.sanand.workers.dev/tds-2026-09-ga6"

    def __init__(self):
        self.field = FakeField()
        self.questions = FakeQuestions(self.field)
        self.status = FakeStatus()
        self.save_button = FakeSaveButton()

    async def title(self):
        return "TDS GA6"

    def locator(self, selector):
        if selector == "#questions":
            return self.questions
        if selector == "#exam-form .save-action":
            return self.save_button
        if selector == "#submission-status":
            return self.status
        raise AssertionError(f"Unexpected selector: {selector}")

    def once(self, event, callback):
        assert event == "dialog"
        self.dialog_callback = callback


class FakeModel:
    def __init__(self, plans):
        self.plans = list(plans)

    async def chat_with_tools(self, messages, tools):
        plan = self.plans.pop(0)
        if plan is None:
            message = SimpleNamespace(content="Saved.", tool_calls=None)
        else:
            name, args = plan
            call = SimpleNamespace(
                id=f"call-{len(self.plans)}",
                function=SimpleNamespace(name=name, arguments=json.dumps(args)),
            )
            message = SimpleNamespace(content=None, tool_calls=[call])
            message.model_dump = lambda exclude_none=True: {
                "role": "assistant",
                "tool_calls": [{
                    "id": call.id,
                    "type": "function",
                    "function": {"name": name, "arguments": call.function.arguments},
                }],
            }
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class FakePublisher:
    async def create_and_push(self, workspace, name, description, paths):
        assert workspace.is_dir()
        assert name == "ga6-work"
        assert paths == ["README.md"]
        return "https://github.com/student/ga6-work"


def make_config(tmp_path: Path) -> Config:
    return Config(
        api_id=0,
        api_hash="",
        bot_username="",
        group_id=0,
        base_url="https://example.invalid/v1",
        api_key="key",
        model="model",
        reviewer_model="",
        session_path=tmp_path / "session",
        database_path=tmp_path / "tasks.sqlite3",
        sandbox_backend="user",
        docker_image="test-image",
        sandbox_workdir=tmp_path / "sandbox",
        max_tool_calls=8,
    )


def test_browser_selectors_cannot_escape_question_area():
    assert _selector("textarea[name='answer']") == "textarea[name='answer']"
    with pytest.raises(ValueError, match="CSS selector"):
        _selector("xpath=../../body button")
    with pytest.raises(ValueError, match="CSS selector"):
        _selector("..")


@pytest.mark.asyncio
async def test_browser_task_publishes_link_then_saves_once(tmp_path):
    repo_url = "https://github.com/student/ga6-work"
    page = FakePage()
    model = FakeModel([
        ("create_github_repository", {
            "name": "ga6-work", "description": "GA6 task", "paths": ["README.md"],
        }),
        ("fill_question_field", {"selector": "textarea[name='answer']", "value": repo_url}),
        ("save_answers", {}),
        None,
    ])
    saved_repositories = []

    async def save_repository(url):
        saved_repositories.append(url)

    result = await run_browser_task(
        make_config(tmp_path),
        page,
        model,
        FakeSandbox(tmp_path / "sandbox"),
        FakePublisher(),
        "Question: publish your work.",
        save_repository,
    )

    assert result == "Submission saved and confirmed by the exam page."
    assert page.field.value == repo_url
    assert saved_repositories == [repo_url]


@pytest.mark.asyncio
async def test_browser_task_refuses_to_save_before_publishing(tmp_path):
    page = FakePage()
    model = FakeModel([
        ("save_answers", {}),
        None,
    ])
    with pytest.raises(RuntimeError, match="stopped before saving"):
        await run_browser_task(
            make_config(tmp_path),
            page,
            model,
            FakeSandbox(tmp_path / "sandbox"),
            FakePublisher(),
            "Question",
            lambda _url: None,
        )
