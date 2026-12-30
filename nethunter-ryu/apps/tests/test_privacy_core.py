# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_casebook as casebook  # noqa: E402
import kaeru_privacy_core as priv  # noqa: E402


def _hardened_snapshot():
    return priv.capture_linux_posture_snapshot(
        timestamp_utc="2026-12-30T10:00:00Z",
        ss_output="",
        sshd_config_text="PermitRootLogin no\nPasswordAuthentication no\n",
        suid_binaries=["/usr/bin/sudo"],
        firewall_active=True,
        sysctls={
            "kernel.kptr_restrict": 2,
            "kernel.dmesg_restrict": 1,
            "kernel.yama.ptrace_scope": 1,
            "kernel.unprivileged_bpf_disabled": 1,
            "kernel.randomize_va_space": 2,
        },
    )


def test_kpa1_snapshot_score_and_canonical_json():
    snap = _hardened_snapshot()
    assert snap["format"] == "KPA1"
    assert snap["platform"] == "linux"
    assert snap["score"] == 100
    text = priv.serialize_posture_snapshot(snap)
    assert list(json.loads(text).keys()) == sorted(json.loads(text).keys())
    parsed = priv.parse_posture_snapshot(text)
    assert parsed == snap


def test_linux_posture_drift_alerts():
    base = _hardened_snapshot()
    regressed = priv.capture_linux_posture_snapshot(
        timestamp_utc="2026-12-30T11:00:00Z",
        ss_output='tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=10,fd=3))\n',
        sshd_config_text="PermitRootLogin yes\nPasswordAuthentication yes\n",
        suid_binaries=["/usr/bin/sudo", "/tmp/evil_suid"],
        firewall_active=False,
        sysctls={
            "kernel.kptr_restrict": 0,
            "kernel.dmesg_restrict": 1,
            "kernel.yama.ptrace_scope": 0,
            "kernel.unprivileged_bpf_disabled": 1,
            "kernel.randomize_va_space": 1,
        },
    )
    assert regressed["score"] < base["score"]
    drift = priv.diff_linux_posture(base, regressed)
    kinds = {a["kind"] for a in drift["alerts"]}
    assert "NEW_LISTENING_SOCKET" in kinds
    assert "FIREWALL_DISABLED" in kinds
    assert "SSH_HARDENING_REGRESSION" in kinds
    assert "NEW_SUID_BINARY" in kinds
    assert "SYSCTL_REGRESSION" in kinds
    assert "SCORE_DROP" in kinds


def test_baseline_atomic_0600_and_symlink_refusal(tmp_path):
    snap = _hardened_snapshot()
    p = tmp_path / "privacy" / "baseline.kpa1.json"
    priv.save_posture_baseline(p, snap)
    assert (os.stat(p).st_mode & 0o777) == 0o600
    assert priv.load_posture_baseline(p) == snap

    link = tmp_path / "link.json"
    link.symlink_to(p)
    with pytest.raises(ValueError, match="symlink"):
        priv.save_posture_baseline(link, snap)
    with pytest.raises(ValueError, match="unsafe|symlink|Refusing"):
        priv.load_posture_baseline(link)


def test_privacy_kcase_export_roundtrip_and_tamper(tmp_path):
    snap = _hardened_snapshot()
    drift = priv.diff_linux_posture(snap, snap)
    blob = priv.export_privacy_kcase_bytes("priv-01", snap, "strong-audit-pass", drift_report=drift, iterations=10_000)
    assert blob[:8] == casebook.MAGIC
    manifest, items = casebook.unpack_casebook_bytes(blob, "strong-audit-pass", iterations=10_000)
    assert manifest["case_id"] == "priv-01"
    assert "privacy/posture.json" in items
    assert "privacy/drift.json" in items
    assert json.loads(items["privacy/posture.json"])["format"] == "KPA1"
    assert all(it["kind"] == "recon_baseline" for it in manifest["items"])

    out = tmp_path / "audit.kcase"
    priv.export_privacy_kcase_file(out, "priv-01", snap, "strong-audit-pass", drift_report=drift, iterations=10_000)
    assert (os.stat(out).st_mode & 0o777) == 0o600

    link = tmp_path / "link.kcase"
    link.symlink_to(out)
    with pytest.raises(ValueError, match="symlink"):
        priv.export_privacy_kcase_file(link, "priv-01", snap, "strong-audit-pass", iterations=10_000)

    bad = bytearray(blob)
    bad[-1] ^= 0xFF
    with pytest.raises(casebook.CasebookError):
        casebook.unpack_casebook_bytes(bytes(bad), "strong-audit-pass", iterations=10_000)
