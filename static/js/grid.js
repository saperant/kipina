// Kipinä grid: spreadsheet-style keyboard navigation for entry tables.
//
// Add data-grid to a <table>. Every <input>, <select> or <textarea> in its
// <tbody> cells becomes a grid cell. Works with rowspan-free tables; columns
// are matched by the cell's position in the row.
//
// Two modes, as in spreadsheets:
//   * navigate mode (on arrival, the whole value is selected): arrow keys move
//     between cells; typing replaces the value and switches to edit mode.
//   * edit mode (after typing, F2 or a click): Left/Right move the caret;
//     Up/Down still move between cells.
//
// Keys:
//   Arrows             move (Left/Right only in navigate mode)
//   Enter / Shift+Enter  down / up              Tab / Shift+Tab  right / left (wraps rows)
//   Home / End         first / last cell of the row (navigate mode)
//   Ctrl+Arrow         jump to the edge of the row / column
//   Ctrl+Home / End    first / last cell of the table
//   PageUp / PageDown  10 rows up / down
//   F2                 toggle edit mode         Escape  undo changes to this cell
//
// The cell's normal "change" event fires when leaving a changed cell, so htmx
// autosave (hx-trigger="change") works as usual.
(function () {
  "use strict";

  var CONTROL = "input:not([type=hidden]):not([type=checkbox]):not([type=radio]), select, textarea";
  var PAGE = 10;

  function gridOf(el) {
    return el && el.closest ? el.closest("table[data-grid]") : null;
  }

  function isControl(el) {
    return el && el.matches && el.matches(CONTROL) && !el.disabled && el.offsetParent !== null;
  }

  // matrix[r][c] = control or null
  function matrix(table) {
    var rows = [];
    Array.prototype.forEach.call(table.tBodies, function (tbody) {
      Array.prototype.forEach.call(tbody.rows, function (tr) {
        var row = [];
        var col = 0;
        Array.prototype.forEach.call(tr.cells, function (td) {
          var control = td.querySelector(CONTROL);
          var span = td.colSpan || 1;
          for (var i = 0; i < span; i++) row[col + i] = i === 0 && isControl(control) ? control : null;
          col += span;
        });
        rows.push(row);
      });
    });
    return rows;
  }

  function position(rows, el) {
    for (var r = 0; r < rows.length; r++) {
      var c = rows[r].indexOf(el);
      if (c !== -1) return { r: r, c: c };
    }
    return null;
  }

  // Step from (r, c) by (dr, dc) until a cell is found; null at the edge.
  function step(rows, r, c, dr, dc, count) {
    var found = null;
    var remaining = count || 1;
    while (true) {
      r += dr; c += dc;
      if (r < 0 || r >= rows.length || c < 0) break;
      if (dc !== 0 && c >= rows[r].length) break;
      var cell = rows[r][c];
      if (cell) {
        found = cell;
        if (--remaining <= 0) break;
      }
    }
    return found;
  }

  function edge(rows, r, c, dr, dc) {
    var last = null;
    var next;
    while ((next = step(rows, r, c, dr, dc))) {
      last = next;
      var p = position(rows, next);
      r = p.r; c = p.c;
    }
    return last;
  }

  function cellsInOrder(rows) {
    var all = [];
    rows.forEach(function (row) { row.forEach(function (cell) { if (cell) all.push(cell); }); });
    return all;
  }

  function supportsSelection(el) {
    try { return typeof el.selectionStart === "number"; } catch (e) { return false; }
  }

  function setEditing(el, editing) {
    el.dataset.gridEditing = editing ? "1" : "";
    var td = el.closest("td");
    if (td) td.classList.toggle("grid-editing", editing);
  }

  function editing(el) { return el.dataset.gridEditing === "1"; }

  function go(target) {
    if (!target) return false;
    target.focus();
    if (target.select && supportsSelection(target)) target.select();
    setEditing(target, false);
    target.scrollIntoView({ block: "nearest", inline: "nearest" });
    return true;
  }

  // Fire "change" now if the value differs from the one on arrival, so the
  // autosave runs although focus stays in the cell (Enter on the last row).
  // Leaving the cell later does not save again: the saved cell is replaced.
  function commit(el) {
    if (!("gridOriginal" in el.dataset) || el.value === el.dataset.gridOriginal) return;
    el.dataset.gridOriginal = el.value;
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function highlight(table, el) {
    table.querySelectorAll(".grid-row-active, .grid-col-active").forEach(function (n) {
      n.classList.remove("grid-row-active", "grid-col-active");
    });
    if (!el) return;
    var td = el.closest("td");
    if (!td) return;
    td.parentElement.classList.add("grid-row-active");
    var index = td.cellIndex;
    Array.prototype.forEach.call(table.rows, function (tr) {
      var cell = tr.cells[index];
      if (cell) cell.classList.add("grid-col-active");
    });
  }

  document.addEventListener("focusin", function (event) {
    var table = gridOf(event.target);
    if (!table || !isControl(event.target)) return;
    var el = event.target;
    if (!("gridOriginal" in el.dataset)) el.dataset.gridOriginal = el.value;
    // Arriving in a cell selects its value (navigate mode), however focus came.
    if (!editing(el) && supportsSelection(el)) el.select();
    highlight(table, el);
  });

  document.addEventListener("focusout", function (event) {
    var table = gridOf(event.target);
    if (!table) return;
    delete event.target.dataset.gridOriginal;
    setEditing(event.target, false);
    highlight(table, null);
  });

  // A click puts the cell in edit mode, like double-click in a spreadsheet.
  document.addEventListener("mouseup", function (event) {
    if (gridOf(event.target) && isControl(event.target)) setEditing(event.target, true);
  });

  document.addEventListener("input", function (event) {
    if (gridOf(event.target)) setEditing(event.target, true);
  });

  document.addEventListener("keydown", function (event) {
    var el = event.target;
    var table = gridOf(el);
    if (!table || !isControl(el) || event.altKey || event.metaKey || event.isComposing) return;

    var rows = matrix(table);
    var pos = position(rows, el);
    if (!pos) return;
    var ctrl = event.ctrlKey;
    var isSelect = el.tagName === "SELECT";
    var isTextarea = el.tagName === "TEXTAREA";
    var nav = !editing(el);
    var target;

    switch (event.key) {
      case "ArrowUp":
      case "ArrowDown":
        if (isSelect && !ctrl && editing(el)) return; // let the select change value
        if (isTextarea && editing(el)) return;
        var dr = event.key === "ArrowUp" ? -1 : 1;
        target = ctrl ? edge(rows, pos.r, pos.c, dr, 0) : step(rows, pos.r, pos.c, dr, 0);
        break;
      case "ArrowLeft":
      case "ArrowRight":
        if (!nav && !ctrl) return; // move the caret while editing
        var dc = event.key === "ArrowLeft" ? -1 : 1;
        target = ctrl ? edge(rows, pos.r, pos.c, 0, dc) : step(rows, pos.r, pos.c, 0, dc);
        break;
      case "Enter":
        if (isTextarea && !ctrl) return;
        target = step(rows, pos.r, pos.c, event.shiftKey ? -1 : 1, 0);
        if (!target) { // last row: stay, don't submit, but save like leaving would
          event.preventDefault();
          commit(el);
          go(el);
          return;
        }
        break;
      case "Tab":
        var all = cellsInOrder(rows);
        var i = all.indexOf(el) + (event.shiftKey ? -1 : 1);
        if (i < 0 || i >= all.length) return; // leave the grid normally
        target = all[i];
        break;
      case "Home":
      case "End":
        if (!nav && !ctrl) return;
        var first = event.key === "Home";
        if (ctrl) {
          var cells = cellsInOrder(rows);
          target = first ? cells[0] : cells[cells.length - 1];
        } else {
          target = first ? edge(rows, pos.r, pos.c, 0, -1) : edge(rows, pos.r, pos.c, 0, 1);
          if (!target) target = el;
        }
        break;
      case "PageUp":
      case "PageDown":
        var dir = event.key === "PageUp" ? -1 : 1;
        target = step(rows, pos.r, pos.c, dir, 0, PAGE) || edge(rows, pos.r, pos.c, dir, 0);
        break;
      case "F2":
        event.preventDefault();
        setEditing(el, !editing(el));
        if (editing(el) && supportsSelection(el)) {
          var end = el.value.length;
          el.setSelectionRange(end, end);
        }
        return;
      case "Escape":
        if ("gridOriginal" in el.dataset && el.value !== el.dataset.gridOriginal) {
          event.preventDefault();
          event.stopPropagation();
          el.value = el.dataset.gridOriginal;
          go(el);
        }
        return;
      default:
        return;
    }
    event.preventDefault();
    if (target && target !== el) go(target);
  });
})();
