// SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
// SPDX-License-Identifier: GPL-3.0-only
// Zero-dependency progressive-enhancement UI helpers for reapingonline.org.
// Strict CSP safe: external script-src 'self', zero eval, zero inline handlers, zero inline styles.
(function () {
  "use strict";

  // 1. Mobile navigation drawer
  var toggle = document.querySelector("[data-nav-toggle]");
  var menu = document.querySelector("[data-nav-menu]");
  if (toggle && menu) {
    toggle.addEventListener("click", function () {
      var open = menu.classList.toggle("is-open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  // 2. Category filter chips + live search ([data-filter-group]) for cards and table rows
  document.querySelectorAll("[data-filter-group]").forEach(function (group) {
    var btns = Array.prototype.slice.call(group.querySelectorAll("[data-filter-btn]"));
    var items = Array.prototype.slice.call(group.querySelectorAll("[data-filter-item]"));
    var search = group.querySelector("[data-filter-search]");
    var emptyMsg = group.querySelector("[data-filter-empty]");
    var countEl = group.querySelector("[data-filter-count]");
    if (!items.length || (!btns.length && !search)) return;

    var activeCat = "all";

    function applyFilter() {
      var q = search ? (search.value || "").trim().toLowerCase() : "";
      var visible = 0;
      btns.forEach(function (b) {
        var active = b.getAttribute("data-filter-btn") === activeCat;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-pressed", active ? "true" : "false");
      });
      items.forEach(function (it) {
        var raw = it.getAttribute("data-filter-item") || "";
        var tags = raw.split(/\s+/).filter(Boolean);
        var catOk = activeCat === "all" || tags.indexOf(activeCat) !== -1;
        var textOk = !q || (it.textContent || "").toLowerCase().indexOf(q) !== -1;
        var show = catOk && textOk;
        it.hidden = !show;
        if (show) visible++;
      });
      if (emptyMsg) emptyMsg.hidden = visible > 0;
      if (countEl) {
        countEl.textContent = (activeCat === "all" && !q)
          ? "Showing " + items.length
          : "Showing " + visible + " of " + items.length;
      }
    }

    btns.forEach(function (btn) {
      btn.addEventListener("click", function () {
        activeCat = btn.getAttribute("data-filter-btn") || "all";
        applyFilter();
      });
    });
    if (search) {
      search.addEventListener("input", applyFilter);
    }
    applyFilter();
  });

  // 3. OS / Architecture tabs ([data-tab-group])
  document.querySelectorAll("[data-tab-group]").forEach(function (group) {
    var btns = Array.prototype.slice.call(group.querySelectorAll("[data-tab-btn]"));
    var panels = Array.prototype.slice.call(group.querySelectorAll("[data-tab-panel]"));
    if (!btns.length || !panels.length) return;

    function activate(id) {
      btns.forEach(function (b) {
        var active = b.getAttribute("data-tab-btn") === id;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-selected", active ? "true" : "false");
      });
      panels.forEach(function (p) {
        p.hidden = p.getAttribute("data-tab-panel") !== id;
      });
    }

    var initial = btns.find(function (b) { return b.classList.contains("is-active"); }) || btns[0];
    if (initial) activate(initial.getAttribute("data-tab-btn"));

    btns.forEach(function (btn) {
      btn.addEventListener("click", function () {
        activate(btn.getAttribute("data-tab-btn"));
      });
    });
  });

  // 4. One-click copy buttons ([data-copy] or [data-copy-target="#id"])
  function writeClip(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text);
    }
    return new Promise(function (resolve, reject) {
      try {
        var ta = document.createElement("textarea");
        ta.value = text;
        ta.setAttribute("readonly", "readonly");
        ta.className = "sr-copy-temp";
        document.body.appendChild(ta);
        ta.select();
        var ok = document.execCommand("copy");
        document.body.removeChild(ta);
        if (ok) resolve(); else reject(new Error("copy failed"));
      } catch (err) {
        reject(err);
      }
    });
  }

  document.querySelectorAll("[data-copy], [data-copy-target]").forEach(function (btn) {
    var orig = btn.textContent;
    btn.addEventListener("click", function () {
      var text = btn.getAttribute("data-copy");
      if (text === null) {
        var sel = btn.getAttribute("data-copy-target");
        var el = sel ? document.querySelector(sel) : null;
        text = el ? (el.textContent || "").trim() : "";
      }
      if (!text) return;
      writeClip(text).then(function () {
        btn.textContent = "Copied";
        btn.classList.add("is-copied");
        window.setTimeout(function () {
          btn.textContent = orig;
          btn.classList.remove("is-copied");
        }, 1600);
      }).catch(function () {
        btn.textContent = "Select manually";
        window.setTimeout(function () {
          btn.textContent = orig;
        }, 1800);
      });
    });
  });

  // 5. Screenshot Lightbox Modal ([data-lightbox] triggers, keyboard nav, focus restore)
  var triggers = Array.prototype.slice.call(document.querySelectorAll("[data-lightbox]"));
  if (triggers.length) {
    var modal = document.createElement("div");
    modal.className = "lightbox";
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    modal.setAttribute("aria-label", "Screenshot viewer");
    modal.hidden = true;

    var inner = document.createElement("div");
    inner.className = "lightbox-inner";

    var bar = document.createElement("div");
    bar.className = "lightbox-bar";
    var prevBtn = document.createElement("button");
    prevBtn.type = "button";
    prevBtn.className = "lightbox-btn";
    prevBtn.textContent = "Prev";
    var countEl = document.createElement("span");
    countEl.className = "lightbox-count";
    var nextBtn = document.createElement("button");
    nextBtn.type = "button";
    nextBtn.className = "lightbox-btn";
    nextBtn.textContent = "Next";
    var closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "lightbox-btn";
    closeBtn.textContent = "Close";
    bar.appendChild(prevBtn);
    bar.appendChild(nextBtn);
    bar.appendChild(countEl);
    bar.appendChild(closeBtn);

    var lbImg = document.createElement("img");
    lbImg.className = "lightbox-img";
    lbImg.alt = "";

    var lbCap = document.createElement("p");
    lbCap.className = "lightbox-cap";

    inner.appendChild(bar);
    inner.appendChild(lbImg);
    inner.appendChild(lbCap);
    modal.appendChild(inner);
    document.body.appendChild(modal);

    var curIdx = 0;
    var lastFocus = null;

    function showSlide(idx) {
      curIdx = (idx + triggers.length) % triggers.length;
      var el = triggers[curIdx];
      var src = el.getAttribute("data-lightbox-src") || "";
      var cap = el.getAttribute("data-lightbox-cap") || "";
      lbImg.src = src;
      lbImg.alt = cap;
      lbCap.textContent = cap;
      countEl.textContent = (curIdx + 1) + " / " + triggers.length;
    }

    function openModal(idx, opener) {
      lastFocus = opener || document.activeElement;
      showSlide(idx);
      modal.hidden = false;
      closeBtn.focus();
    }

    function closeModal() {
      modal.hidden = true;
      lbImg.removeAttribute("src");
      if (lastFocus && lastFocus.focus) lastFocus.focus();
    }

    triggers.forEach(function (el, idx) {
      el.addEventListener("click", function () { openModal(idx, el); });
    });
    prevBtn.addEventListener("click", function () { showSlide(curIdx - 1); });
    nextBtn.addEventListener("click", function () { showSlide(curIdx + 1); });
    closeBtn.addEventListener("click", closeModal);
    modal.addEventListener("click", function (ev) {
      if (ev.target === modal) closeModal();
    });
    document.addEventListener("keydown", function (ev) {
      if (modal.hidden) return;
      if (ev.key === "Escape") closeModal();
      else if (ev.key === "ArrowLeft") showSlide(curIdx - 1);
      else if (ev.key === "ArrowRight") showSlide(curIdx + 1);
    });
  }

  // 6. Subtle scroll-reveal (honors prefers-reduced-motion; readable without JS)
  var prefersReduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var revealEls = Array.prototype.slice.call(document.querySelectorAll(".reveal"));
  if (revealEls.length && !prefersReduced && "IntersectionObserver" in window) {
    document.documentElement.classList.add("js-reveal-ready");
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          io.unobserve(entry.target);
        }
      });
    }, { rootMargin: "0px 0px -40px 0px", threshold: 0.08 });
    revealEls.forEach(function (el) { io.observe(el); });
  }
})();
