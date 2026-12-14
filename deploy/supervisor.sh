#!/bin/sh
set -eu
cd /opt/tds-agent
PID_FILE=/opt/tds-agent/data/supervisor.pid
CHILD=
cleanup() {
    if [ -n "$CHILD" ]; then
        kill -TERM -- "-$CHILD" 2>/dev/null || true
        wait "$CHILD" 2>/dev/null || true
    fi
    rm -f "$PID_FILE"
}
trap cleanup EXIT INT TERM
echo "$$" > "$PID_FILE"
while :; do
    setsid /opt/tds-agent/.venv/bin/python -m tds_agent.cli run &
    CHILD=$!
    wait "$CHILD" || true
    CHILD=
    sleep 5
done
