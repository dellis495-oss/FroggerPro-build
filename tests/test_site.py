# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Static CSP, asset-link, JSON/XML validity, and updater compatibility tests for FB/site."""
from __future__ import annotations

from html.parser import HTMLParser
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

FB_ROOT = Path(__file__).resolve().parents[1]
SITE_DIR = FB_ROOT / "site"


class _CspAndLinksParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.inline_scripts: list[str] = []
        self.style_tags = 0
        self.style_attrs: list[str] = []
        self.event_attrs: list[tuple[str, str]] = []
        self.external_assets: list[tuple[str, str]] = []
        self.local_refs: list[str] = []
        self._in_script_no_src = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t == "style":
            self.style_tags += 1
        if "style" in amap:
            self.style_attrs.append(f"<{t} style=...>")
        for k in amap:
            if k.startswith("on"):
                self.event_attrs.append((t, k))
        if t == "script":
            src = amap.get("src", "").strip()
            if not src:
                self._in_script_no_src = True
            elif src.startswith(("http://", "https://", "//")):
                self.external_assets.append((t, src))
            else:
                self.local_refs.append(src)
        if t == "img":
            src = amap.get("src", "").strip()
            if src.startswith(("http://", "https://", "//")):
                self.external_assets.append((t, src))
            elif src:
                self.local_refs.append(src)
        if t == "link":
            rel = amap.get("rel", "").lower()
            href = amap.get("href", "").strip()
            if rel != "canonical" and href:
                if href.startswith(("http://", "https://", "//")):
                    self.external_assets.append((t, href))
                else:
                    self.local_refs.append(href)
        if t == "a":
            href = amap.get("href", "").strip()
            if href and not href.startswith(("http://", "https://", "mailto:", "#", "//")):
                self.local_refs.append(href)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script":
            self._in_script_no_src = False

    def handle_data(self, data: str) -> None:
        if self._in_script_no_src and data.strip():
            self.inline_scripts.append(data.strip())


def _html_files() -> list[Path]:
    return sorted(SITE_DIR.glob("*.html"))


def test_site_html_strict_csp_and_no_external_assets():
    files = _html_files()
    assert files, "No HTML files found in FB/site/"
    for hf in files:
        parser = _CspAndLinksParser()
        parser.feed(hf.read_text(encoding="utf-8"))
        assert not parser.inline_scripts, f"{hf.name}: inline <script> forbidden by CSP"
        assert parser.style_tags == 0, f"{hf.name}: <style> tag forbidden by CSP"
        assert not parser.style_attrs, f"{hf.name}: inline style= attr forbidden: {parser.style_attrs}"
        assert not parser.event_attrs, f"{hf.name}: inline on*= attr forbidden: {parser.event_attrs}"
        assert not parser.external_assets, f"{hf.name}: external asset URL forbidden: {parser.external_assets}"


def test_site_local_links_and_assets_resolve():
    for hf in _html_files():
        parser = _CspAndLinksParser()
        parser.feed(hf.read_text(encoding="utf-8"))
        for ref in parser.local_refs:
            clean = ref.split("#", 1)[0].split("?", 1)[0].strip()
            if not clean or clean == "/":
                continue
            rel = clean.lstrip("/")
            if rel in ("downloads", "legal"):
                target = SITE_DIR / f"{rel}.html"
            elif rel == ".well-known/security.txt":
                target = SITE_DIR / rel
            else:
                target = SITE_DIR / rel
            assert target.exists(), f"{hf.name}: broken local ref '{ref}' -> {target}"


def test_site_updates_json_and_sitemap_xml_valid():
    updates_path = SITE_DIR / "updates.json"
    data = json.loads(updates_path.read_text(encoding="utf-8"))
    assert isinstance(data, list) and data, "updates.json must be a non-empty JSON list"
    assert isinstance(data[0], dict) and "version" in data[0] and "files" in data[0]

    sitemap_path = SITE_DIR / "sitemap.xml"
    tree = ET.fromstring(sitemap_path.read_text(encoding="utf-8"))
    locs = [el.text for el in tree.iter() if el.tag.endswith("loc") and el.text]
    assert "https://reapingonline.org/" in locs
    assert "https://reapingonline.org/downloads" in locs
    assert "https://reapingonline.org/legal" in locs


def _text(name: str) -> str:
    return (SITE_DIR / name).read_text(encoding="utf-8")


def test_site_offers_one_release_everywhere():
    """The feed, the page and every download link must name the same published files."""
    [entry] = json.loads(_text("updates.json"))
    [item] = entry["files"]
    page = _text("downloads.html")
    assert entry["version"] in item["filename"] and item["url"].endswith("/" + item["filename"])
    assert set(re.findall(r"RyuKaeruOS-[0-9.]+-\d{8}-FroggerPro", page)) == {item["filename"][:-4]}
    assert f'id="rom-sha256">SHA-256: <code>{item["sha256"]}</code>' in page
    assert f"{item['size'] / 2**30:.2f} GiB" in page
    assert f'data-current-version="{entry["version"]}"' in page
    apps = re.findall(r"<strong>([A-Za-z]+)™? v([0-9.]+)</strong>(.*?)</tr>", page, re.S)
    assert len(apps) == int(re.search(r'stat-val">(\d+)</span>\s*<span class="stat-lbl">Android standalone', _text("index.html"))[1])
    hashes = [re.search(r"<small><code>([0-9a-f]{64})<", row)[1] for _, _, row in apps]
    assert len(set(hashes)) == len(apps)
    [version] = {v for _, v, _ in apps}
    assert set(re.findall(r"-v([0-9.]+)-arm64\.apk", page)) == {version}
    assert f"Standalone Kaeru Suite {version} for" in page
    # No page may talk about a ROM that is newer than the published one.
    newest = [int(n) for n in entry["version"].split(".")]
    for hf in _html_files():
        for found in re.findall(r"(?:Android|ROM|KaeruOS|in|to)\s+(?:<\w+>)?(1\.0\.\d+)", hf.read_text(encoding="utf-8")):
            assert [int(n) for n in found.split(".")] <= newest, f"{hf.name} mentions unpublished {found}"


def test_site_does_not_oversell():
    for hf in _html_files():
        text = re.sub(r"\s+", " ", hf.read_text(encoding="utf-8"))
        assert not re.search(r"out of testing|&amp; functional|active &amp; verified", text, re.I), hf.name
    index, page = _text("index.html"), _text("downloads.html")
    for name, text, start in (("index", index, 'id="field-usb"'), ("downloads", page, 'id="field-kit"')):
        section = re.sub(r"\s+", " ", text[text.index(start):][:2500])
        assert re.search(r"not (?:in any download|published)", section, re.I), name
        assert re.search(r"not (?:been )?(?:phone )?tested", section), name
    # Holding a button can erase the phone. That warning must not get lost in a redesign.
    assert "erase the whole phone" in index
    assert 'id="known-problems"' in index and '/#known-problems' in page


def test_site_anchors_resolve():
    ids = {hf.stem: set(re.findall(r'\bid="([^"]+)"', hf.read_text(encoding="utf-8"))) for hf in _html_files()}
    for hf in _html_files():
        text = hf.read_text(encoding="utf-8")
        for page, anchor in re.findall(r'href="(/|/downloads|/legal)?#([^"]+)"', text):
            target = {"": hf.stem, "/": "index"}.get(page, page.lstrip("/"))
            assert anchor in ids[target], f"{hf.name}: {page}#{anchor}"
        for anchor in re.findall(r'data-copy-target="#([^" ]+)', text):
            assert anchor in ids[hf.stem], f"{hf.name}: copy target #{anchor}"


def test_site_pages_share_one_stylesheet_address():
    # /assets is cached for a week; two addresses mean one page keeps the old look.
    for asset in ("style.css", "site.js"):
        assert len({x for hf in _html_files() for x in re.findall(re.escape(asset) + r"[^\"]*", hf.read_text(encoding="utf-8"))}) == 1


def test_site_zero_aera_references():
    for p in SITE_DIR.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in (".html", ".css", ".js", ".xml", ".json", ".txt", ".md"):
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        assert not re.search(r"\baera\b", text, flags=re.IGNORECASE), f"Forbidden reference in {p}"


def test_site_js_syntax_sanity():
    node = shutil.which("node")
    for js_name in ("site.js", "ota-check.js"):
        js_path = SITE_DIR / "assets" / js_name
        if not js_path.is_file():
            continue
        if node:
            res = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True)
            assert res.returncode == 0, f"JS syntax error in {js_name}: {res.stderr}"
        else:
            src = js_path.read_text(encoding="utf-8")
            assert src.count("{") == src.count("}"), f"Unbalanced braces in {js_name}"
            assert src.count("(") == src.count(")"), f"Unbalanced parens in {js_name}"


def test_update_site_downloads_compat_on_tmp_copy(tmp_path: Path):
    spec = importlib.util.spec_from_file_location("update_site_downloads", FB_ROOT / "update-site-downloads.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    tmp_site = tmp_path / "site"
    tmp_site.mkdir()
    shutil.copy2(SITE_DIR / "downloads.html", tmp_site / "downloads.html")
    shutil.copy2(SITE_DIR / "index.html", tmp_site / "index.html")
    shutil.copy2(SITE_DIR / "sitemap.xml", tmp_site / "sitemap.xml")

    rel_dir = tmp_path / "rom"
    apps_dir = tmp_path / "apps"
    rel_dir.mkdir()
    apps_dir.mkdir()

    fake_sha = "a" * 64
    rom_name = "RyuKaeruOS-1.0.99-20261231-FroggerPro.zip"
    (rel_dir / "FroggerPro.json").write_text(
        json.dumps([{"files": [{"filename": rom_name, "size": 2 * 2**30, "sha256": fake_sha}]}]),
        encoding="utf-8",
    )
    (rel_dir / (rom_name[:-4] + "-fastboot-images.zip")).write_bytes(b"x" * 1024)

    # Pull existing app filenames from real downloads.html so test tracks actual catalog
    dl_text = (SITE_DIR / "downloads.html").read_text(encoding="utf-8")
    app_names = sorted(set(re.findall(r"/apps/([A-Za-z0-9]+)-v[0-9.]+-arm64\.apk", dl_text)))
    assert app_names, "No standalone app rows found in downloads.html"
    apps_list = [
        {
            "name": name,
            "filename": f"{name}-v1.0.99-arm64.apk",
            "packageName": f"org.froggerpro.{name.lower()}",
            "version": "1.0.99",
            "size": 5_000_000,
            "sha256": "b" * 64,
            "description": "Test app",
        }
        for name in app_names
    ]
    (apps_dir / "latest.json").write_text(json.dumps({"apps": apps_list}), encoding="utf-8")

    orig_site = mod.SITE
    orig_page = mod.PAGE
    orig_argv = sys.argv[:]
    try:
        mod.SITE = tmp_site
        mod.PAGE = tmp_site / "downloads.html"
        sys.argv = ["update-site-downloads.py", str(rel_dir), str(apps_dir)]
        mod.main()
    finally:
        mod.SITE = orig_site
        mod.PAGE = orig_page
        sys.argv = orig_argv

    updated = (tmp_site / "downloads.html").read_text(encoding="utf-8")
    assert rom_name in updated
    assert fake_sha in updated
    assert "1.0.99" in updated
    index = (tmp_site / "index.html").read_text(encoding="utf-8")
    assert f'<span class="stat-val">{len(app_names)}</span>' in index
