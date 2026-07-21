#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
PROJECT_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd -P)
MODE_SOURCE="$PROJECT_ROOT/deploy/cameraq-mode"
CONFIG_SOURCE="$PROJECT_ROOT/deploy/network-mode.conf"
VERIFY_SOURCE="$PROJECT_ROOT/deploy/verify-network-mode.sh"
LOGROTATE_SOURCE="$PROJECT_ROOT/deploy/cameraq-network-mode.logrotate"
TRANSITION_UNIT_SOURCE="$PROJECT_ROOT/systemd/cameraq-network-transition@.service"
ROLLBACK_UNIT_SOURCE="$PROJECT_ROOT/systemd/cameraq-network-rollback.service"
BOOT_UNIT_SOURCE="$PROJECT_ROOT/systemd/cameraq-network-boot.service"
DOC_MODES_SOURCE="$PROJECT_ROOT/docs/NETWORK_MODES.md"
DOC_RECOVERY_SOURCE="$PROJECT_ROOT/docs/NETWORK_RECOVERY.md"

MODE_DESTINATION="/usr/local/sbin/cameraq-mode"
CONFIG_DESTINATION="/etc/cameraq/network-mode.conf"
TRANSITION_UNIT_DESTINATION="/etc/systemd/system/cameraq-network-transition@.service"
ROLLBACK_UNIT_DESTINATION="/etc/systemd/system/cameraq-network-rollback.service"
BOOT_UNIT_DESTINATION="/etc/systemd/system/cameraq-network-boot.service"
LOGROTATE_DESTINATION="/etc/logrotate.d/cameraq-network-mode"
DOC_DIR="/usr/local/share/doc/cameraq"
LOG_FILE="/var/log/cameraq-network-mode.log"
STATE_DIR="/var/lib/cameraq-network-mode"
BACKUP_ROOT="/var/backups/cameraq-network-mode"
DRY_RUN=0
UNINSTALL=0

usage() {
    cat <<'EOF'
Usage: sudo deploy/install-network-mode.sh [--dry-run]
       sudo deploy/install-network-mode.sh --uninstall

Install the cameraQ dual-network mode utility without changing the active network.

Options:
  --dry-run    Validate and print the installation plan without changing anything.
  --uninstall  Remove installed utility files and units. Profiles/config/logs are kept.
  -h, --help   Show this help text.
EOF
}

fail() {
    printf 'cameraQ network-mode installation failed: %s\n' "$*" >&2
    exit 1
}

while (($# > 0)); do
    case "$1" in
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        --uninstall)
            UNINSTALL=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            usage >&2
            exit 2
            ;;
    esac
done

((DRY_RUN == 0 || UNINSTALL == 0)) || fail "--dry-run and --uninstall cannot be combined"

config_value() {
    local key=$1
    local path=$2
    local line
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" == "$key="* ]] || continue
        printf '%s\n' "${line#*=}"
        return 0
    done < "$path"
    return 1
}

require_source_asset() {
    [[ -f "$1" ]] || fail "missing repository asset: $1"
}

for source_asset in \
    "$MODE_SOURCE" "$CONFIG_SOURCE" "$VERIFY_SOURCE" "$LOGROTATE_SOURCE" \
    "$TRANSITION_UNIT_SOURCE" "$ROLLBACK_UNIT_SOURCE" "$BOOT_UNIT_SOURCE" \
    "$DOC_MODES_SOURCE" "$DOC_RECOVERY_SOURCE"; do
    require_source_asset "$source_asset"
done

bash "$VERIFY_SOURCE" --source-only || fail "repository deployment assets did not pass validation"

for command_name in bash nmcli systemctl systemd-run flock curl getent ip iw ss \
    dnsmasq nginx install cp date mktemp; do
    command -v "$command_name" >/dev/null 2>&1 || \
        fail "required command is not installed: $command_name"
done

if ((UNINSTALL == 0)); then
    config_for_validation=$CONFIG_SOURCE
    [[ -r "$CONFIG_DESTINATION" ]] && config_for_validation=$CONFIG_DESTINATION
    bash "$MODE_SOURCE" __validate-config "$config_for_validation" || \
        fail "network-mode configuration is invalid: $config_for_validation"
    dev_connection=$(config_value DEV_CONNECTION "$config_for_validation")
    field_connection=$(config_value FIELD_CONNECTION "$config_for_validation")
    nmcli -g connection.id connection show "$dev_connection" >/dev/null 2>&1 || \
        fail "Development NetworkManager profile does not exist: $dev_connection"
    nmcli -g connection.id connection show "$field_connection" >/dev/null 2>&1 || \
        fail "Field NetworkManager profile does not exist: $field_connection"
fi

if ((DRY_RUN == 1)); then
    printf '\nDry run passed. No files, services, profiles, or network connections were changed.\n'
    printf 'Would install: %s\n' "$MODE_DESTINATION"
    printf 'Would preserve if present: %s\n' "$CONFIG_DESTINATION"
    printf 'Would install units under /etc/systemd/system and enable only cameraq-network-boot.service.\n'
    printf 'Would not start a transition or switch the active connection.\n'
    exit 0
fi

((EUID == 0)) || fail "run this installer as root (use sudo), or use --dry-run"

backup_path() {
    local source_path=$1
    local relative_path
    if [[ -e "$source_path" || -L "$source_path" ]]; then
        relative_path=${source_path#/}
        install -d -o root -g root -m 0700 "$backup_dir/$(dirname -- "$relative_path")"
        cp -a "$source_path" "$backup_dir/$relative_path"
    fi
}

backup_stamp=$(date -u +%Y%m%dT%H%M%SZ)
install -d -o root -g root -m 0700 "$BACKUP_ROOT"
backup_dir=$(mktemp -d "$BACKUP_ROOT/$backup_stamp.XXXXXX")
chown root:root "$backup_dir"
chmod 0700 "$backup_dir"

for managed_path in \
    "$MODE_DESTINATION" \
    /usr/local/sbin/cameraq-dev \
    /usr/local/sbin/cameraq-field \
    "$TRANSITION_UNIT_DESTINATION" \
    "$ROLLBACK_UNIT_DESTINATION" \
    "$BOOT_UNIT_DESTINATION" \
    "$LOGROTATE_DESTINATION" \
    "$DOC_DIR/NETWORK_MODES.md" \
    "$DOC_DIR/NETWORK_RECOVERY.md"; do
    backup_path "$managed_path"
done

if ((UNINSTALL == 1)); then
    if systemctl is-active --quiet \
        cameraq-network-transition@dev.service \
        cameraq-network-transition@field.service \
        cameraq-network-rollback.service \
        cameraq-network-rollback-trigger.service 2>/dev/null; then
        fail "a cameraQ network transition or rollback is active; wait for it before uninstalling"
    fi
    systemctl disable cameraq-network-boot.service >/dev/null 2>&1 || true
    rm -f \
        "$MODE_DESTINATION" \
        "$TRANSITION_UNIT_DESTINATION" \
        "$ROLLBACK_UNIT_DESTINATION" \
        "$BOOT_UNIT_DESTINATION" \
        "$LOGROTATE_DESTINATION" \
        "$DOC_DIR/NETWORK_MODES.md" \
        "$DOC_DIR/NETWORK_RECOVERY.md"
    for alias_path in /usr/local/sbin/cameraq-dev /usr/local/sbin/cameraq-field; do
        if [[ -L "$alias_path" && "$(readlink "$alias_path")" == cameraq-mode ]]; then
            rm -f "$alias_path"
        fi
    done
    systemctl daemon-reload
    printf 'cameraq-mode was uninstalled. Backup: %s\n' "$backup_dir"
    printf 'NetworkManager profiles, %s, logs, and desired-mode state were preserved.\n' \
        "$CONFIG_DESTINATION"
    exit 0
fi

install -d -o root -g root -m 0755 /usr/local/sbin /etc/cameraq /etc/systemd/system \
    /etc/logrotate.d "$DOC_DIR" "$STATE_DIR"
install -o root -g root -m 0755 "$MODE_SOURCE" "$MODE_DESTINATION"
ln -sfn cameraq-mode /usr/local/sbin/cameraq-dev
ln -sfn cameraq-mode /usr/local/sbin/cameraq-field

if [[ ! -e "$CONFIG_DESTINATION" ]]; then
    install -o root -g root -m 0644 "$CONFIG_SOURCE" "$CONFIG_DESTINATION"
    printf 'Installed default configuration: %s\n' "$CONFIG_DESTINATION"
else
    printf 'Preserved existing configuration: %s\n' "$CONFIG_DESTINATION"
fi

install -o root -g root -m 0644 "$TRANSITION_UNIT_SOURCE" "$TRANSITION_UNIT_DESTINATION"
install -o root -g root -m 0644 "$ROLLBACK_UNIT_SOURCE" "$ROLLBACK_UNIT_DESTINATION"
install -o root -g root -m 0644 "$BOOT_UNIT_SOURCE" "$BOOT_UNIT_DESTINATION"
install -o root -g root -m 0644 "$LOGROTATE_SOURCE" "$LOGROTATE_DESTINATION"
install -o root -g root -m 0644 "$DOC_MODES_SOURCE" "$DOC_DIR/NETWORK_MODES.md"
install -o root -g root -m 0644 "$DOC_RECOVERY_SOURCE" "$DOC_DIR/NETWORK_RECOVERY.md"

log_group=root
getent group adm >/dev/null 2>&1 && log_group=adm
if [[ ! -e "$LOG_FILE" ]]; then
    install -o root -g "$log_group" -m 0640 /dev/null "$LOG_FILE"
else
    chown root:"$log_group" "$LOG_FILE"
    chmod 0640 "$LOG_FILE"
fi

systemctl daemon-reload
systemctl enable cameraq-network-boot.service

printf '\nInstallation complete. No network mode was changed.\n'
printf 'Backup: %s\n' "$backup_dir"
printf 'Configuration: %s\n' "$CONFIG_DESTINATION"
printf 'Log: %s\n\n' "$LOG_FILE"
"$MODE_DESTINATION" verify
