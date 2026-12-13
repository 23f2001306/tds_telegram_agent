#!/bin/sh
set -eu

APP_USER=tds-agent
RUNNER_USER=tds-sandbox
SHARE_GROUP=tds-share
RUNNER_HOME=/var/lib/tds-agent-sandbox
APP_DIR=/opt/tds-agent

getent group "$SHARE_GROUP" >/dev/null || groupadd --system "$SHARE_GROUP"
getent group "$RUNNER_USER" >/dev/null || groupadd --system "$RUNNER_USER"
NOLOGIN=$(command -v nologin || echo /bin/false)
id "$APP_USER" >/dev/null 2>&1 || useradd --system --home-dir "$APP_DIR" --shell "$NOLOGIN" "$APP_USER"
getent group "$RUNNER_USER" >/dev/null || groupadd --system "$RUNNER_USER"
id "$RUNNER_USER" >/dev/null 2>&1 || useradd --system --gid "$RUNNER_USER" --home-dir "$RUNNER_HOME" --shell "$NOLOGIN" "$RUNNER_USER"
usermod -a -G "$SHARE_GROUP" "$APP_USER"
usermod -a -G "$SHARE_GROUP" "$RUNNER_USER"
install -d -o "$RUNNER_USER" -g "$SHARE_GROUP" -m 0710 "$RUNNER_HOME"
install -d -o "$RUNNER_USER" -g "$RUNNER_USER" -m 0750 "$RUNNER_HOME/home"
install -d -o "$RUNNER_USER" -g "$SHARE_GROUP" -m 2770 "$RUNNER_HOME/work"
install -d -o "$RUNNER_USER" -g "$SHARE_GROUP" -m 2770 "$RUNNER_HOME/watch"
install -o root -g root -m 0755 "$APP_DIR/scripts/tds-sandbox-run" /usr/local/bin/tds-sandbox-run
install -d -o "$RUNNER_USER" -g "$RUNNER_USER" -m 0750 "$RUNNER_HOME/project"
install -o "$RUNNER_USER" -g "$RUNNER_USER" -m 0644 "$APP_DIR/pyproject.toml" "$APP_DIR/uv.lock" "$RUNNER_HOME/project/"
runuser -u "$RUNNER_USER" -- env UV_PYTHON_INSTALL_DIR=/opt/uv-python UV_CACHE_DIR="$RUNNER_HOME/.cache/uv" uv sync --frozen --no-dev --no-install-project --directory "$RUNNER_HOME/project"
printf '%s ALL=(root) NOPASSWD: /usr/local/bin/tds-sandbox-run\n' "$APP_USER" > /etc/sudoers.d/tds-agent-sandbox
chmod 0440 /etc/sudoers.d/tds-agent-sandbox
visudo -cf /etc/sudoers.d/tds-agent-sandbox >/dev/null
runuser -u "$APP_USER" -- sudo -n /usr/local/bin/tds-sandbox-run python 10 <<'PY'
print("sandbox-ready")
PY
HASH=$(runuser -u "$APP_USER" -- sudo -n /usr/local/bin/tds-sandbox-run python 10 <<'PY'
from pathlib import Path
Path("sample.txt").write_bytes(b"Practice task SDPD5kLZyfP_3q96")
import subprocess
result = subprocess.run(["git", "hash-object", "sample.txt"], capture_output=True, text=True)
print(result.stdout.strip())
if result.returncode:
    raise SystemExit(result.returncode)
PY
)
if [ "$HASH" != "e34a81adf23a4e523e93c361efd06ea4b91685f1" ]; then
    echo "Unprivileged-user sandbox hash test failed; refusing to select it." >&2
    exit 1
fi
test "$(runuser -u "$APP_USER" -- sudo -n /usr/local/bin/tds-sandbox-run python 10 <<'PY'
import os
try:
    os.open("/opt/tds-agent/.env", os.O_RDONLY)
except PermissionError:
    print("blocked")
except FileNotFoundError:
    raise SystemExit(3)
else:
    raise SystemExit(4)
PY
)" = "blocked" || { echo "Sandbox can read the agent .env; refusing to select it." >&2; exit 1; }
echo "Unprivileged-user sandbox real hash and isolation tests passed."
