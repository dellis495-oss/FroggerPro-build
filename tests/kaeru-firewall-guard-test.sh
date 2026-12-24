#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Exercise mode guard verification and restoration without changing host or phone rules.
set -euo pipefail

test_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
controller="${MODES_DIR:-$test_dir/../../device/nothing/FroggerPro/security-modes}/kaeru-mode.sh"
[[ -r $controller ]] || { echo "Missing $controller" >&2; exit 1; }
source <(sed -n '/^guard_chain_active() {/,/^# Inbound unsolicited/{ /^# Inbound unsolicited/!p; }' "$controller")

print_rules() {
    local hook=$1
    case "$hook" in
        INPUT)
            printf '%s\n' '-P INPUT ACCEPT'
            if [[ ${first_rule:-guard} == accept ]]; then
                printf '%s\n' '-A INPUT -j ACCEPT'
            fi
            printf '%s\n' "-A INPUT -j ${input_chain:-KAERU_HARDENED_IN}"
            ;;
        OUTPUT)
            printf '%s\n' '-P OUTPUT ACCEPT' "-A OUTPUT -j ${output_chain:-KAERU_DARK_OUT}"
            ;;
        KAERU_HARDENED_IN|KAERU_DARK_OUT|KAERU_AIRGAP_IN|KAERU_AIRGAP_OUT)
            printf '%s\n' "-N $hook"
            if [[ ${terminal_rule:-drop} == drop ]]; then
                printf '%s\n' "-A $hook -j DROP"
            fi
            ;;
        *) return 1 ;;
    esac
}

iptables() { print_rules "$3"; }
ip6tables() { [[ ${ipv6_available:-yes} == yes ]] && print_rules "$3"; }

expect_inactive() {
    if guard_rules_active "$1"; then
        printf 'Incorrectly reported an active %s guard\n' "$1" >&2
        exit 1
    fi
}

guard_rules_active hardened
guard_rules_active dark_tor
input_chain=KAERU_AIRGAP_IN output_chain=KAERU_AIRGAP_OUT guard_rules_active lab_airgap
ipv6_available=no expect_inactive hardened
first_rule=accept expect_inactive hardened
terminal_rule=missing expect_inactive hardened
output_chain=KAERU_AIRGAP_OUT expect_inactive dark_tor

MODE_FILE=$(mktemp)
trap 'rm -f -- "$MODE_FILE"' EXIT
fw_hardened_on() { printf '%s\n' hardened; }
fw_tor_guard() { [[ $1 == on ]] && printf '%s\n' dark; }
fw_clear_all() { printf '%s\n' clear; }
for mode in hardened dark ops lab rf; do
    printf '%s\n' "$mode" > "$MODE_FILE"
    expected=clear
    case "$mode" in hardened|dark) expected=$mode ;; esac
    [[ $(restore_posture_guard) == "$expected" ]]
done

printf '%s\n' 'PASS: dual-stack guard rules, incomplete rule detection and posture restoration'
