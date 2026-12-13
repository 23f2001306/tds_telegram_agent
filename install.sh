#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
APP_DIR=/opt/tds-agent
LOG_DIR=/var/log

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this installer as root: sudo ./install.sh" >&2
    exit 1
fi

if command -v apt-get >/dev/null 2>&1; then
    PM=apt
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y ca-certificates curl git sudo util-linux coreutils python3 cron libatomic1
elif command -v dnf >/dev/null 2>&1; then
    PM=dnf
    dnf install -y ca-certificates curl git sudo util-linux coreutils python3 cronie
elif command -v yum >/dev/null 2>&1; then
    PM=yum
    yum install -y ca-certificates curl git sudo util-linux coreutils python3 cronie
elif command -v apk >/dev/null 2>&1; then
    PM=apk
    apk add --no-cache ca-certificates curl git sudo shadow util-linux coreutils python3 dcron
elif command -v pacman >/dev/null 2>&1; then
    PM=pacman
    pacman -Sy --noconfirm ca-certificates curl git sudo util-linux coreutils python cronie
elif command -v zypper >/dev/null 2>&1; then
    PM=zypper
    zypper --non-interactive install ca-certificates curl git sudo util-linux coreutils python3 cron
else
    echo "Unsupported system: no apt, dnf, yum, apk, pacman, or zypper found." >&2
    exit 1
fi
echo "Package manager: $PM"

if ! command -v uv >/dev/null 2>&1; then
    curl --fail --silent --show-error --location https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh
fi
command -v uv >/dev/null 2>&1 || { echo "uv installation failed." >&2; exit 1; }
UV_PYTHON_INSTALL_DIR=/opt/uv-python uv python install 3.12
chmod -R a+rX /opt/uv-python

if [ "$(awk '/MemAvailable:/ {print $2}' /proc/meminfo 2>/dev/null || echo 9999999)" -lt 1572864 ] && ! grep -q '^[^#].*\sswap\s' /etc/fstab; then
    if [ ! -e /swapfile ] && fallocate -l 1G /swapfile 2>/dev/null; then
        chmod 600 /swapfile
        if mkswap /swapfile >/dev/null 2>&1 && swapon /swapfile 2>/dev/null; then
            echo '/swapfile none swap sw 0 0' >> /etc/fstab
            echo "Added 1 GiB swap."
        else
            rm -f /swapfile
            echo "Swap unavailable; continuing without it."
        fi
    else
        echo "Swap unavailable; continuing without it."
    fi
fi

if getent group tds-agent >/dev/null 2>&1; then
    :
else
    groupadd --system tds-agent
fi
if id tds-agent >/dev/null 2>&1; then
    :
else
    NOLOGIN=$(command -v nologin || echo /bin/false)
    useradd --system --gid tds-agent --home-dir "$APP_DIR" --shell "$NOLOGIN" tds-agent
fi
install -d -o tds-agent -g tds-agent -m 0750 "$APP_DIR" "$APP_DIR/data"
if [ "$ROOT" != "$APP_DIR" ]; then
    for item in "$ROOT"/* "$ROOT"/.[!.]* "$ROOT"/..?*; do
        [ -e "$item" ] || continue
        case "$(basename "$item")" in
            .env|data|.venv|.git) continue ;;
        esac
        cp -a "$item" "$APP_DIR/"
    done
fi
chown -R tds-agent:tds-agent "$APP_DIR"
chmod 0750 "$APP_DIR"
chmod 0755 "$APP_DIR/deploy/supervisor.sh"
chmod 0600 "$APP_DIR/.env" 2>/dev/null || true
if [ ! -e "$APP_DIR/.env" ]; then
    install -o tds-agent -g tds-agent -m 0600 "$APP_DIR/.env.example" "$APP_DIR/.env"
    echo "Created $APP_DIR/.env; edit it with your Telegram and model settings before starting."
fi
install -d -o tds-agent -g tds-agent -m 0700 "$APP_DIR/data"
runuser -u tds-agent -- env UV_PYTHON_INSTALL_DIR=/opt/uv-python uv sync --frozen --directory "$APP_DIR"
if [ "$PM" = apt ]; then
    uv run --frozen --directory "$APP_DIR" playwright install-deps chromium
fi
runuser -u tds-agent -- env \
    UV_PYTHON_INSTALL_DIR=/opt/uv-python \
    PLAYWRIGHT_BROWSERS_PATH="$APP_DIR/data/ms-playwright" \
    uv run --frozen --directory "$APP_DIR" playwright install chromium

ACTIVE=none
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    if docker build --quiet -t tds-agent-sandbox:local "$APP_DIR" >/dev/null 2>&1; then
        GOT=$(docker run --rm --network bridge --memory 384m --memory-swap 384m --cpus 1 --pids-limit 64 --read-only --tmpfs /workspace:rw,nosuid,size=16m,mode=1777 -w /workspace --entrypoint /bin/sh tds-agent-sandbox:local -lc "printf 'Practice task SDPD5kLZyfP_3q96' > sample.txt && git hash-object sample.txt" 2>/dev/null || true)
        if [ "$GOT" = e34a81adf23a4e523e93c361efd06ea4b91685f1 ]; then
            ACTIVE=docker
            echo "Docker sandbox real-container test passed."
        else
            echo "Docker present but its real isolation/hash test failed."
        fi
    fi
else
    echo "Docker daemon unavailable; testing unprivileged-user sandbox."
fi

if [ "$ACTIVE" = docker ]; then
    if sh "$APP_DIR/scripts/install-docker-sandbox.sh"; then
        if getent group docker >/dev/null 2>&1; then
            usermod -a -G docker tds-agent
        else
            echo "Docker group missing; trying the separate-user backend."
            ACTIVE=none
        fi
    else
        echo "Docker sandbox integration test failed; trying the separate-user backend."
        ACTIVE=none
    fi
fi
if [ "$ACTIVE" = none ]; then
    sh "$APP_DIR/scripts/install-sandbox-runner.sh"
    ACTIVE=user
fi
install -d -m 0755 /etc/tds-agent
printf '%s\n' "$ACTIVE" > /etc/tds-agent/backend
chmod 0644 /etc/tds-agent/backend
echo "Active sandbox backend: $ACTIVE"

if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
    install -o root -g root -m 0644 "$APP_DIR/deploy/tds-agent.service" /etc/systemd/system/tds-agent.service
    install -o root -g root -m 0644 "$APP_DIR/deploy/tds-watcher.service" /etc/systemd/system/tds-watcher.service
    if [ "$ACTIVE" = docker ]; then
        sed -i 's/SupplementaryGroups=tds-share/SupplementaryGroups=tds-share docker/' /etc/systemd/system/tds-agent.service
        sed -i 's/SupplementaryGroups=tds-share/SupplementaryGroups=tds-share docker/' /etc/systemd/system/tds-watcher.service
    fi
    systemctl daemon-reload
    systemctl enable tds-agent.service
    systemctl enable tds-watcher.service
    echo "Services installed for systemd (not started; start tds-agent and tds-watcher when ready)."
elif command -v rc-update >/dev/null 2>&1 && command -v rc-service >/dev/null 2>&1; then
    RUNUSER=$(command -v runuser)
    cat > /etc/init.d/tds-agent <<'EOF'
#!/sbin/openrc-run
name="tds-agent"
command="RUNUSER_PLACEHOLDER"
command_args="-u tds-agent -- /opt/tds-agent/deploy/supervisor.sh"
command_background=true
pidfile="/run/tds-agent.pid"
output_log="/var/log/tds-agent.log"
error_log="/var/log/tds-agent.log"
EOF
    sed -i "s|RUNUSER_PLACEHOLDER|$RUNUSER|" /etc/init.d/tds-agent
    chmod 0755 /etc/init.d/tds-agent
    rc-update add tds-agent default
    echo "Service installed for OpenRC (not started until .env is configured)."
else
    RUNUSER=$(command -v runuser)
    cat > /etc/cron.d/tds-agent <<'EOF'
@reboot root RUNUSER_PLACEHOLDER -u tds-agent -- /opt/tds-agent/deploy/supervisor.sh >> /var/log/tds-agent.log 2>&1
EOF
    sed -i "s|RUNUSER_PLACEHOLDER|$RUNUSER|" /etc/cron.d/tds-agent
    chmod 0644 /etc/cron.d/tds-agent
    if command -v crond >/dev/null 2>&1; then
        crond -b 2>/dev/null || true
    elif command -v cron >/dev/null 2>&1; then
        cron 2>/dev/null || true
    fi
    echo "Cron @reboot supervisor installed (not started until .env is configured)."
fi

echo "Installation complete. Configure $APP_DIR/.env, then sign in and run doctor."
