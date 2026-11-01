// Kipinä quick jump: Ctrl+K (or "/" when not typing) opens a switcher that
// finds competitions, pages, and later series and tasks, by typing a few
// letters. Also: Alt+PageDown / Alt+PageUp follow the page's "next" / "prev"
// shortcut links (e.g. next task), and with Shift the "next-group" /
// "prev-group" links (e.g. next series).
(function () {
  "use strict";

  var dialog, input, list, targets = [], matches = [], selected = 0;

  function normalise(s) {
    return s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
  }

  // Every typed word must appear somewhere in "group label".
  function filter(query) {
    var words = normalise(query).split(/\s+/).filter(Boolean);
    return targets.filter(function (t) {
      var text = normalise(t.group + " " + t.label);
      return words.every(function (w) { return text.indexOf(w) !== -1; });
    });
  }

  function render() {
    matches = filter(input.value);
    if (selected >= matches.length) selected = Math.max(0, matches.length - 1);
    list.innerHTML = "";
    matches.forEach(function (t, i) {
      var li = document.createElement("li");
      li.setAttribute("role", "option");
      li.id = "jump-option-" + i;
      li.setAttribute("aria-selected", i === selected ? "true" : "false");
      var a = document.createElement("a");
      a.href = t.url;
      a.textContent = t.label;
      var small = document.createElement("small");
      small.textContent = t.group;
      li.appendChild(a);
      li.appendChild(small);
      list.appendChild(li);
    });
    input.setAttribute("aria-activedescendant", matches.length ? "jump-option-" + selected : "");
    var active = list.children[selected];
    if (active) active.scrollIntoView({ block: "nearest" });
  }

  function open() {
    dialog = document.getElementById("jump-dialog");
    if (!dialog) return;
    input = dialog.querySelector("input");
    list = dialog.querySelector("ul");
    input.value = "";
    selected = 0;
    dialog.showModal();
    input.focus();
    fetch(dialog.dataset.url, { headers: { Accept: "application/json" }, credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (data) { targets = data.targets; render(); });
  }

  function follow(name) {
    var link = document.querySelector('[data-shortcut="' + name + '"]');
    if (link && link.href) window.location.href = link.href;
  }

  document.addEventListener("keydown", function (event) {
    var el = document.activeElement;
    var typing = el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));

    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      open();
      return;
    }
    if (event.key === "/" && !typing && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      open();
      return;
    }
    if (event.altKey && (event.key === "PageDown" || event.key === "PageUp")) {
      event.preventDefault();
      var next = event.key === "PageDown";
      follow(event.shiftKey ? (next ? "next-group" : "prev-group") : next ? "next" : "prev");
    }
  });

  document.addEventListener("input", function (event) {
    if (event.target.id === "jump-input") { selected = 0; render(); }
  });

  document.addEventListener("keydown", function (event) {
    if (event.target.id !== "jump-input") return;
    if (event.key === "ArrowDown") { selected = Math.min(selected + 1, matches.length - 1); render(); event.preventDefault(); }
    else if (event.key === "ArrowUp") { selected = Math.max(selected - 1, 0); render(); event.preventDefault(); }
    else if (event.key === "Enter") {
      event.preventDefault();
      if (matches[selected]) window.location.href = matches[selected].url;
    }
  });

  // Click on the backdrop closes the dialog.
  document.addEventListener("click", function (event) {
    if (event.target.id === "jump-dialog") event.target.close();
    if (event.target.closest("[data-open-jump]")) { event.preventDefault(); open(); }
  });
})();
