from __future__ import annotations

import asyncio
import hashlib
import os
import shlex
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path


MAX_OUTPUT = 16_000
COMMAND_TIMEOUT = 30


@dataclass
class CommandResult:
    stdout: str
    stderr: str
    returncode: int

    def as_text(self) -> str:
        text = self.stdout
        if self.stderr:
            text += ("\n" if text else "") + "STDERR:\n" + self.stderr
        if len(text) > MAX_OUTPUT:
            text = text[:MAX_OUTPUT] + "\n[output truncated]"
        return f"exit={self.returncode}\n{text}"


class Sandbox:
    async def run(self, mode: str, code: str, timeout: int = COMMAND_TIMEOUT) -> CommandResult:
        raise NotImplementedError

    async def close(self) -> None:
        return None


async def _run_bounded(
    argv: list[str], *, cwd: Path, code: str, timeout: int, env: dict[str, str] | None = None
) -> CommandResult:
    encoded_code = code.encode()
    if len(encoded_code) > 1_000_000:
        raise ValueError("Sandbox input exceeds 1 MB")
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
        start_new_session=(os.name != "nt"),
    )
    async def drain(stream: asyncio.StreamReader) -> tuple[bytes, bool]:
        retained = bytearray()
        total = 0
        while chunk := await stream.read(4096):
            total += len(chunk)
            room = MAX_OUTPUT - len(retained)
            if room > 0:
                retained.extend(chunk[:room])
        return bytes(retained), total > MAX_OUTPUT

    stdout_task = asyncio.create_task(drain(process.stdout))
    stderr_task = asyncio.create_task(drain(process.stderr))

    async def terminate() -> None:
        if process.returncode is not None:
            return
        if os.name != "nt":
            import signal

            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        else:
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=2)
        except TimeoutError:
            if os.name != "nt":
                import signal

                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            await process.wait()

    async def feed_and_wait() -> None:
        if process.stdin:
            try:
                process.stdin.write(encoded_code)
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                process.stdin.close()
        await process.wait()

    try:
        await asyncio.wait_for(feed_and_wait(), timeout=timeout)
    except TimeoutError:
        await terminate()
        (stdout, stdout_truncated), (stderr, stderr_truncated) = await asyncio.gather(stdout_task, stderr_task)
        return CommandResult(
            stdout.decode(errors="replace") + ("\n[output truncated]" if stdout_truncated else ""),
            (stderr.decode(errors="replace") + ("\n[output truncated]" if stderr_truncated else "") + "\n[process timed out]")[:MAX_OUTPUT],
            124,
        )
    except asyncio.CancelledError:
        await terminate()
        stdout_task.cancel()
        stderr_task.cancel()
        await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)
        raise
    (stdout, stdout_truncated), (stderr, stderr_truncated) = await asyncio.gather(stdout_task, stderr_task)
    return CommandResult(
        stdout.decode(errors="replace") + ("\n[output truncated]" if stdout_truncated else ""),
        stderr.decode(errors="replace") + ("\n[output truncated]" if stderr_truncated else ""),
        process.returncode or 0,
    )


class DockerSandbox(Sandbox):
    def __init__(self, image: str, workdir: Path, user: str = "10001:10001"):
        self.image = image
        self.workdir = workdir.resolve()
        self.user = user
        self.workdir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            self.workdir.chmod(0o2770)

    async def run(self, mode: str, code: str, timeout: int = COMMAND_TIMEOUT) -> CommandResult:
        if mode not in {"python", "shell"}:
            raise ValueError("Unsupported sandbox mode")
        name = f"tds-task-{uuid.uuid4().hex[:12]}"
        entry = "python -c " + shlex.quote(code) if mode == "python" else "sh -c " + shlex.quote(code)
        argv = [
            "docker", "run", "--rm", "--name", name, "--network", "bridge", "--memory", "384m",
            "--memory-swap", "384m", "--cpus", "1", "--pids-limit", "64",
            "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
            "--user", self.user, "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--volume", f"{self.workdir}:/workspace:rw", "--workdir", "/workspace",
            self.image, entry,
        ]
        try:
            result = await _run_bounded(
                argv, cwd=self.workdir, code="", timeout=timeout,
                env={"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"},
            )
        except asyncio.CancelledError:
            await _run_bounded(
                ["docker", "rm", "--force", name], cwd=self.workdir, code="", timeout=5,
                env={"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"},
            )
            raise
        if result.returncode == 124:
            await _run_bounded(
                ["docker", "rm", "--force", name], cwd=self.workdir, code="", timeout=5,
                env={"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"},
            )
        return result


class UserSandbox(Sandbox):
    """Calls an installer-provisioned root-owned wrapper that always drops to sandbox UID."""

    def __init__(self, workdir: Path, runner: str = "/usr/local/bin/tds-sandbox-run"):
        self.workdir = workdir.resolve()
        self.workdir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            self.workdir.chmod(0o2770)
        self.runner = runner

    async def run(self, mode: str, code: str, timeout: int = COMMAND_TIMEOUT) -> CommandResult:
        if mode not in {"python", "shell"}:
            raise ValueError("Unsupported sandbox mode")
        return await _run_bounded(
            [
                "sudo", "-n", self.runner, mode, str(max(1, min(timeout, COMMAND_TIMEOUT))),
                str(self.workdir),
            ],
            cwd=self.workdir,
            code=code,
            timeout=timeout + 3,
            env={"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"},
        )


class FakeSandbox(Sandbox):
    """Test adapter; production selection never instantiates this backend."""

    def __init__(self, workdir: Path | None = None):
        self.workdir = workdir or Path(tempfile.mkdtemp(prefix="tds-fake-sandbox-"))
        self.workdir.mkdir(parents=True, exist_ok=True)

    async def run(self, mode: str, code: str, timeout: int = COMMAND_TIMEOUT) -> CommandResult:
        if mode == "python":
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-c", code, cwd=self.workdir,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
        elif mode == "shell":
            if not code.strip().startswith("git hash-object "):
                return CommandResult("", "unsupported fake shell command", 127)
            proc = await asyncio.create_subprocess_exec(
                "git", "hash-object", *shlex.split(code)[2:], cwd=self.workdir,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
        else:
            raise ValueError("Unsupported fake sandbox mode")
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except TimeoutError:
            proc.kill()
            return CommandResult("", "process timed out", 124)
        return CommandResult(
            out.decode(errors="replace")[:MAX_OUTPUT],
            err.decode(errors="replace")[:MAX_OUTPUT],
            proc.returncode or 0,
        )
