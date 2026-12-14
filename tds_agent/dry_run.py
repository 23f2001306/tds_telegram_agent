from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from playwright.async_api import async_playwright

from .config import Config
from .github import GitHubPublisher
from .watcher import WatcherStore, chart_is_available

LOG = logging.getLogger(__name__)
EXPECTED_VALUES = [12, 27, 38, 54, 81]


def _dummy_page(delay_ms: int) -> str:
    labels = "\n".join(
        f'<text x="20" y="{35 + index * 35}" data-value="{value}">Value {index + 1}</text>'
        for index, value in enumerate(EXPECTED_VALUES)
    )
    return f"""<!doctype html>
<html><body data-status="running">
  <form id="exam-form"><section id="questions">
    <p>Local dry-run chart. The chart appears after a delay.</p>
    <div id="chart" hidden><svg width="400" height="240">{labels}</svg></div>
  </section></form>
  <script>
    window.setTimeout(() => {{ document.querySelector("#chart").hidden = false; }}, {delay_ms});
  </script>
</body></html>"""


async def _extract_values(page: Any) -> list[int]:
    raw_values = await page.locator("#chart text[data-value]").evaluate_all(
        "(nodes) => nodes.map((node) => Number(node.dataset.value))"
    )
    if not isinstance(raw_values, list) or any(
        isinstance(value, bool) or not isinstance(value, (int, float)) or not float(value).is_integer()
        for value in raw_values
    ):
        raise AssertionError("Dummy chart values were not all integers.")
    return [int(value) for value in raw_values]


def _write_and_check_values(path: Path, values: list[int]) -> None:
    if values != EXPECTED_VALUES:
        raise AssertionError(f"Extracted values differ from expected values: {values!r}")
    path.write_text(json.dumps({"values": values}, indent=2) + "\n", encoding="utf-8")
    if json.loads(path.read_text(encoding="utf-8")) != {"values": EXPECTED_VALUES}:
        raise AssertionError("Generated values file did not match the five expected values.")
    if os.name != "nt":
        path.chmod(0o600)


def _verify_public_github_link(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.username or parsed.password:
        raise ValueError("Publisher returned an unexpected repository URL.")
    request = urllib.request.Request(url, headers={"User-Agent": "tds-ga6-dry-run"})
    last_error: Exception | None = None
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                if response.status != 200 or urlparse(response.geturl()).hostname != "github.com":
                    raise RuntimeError("The published test repository link did not open successfully.")
                return
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in {404, 429, 500, 502, 503, 504}:
                break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
        if attempt < 4:
            time.sleep(2)
    raise RuntimeError("Could not verify the public GitHub test repository link.") from last_error


async def run_dry_run(
    config: Config,
    *,
    appearance_delay_seconds: int = 10,
    publish: bool = False,
) -> Path:
    if not 0 <= appearance_delay_seconds <= 600:
        raise ValueError("Appearance delay must be between 0 and 600 seconds.")

    run_root = config.watch_database_path.parent / "dry-runs"
    run_root.mkdir(parents=True, exist_ok=True)
    run_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
    run_dir = run_root / run_id
    run_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
    if os.name != "nt":
        run_dir.chmod(0o700)

    values_path = run_dir / "chart-values.json"
    store = WatcherStore(run_dir / "watcher.sqlite3")
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True, args=["--no-sandbox"])
            try:
                page = await browser.new_page()
                await page.set_content(
                    _dummy_page(appearance_delay_seconds * 1000),
                    wait_until="load",
                )
                deadline = time.monotonic() + appearance_delay_seconds + 30
                while True:
                    is_open, page_text = await chart_is_available(
                        page,
                        "No chart currently available.",
                        "svg",
                    )
                    event_id = store.observe(
                        is_open=is_open,
                        url="http://local-ga6-dry-run/",
                        title="Local GA6 dry run",
                        page_text=page_text,
                    )
                    if event_id:
                        break
                    if time.monotonic() >= deadline:
                        raise TimeoutError("The watcher did not detect the delayed dummy chart.")
                    await asyncio.sleep(0.25)

                if not store.claim_event(event_id):
                    raise AssertionError("The detected dry-run event could not be claimed once.")
                values = await _extract_values(page)
                _write_and_check_values(values_path, values)

                repo_url = None
                if publish:
                    if not config.github_token:
                        raise ValueError("Publishing requires GITHUB_TOKEN in the VM's protected .env.")
                    repo_name = f"tds-ga6-dry-run-{run_id}"
                    publisher = GitHubPublisher(config.github_token, "public")
                    repo_url = await publisher.create_and_push(
                        run_dir,
                        repo_name,
                        "Temporary public repository for the GA6 watcher dry-run.",
                        ["chart-values.json"],
                    )
                    await asyncio.to_thread(_verify_public_github_link, repo_url)
                    store.set_repository(event_id, repo_url)
                store.finish_event(event_id)
            finally:
                await browser.close()

        store.close()
        store = WatcherStore(run_dir / "watcher.sqlite3")
        if store.mark_interrupted() != 0 or store.pending_event(600) is not None:
            raise AssertionError("A completed event was repeated after reopening its SQLite state.")

        if store.observe(
            is_open=False,
            url="http://local-ga6-dry-run/",
        ) is not None:
            raise AssertionError("A closed dummy chart unexpectedly created an event.")
        interrupted_id = store.observe(
            is_open=True,
            url="http://local-ga6-dry-run/",
            page_text="Restart idempotency check",
        )
        if interrupted_id is None or not store.claim_event(interrupted_id):
            raise AssertionError("Could not create the restart idempotency check event.")
        store.close()
        store = WatcherStore(run_dir / "watcher.sqlite3")
        if store.mark_interrupted() != 1 or store.pending_event(600) is not None:
            raise AssertionError("An interrupted event was incorrectly retried after restart.")

        LOG.info("Dummy chart detected; extracted values verified: %s", EXPECTED_VALUES)
        LOG.info("Verified sample file: %s", values_path)
        if repo_url:
            LOG.info("Published test repository and verified its public link: %s", repo_url)
        else:
            LOG.info("GitHub publishing skipped; pass --publish to create a public test repository.")
        LOG.info("Restart/idempotency checks passed. No exam answers were submitted.")
        return values_path
    finally:
        store.close()
