from __future__ import annotations

import argparse
import asyncio
import logging
import time
from dataclasses import replace
from pathlib import Path

from .agent import TaskAgent
from .config import Config
from .doctor import print_doctor
from .dry_run import run_dry_run
from .model import Model
from .sandbox import DockerSandbox, Sandbox, UserSandbox
from .store import TaskStore
from .telegram import TelegramGateway, create_client, list_groups, run_service, sign_in
from .watcher import run_watch_login, run_watcher


def _sandbox(config: Config, workdir: Path | None = None) -> Sandbox:
    selected_file = Path("/etc/tds-agent/backend")
    selected = selected_file.read_text().strip() if selected_file.is_file() else config.sandbox_backend
    workspace = workdir or config.sandbox_workdir
    if selected == "docker":
        import grp
        import pwd

        runner_uid = pwd.getpwnam("tds-sandbox").pw_uid
        share_gid = grp.getgrnam("tds-share").gr_gid
        return DockerSandbox(config.docker_image, workspace, f"{runner_uid}:{share_gid}")
    if selected == "user":
        return UserSandbox(workspace)
    raise RuntimeError("No tested sandbox backend selected; run sudo ./install.sh and inspect its isolation test.")


async def _run(config: Config, *, test_task: str | None = None) -> None:
    test_mode = test_task is not None
    if test_mode:
        database_path = config.database_path
        config = replace(
            config,
            database_path=database_path.with_name(
                f"{database_path.stem}.telegram-test{database_path.suffix}"
            ),
            github_token="",
        )
    client = create_client(config)
    gateway = TelegramGateway(
        client,
        "me" if test_mode else None,
        "me" if test_mode else None,
        config.sandbox_workdir,
        test_mode=test_mode,
    )
    model = Model(config.base_url, config.api_key, config.model, config.reviewer_model)
    sandbox = _sandbox(config)
    store = TaskStore(config.database_path)
    agent = TaskAgent(config, gateway, model, sandbox, store)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise RuntimeError(
                "Telegram is not signed in; run `python -m tds_agent.cli sign-in` interactively first."
            )
        if test_task is None:
            await run_service(config, agent, gateway)
        else:
            task_id = time.time_ns()
            if not await agent.start_task(task_id, test_task):
                raise RuntimeError("Could not start the Telegram test task.")
            await asyncio.gather(agent.active[task_id])
            if store.status(task_id) != "done":
                logging.getLogger(__name__).error(
                    "Telegram test task failed; check Saved Messages and service logs."
                )
                raise SystemExit(1)
    finally:
        await client.disconnect()
        await model.close()
        await sandbox.close()
        store.close()


async def _doctor(config: Config) -> bool:
    client = create_client(config)
    model = Model(config.base_url, config.api_key, config.model, config.reviewer_model)
    sandbox = _sandbox(config)
    try:
        return await print_doctor(config, client, model, sandbox)
    finally:
        await model.close()
        await sandbox.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="tds-agent")
    parser.add_argument(
        "command",
        choices=[
            "run", "sign-in", "list-groups", "doctor", "watch", "watch-login", "dry-run",
            "telegram-test",
        ],
    )
    parser.add_argument("--appearance-delay", type=int, default=10)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--task", help="Task text for the one-shot Telegram Saved Messages test")
    args = parser.parse_args()
    if args.command == "telegram-test" and not (args.task and args.task.strip()):
        parser.error("telegram-test requires a non-empty --task")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        config = Config.from_env(require_telegram=args.command not in {"watch", "watch-login", "dry-run"})
        if args.command in {"run", "doctor", "telegram-test"}:
            config.require_runtime()
        if args.command == "sign-in":
            asyncio.run(sign_in(config))
        elif args.command == "list-groups":
            asyncio.run(list_groups(config))
        elif args.command == "doctor":
            if not asyncio.run(_doctor(config)):
                raise SystemExit(1)
        elif args.command == "watch":
            config.require_watcher()
            asyncio.run(run_watcher(config, lambda workdir: _sandbox(config, workdir)))
        elif args.command == "watch-login":
            config.require_watch_url()
            asyncio.run(run_watch_login(config))
        elif args.command == "dry-run":
            asyncio.run(
                run_dry_run(
                    config,
                    appearance_delay_seconds=args.appearance_delay,
                    publish=args.publish,
                )
            )
        elif args.command == "telegram-test":
            asyncio.run(_run(config, test_task=args.task))
        else:
            asyncio.run(_run(config))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
