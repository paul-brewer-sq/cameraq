#!/bin/sh
set -eu

SERVICE_NAME="cameraq.service"
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
PROJECT_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd -P)
TEMPLATE_PATH="$PROJECT_ROOT/deploy/cameraq.service"
UNIT_PATH="/etc/systemd/system/$SERVICE_NAME"
SERVICE_USER=""
START_SERVICE=1

usage() {
    cat <<'EOF'
Usage: ./scripts/install-service.sh [--user USER] [--no-start]

Install and enable cameraQ as a system service for the current checkout.

Options:
  --user USER  Run cameraQ as USER instead of the invoking non-root user.
  --no-start   Enable cameraQ at boot without starting it immediately.
  -h, --help   Show this help text.
EOF
}

fail() {
    printf 'cameraQ service installation failed: %s\n' "$*" >&2
    exit 1
}

run_as_root() {
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    else
        sudo "$@"
    fi
}

escape_service_value() {
    # Escape a validated value for use as a sed replacement.
    printf '%s' "$1" | sed \
        -e 's/\\/\\\\/g' \
        -e 's/[&|]/\\&/g'
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --user)
            [ "$#" -ge 2 ] || fail "--user requires a value"
            SERVICE_USER=$2
            shift 2
            ;;
        --no-start)
            START_SERVICE=0
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            fail "unknown option: $1"
            ;;
    esac
done

if [ -z "$SERVICE_USER" ]; then
    if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
        SERVICE_USER=$SUDO_USER
    else
        SERVICE_USER=$(id -un)
    fi
fi

[ "$SERVICE_USER" != "root" ] || fail "refusing to run cameraQ as root; pass --user USER"
id "$SERVICE_USER" >/dev/null 2>&1 || fail "Linux user does not exist: $SERVICE_USER"
SERVICE_GROUP=$(id -gn "$SERVICE_USER")

[ -f "$TEMPLATE_PATH" ] || fail "service template not found: $TEMPLATE_PATH"
[ -x "$PROJECT_ROOT/run-cameraq.sh" ] || fail "run-cameraq.sh is not executable"
command -v systemctl >/dev/null 2>&1 || fail "systemctl is not installed"
command -v install >/dev/null 2>&1 || fail "install is not installed"
if [ "$(id -u)" -ne 0 ]; then
    command -v sudo >/dev/null 2>&1 || fail "sudo is required when not running as root"
fi

case "$PROJECT_ROOT" in
    *[!A-Za-z0-9_./-]*)
        fail "checkout path contains characters unsupported by the service installer: $PROJECT_ROOT"
        ;;
esac
case "$SERVICE_USER$SERVICE_GROUP" in
    *[!A-Za-z0-9_.@-]*)
        fail "service account or group contains unsupported characters"
        ;;
esac

escaped_root=$(escape_service_value "$PROJECT_ROOT")
escaped_user=$(escape_service_value "$SERVICE_USER")
escaped_group=$(escape_service_value "$SERVICE_GROUP")
temporary_unit=$(mktemp "${TMPDIR:-/tmp}/cameraq.service.XXXXXX")
trap 'rm -f "$temporary_unit"' EXIT HUP INT TERM

sed \
    -e "s|@CAMERAQ_ROOT@|$escaped_root|g" \
    -e "s|@CAMERAQ_USER@|$escaped_user|g" \
    -e "s|@CAMERAQ_GROUP@|$escaped_group|g" \
    "$TEMPLATE_PATH" > "$temporary_unit"

run_as_root install -o root -g root -m 0644 "$temporary_unit" "$UNIT_PATH"
run_as_root systemctl daemon-reload
run_as_root systemctl enable "$SERVICE_NAME"

if [ "$START_SERVICE" -eq 1 ]; then
    run_as_root systemctl restart "$SERVICE_NAME"
    sleep 1
    if ! run_as_root systemctl is-active --quiet "$SERVICE_NAME"; then
        run_as_root systemctl --no-pager --full status "$SERVICE_NAME" || true
        fail "systemd did not keep $SERVICE_NAME active"
    fi
    run_as_root systemctl --no-pager --full status "$SERVICE_NAME" || true
    printf '\ncameraQ is installed, enabled at boot, and started.\n'
else
    printf 'cameraQ is installed and enabled at boot. It was not started.\n'
fi

printf 'Unit: %s\n' "$UNIT_PATH"
printf 'Logs: sudo journalctl -u %s -f\n' "$SERVICE_NAME"
