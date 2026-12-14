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

  // The mouse wheel must not change a focused number field: scrolling the page
  // past e.g. "Expected total count" would silently alter competition data.
  // Dropping focus lets the wheel scroll the page instead.
  document.addEventListener("wheel", function (event) {
    var el = event.target;
    if (el && el.tagName === "INPUT" && el.type === "number" && el === document.activeElement) {
      el.blur();
    }
  }, { passive: true });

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

// Save status for pages that save each change automatically
// (templates/competitions/_autosave_status.html): "Saving…" while a change
// (non-GET htmx request) is on its way, "Saving failed" while the
// #request-error banner above is shown, "Not saved" while a cell holds a
// value the server rejected, "Unsaved change" while a cell has been edited but
// not yet sent (it is sent on change, when the cell is left), otherwise
// "All changes saved".
(function () {
  "use strict";
  var pending = [];   // XMLHttpRequests of changes on their way
  var edited = [];    // inputs typed into since their last save

  function statuses() { return document.querySelectorAll("[data-autosave-status]"); }
  function isChange(event) {
    var config = event.detail.requestConfig;
    return config && config.verb && config.verb.toLowerCase() !== "get";
  }
  // An input that saves itself (inside an hx-post element) and differs from
  // the value the page was drawn with. A swapped-out cell no longer counts.
  function unsaved(input) {
    return input.isConnected && input.value !== input.defaultValue;
  }
  function state() {
    pending = pending.filter(function (xhr) { return xhr.readyState !== 4; });
    edited = edited.filter(unsaved);
    if (pending.length) return "saving";
    var banner = document.getElementById("request-error");
    if (banner && !banner.hidden) return "failed";
    if (document.querySelector("td.cell-invalid [hx-post]")) return "invalid";
    if (edited.length) return "unsaved";
    return "saved";
  }
  function render() {
    var now = state();
    statuses().forEach(function (status) {
      status.hidden = false;
      if (status.dataset.state === now) return;
      status.dataset.state = now;
      status.querySelector("[data-autosave-text]").textContent = status.dataset[now];
    });
  }

  document.addEventListener("htmx:beforeSend", function (event) {
    if (isChange(event) && event.detail.xhr) pending.push(event.detail.xhr);
    render();
  });
  ["htmx:afterRequest", "htmx:afterSettle", "htmx:sendError", "htmx:responseError"].forEach(function (name) {
    document.addEventListener(name, render);
  });
  document.addEventListener("input", function (event) {
    var input = event.target;
    if (!/^(INPUT|TEXTAREA)$/.test(input.tagName) || !input.closest("[hx-post]")) return;
    if (edited.indexOf(input) < 0) edited.push(input);
    render();
  });
  document.addEventListener("focusout", function () { render(); });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", render);
  else render();
})();

// Character counter for fields with a recommended (not enforced) length,
// e.g. a task's short name: "7/10", and a gentle warning above it.
(function () {
  "use strict";
  function update(input) {
    var counter = input._counter;
    var max = parseInt(input.dataset.recommendedLength, 10);
    var n = Array.from(input.value).length;
    var over = n > max;
    counter.textContent = n + "/" + max + (over ? " – " + input.dataset.lengthWarning : "");
    counter.classList.toggle("char-count-over", over);
  }
  function init() {
    document.querySelectorAll("input[data-recommended-length]").forEach(function (input) {
      if (input._counter) return;
      var counter = document.createElement("small");
      counter.className = "char-count";
      counter.id = input.id + "-count";
      input.insertAdjacentElement("afterend", counter);
      input.setAttribute("aria-describedby", ((input.getAttribute("aria-describedby") || "") + " " + counter.id).trim());
      input._counter = counter;
      input.addEventListener("input", function () { update(input); });
      update(input);
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
