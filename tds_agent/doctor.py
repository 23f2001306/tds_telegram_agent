from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any

from .config import Config
from .github import GitHubPublisher
from .sandbox import Sandbox

LOG = logging.getLogger(__name__)
SAMPLE = "Practice task SDPD5kLZyfP_3q96"
SAMPLE_HASH = "e34a81adf23a4e523e93c361efd06ea4b91685f1"


async def doctor(config: Config, client: Any, model: Any, sandbox: Sandbox) -> list[tuple[str, bool, str]]:
    checks: list[tuple[str, bool, str]] = []
    await client.connect()
    checks.append(("Telegram sign-in", await client.is_user_authorized(), ""))
    try:
        group = await client.get_entity(config.group_id)
        await client.get_messages(group, limit=1)
        checks.append(("P2 group", True, str(getattr(group, "title", config.group_id))))
    except Exception:
        checks.append(("P2 group", False, "Unable to resolve configured group ID"))
    try:
        response = await model._complete(model=config.model, messages=[{"role": "user", "content": "Reply with OK"}])
        checks.append(("Model", bool(response.choices), ""))
    except Exception as exc:
        checks.append(("Model", False, type(exc).__name__))
    try:
        response = await model._complete(
            model=config.model,
            messages=[{"role": "user", "content": "Call the function with value ok"}],
            tools=[{"type": "function", "function": {"name": "doctor_probe", "description": "Probe tool calling", "parameters": {"type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"], "additionalProperties": False}}}],
            tool_choice={"type": "function", "function": {"name": "doctor_probe"}},
        )
        calls = response.choices[0].message.tool_calls
        checks.append(("Tool calling", bool(calls and calls[0].function.name == "doctor_probe"), ""))
    except Exception as exc:
        checks.append(("Tool calling", False, type(exc).__name__))
    if config.github_token:
        try:
            login = await GitHubPublisher(config.github_token, config.github_visibility).authenticated_user()
            checks.append(("GitHub publishing auth", True, login))
        except Exception as exc:
            checks.append(("GitHub publishing auth", False, type(exc).__name__))
    try:
        approved, reason = await model.review("Doctor check: respond with 4.", "4")
        checks.append(("Reviewer model", approved, reason[:120]))
    except Exception as exc:
        checks.append(("Reviewer model", False, type(exc).__name__))
    try:
        code = f"from pathlib import Path\nPath('sample.txt').write_bytes({SAMPLE.encode()!r})\nimport subprocess\nr=subprocess.run(['git','hash-object','sample.txt'],capture_output=True,text=True)\nprint(r.stdout.strip())\nif r.returncode: raise SystemExit(r.returncode)"
        result = await sandbox.run("python", code, timeout=10)
        ok = result.returncode == 0 and result.stdout.strip() == SAMPLE_HASH
        checks.append(("Sandbox sample hash", ok, result.as_text()))
    except Exception as exc:
        checks.append(("Sandbox sample hash", False, type(exc).__name__))
    try:
        secrets = [Path(".env").resolve(), config.session_path.with_suffix(".session").resolve()]
        if not all(path.is_file() for path in secrets):
            raise FileNotFoundError("Expected protected .env and Telegram session files")
        probes = "\n".join(
            "try:\n"
            f"    open({str(path)!r}, 'rb').close()\n"
            "except PermissionError:\n"
            "    pass\n"
            "except FileNotFoundError:\n"
            "    pass\n"
            "else:\n"
            "    raise SystemExit(4)"
            for path in secrets
        )
        result = await sandbox.run("python", probes, timeout=10)
        checks.append(("Sandbox secrets inaccessible", result.returncode == 0, result.as_text()))
    except Exception as exc:
        checks.append(("Sandbox secrets inaccessible", False, type(exc).__name__))
    await client.disconnect()
    return checks


async def print_doctor(config: Config, client: Any, model: Any, sandbox: Sandbox) -> bool:
    checks = await doctor(config, client, model, sandbox)
    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'} {name}" + (f": {detail}" if detail else ""))
    return all(ok for _, ok, _ in checks)
