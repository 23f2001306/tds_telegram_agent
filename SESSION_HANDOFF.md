# Session handoff

Updated: 2026-12-13

This file summarizes the Telegram task agent work and the current Azure setup so a new session can continue without relying on chat history. It contains no credentials.

## Project

Python Telegram user-account agent for `@tdsiitmbot`, using Telethon and an OpenAI-compatible chat-completions API. The model reasons through tasks; task code runs on the Linux VM in an isolated sandbox. A local/on-device LLM is not required.

## Implemented

- Telethon sign-in, group listing, user-account messaging, bot/group reads, waits, inline buttons, image inspection, and file sending.
- Task persistence and duplicate detection, concurrent task handling, bounded model/tool retries, reviewer calls before Telegram sends, feedback routing, summaries and failure alerts to Saved Messages.
- Sends are restricted to the configured task bot, P2 group, and Saved Messages. Only bot-originated messages start tasks; group messages are information only.
- Docker and separate-unprivileged-user sandbox backends, selected by the installer only after a real isolation/hash test. Sandbox execution environments use an explicit environment allowlist, not the agent's secrets.
- GitHub publishing via the GitHub REST API (no Copilot CLI or Claude CLI required). The tool creates one repository per task under the authenticated account and pushes only explicitly selected sandbox workspace paths. It does not push to arbitrary existing remotes. Visibility defaults to private and is operator-controlled.
- Publishing rejects symlinks, common secret/session/key paths, generated directories, excessive file counts, and oversized files. Configure `GITHUB_TOKEN` in the VM's `.env`; do not pass it to the sandbox. `doctor` checks token identity if configured, but does not prove repository-creation permission. A live disposable-repo test is still needed.
- Deadline parsing supports `within N seconds/minutes/hours` and explicit `Deadline: 13 Dec, 05:56 am IST`-style timestamps in IST, UTC, or GMT. A missing year uses the current year; an unrecognized deadline falls back to 10 minutes.
- README documents the known trigger-filtering limitation: every new bot message not matched as feedback is a task candidate, including non-task bot replies triggered manually by the user.

## Important limitations and safety notes

- Task-trigger filtering is not implemented. Any new message from `@tdsiitmbot` can start processing, regardless of whether the user or a schedule caused it. User messages and P2 group messages do not start tasks.
- GitHub publishing is optional. Its token must be powerful enough to create repositories and write contents. Prefer a dedicated GitHub account; set visibility to `public` only if deliberately needed.
- GitHub publishing has only been tested with a mocked API, not a live GitHub token/account. `doctor` tests authentication identity only.
- The task workspace is shared across work in the sandbox. The publishing tool accepts explicit file paths and blocks common secrets, but this is not a comprehensive secret scanner; only select files intended for that repository.
- Model review is a quality check, not a security boundary. Do not expose unrelated secrets in the sandbox workspace.
- The submitted example `Deadline: 13 Dec, 05:56 am IST` was already expired at the time it was discussed (13 Dec 2026, afternoon IST); the agent should ignore it rather than answer late.

## Files changed or added

- Core: `tds_agent/agent.py`, `model.py`, `config.py`, `github.py`, `doctor.py`, `telegram.py`, `sandbox.py`, `store.py`, `cli.py`
- Tests: `tests/test_agent.py`
- Deployment/dependencies: `install.sh`, `scripts/`, `deploy/`, `Dockerfile`, `pyproject.toml`, `uv.lock`, `.env.example`, `.gitignore`
- Documentation: `README.md`, this file

`GITHUB_TOKEN` and `GITHUB_REPOSITORY_VISIBILITY=private` are in `.env.example`. The GitHub publisher uses Python's standard library, so no dependency or lockfile change was required for it.

## Verification

- Latest local run: `uv run pytest` -> 12 passed, 1 skipped. The symlink test was skipped because this Windows environment did not permit creating symlinks.
- `uv run python -m compileall -q tds_agent tests` passed.
- `uv lock --check` passed.
- GitHub REST requests were mocked in tests; no live GitHub publishing test has run.
- No complete Linux VM install, sandbox integration test, or Azure end-to-end run has been verified here. Prior Ubuntu 22.04 WSL work stopped before app installation; Docker was unavailable there. Do not describe the Azure deployment as fully verified until its installer and `doctor` pass.

## Azure VM setup status and recovery

- User selected Azure and was advised to use Ubuntu Server 22.04 LTS Gen2, x64, Standard_B1s if eligible. B1s has 1 GiB RAM; installer attempts swap, but a 2 GiB VM is preferable if the Azure student credit can cover it. Azure free eligibility and ancillary disk/network charges must be checked in the portal.
- User fixed Windows SSH private-key ACLs and connected to the VM at an SSH prompt. Do not include the key, phone number, API credentials, Telegram code, or token in any handoff or chat.
- The installer appears to have created `/opt/tds-agent` and its uv environment. Complete installer output, selected sandbox backend, and a passing `doctor` result have not been shared.
- `/opt/tds-agent` is intentionally inaccessible to the normal `azureuser` account (directory mode is restrictive to protect `.env` and the Telegram session). Do not loosen permissions or add `azureuser` to the service group.
- Running `cd /opt/tds-agent` as `azureuser` fails. Run service-user commands with a login home reset:

  ```sh
  sudo -H -u tds-agent sh -c 'cd /opt/tds-agent && /opt/tds-agent/.venv/bin/python -m tds_agent.cli list-groups'
  ```

  Use the same pattern for `sign-in` and `doctor`. `-H` matters: without it, `uv` tried to read `/home/azureuser/uv.toml` and failed with permission denied.
- Edit the service `.env` with `sudo nano /opt/tds-agent/.env`, then preserve its security:

  ```sh
  sudo chown tds-agent:tds-agent /opt/tds-agent/.env
  sudo chmod 600 /opt/tds-agent/.env
  ```

- Telegram sign-in first failed because the phone was entered without a country code. Retry using the account's full international format (`+<country-code><number>`). Enter any Telegram login code and 2-step-verification password only in the VM terminal. Successful sign-in has not yet been confirmed.
- Next: finish sign-in, run `list-groups`, set `TELEGRAM_GROUP_ID`, configure `OPENAI_MODEL` and `REVIEWER_MODEL` from the authenticated AI Pipe model list, optionally configure a GitHub token, run `doctor`, then start and monitor the systemd service.
- The README's setup examples still include `cd /opt/tds-agent` before running some `sudo -u` commands. Update those examples to use `sudo -H -u tds-agent sh -c 'cd ... && ...'` to match the permissions on the installed VM.

## Model budget guidance discussed

- A local LLM is not needed; the Azure VM executes Python/shell/Git while the configured API model handles reasoning and tool selection.
- Suggested starting candidate: `qwen/qwen4-35b-a3b` for both model and reviewer, with `MAX_TOOL_CALLS=12`. OpenRouter listed very low prices and tool/structured-output support at the time, but AI Pipe may expose different models or pricing. Verify IDs with AI Pipe and run `doctor`; do not treat OpenRouter prices as AI Pipe guarantees.
- `meta/muse-ember-1.1:free` was suggested as an optional free reviewer if it is available through AI Pipe. Provider-side limits and reliability may vary. The agent's tool-call limit is not a dollar-spending cap.
