/* procurement-app KB: shared script.
 * Holds the ONE navigation list and builds, on every page: the sidebar (with a keyword
 * filter), the on-page TOC from h2[id], the previous/next pager, the light/dark toggle,
 * and Mermaid diagrams from <pre class="mermaid"> (pinned CDN version below).
 * To add a page: add one entry to NAV (file, title, group) in reading order.
 */
(function () {
  "use strict";

  var MERMAID_URL = "https://cdn.jsdelivr.net/npm/mermaid@11.4.1/dist/mermaid.esm.min.mjs";

  var NAV = [
    { file: "index.html", title: "Index", group: "Start" },
    { file: "00-ai-native-workflow.html", title: "0 · AI-native development", group: "Start" },
    { file: "01-big-picture.html", title: "1 · Big picture", group: "System" },
    { file: "02-architecture.html", title: "2 · Architecture & libraries", group: "System" },
    { file: "03-design-patterns.html", title: "3 · Design & patterns", group: "System" },
    { file: "04-01-document-upload.html", title: "4.1 · Document upload", group: "Features" },
    { file: "04-02-parsing-elements.html", title: "4.2 · Parsing & elements", group: "Features" },
    { file: "04-03-chunk-embed-index.html", title: "4.3 · Chunk, embed, index", group: "Features" },
    { file: "04-04-document-lifecycle.html", title: "4.4 · Document lifecycle", group: "Features" },
    { file: "04-05-hybrid-search.html", title: "4.5 · Hybrid search", group: "Features" },
    { file: "04-06-assistant-chat.html", title: "4.6 · Assistant chat", group: "Features" },
    { file: "04-07-diagram-mode.html", title: "4.7 · Diagram mode", group: "Features" },
    { file: "04-08-web-ui.html", title: "4.8 · Web UI", group: "Features" },
    { file: "04-09-observability-evals.html", title: "4.9 · Observability & evals", group: "Features" },
    { file: "05-playbook.html", title: "5 · Playbook: add a slice", group: "Build & operate" },
    { file: "06-build-test-run-deploy.html", title: "6 · Build, test, run, deploy", group: "Build & operate" },
    { file: "07-gap-register.html", title: "7 · Gap register", group: "Build & operate" },
    { file: "08-reference.html", title: "8 · Reference", group: "Build & operate" }
  ];
  window.KB_NAV = NAV; // used by the link checker

  function currentFile() {
    var last = location.pathname.split("/").pop();
    return last === "" ? "index.html" : last;
  }

  function el(tag, attrs, text) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) { node.setAttribute(k, attrs[k]); });
    if (text !== undefined) node.textContent = text;
    return node;
  }

  /* ---- Theme ---- */
  function storedTheme() {
    try { return localStorage.getItem("kb-theme"); } catch (e) { return null; }
  }
  function applyTheme(theme) {
    if (theme) document.documentElement.setAttribute("data-theme", theme);
    else document.documentElement.removeAttribute("data-theme");
  }
  function effectiveTheme() {
    var t = document.documentElement.getAttribute("data-theme");
    if (t) return t;
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  applyTheme(storedTheme());

  /* ---- Sidebar with filter ---- */
  function buildSidebar() {
    var nav = document.querySelector("nav.sidebar");
    if (!nav) return;
    var here = currentFile();
    nav.innerHTML = "";
    nav.appendChild(el("a", { "class": "brand", href: "index.html" }, "procurement-app KB"));
    var filter = el("input", { type: "search", placeholder: "Filter pages…", "aria-label": "Filter pages" });
    nav.appendChild(filter);
    var lists = [];
    var group = null, ul = null;
    NAV.forEach(function (item) {
      if (item.group !== group) {
        group = item.group;
        var g = el("div", { "class": "group" }, group);
        ul = el("ul");
        nav.appendChild(g); nav.appendChild(ul);
        lists.push({ head: g, list: ul });
      }
      var li = el("li");
      var a = el("a", { href: item.file }, item.title);
      if (item.file === here) { a.className = "current"; a.setAttribute("aria-current", "page"); }
      li.appendChild(a); ul.appendChild(li);
    });
    filter.addEventListener("input", function () {
      var q = filter.value.trim().toLowerCase();
      lists.forEach(function (g) {
        var shown = 0;
        Array.prototype.forEach.call(g.list.children, function (li) {
          var hit = !q || li.textContent.toLowerCase().indexOf(q) >= 0;
          li.style.display = hit ? "" : "none";
          if (hit) shown++;
        });
        g.head.style.display = shown ? "" : "none";
      });
    });
    var toggle = el("button", { type: "button", "class": "theme-toggle" }, "Toggle light / dark");
    toggle.addEventListener("click", function () {
      var next = effectiveTheme() === "dark" ? "light" : "dark";
      applyTheme(next);
      try { localStorage.setItem("kb-theme", next); } catch (e) { /* private mode */ }
      renderMermaid();
    });
    nav.appendChild(toggle);
  }

  /* ---- On-page TOC from h2[id] ---- */
  function buildToc() {
    var slot = document.querySelector(".toc");
    if (!slot) return;
    var heads = document.querySelectorAll("main h2[id]");
    if (!heads.length) { slot.remove(); return; }
    slot.innerHTML = "";
    slot.appendChild(el("strong", {}, "On this page"));
    var ol = el("ol");
    Array.prototype.forEach.call(heads, function (h) {
      var li = el("li");
      li.appendChild(el("a", { href: "#" + h.id }, h.textContent));
      ol.appendChild(li);
    });
    slot.appendChild(ol);
  }

  /* ---- Previous / next pager ---- */
  function buildPager() {
    var slot = document.querySelector(".pager");
    if (!slot) return;
    var i = NAV.findIndex(function (n) { return n.file === currentFile(); });
    if (i < 0) return;
    slot.innerHTML = "";
    if (i > 0) {
      var p = el("a", { href: NAV[i - 1].file, "class": "prev" });
      p.appendChild(el("small", {}, "Previous")); p.appendChild(document.createTextNode(NAV[i - 1].title));
      slot.appendChild(p);
    }
    if (i < NAV.length - 1) {
      var n = el("a", { href: NAV[i + 1].file, "class": "next" });
      n.appendChild(el("small", {}, "Next")); n.appendChild(document.createTextNode(NAV[i + 1].title));
      slot.appendChild(n);
    }
  }

  /* ---- Mermaid (re-rendered on theme change) ---- */
  var mermaidPromise = null;
  function renderMermaid() {
    var blocks = document.querySelectorAll("pre.mermaid");
    if (!blocks.length) return Promise.resolve();
    Array.prototype.forEach.call(blocks, function (b) {
      if (!b.dataset.src) b.dataset.src = b.textContent;
      b.removeAttribute("data-processed");
      b.classList.remove("error");
      b.textContent = b.dataset.src;
    });
    mermaidPromise = mermaidPromise || import(MERMAID_URL).then(function (m) { return m.default; });
    return mermaidPromise.then(function (mermaid) {
      mermaid.initialize({ startOnLoad: false, securityLevel: "strict",
        theme: effectiveTheme() === "dark" ? "dark" : "default" });
      return mermaid.run({ querySelector: "pre.mermaid", suppressErrors: true });
    }).catch(function (err) {
      Array.prototype.forEach.call(blocks, function (b) {
        if (!b.querySelector("svg")) b.classList.add("error");
      });
      console.error("Mermaid failed to load or render", err);
    });
  }
  window.KB_RENDER_MERMAID = renderMermaid;

  document.addEventListener("DOMContentLoaded", function () {
    buildSidebar();
    buildToc();
    buildPager();
    renderMermaid();
  });
})();
