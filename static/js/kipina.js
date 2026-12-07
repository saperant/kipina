// Kipinä: tiny progressive enhancements. Everything works without this file.
(function () {
  "use strict";

  function panel() { return document.getElementById("help-panel"); }

  function closeHelp() {
    var p = panel();
    if (p && !p.hidden) {
      p.hidden = true;
      if (p._opener) p._opener.focus();
    }
  }

  // Show the help panel after htmx has loaded a topic into it.
  document.addEventListener("htmx:afterSwap", function (event) {
    if (event.detail.target && event.detail.target.id === "help-panel-body") {
      var p = panel();
      p._opener = document.activeElement;
      p.hidden = false;
      p.querySelector(".close").focus();
    }
  });

  document.addEventListener("click", function (event) {
    if (event.target.closest("[data-close-help]")) closeHelp();
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") { if (!event.defaultPrevented) closeHelp(); return; }
    // "?" opens help, unless the user is typing.
    var el = document.activeElement;
    var typing = el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
    if (event.key === "?" && !typing && !event.ctrlKey && !event.metaKey && !event.altKey) {
      var button = document.querySelector(".help-button");
      if (button) { event.preventDefault(); button.click(); }
    }
  });
})();

// Light/dark theme switch: toggles between the two and remembers the choice
// in this browser (the inline script in <head> applies it before drawing).
(function () {
  "use strict";
  function current() {
    var chosen = document.documentElement.getAttribute("data-theme");
    if (chosen) return chosen;
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  // The switch shows the mode in use (also when it comes from the system).
  function show() {
    document.querySelectorAll("[data-theme-switch]").forEach(function (button) {
      button.setAttribute("aria-checked", current() === "dark" ? "true" : "false");
    });
  }
  document.addEventListener("click", function (event) {
    if (!event.target.closest("[data-theme-switch]")) return;
    var next = current() === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try { localStorage.setItem("kipina-theme", next); } catch (e) { /* private mode */ }
    show();
  });
  if (window.matchMedia) {
    var query = window.matchMedia("(prefers-color-scheme: dark)");
    if (query.addEventListener) query.addEventListener("change", show);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", show);
  else show();
})();

// A failed htmx request (server error, no connection, access ended) must not
// look like a saved value: show a banner until the next request succeeds.
(function () {
  "use strict";
  function banner() { return document.getElementById("request-error"); }
  function show(offline) {
    var b = banner();
    if (!b) return;
    if (!b.dataset.server) b.dataset.server = b.textContent;
    b.textContent = offline ? b.dataset.offline : b.dataset.server;
    b.hidden = false;
  }
  // Only changes (POST): a missed background refresh (GET) just tries again.
  function isChange(event) {
    var config = event.detail.requestConfig;
    return config && config.verb && config.verb.toLowerCase() !== "get";
  }
  document.addEventListener("htmx:responseError", function (event) {
    if (isChange(event)) show(false);
  });
  document.addEventListener("htmx:sendError", function (event) {
    if (isChange(event)) show(true);
  });
  document.addEventListener("htmx:afterRequest", function (event) {
    var b = banner();
    if (b && event.detail.successful && isChange(event)) b.hidden = true;
  });
})();
