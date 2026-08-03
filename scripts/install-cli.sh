#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
PROJECT_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd -P)
TEMPLATE_PATH="$PROJECT_ROOT/deploy/cameraq"
DESTINATION="/usr/local/bin/cameraq"

fail() {
    printf 'cameraQ CLI installation failed: %s\n' "$*" >&2
    exit 1
}

run_as_root() {
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    else
        sudo "$@"
    fi
}

escape_value() {
    printf '%s' "$1" | sed \
        -e 's/\\/\\\\/g' \
        -e 's/[&|]/\\&/g'
}

[ -f "$TEMPLATE_PATH" ] || fail "launcher template not found: $TEMPLATE_PATH"
[ -f "$PROJECT_ROOT/src/cameraq/cli/main.py" ] || \
    fail "CLI package not found below project root: $PROJECT_ROOT"
command -v install >/dev/null 2>&1 || fail "install is not available"
command -v python3 >/dev/null 2>&1 || fail "python3 is not available"
if [ "$(id -u)" -ne 0 ]; then
    command -v sudo >/dev/null 2>&1 || fail "sudo is required"
fi

case "$PROJECT_ROOT" in
    *[!A-Za-z0-9_./-]*)
        fail "checkout path contains unsupported characters"
        ;;
esac

temporary_launcher=$(mktemp "${TMPDIR:-/tmp}/cameraq-cli.XXXXXX")
trap 'rm -f "$temporary_launcher"' EXIT HUP INT TERM
escaped_root=$(escape_value "$PROJECT_ROOT")
sed "s|@CAMERAQ_ROOT@|$escaped_root|g" "$TEMPLATE_PATH" > "$temporary_launcher"

run_as_root install -o root -g root -m 0755 "$temporary_launcher" "$DESTINATION"
printf 'Installed cameraQ CLI: %s\n' "$DESTINATION"
printf 'Command reference: cameraq cli\n'
