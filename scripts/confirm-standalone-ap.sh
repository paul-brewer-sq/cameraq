#!/bin/sh
set -eu

AP_CONNECTION="cameraQ-Hotspot"

[ "$(id -u)" -eq 0 ] || {
    printf 'Run this script as root (use sudo).\n' >&2
    exit 1
}

nmcli connection modify "$AP_CONNECTION" connection.autoconnect yes
systemctl stop cameraq-ap-rollback.timer >/dev/null 2>&1 || true
systemctl reset-failed cameraq-ap-rollback.service >/dev/null 2>&1 || true

if [ "$(nmcli -g GENERAL.CONNECTION device show wlan0)" = "$AP_CONNECTION" ]; then
    systemctl start cameraq-dhcp.service
fi

printf 'Hotspot confirmed; the automatic rollback timer is cancelled.\n'

