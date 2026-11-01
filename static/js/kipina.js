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
