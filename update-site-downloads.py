#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Point site/downloads.html at a staged ROM release and standalone app release.

Usage: update-site-downloads.py <rom-release-dir> <standalone-app-dir>
Rewrites only version labels, dates, filenames, sizes and SHA-256 values, from the
release's FroggerPro.json and the apps' latest.json. Fails if anything it expects is missing.
"""
from datetime import datetime, timezone
import html
import json
from pathlib import Path
import re
import sys

SITE = Path(__file__).resolve().parent / "site"
PAGE = SITE / "downloads.html"

MIN_SDK_LABEL = {
    "KaeruKeyboard": "Android 11+",
    "KaeruLauncher": "Android 12+",
    "KaeruDolphy": "Android 9+",
}


def make_app_row(a, app_ver):
    label = a["filename"].split("-v")[0]
    display = f"{a['name']}™" if a["name"] == "RyuHeart" else a["name"]
    min_sdk = MIN_SDK_LABEL.get(label, "Android 8+")
    desc = html.escape(a.get("description", ""))
    fname = html.escape(a["filename"])
    pkg = html.escape(a["packageName"])
    sha = html.escape(a["sha256"])
    sha_id = f"sha-app-{re.sub(r'[^a-z0-9]+', '-', label.lower()).strip('-')}"
    return (
        '        <tr data-filter-item="app">\n'
        f"          <td><strong>{html.escape(display)} v{html.escape(app_ver)}</strong><br><code>{pkg}</code></td>\n"
        f"          <td><code>arm64-v8a</code><br>{min_sdk}<br>{mb(a['size'])}</td>\n"
        f"          <td>{desc}</td>\n"
        "          <td>\n"
        '            <div class="actions mb-sm">\n'
        f'              <a class="btn btn-primary" href="https://ota.reapingonline.org/ryukaeruos/apps/{fname}">Download (.apk)</a>\n'
        f'              <a class="btn" href="https://ota.reapingonline.org/ryukaeruos/apps/{fname}.sha256">SHA-256</a>\n'
        "            </div>\n"
        f'            <div class="actions"><span id="{sha_id}"><small><code>{sha}</code></small></span><button type="button" class="copy-btn" data-copy-target="#{sha_id} code">Copy</button></div>\n'
        "          </td>\n"
        "        </tr>\n"
    )


def gib(n): return f"{n / 2**30:.2f} GiB"
def mib(n): return f"{n / 2**20:.0f} MiB"
def mb(n): return f"{n / 1e6:.1f} MB"


def sub(pattern, repl, text, count=0, need=1):
    new, n = re.subn(pattern, repl, text, count=count)
    if n < need:
        sys.exit(f"STOP pattern not found in downloads.html: {pattern}")
    return new


def main():
    rel, apps_dir = Path(sys.argv[1]), Path(sys.argv[2])
    [entry] = json.loads((rel / "FroggerPro.json").read_text())
    [item] = entry["files"]
    name = item["filename"]
    m = re.fullmatch(r"RyuKaeruOS-([0-9.]+)-(\d{8})-FroggerPro\.zip", name)
    if not m:
        sys.exit(f"STOP bad ROM filename {name}")
    ver, ymd = m[1], m[2]
    date = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}"
    kit = rel / (name[:-4] + "-fastboot-images.zip")
    apps = json.loads((apps_dir / "latest.json").read_text())

    s = PAGE.read_text()
    # ROM: every old ROM file name (zip, fastboot kit, sideload commands).
    s = sub(r"RyuKaeruOS-[0-9.]+-\d{8}-FroggerPro", name[:-4], s, need=2)
    s = sub(r"(<strong>Ryū KaeruOS )[0-9.]+(</strong><br><code>RELEASE</code></td>\s*<td>)\d{4}-\d\d-\d\d",
            rf"\g<1>{ver}\g<2>{date}", s)
    s = sub(r"Download ROM \(\.zip · [0-9.]+ GiB\)", f"Download ROM (.zip · {gib(item['size'])})", s)
    if kit.exists():
        s = sub(r"Fastboot Images \(from stock · [0-9.]+ MiB\)",
                f"Fastboot Images (from stock · {mib(kit.stat().st_size)})", s)
    s = sub(r"(SHA-256: <code>)[0-9a-f]{64}", rf"\g<1>{item['sha256']}", s, count=1)
    s = sub(r'data-current-version="[^"]*" data-current-date="[^"]*"',
            f'data-current-version="{ver}" data-current-date="{date}"', s)

    # Apps: one table row per app, keyed by its file-name prefix.
    versions = {a["version"] for a in apps["apps"]}
    if len(versions) != 1:
        sys.exit("STOP mixed app versions")
    app_ver = versions.pop()
    s = sub(r"(Standalone Kaeru Suite )[0-9.]+( for ARM64)", rf"\g<1>{app_ver}\g<2>", s)
    for a in apps["apps"]:
        label = a["filename"].split("-v")[0]
        row = re.search(r"<tr(?:\s[^>]*)?>(?:(?!</tr>).)*?/apps/" + re.escape(label) + r"-v[0-9.]+-arm64\.apk.*?</tr>", s, re.S)
        if not row:
            anchor = re.search(r"(<h2 id=\"ryuheart\">.*?<tbody>.*?)(      </tbody>)", s, re.S)
            if not anchor:
                sys.exit(f"STOP standalone apps table not found for {label}")
            insert_at = anchor.start(2)
            s = s[:insert_at] + make_app_row(a, app_ver) + s[insert_at:]
            print(f"added new standalone row for {label} v{app_ver}")
            continue
        r = row[0]
        r = sub(r"(<strong>[^<]*? v)[0-9.]+(</strong>)", rf"\g<1>{app_ver}\g<2>", r)
        r = sub(re.escape(label) + r"-v[0-9.]+-arm64\.apk", a["filename"], r, need=2)
        r = sub(r"<br>[0-9.]+ MB</td>", f"<br>{mb(a['size'])}</td>", r)
        r = sub(r"(<small><code>)[0-9a-f]{64}", rf"\g<1>{a['sha256']}", r)
        s = s[:row.start()] + r + s[row.end():]

    app_count = len(apps["apps"])
    s = re.sub(r"\b\d+( standalone Kaeru Suite APKs)", rf"{app_count}\1", s)
    s = re.sub(r"(In addition to the )\d+( standalone APKs above)", rf"\g<1>{app_count}\2", s)

    PAGE.write_text(s)
    stale = sorted(set(re.findall(r"RyuKaeruOS-[0-9.]+-\d{8}-FroggerPro", s)) - {name[:-4]})
    if stale:
        sys.exit(f"STOP stale ROM names remain: {stale}")

    # Keep index.html standalone count & sitemap.xml lastmod current as well.
    index_page = SITE / "index.html"
    if index_page.exists():
        idx_s = index_page.read_text()
        idx_new, n = re.subn(r'(<span class="stat-val">)\d+(</span>\s*<span class="stat-lbl">Android standalone APKs)',
                             rf"\g<1>{app_count}\g<2>", idx_s)
        idx_new, m = re.subn(r"\b\d+( standalone Android apps)", rf"{app_count}\1", idx_new)
        if not n or not m:
            sys.exit("STOP app count not found in index.html")
        if idx_new != idx_s:
            index_page.write_text(idx_new)

    sitemap = SITE / "sitemap.xml"
    if sitemap.exists():
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        sm_s = sitemap.read_text()
        sm_new = re.sub(r"<lastmod>\d{4}-\d{2}-\d{2}</lastmod>", f"<lastmod>{today}</lastmod>", sm_s)
        if sm_new != sm_s:
            sitemap.write_text(sm_new)

    # These texts are written by hand, so only point at them.
    for page in sorted(SITE.glob("*.html")):
        text = page.read_text()
        old = sorted(set(re.findall(r"Known Problems in (?:Android )?([0-9.]+)<", text)) - {ver})
        if old:
            print(f"NOTE {page.name} still lists the known problems of {', '.join(old)}. Check that text, "
                  "and what it calls 'Next version', before you deploy.")

    print(f"downloads.html -> ROM {ver} ({date}), {app_count} standalone apps {app_ver} "
          f"[{datetime.now(timezone.utc):%Y-%m-%dT%H:%MZ}]")


if __name__ == "__main__":
    main()
