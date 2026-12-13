#!/bin/sh
set -eu

SHARE_GROUP=tds-share
RUNNER_USER=tds-sandbox
RUNNER_HOME=/var/lib/tds-agent-sandbox

getent group "$SHARE_GROUP" >/dev/null || groupadd --system "$SHARE_GROUP"
getent group "$RUNNER_USER" >/dev/null || groupadd --system "$RUNNER_USER"
if ! id "$RUNNER_USER" >/dev/null 2>&1; then
    NOLOGIN=$(command -v nologin || echo /bin/false)
    useradd --system --gid "$RUNNER_USER" --home-dir "$RUNNER_HOME" --shell "$NOLOGIN" "$RUNNER_USER"
fi
usermod -a -G "$SHARE_GROUP" "$RUNNER_USER"
usermod -a -G "$SHARE_GROUP" tds-agent
install -d -o "$RUNNER_USER" -g "$SHARE_GROUP" -m 0710 "$RUNNER_HOME"
install -d -o "$RUNNER_USER" -g "$RUNNER_USER" -m 0750 "$RUNNER_HOME/home"
install -d -o "$RUNNER_USER" -g "$SHARE_GROUP" -m 2770 "$RUNNER_HOME/work"
install -d -o "$RUNNER_USER" -g "$SHARE_GROUP" -m 2770 "$RUNNER_HOME/watch"

RUNNER_UID=$(id -u "$RUNNER_USER")
SHARE_GID=$(getent group "$SHARE_GROUP" | cut -d: -f3)
HASH=$(docker run --rm --network bridge --memory 384m --memory-swap 384m --cpus 1 --pids-limit 64 --read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m --user "$RUNNER_UID:$SHARE_GID" --cap-drop ALL --security-opt no-new-privileges --volume "$RUNNER_HOME/work:/workspace:rw" --workdir /workspace --entrypoint python tds-agent-sandbox:local -c "from pathlib import Path; Path('sample.txt').write_bytes(b'Practice task SDPD5kLZyfP_3q96'); import subprocess; r=subprocess.run(['git','hash-object','sample.txt'],capture_output=True,text=True); print(r.stdout.strip()); raise SystemExit(r.returncode)" 2>/dev/null)
if [ "$HASH" != "e34a81adf23a4e523e93c361efd06ea4b91685f1" ]; then
    echo "Docker sandbox real-container hash test failed; refusing to select it." >&2
    exit 1
fi
echo "Docker sandbox real-container hash test passed."
