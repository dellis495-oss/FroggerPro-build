#!/usr/bin/env bash
# Attach/detach Qualcomm EDL (05c6:9008) USB passthrough on WinBoat's QEMU VM via QMP.
set -euo pipefail

MODE="${1:-attach}"
QMP_HOST="${WINBOAT_QMP_HOST:-127.0.0.1}"
QMP_PORT="${WINBOAT_QMP_PORT:-47290}"

python3 - "$MODE" "$QMP_HOST" "$QMP_PORT" <<'PY'
import json
import socket
import sys

mode, host, port = sys.argv[1], sys.argv[2], int(sys.argv[3])

def qmp_cmd(f, obj):
    f.write((json.dumps(obj) + "\n").encode())
    while True:
        line = f.readline().decode().strip()
        if not line:
            raise RuntimeError("QMP closed unexpectedly")
        msg = json.loads(line)
        if "event" not in msg:
            return msg

s = socket.create_connection((host, port), timeout=5)
f = s.makefile("rwb", buffering=0)
f.readline()  # greeting
qmp_cmd(f, {"execute": "qmp_capabilities"})

def get_qtree():
    resp = qmp_cmd(f, {"execute": "human-monitor-command", "arguments": {"command-line": "info qtree"}})
    return resp.get("return", "")

tree = get_qtree()
attached = 'id "edl-9008"' in tree

if mode in ("attach", "--attach"):
    if attached:
        print("Qualcomm EDL (05c6:9008) is already attached to WinBoat (xhci.0 / edl-9008).")
    else:
        resp = qmp_cmd(f, {
            "execute": "device_add",
            "arguments": {
                "driver": "usb-host",
                "id": "edl-9008",
                "bus": "xhci.0",
                "vendorid": 0x05C6,
                "productid": 0x9008,
            },
        })
        if "error" in resp:
            print("QMP error:", resp["error"], file=sys.stderr)
            sys.exit(1)
        print("Attached Qualcomm EDL (05c6:9008) to WinBoat (xhci.0 / edl-9008).")
elif mode in ("detach", "--detach"):
    if not attached:
        print("Qualcomm EDL (05c6:9008) is not currently attached to WinBoat.")
    else:
        resp = qmp_cmd(f, {"execute": "device_del", "arguments": {"id": "edl-9008"}})
        if "error" in resp:
            print("QMP error:", resp["error"], file=sys.stderr)
            sys.exit(1)
        print("Detached Qualcomm EDL (05c6:9008) from WinBoat.")
elif mode in ("status", "--status"):
    print(f"WinBoat QMP ({host}:{port}): edl-9008={'ATTACHED' if attached else 'DETACHED'}")
    for line in tree.splitlines():
        if any(k in line.lower() for k in ("edl-9008", "vendorid", "productid", "usb-host")):
            print(line)
else:
    print("Usage: winboat-attach-edl.sh [attach|detach|status]", file=sys.stderr)
    sys.exit(2)

s.close()
PY
