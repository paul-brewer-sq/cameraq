#!/bin/sh
set -eu

FALLBACK_CONNECTION="SpatialQ"

if [ "${1:-}" = "--fallback" ]; then
    [ "$#" -eq 2 ] || {
        printf 'Usage: sudo %s [--fallback CONNECTION]\n' "$0" >&2
        exit 1
    }
    FALLBACK_CONNECTION=$2
elif [ "$#" -ne 0 ]; then
    printf 'Usage: sudo %s [--fallback CONNECTION]\n' "$0" >&2
    exit 1
fi

[ "$(id -u)" -eq 0 ] || {
    printf 'Run this script as root (use sudo).\n' >&2
    exit 1
}

systemctl stop cameraq-ap-rollback.timer >/dev/null 2>&1 || true
/usr/local/sbin/cameraq-hotspot-rollback "$FALLBACK_CONNECTION"

