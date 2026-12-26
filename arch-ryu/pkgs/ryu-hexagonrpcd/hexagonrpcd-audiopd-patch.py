#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
"""Add -a (static audio PD: audiopd) support to linux-msm/hexagonrpc rpcd.c.

Usage: hexagonrpcd-audiopd-patch.py [hexagonrpc-source-dir]
"""
from pathlib import Path
import sys


def replace_once(text: str, old: str, new: str) -> str:
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"expected 1 match for {old!r}, found {count}")
    return text.replace(old, new, 1)


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path(".")
    rpcd = root / "hexagonrpcd/rpcd.c"
    t = rpcd.read_text()
    t = replace_once(
        t,
        '"\\t-s\\t\\tAttach to sensorspd\\n"',
        '"\\t-s\\t\\tAttach to sensorspd\\n"\n'
        '\t       "\\t-a\\t\\tCreate and serve the static audio PD (audiopd)\\n"',
    )
    t = replace_once(
        t,
        'getopt(argc, argv, "c:d:f:p:R:sh")',
        'getopt(argc, argv, "c:d:f:p:R:ash")',
    )
    t = replace_once(
        t,
        """\t\t\tcase 's':
\t\t\t\tattach_sns = true;
\t\t\t\tbreak;""",
        """\t\t\tcase 's':
\t\t\t\tattach_sns = true;
\t\t\t\tbreak;
\t\t\tcase 'a':
\t\t\t\taudio_pd = true;
\t\t\t\tbreak;""",
    )
    t = replace_once(
        t,
        """\tif (attach_sns)
\t\tret = ioctl(fd, FASTRPC_IOCTL_INIT_ATTACH_SNS, NULL);""",
        """\tif (audio_pd) {
\t\t/*
\t\t * FroggerPro: same as Qualcomm's "adsprpcd audiopd": start the
\t\t * static audio PD with 3 MiB, then serve its file requests
\t\t * (dynamic SPF modules from /vendor/dsp/adsp).
\t\t */
\t\tstatic const char pd_name[] = "audiopd";
\t\tstruct fastrpc_init_create_static init = {
\t\t\t.namelen = sizeof(pd_name),
\t\t\t.memlen = 3 * 1024 * 1024,
\t\t\t.name = (__u64) (uintptr_t) pd_name,
\t\t};

\t\tret = ioctl(fd, FASTRPC_IOCTL_INIT_CREATE_STATIC, &init);
\t} else if (attach_sns)
\t\tret = ioctl(fd, FASTRPC_IOCTL_INIT_ATTACH_SNS, NULL);""",
    )
    t = replace_once(
        t,
        'attach_sns? "INIT_ATTACH_SNS": "INIT_ATTACH"',
        'audio_pd? "INIT_CREATE_STATIC audiopd": attach_sns? "INIT_ATTACH_SNS": "INIT_ATTACH"',
    )
    t = replace_once(
        t,
        "\tbool attach_sns = false;",
        "\tbool attach_sns = false;\n\tbool audio_pd = false;",
    )
    rpcd.write_text(t)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
