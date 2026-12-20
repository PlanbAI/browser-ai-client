#!/bin/sh
set -eu
umask 077
if [ "${GATEWAY_LOCKED:-}" != 1 ]; then
    export GATEWAY_LOCKED=1
    exec flock --no-fork --nonblock /data/gateway.lock "$0" "$@"
fi
export DISPLAY=:99
xp= wm= vp= wp= bp=
cleanup() {
    if [ -n "$bp" ]; then kill -TERM "$bp" 2>/dev/null || true; wait "$bp" 2>/dev/null || true; fi
    for p in "$wp" "$vp" "$wm" "$xp"; do if [ -n "$p" ]; then kill "$p" 2>/dev/null || true; wait "$p" 2>/dev/null || true; fi; done
    rm -f /tmp/vnc-password
}
trap cleanup EXIT
trap 'exit 143' TERM INT
Xvfb :99 -screen 0 1280x800x24 -nolisten tcp & xp=$!
sleep 1
kill -0 "$xp"
case "${1:-}" in
  api)
    if [ -n "${GATEWAY_TLS_CERT:-}" ] || [ -n "${GATEWAY_TLS_KEY:-}" ]; then
      : "${GATEWAY_TLS_CERT:?Set both GATEWAY_TLS_CERT and GATEWAY_TLS_KEY}"
      : "${GATEWAY_TLS_KEY:?Set both GATEWAY_TLS_CERT and GATEWAY_TLS_KEY}"
      python -m uvicorn gateway.api:create_app --factory --host 0.0.0.0 --port 8000 --workers 1 --no-access-log --limit-concurrency 32 --ws-max-size 37748736 --ssl-certfile "$GATEWAY_TLS_CERT" --ssl-keyfile "$GATEWAY_TLS_KEY" & bp=$!
    else
      python -m uvicorn gateway.api:create_app --factory --host 0.0.0.0 --port 8000 --workers 1 --no-access-log --limit-concurrency 32 --ws-max-size 37748736 & bp=$!
    fi
    ;;
  login)
    : "${LOGIN_PROVIDER:?Set LOGIN_PROVIDER}"
    : "${VNC_PASSWORD:?Set a VNC password for the login service}"
    openbox & wm=$!
    x11vnc -storepasswd "$VNC_PASSWORD" /tmp/vnc-password >/dev/null
    x11vnc -display :99 -localhost -rfbport 5900 -rfbauth /tmp/vnc-password -forever -shared -quiet & vp=$!
    websockify --web=/usr/share/novnc 6080 127.0.0.1:5900 & wp=$!
    python -m gateway.login "$LOGIN_PROVIDER" & bp=$!
    ;;
  *) echo 'Expected api or login' >&2; exit 2;;
esac
wait "$bp"
