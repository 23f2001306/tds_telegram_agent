# TDS Telegram course-task agent

A persistent Telethon user-account worker for tasks delivered by `@tdsiitmbot`. It runs Python and shell commands in an isolated backend, verifies proposed Telegram sends with a separate chat-completions model, and limits outbound destinations to the configured task bot, P2 group, and Saved Messages.

## What it does

- Accepts task starts only from the resolved `@tdsiitmbot` account. Messages from the P2 group are passed to the model as untrusted context and never start tasks.
- Gives the model isolated Python, shell, message read/send, file send, wait-for-message, bot-button, image-inspection, and optional GitHub publishing tools. Bot sends/files and Saved Messages reports are reviewed before sending.
- Threads task-bot answers to the originating task message and correction replies to the bot feedback being addressed. A temporary Git repository stays local unless the task explicitly asks for GitHub publishing.
- When configured, can create one repository per task under the authenticated GitHub account and push only explicitly selected workspace files. Repository visibility is operator-controlled and defaults to private.
- Includes an independent Playwright watcher service for the GA6 page. When a chart opens, it gives the configured model scoped browser controls and an isolated sandbox, publishes selected files to one GitHub repository, places the repository URL in the exam answer, and saves once for grader confirmation. It does not open or reuse the Telegram session.
- Keeps task IDs, status, deadlines, sent-message IDs, and completion summaries in SQLite. It ignores duplicate bot message IDs, resumes pending unexpired work after restart, routes bot replies that quote a recorded answer to that task, and caps corrections.
- Runs task handling concurrently so a long task does not block incoming updates. API/network requests retry a bounded number of times; Telegram flood waits are respected.
- Uses only `bot`, `group`, and `saved` as send destinations. Inline-button clicks are restricted to the task bot.

Group messages, task text, attachments, model-written code, and tool output are untrusted. A second model review is a quality check, not a security boundary. Do not use this with tasks that could cause harm or unauthorized actions.

## Fresh Linux VPS setup

1. Copy or clone this project onto a supported Linux VPS (Debian, Ubuntu, Fedora/RHEL-compatible, Alpine, Arch, or openSUSE; x86_64 or arm64), enter its directory, then run:

   ```sh
   sudo ./install.sh
   ```

   The installer detects `apt`, `dnf`, `yum`, `apk`, `pacman`, or `zypper`; installs system packages and `uv`; installs Python 3.12 with uv; attempts to add 1 GiB swap on low-memory hosts; installs locked dependencies with `uv sync --frozen --no-install-project`; then tests a real Docker container. The application runs directly from `/opt/tds-agent` with its virtualenv Python, avoiding a package build during deployment. Docker is selected only when its daemon is available and the actual container computes the expected sample hash. Otherwise it installs and tests the dedicated unprivileged-user backend. If that backend cannot run the sample and prove it cannot open `.env`, installation stops. The selected backend is recorded in `/etc/tds-agent/backend` and printed.

   The installer copies app files to `/opt/tds-agent`, creates `/opt/tds-agent/.env` only if it does not exist, and never copies over the `data` directory. Existing `.env`, SQLite data, browser profile, and Telegram session files are preserved on reruns. On systemd hosts it enables both the Telegram worker and GA6 watcher; neither is started by the installer. On apt systems it installs Playwright Chromium dependencies; on other systems, install the browser's OS dependencies for that distribution.

2. Edit `/opt/tds-agent/.env` as the service user. Fill in:

   - `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` from `my.telegram.org`.
   - `OPENAI_API_KEY` with your AI Pipe token (or another compatible API key).
   - `OPENAI_MODEL` and `REVIEWER_MODEL` with IDs that are currently available to your configured provider. The project intentionally does not choose or invent model IDs. AI Pipe's OpenRouter-compatible model list is at `https://aipipe.org/openrouter/v1/models`; check the provider's current listing and tool-calling support before choosing.
   - Optional `GITHUB_TOKEN` to enable repository creation and publishing. Prefer a dedicated GitHub account and a fine-grained token with only the permissions needed to create repositories and write their contents; keep the token on the VM. The token is used only by the agent process and is not passed to either sandbox backend. If tasks specifically require public repositories, set `GITHUB_REPOSITORY_VISIBILITY=public`; otherwise leave the private default. The model cannot change visibility or choose an arbitrary existing remote.
   - `TELEGRAM_GROUP_ID` after the next step.

   The default base URL is `https://aipipe.org/openrouter/v1`. AI Pipe's API reference describes OpenAI-compatible requests and its OpenRouter proxy: <https://github.com/sanand0/aipipe#api>. Never paste credentials into a task or group chat. Keep `.env` mode `0600`.

   For GitHub publishing, the model supplies a repository name, description, and explicit list of relative workspace file paths. Publishing rejects symlinks, `.env` files, session/key files, generated directories, and files over the size limits. Use a dedicated GitHub account if you need unattended repository creation; a GitHub token is a powerful credential even though the sandbox cannot read it. GitHub token guidance: <https://docs.github.com/authentication/keeping-your-account-and-data-secure/creating-a-personal-access-token>.

3. Sign into Telegram interactively as yourself, then find the numeric P2 group ID:

   ```sh
   cd /opt/tds-agent
   sudo -u tds-agent /opt/tds-agent/.venv/bin/python -m tds_agent.cli sign-in
   sudo -u tds-agent /opt/tds-agent/.venv/bin/python -m tds_agent.cli list-groups
   ```

   Enter the phone, Telegram code, and (if prompted) two-step-verification password only in the terminal prompt. The code/password are not written to logs. The session is stored in `/opt/tds-agent/data/telegram.session`; protect and back up that file as a credential. Set the exact P2 group ID in `.env`.

4. Run the preflight checks:

   ```sh
   cd /opt/tds-agent
   sudo -u tds-agent /opt/tds-agent/.venv/bin/python -m tds_agent.cli doctor
   ```

   Doctor checks authorization, reads the configured group, tests both models and function calling, verifies GitHub authentication when configured, computes the sample Git hash in the selected backend, and verifies that the sandbox cannot open the actual `.env` and session files. A failed check exits nonzero; do not start the service until it passes.

5. Start the service:

   ```sh
   sudo systemctl start tds-agent
   ```

   On OpenRC instead:

   ```sh
   sudo rc-service tds-agent start
   ```

   With the cron fallback, start the supervisor once after configuration:

   ```sh
   sudo sh -c 'nohup runuser -u tds-agent -- /opt/tds-agent/deploy/supervisor.sh >> /var/log/tds-agent.log 2>&1 </dev/null &'
   ```

   The supervisor restarts the worker and the installed cron entry starts it after reboot.

## Operations

| Action | systemd | OpenRC | cron fallback |
|---|---|---|---|
| Logs | `sudo journalctl -u tds-agent -f` | `sudo tail -f /var/log/tds-agent.log` | `sudo tail -f /var/log/tds-agent.log` |
| Stop | `sudo systemctl stop tds-agent` | `sudo rc-service tds-agent stop` | `sudo kill -TERM "$(sudo cat /opt/tds-agent/data/supervisor.pid)"` |
| Start | `sudo systemctl start tds-agent` | `sudo rc-service tds-agent start` | `sudo sh -c 'nohup runuser -u tds-agent -- /opt/tds-agent/deploy/supervisor.sh >> /var/log/tds-agent.log 2>&1 </dev/null &'` |
| Disable at boot | `sudo systemctl disable tds-agent` | `sudo rc-update del tds-agent default` | Remove `/etc/cron.d/tds-agent` |

The GA6 watcher is a separate systemd service on systemd hosts. Sign into GA6 once on a desktop browser, then transfer Playwright's browser auth state to the VM; do not put the email password in `.env`. On a computer with a graphical desktop, from the project directory, install Chromium and run:

```sh
uv run playwright install chromium
uv run python -m tds_agent.cli watch-login
```

Complete Google/email sign-in in the opened browser. The command writes `data/browser-auth.json`, which contains login cookies and local storage and must be treated as a credential: do not commit, upload to a public location, or share it. The watcher requires `OPENAI_API_KEY`, `OPENAI_MODEL`, and `GITHUB_TOKEN` in the existing `/opt/tds-agent/.env`; it uses `WATCH_GITHUB_VISIBILITY` (public by default) without changing the Telegram agent's repository visibility. Set `WATCH_VISION_MODEL` to a provider-supported vision model if `OPENAI_MODEL` cannot interpret screenshots.

Copy the auth file over SSH, install it with service-user-only permissions, then remove the staging copy:

```sh
scp data/browser-auth.json azureuser@<VM-IP>:~/browser-auth.json
ssh azureuser@<VM-IP>
sudo systemctl stop tds-watcher
sudo install -o tds-agent -g tds-agent -m 0600 /home/azureuser/browser-auth.json /opt/tds-agent/data/browser-auth.json
rm /home/azureuser/browser-auth.json
sudo systemctl start tds-watcher
sudo journalctl -u tds-watcher -f
```

Run the watcher only after deploying the code that supports `watch-login`. It loads `WATCH_AUTH_STATE` (default `/opt/tds-agent/data/browser-auth.json`) and checks that the saved GA6 session is authenticated; if the session expires, sign in again and replace the file. The watcher also saves refreshed browser state after periodic reloads. Protect `/opt/tds-agent/data` as credential-bearing data.

```sh
sudo systemctl start tds-watcher
sudo journalctl -u tds-watcher -f
```

It reads `WATCH_URL`, `WATCH_INTERVAL_SECONDS`, `WATCH_RELOAD_SECONDS`, `WATCH_NO_CHART_TEXT`, `WATCH_CHART_SELECTOR`, `WATCH_SANDBOX_WORKDIR`, `WATCH_GITHUB_VISIBILITY`, `WATCH_TASK_MAX_SECONDS`, and optional `WATCH_VISION_MODEL` from `.env`. Its persistent Chromium profile and `watcher.sqlite3` state database are under `/opt/tds-agent/data`; protect that directory as credential-bearing data. The watcher records each closed-to-open transition and processes a detected event once.
A crash during a task is marked interrupted rather than replayed, avoiding duplicate public repositories or exam submissions.

### Local dummy-chart dry run

Before relying on the live watcher, run the no-LLM test on the VM. It opens a local page where a chart appears after a delay, detects it with the watcher's chart detector, extracts five known values, writes and verifies `chart-values.json`, and exercises persisted event completion/interruption handling. It never visits GA6 or submits answers. Without `--publish`, it makes no GitHub calls:

```sh
cd /opt/tds-agent
sudo -u tds-agent /opt/tds-agent/.venv/bin/python -m tds_agent.cli dry-run --appearance-delay 60
```

For an unattended VM run that continues after SSH/chat closes, start it as a transient systemd service and inspect its journal later:

```sh
sudo systemd-run --unit=tds-ga6-dry-run --property=User=tds-agent --property=WorkingDirectory=/opt/tds-agent /opt/tds-agent/.venv/bin/python -m tds_agent.cli dry-run --appearance-delay 60
sudo systemctl status tds-ga6-dry-run --no-pager
sudo journalctl -u tds-ga6-dry-run -n 40 --no-pager
```

Once local detection and file verification pass, opt in to create a uniquely named **public** GitHub test repository using the protected `GITHUB_TOKEN` in `.env`, then verify its link opens:

```sh
sudo -u tds-agent /opt/tds-agent/.venv/bin/python -m tds_agent.cli dry-run --appearance-delay 5 --publish
```

Each run saves its sample and SQLite state in a unique directory under `/opt/tds-agent/data/dry-runs`. The public test repository contains only `chart-values.json`; remove the test repository from GitHub after verification if it is no longer needed.

Task text and model answers are not logged. SQLite task records and the Telegram session live below `/opt/tds-agent/data`.

## Sandbox boundaries and operational notes

- **Docker backend:** requires a working Docker daemon. Each run uses a non-root `tds-sandbox` UID, only the dedicated shared work directory as a writable mount, bridge networking, a read-only container root, no capabilities, `no-new-privileges`, 384 MiB memory/no swap, one CPU, at most 64 processes, a 30-second tool timeout, and bounded output. The installer uses a real container run, not merely `command -v docker`.
- **No-Docker backend:** model code runs under the separate `tds-sandbox` account in its own uv-managed environment and work directory. A root-owned, narrowly-scoped launcher accepts only `python` or `shell`, drops groups/UID before executing the code, sets CPU, address-space, process, file-size, open-file, and core-dump limits, caps input/output, and kills its process group on timeout. Sudoers permits the agent account to invoke only that launcher. The sandbox account cannot access the app directory, `.env`, or Telethon session.
- Both backends intentionally allow internet access for course tasks. Their environment is explicitly reduced to a small allowlist, so the agent's GitHub token and other environment secrets are not inherited. They are resource-limited OS/container sandboxes, not a defense against kernel vulnerabilities or a malicious VPS administrator. Review tasks and host security; do not put unrelated secrets in the sandbox work directory.
- A send is marked as in-flight before its network call. If the process crashes during an ambiguous Telegram send, that task is not automatically replayed to avoid sending the same answer twice; check Saved Messages and the bot before manually retrying.
- Task deadlines are parsed from phrases such as `within 10 minutes` and explicit `Deadline: 13 Dec, 05:56 am IST` timestamps (IST, UTC, or GMT). A date without a year is interpreted in the current year; absent a recognizable deadline, a 10-minute window is assumed. The worker stops accepting a task near its deadline and also applies `TASK_MAX_SECONDS`.
- **Task-trigger filtering limitation:** every new message from `@tdsiitmbot` that is not a reply to a recorded outgoing answer is treated as a task candidate. This includes non-task bot replies triggered manually by the user; the agent does not currently filter by task format or by what caused the bot to send it. Messages sent by the user or P2 group do not start tasks.
- Set `MAX_REVIEW_REJECTIONS`, `MAX_CORRECTIONS`, `MAX_TOOL_CALLS`, and `TASK_MAX_SECONDS` in `.env` to tune bounds. Tool calls use code from the model and can access the internet; the execution environment is not a trusted computer.

## Development and tests

Use uv only:

```sh
uv sync --frozen
uv run pytest
```

Tests use fake Telegram/model interfaces and a fake sandbox for the sample task; they cover correct hashing and send flow, reviewer rejection and correction, transient model API failure retry, duplicate task IDs, group prompt injection, and both production backend command configurations. The production backends are tested for real by the Linux installer when available; the tests do not claim a simulated container or user account is a real isolation test.

To run one real task through the configured model, reviewer, sandbox, and Telegram account without contacting `@tdsiitmbot`, use the one-shot test command on the VM:

```sh
sudo systemctl stop tds-agent
sudo -H -u tds-agent sh -c 'cd /opt/tds-agent && /opt/tds-agent/.venv/bin/python -m tds_agent.cli telegram-test --task "Compute 2 + 2 and report the result."'
sudo systemctl start tds-agent
```

Stop the service first so it releases the shared Telethon session. The test uses the configured models and sandbox, disables GitHub publishing, redirects every Telegram destination to your account's Saved Messages, and stores task state in a separate `*.telegram-test.sqlite3` database. It tests a manually supplied task and outbound Telegram delivery; it does not test the live bot-message listener. The sandbox workspace is still the configured shared workspace.

## Verification report for this delivery

The authoring environment for this delivery was Windows. An Ubuntu 22.04 WSL installer attempt updated apt metadata and upgraded Git/CA certificates, then stopped at uv bootstrap because the installer did not follow the download redirect; redirect handling has since been fixed, but WSL was not modified further. No app, service, or sandbox was installed there. Docker's daemon was unavailable. No end-to-end VPS installer or production sandbox run completed; use the installer and `doctor` checks on the target cloud server before relying on it.

| Platform/backend | Real test in this environment | Simulated/automated test | Status |
|---|---|---|---|
| Windows development environment | `uv sync --frozen`, `uv run pytest` (9 tests), and `uv lock --check` passed on Python 3.14 | Fake Telegram/model and backend command-shape tests | Tested for development only |
| Ubuntu 22.04 WSL | Installer began; apt updated and upgraded Git/CA certificates, then uv bootstrap failed before app install | None for installer/backend | Partial only; not an end-to-end test |
| Debian | No | Installer logic only | Not tested |
| Fedora / RHEL-compatible | No | Installer logic only | Not tested |
| Alpine | No | Installer logic only | Not tested |
| Arch | No | Installer logic only | Not tested |
| openSUSE | No | Installer logic only | Not tested |
| Docker backend | No real daemon/container | Docker argument/limit tests | Not tested for real |
| Separate-user backend | No Linux users/sudo/cgroups | Runner invocation and code-path tests | Not tested for real |
| x86_64 / arm64 | No Linux architecture images | Dependencies are platform-resolved by uv lock | Not tested |

Never treat an untested row as a supported working installation merely because the package manager is detected.
