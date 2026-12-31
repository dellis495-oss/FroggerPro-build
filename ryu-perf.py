#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Automated Android frame-timing profiler & regression checker for FroggerPro.

Samples ``adb shell dumpsys gfxinfo <pkg>`` (and optional Perfetto trace) for:
  - com.android.systemui
  - org.froggerpro.launcher
  - org.froggerpro.ryuheart

Supports fully offline parsing and baseline JSON diffing:
  ryu-perf.py --offline-parse path/to/gfxinfo_dir_or_file [--baseline base.json] [--save-baseline out.json]
  ryu-perf.py [--packages pkg1,pkg2] [--perfetto 10] [--baseline base.json] [--save-baseline out.json]
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

DEFAULT_PACKAGES = (
    "com.android.systemui",
    "org.froggerpro.launcher",
    "org.froggerpro.ryuheart",
)


def parse_gfxinfo(text: str) -> dict:
    """Extract frame timing metrics from ``dumpsys gfxinfo <pkg>`` text output."""
    def grab_int(pattern: str) -> int | None:
        m = re.search(pattern, text, re.MULTILINE)
        return int(m.group(1)) if m else None

    def grab_float(pattern: str) -> float | None:
        m = re.search(pattern, text, re.MULTILINE)
        return float(m.group(1)) if m else None

    total = grab_int(r"Total frames rendered:\s*(\d+)")
    janky = grab_int(r"Janky frames:\s*(\d+)")
    janky_pct = grab_float(r"Janky frames:\s*\d+\s*\(([0-9.]+)%\)")
    if janky_pct is None and total and janky is not None and total > 0:
        janky_pct = round(100.0 * janky / total, 2)

    return {
        "total_frames": total or 0,
        "janky_frames": janky or 0,
        "janky_pct": janky_pct if janky_pct is not None else 0.0,
        "p50_ms": grab_int(r"50th percentile:\s*(\d+)ms"),
        "p90_ms": grab_int(r"90th percentile:\s*(\d+)ms"),
        "p95_ms": grab_int(r"95th percentile:\s*(\d+)ms"),
        "p99_ms": grab_int(r"99th percentile:\s*(\d+)ms"),
        "missed_vsync": grab_int(r"Number Missed Vsync:\s*(\d+)"),
        "slow_ui_thread": grab_int(r"Number Slow UI thread:\s*(\d+)"),
    }


def compare_baselines(
    current: dict[str, dict],
    baseline: dict[str, dict],
    max_jank_delta_pct: float = 2.0,
    max_p95_delta_ms: int = 5,
    max_p99_delta_ms: int = 10,
) -> list[dict]:
    """Return a list of regression dicts where current metrics exceed baseline thresholds."""
    if not baseline or not current:
        raise ValueError("No packages to compare")
    for pkg in baseline.keys() | current.keys():
        for group in (baseline, current):
            if pkg not in group or group[pkg].get("total_frames", 1) <= 0:
                raise ValueError(f"{pkg}: missing or empty frame sample")
    regressions = []
    for pkg, cur in sorted(current.items()):
        base = baseline.get(pkg)
        if not base:
            continue
        cur_jank = float(cur.get("janky_pct", 0.0))
        base_jank = float(base.get("janky_pct", 0.0))
        if cur_jank - base_jank > max_jank_delta_pct:
            regressions.append({
                "package": pkg,
                "metric": "janky_pct",
                "baseline": base_jank,
                "current": cur_jank,
                "delta": round(cur_jank - base_jank, 2),
            })
        for key, limit in (("p95_ms", max_p95_delta_ms), ("p99_ms", max_p99_delta_ms)):
            c_val = cur.get(key)
            b_val = base.get(key)
            if c_val is not None and b_val is not None and (c_val - b_val) > limit:
                regressions.append({
                    "package": pkg,
                    "metric": key,
                    "baseline": b_val,
                    "current": c_val,
                    "delta": c_val - b_val,
                })
    return regressions


def collect_offline(path: Path, packages: tuple[str, ...]) -> dict[str, dict]:
    """Parse gfxinfo text from either a single file or a directory of ``<pkg>.txt`` files."""
    if path.is_file():
        name = path.stem if path.stem else "unknown"
        return {name: parse_gfxinfo(path.read_text(encoding="utf-8", errors="replace"))}
    if not path.is_dir():
        raise FileNotFoundError(f"offline parse path not found: {path}")
    results: dict[str, dict] = {}
    for pkg in packages:
        cand = path / f"{pkg}.txt"
        if cand.is_file():
            results[pkg] = parse_gfxinfo(cand.read_text(encoding="utf-8", errors="replace"))
    if not results:
        for txt in sorted(path.glob("*.txt")):
            results[txt.stem] = parse_gfxinfo(txt.read_text(encoding="utf-8", errors="replace"))
    return results


def collect_adb(packages: tuple[str, ...], serial: str | None = None) -> dict[str, dict]:
    prefix = ["adb"] + (["-s", serial] if serial else [])
    results: dict[str, dict] = {}
    for pkg in packages:
        out = subprocess.run(
            [*prefix, "shell", "dumpsys", "gfxinfo", pkg],
            capture_output=True, text=True, timeout=30, check=True,
        ).stdout
        results[pkg] = parse_gfxinfo(out)
    return results


def capture_perfetto(seconds: int, out_file: Path, serial: str | None = None) -> None:
    if not (1 <= seconds <= 120):
        raise ValueError("perfetto duration must be 1..120 seconds")
    prefix = ["adb"] + (["-s", serial] if serial else [])
    remote = "/data/misc/perfetto-traces/ryu-perf.perfetto-trace"
    cfg = (
        f"duration_ms: {seconds * 1000}\n"
        "buffers { size_kb: 32768 fill_policy: RING_BUFFER }\n"
        'data_sources { config { name: "linux.ftrace" ftrace_config { ftrace_events: "sched/sched_switch" ftrace_events: "gfx" } } }\n'
    )
    subprocess.run(
        [*prefix, "shell", "perfetto", "--txt", "-c", "-", "-o", remote],
        input=cfg, text=True, check=True, timeout=seconds + 30,
    )
    subprocess.run([*prefix, "pull", remote, str(out_file)], check=True, timeout=60)
    subprocess.run([*prefix, "shell", "rm", "-f", remote], check=False, timeout=15)


def write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".ryu-perf-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def format_table(results: dict[str, dict]) -> str:
    lines = [f"{'Package':<28} {'Frames':>8} {'Janky':>8} {'Jank%':>7} {'p50':>6} {'p95':>6} {'p99':>6}"]
    for pkg, m in sorted(results.items()):
        p50 = f"{m['p50_ms']}ms" if m.get("p50_ms") is not None else "-"
        p95 = f"{m['p95_ms']}ms" if m.get("p95_ms") is not None else "-"
        p99 = f"{m['p99_ms']}ms" if m.get("p99_ms") is not None else "-"
        lines.append(
            f"{pkg:<28} {m.get('total_frames', 0):>8} {m.get('janky_frames', 0):>8} "
            f"{m.get('janky_pct', 0.0):>6.2f}% {p50:>6} {p95:>6} {p99:>6}"
        )
    return "\n".join(lines)


def format_markdown(
    results: dict[str, dict],
    baseline: dict[str, dict] | None = None,
    regressions: list[dict] | None = None,
) -> str:
    """Format frame-timing results (and optional baseline deltas) as a Markdown report."""
    regs = regressions or []
    lines = ["# Ryu Performance Report", ""]
    if baseline is not None:
        lines.append("| Package | Frames | Jank% (Δ) | p50 | p95 (Δ) | p99 (Δ) |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
    else:
        lines.append("| Package | Frames | Janky | Jank% | p50 | p95 | p99 |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for pkg, m in sorted(results.items()):
        p50 = f"{m['p50_ms']}ms" if m.get("p50_ms") is not None else "-"
        p95 = f"{m['p95_ms']}ms" if m.get("p95_ms") is not None else "-"
        p99 = f"{m['p99_ms']}ms" if m.get("p99_ms") is not None else "-"
        if baseline is not None:
            b = baseline.get(pkg) or {}
            jd = ""
            if "janky_pct" in b:
                d = round(float(m.get("janky_pct", 0.0)) - float(b["janky_pct"]), 2)
                jd = f" ({d:+.2f}%)"
            p95d = f" ({m['p95_ms'] - b['p95_ms']:+d}ms)" if m.get("p95_ms") is not None and b.get("p95_ms") is not None else ""
            p99d = f" ({m['p99_ms'] - b['p99_ms']:+d}ms)" if m.get("p99_ms") is not None and b.get("p99_ms") is not None else ""
            lines.append(f"| `{pkg}` | {m.get('total_frames', 0)} | {m.get('janky_pct', 0.0):.2f}%{jd} | {p50} | {p95}{p95d} | {p99}{p99d} |")
        else:
            lines.append(
                f"| `{pkg}` | {m.get('total_frames', 0)} | {m.get('janky_frames', 0)} | "
                f"{m.get('janky_pct', 0.0):.2f}% | {p50} | {p95} | {p99} |"
            )
    lines.append("")
    if regs:
        lines.append("## Regressions")
        lines.append("")
        for r in regs:
            lines.append(f"- `{r['package']}` **{r['metric']}**: `{r['baseline']}` -> `{r['current']}` (delta `{r['delta']:+}`)")
    elif baseline is not None:
        lines.append("**Verdict:** PASS (no regressions above thresholds)")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--packages", default=",".join(DEFAULT_PACKAGES))
    parser.add_argument("--serial", default=None)
    parser.add_argument("--offline-parse", type=Path, help="Parse saved dumpsys gfxinfo file or directory")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("BASELINE_JSON", "CURRENT_JSON"),
                        help="Compare two saved baseline JSON files for regressions")
    parser.add_argument("--baseline", type=Path, help="Compare results against baseline JSON")
    parser.add_argument("--save-baseline", type=Path, help="Write parsed results as baseline JSON")
    parser.add_argument("--report-md", nargs="?", const="-", default=None, metavar="OUT_MD",
                        help="Emit Markdown report (stdout when '-' or omitted path)")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    parser.add_argument("--perfetto", type=int, metavar="SECS", help="Capture Perfetto trace over adb")
    parser.add_argument("--perfetto-out", type=Path, default=Path("ryu-perf.perfetto-trace"))
    parser.add_argument("--max-jank-delta", type=float, default=2.0)
    parser.add_argument("--max-p95-delta", type=int, default=5)
    parser.add_argument("--max-p99-delta", type=int, default=10)
    parser.add_argument("--fail-on-regression", action="store_true")
    args = parser.parse_args(argv)

    packages = tuple(p.strip() for p in args.packages.split(",") if p.strip())
    base_pkgs: dict[str, dict] | None = None
    if args.compare is not None:
        base_loaded = json.loads(args.compare[0].read_text(encoding="utf-8"))
        cur_loaded = json.loads(args.compare[1].read_text(encoding="utf-8"))
        base_pkgs = base_loaded.get("packages", base_loaded)
        results = cur_loaded.get("packages", cur_loaded)
        if not base_pkgs:
            parser.error(f"{args.compare[0]} has no packages to compare with")
    elif args.offline_parse is not None:
        results = collect_offline(args.offline_parse, packages)
    else:
        results = collect_adb(packages, args.serial)
        if args.perfetto:
            capture_perfetto(args.perfetto, args.perfetto_out, args.serial)

    if not results or any(m.get("total_frames", 0) <= 0 for m in results.values()):
        parser.error("No rendered frames for one or more packages. Exercise the apps and retry.")

    regressions: list[dict] = []
    if base_pkgs is None and args.baseline is not None:
        loaded = json.loads(args.baseline.read_text(encoding="utf-8"))
        base_pkgs = loaded.get("packages", loaded)
    if base_pkgs is not None:
        if not base_pkgs or base_pkgs.keys() != results.keys() or any(
            m.get("total_frames", 0) <= 0 for m in base_pkgs.values()
        ):
            parser.error("Baseline has missing packages or empty frame samples")
        regressions = compare_baselines(
            results, base_pkgs,
            max_jank_delta_pct=args.max_jank_delta,
            max_p95_delta_ms=args.max_p95_delta,
            max_p99_delta_ms=args.max_p99_delta,
        )

    if args.save_baseline is not None:
        write_json_atomic(args.save_baseline, {"packages": results})
    if args.report_md is not None:
        md = format_markdown(results, base_pkgs, regressions)
        if args.report_md == "-":
            print(md, end="")
        else:
            out_md = Path(args.report_md)
            out_md.parent.mkdir(parents=True, exist_ok=True)
            out_md.write_text(md, encoding="utf-8")
    elif args.json:
        print(json.dumps({"packages": results, "regressions": regressions}, indent=2, sort_keys=True))
    else:
        print(format_table(results))
        if regressions:
            print("\nREGRESSIONS:")
            for r in regressions:
                print(f"  {r['package']} {r['metric']}: {r['baseline']} -> {r['current']} (delta {r['delta']:+})")

    if (args.fail_on_regression or args.compare is not None) and regressions:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
