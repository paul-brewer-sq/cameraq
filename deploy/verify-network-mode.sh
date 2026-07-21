#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
PROJECT_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd -P)
SOURCE_ONLY=0
INSTALLED_ONLY=0
PASS_COUNT=0
WARN_COUNT=0
FAIL_COUNT=0

usage() {
    cat <<'EOF'
Usage: deploy/verify-network-mode.sh [--source-only|--installed-only]

Perform non-destructive validation of the network-mode deployment assets. By default,
the installed cameraq-mode preflight is also run when the utility is installed.

Options:
  --source-only     Validate repository assets only.
  --installed-only  Run only the installed cameraq-mode verify command.
  -h, --help        Show this help text.
EOF
}

report() {
    local level=$1
    local label=$2
    local detail=$3
    case "$level" in
        PASS) ((PASS_COUNT += 1)) ;;
        WARN) ((WARN_COUNT += 1)) ;;
        FAIL) ((FAIL_COUNT += 1)) ;;
    esac
    printf '%-4s  %-24s %s\n' "$level" "$label" "$detail"
}

while (($# > 0)); do
    case "$1" in
        --source-only)
            SOURCE_ONLY=1
            shift
            ;;
        --installed-only)
            INSTALLED_ONLY=1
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

if ((SOURCE_ONLY == 1 && INSTALLED_ONLY == 1)); then
    printf 'Choose only one of --source-only or --installed-only.\n' >&2
    exit 2
fi

validate_source() {
    local asset
    local verify_output
    local unexpected_output
    local verify_line
    local -a required_assets=(
        deploy/cameraq-mode
        deploy/network-mode.conf
        deploy/install-network-mode.sh
        deploy/verify-network-mode.sh
        deploy/cameraq-network-mode.logrotate
        systemd/cameraq-network-transition@.service
        systemd/cameraq-network-rollback.service
        systemd/cameraq-network-boot.service
        docs/NETWORK_MODES.md
        docs/NETWORK_RECOVERY.md
    )

    for asset in "${required_assets[@]}"; do
        if [[ -f "$PROJECT_ROOT/$asset" ]]; then
            report PASS "$asset" "present"
        else
            report FAIL "$asset" "missing"
        fi
    done

    for asset in \
        "$PROJECT_ROOT/deploy/cameraq-mode" \
        "$PROJECT_ROOT/deploy/install-network-mode.sh" \
        "$PROJECT_ROOT/deploy/verify-network-mode.sh"; do
        if bash -n "$asset"; then
            report PASS "$(basename "$asset") syntax" "valid Bash"
        else
            report FAIL "$(basename "$asset") syntax" "invalid Bash"
        fi
    done

    if bash "$PROJECT_ROOT/deploy/cameraq-mode" __validate-config \
        "$PROJECT_ROOT/deploy/network-mode.conf" >/dev/null; then
        report PASS "default configuration" "valid"
    else
        report FAIL "default configuration" "invalid"
    fi

    if command -v systemd-analyze >/dev/null 2>&1; then
        if verify_output=$(systemd-analyze verify \
            "$PROJECT_ROOT/systemd/cameraq-network-transition@.service" \
            "$PROJECT_ROOT/systemd/cameraq-network-rollback.service" \
            "$PROJECT_ROOT/systemd/cameraq-network-boot.service" 2>&1); then
            report PASS "systemd units" "systemd-analyze verification passed"
        elif [[ "$verify_output" == *"Operation not permitted"* ]]; then
            report WARN "systemd units" "sandbox prevented systemd-analyze verification"
        else
            unexpected_output=""
            while IFS= read -r verify_line; do
                if [[ "$verify_line" == *"Command /usr/local/sbin/cameraq-mode is not executable: No such file or directory" ]]; then
                    continue
                fi
                unexpected_output+="$verify_line"$'\n'
            done <<< "$verify_output"
            if [[ -z "$unexpected_output" ]]; then
                report PASS "systemd units" \
                    "unit syntax is valid (installed executable is not present yet)"
            else
                report FAIL "systemd units" "systemd-analyze verification failed"
                printf '%s' "$unexpected_output" >&2
            fi
        fi
    else
        report WARN "systemd units" "systemd-analyze is unavailable"
    fi

    if grep -ERn 'cameraQ123|802-11-wireless-security\.psk[[:space:]]*=' \
        "$PROJECT_ROOT/deploy/cameraq-mode" \
        "$PROJECT_ROOT/deploy/network-mode.conf" \
        "$PROJECT_ROOT/systemd" >/dev/null 2>&1; then
        report FAIL "secret handling" "a hotspot password appears in executable/config/unit assets"
    else
        report PASS "secret handling" "no hotspot password is duplicated in executable/config/unit assets"
    fi
}

validate_installed() {
    if [[ -x /usr/local/sbin/cameraq-mode ]]; then
        report PASS "installed utility" "/usr/local/sbin/cameraq-mode is executable"
        if /usr/local/sbin/cameraq-mode verify; then
            report PASS "installed preflight" "cameraq-mode verify passed"
        else
            report FAIL "installed preflight" "cameraq-mode verify reported failures"
        fi
    else
        report FAIL "installed utility" "cameraq-mode is not installed"
    fi
}

printf 'cameraQ network-mode deployment verification (no changes will be made)\n\n'
if ((INSTALLED_ONLY == 0)); then
    validate_source
fi
if ((SOURCE_ONLY == 0)); then
    if [[ -x /usr/local/sbin/cameraq-mode || INSTALLED_ONLY -eq 1 ]]; then
        printf '\nInstalled preflight\n'
        validate_installed
    else
        report WARN "installed preflight" "utility is not installed; source validation only"
    fi
fi

printf '\nSummary: %d PASS, %d WARN, %d FAIL\n' "$PASS_COUNT" "$WARN_COUNT" "$FAIL_COUNT"
((FAIL_COUNT == 0))
