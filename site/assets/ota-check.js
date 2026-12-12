// SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
// SPDX-License-Identifier: GPL-3.0-only
//
// Live "check for updates" for the Ryū KaeruOS downloads page. Fetches a same-origin mirror of the
// OTA feed (/updates.json, kept in sync by frogger-build/release.sh) and shows the latest official
// build. Same-origin only: no third-party calls, no cookies, no tracking — the CSP allows
// script-src 'self' and connect-src 'self' and nothing else.
(function () {
  "use strict";

  var root = document.getElementById("ota-check");
  if (!root) return;
  var out = document.getElementById("ota-check-result");
  var btn = document.getElementById("ota-check-btn");
  if (!out) return;

  var feed = root.getAttribute("data-feed") || "/updates.json";
  var curVer = root.getAttribute("data-current-version") || "";

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmtSize(bytes) {
    var n = Number(bytes);
    if (!isFinite(n) || n <= 0) return "";
    return (n / (1024 * 1024 * 1024)).toFixed(2) + " GiB";
  }
  function fmtDate(dt) {
    var n = Number(dt);
    if (!isFinite(n) || n <= 0) return "";
    try { return new Date(n * 1000).toISOString().slice(0, 10); } catch (e) { return ""; }
  }

  function render(data) {
    // Accept the LineageOS feed array ([{version, datetime, files:[{...}]}]) or a {latest:{...}} shape.
    var entry = Array.isArray(data) ? data[0] : (data && data.latest) ? data.latest : data;
    if (!entry) throw new Error("empty feed");
    var file = (entry.files && entry.files[0]) ? entry.files[0] : entry;
    var ver = entry.version || "";
    var date = fmtDate(entry.datetime) || esc(entry.date || "");
    var size = fmtSize(file.size);
    var url = file.url || "";
    var sha = file.sha256 || "";

    var html = "<p><strong>Latest official build:</strong> Ryū KaeruOS " + esc(ver);
    if (date) html += " <span>(" + esc(date) + ")</span>";
    if (size) html += " · " + esc(size);
    html += "</p>";
    if (sha) html += "<p><small>SHA-256: <code>" + esc(sha) + "</code></small></p>";
    // Only link http(s) URLs, and only to the OTA host, so a tampered mirror can't inject a link.
    if (/^https:\/\/ota\.reapingonline\.org\//.test(url)) {
      html += '<p class="actions"><a class="btn btn-primary" href="' + esc(url) + '">Download ROM (.zip)</a></p>';
    }
    if (curVer && ver && ver !== curVer) {
      html += "<p><strong>Heads up:</strong> a newer build than this page lists (" + esc(curVer) + ") is available.</p>";
    } else if (curVer && ver) {
      html += "<p><small>This page is current with the feed.</small></p>";
    }
    out.innerHTML = html;
  }

  function check() {
    if (btn) btn.disabled = true;
    out.innerHTML = "<small>Checking the update feed…</small>";
    fetch(feed, { cache: "no-store", credentials: "omit" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(render)
      .catch(function () {
        out.innerHTML = '<small>Could not read the update feed. You can open the ' +
          '<a href="https://ota.reapingonline.org/ryukaeruos/FroggerPro.json">live OTA feed</a> directly.</small>';
      })
      .then(function () { if (btn) btn.disabled = false; });
  }

  if (btn) btn.addEventListener("click", check);
  check();
})();
