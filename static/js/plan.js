// Route planner: drag checkpoints from the palette into the series' columns
// and tasks into order (SortableJS, vendored). Every change posts the new
// order of the changed series with htmx, and the server redraws the board.
// Without JavaScript the small buttons on each card do the same.
(function () {
  "use strict";

  function items(list) {
    return Array.prototype.map.call(list.querySelectorAll(":scope > [data-item]"), function (el) {
      return el.dataset.item;
    });
  }

  // Post the order of one series' list through its (hidden) order form.
  function save(list) {
    var column = list.closest(".plan-column");
    var form = column.querySelector("[data-order-form]");
    form.querySelectorAll("input[name=item], input[name=empty]").forEach(function (el) { el.remove(); });
    var values = items(list);
    values.forEach(function (value) {
      var input = document.createElement("input");
      input.type = "hidden";
      input.name = "item";
      input.value = value;
      form.appendChild(input);
    });
    if (!values.length) {
      var empty = document.createElement("input");
      empty.type = "hidden";
      empty.name = "empty";
      empty.value = "1";
      form.appendChild(empty);
    }
    document.getElementById("plan-board").classList.add("plan-saving");
    form.requestSubmit();
  }

  // While a change is saved the board is dimmed and takes no clicks. A save
  // that fails (server error, no connection, request cut off) leaves the old
  // board in place, so it must be released here, or every link and button on
  // it would stay dead until the page is reloaded. The dragged card may be in
  // the wrong place then: the board is drawn again from the server.
  function release(event) {
    var board = document.getElementById("plan-board");
    if (!board || !board.classList.contains("plan-saving")) return;
    var elt = event.detail && event.detail.elt;
    if (elt && !board.contains(elt)) return;
    board.classList.remove("plan-saving");
    if (event.type !== "htmx:afterRequest" || !event.detail.successful) {
      if (window.htmx) htmx.ajax("GET", board.dataset.planUrl, { target: "#plan-board", swap: "outerHTML" });
    }
  }
  ["htmx:afterRequest", "htmx:sendError", "htmx:sendAbort", "htmx:timeout"].forEach(function (name) {
    document.addEventListener(name, release);
  });

  // Dragging to a series that is out of sight: the series scroll sideways
  // while the pointer is near (or beyond) the right edge of the board, or just
  // right of the task templates on the left, which stay in place. Sortable's
  // own scrolling only reacts inside the scrolling area itself, and not next
  // to the templates that cover its left edge.
  var EDGE = 60; // px from the edge where scrolling starts
  var MAX_SPEED = 24; // px per frame at the very edge
  var dragging = false;
  var pointerX = null;
  var pointerY = null;

  function track(event) {
    if (!dragging) return;
    var point = event.touches ? event.touches[0] : event;
    if (!point || (point.clientX === 0 && point.clientY === 0)) return; // a dragend-like zero event
    pointerX = point.clientX;
    pointerY = point.clientY;
  }
  ["dragover", "pointermove", "mousemove", "touchmove"].forEach(function (name) {
    document.addEventListener(name, track, { passive: true });
  });

  function speed(grid) {
    if (pointerX === null) return 0;
    var rect = grid.getBoundingClientRect();
    if (pointerY < rect.top - EDGE || pointerY > rect.bottom + EDGE) return 0;
    var right = Math.min(rect.right, document.documentElement.clientWidth);
    if (pointerX > right - EDGE) {
      return Math.ceil(MAX_SPEED * Math.min(1, (pointerX - (right - EDGE)) / EDGE));
    }
    // left: from where the templates (sticky) end, or from the board's edge
    var palette = grid.querySelector(".plan-palette");
    var left = rect.left;
    if (palette && getComputedStyle(palette).position === "sticky") {
      left = palette.getBoundingClientRect().right;
      if (pointerX < left) return 0; // over the templates: a drop there removes
    }
    if (pointerX < left + EDGE) {
      return -Math.ceil(MAX_SPEED * Math.min(1, (left + EDGE - pointerX) / EDGE));
    }
    return 0;
  }

  function scrollLoop() {
    if (!dragging) return;
    var grid = document.querySelector("#plan-board .plan-grid");
    if (grid) {
      var step = speed(grid);
      if (step) grid.scrollLeft += step;
    }
    window.requestAnimationFrame(scrollLoop);
  }

  function dragStart() {
    dragging = true;
    pointerX = pointerY = null;
    window.requestAnimationFrame(scrollLoop);
  }
  function dragEnd() {
    dragging = false;
    pointerX = pointerY = null;
  }

  var common = {
    animation: 150,
    delay: 150,
    delayOnTouchOnly: true, // touch: a short press starts dragging, a swipe scrolls
    filter: "button, select, input",
    preventOnFilter: false,
    ghostClass: "plan-ghost",
    chosenClass: "plan-chosen",
    onStart: function () { dragStart(); },
    onEnd: function () { dragEnd(); },
  };

  function init() {
    var board = document.getElementById("plan-board");
    if (!board) return;
    topScrollbar(board);
    if (!window.Sortable) return;
    var palette = board.querySelector("[data-palette]");
    if (palette && !palette.sortable) {
      palette.sortable = Sortable.create(palette, Object.assign({}, common, {
        sort: false,
        group: {
          name: "palette",
          pull: "clone",
          // a task dropped here is removed from its series
          put: function (to, from) { return from.el.dataset.series !== undefined; },
        },
        onAdd: function (event) {
          var from = event.from;
          event.item.remove();
          save(from);
        },
      }));
    }
    board.querySelectorAll("[data-series]").forEach(function (list) {
      if (list.sortable) return;
      list.sortable = Sortable.create(list, Object.assign({}, common, {
        group: {
          name: "series-" + list.dataset.series,
          pull: true,
          // checkpoints from the palette, not already in the series (a hidden
          // task is taken into use again with its own button)
          put: function (to, from, dragged) {
            return from.el.dataset.palette !== undefined &&
              !to.el.querySelector('[data-checkpoint="' + dragged.dataset.checkpoint + '"]');
          },
        },
        onUpdate: function () { save(list); },
        onAdd: function () { save(list); },
      }));
    });
    board.classList.add("plan-draggable");
  }

  // The sideways scrollbar is above the series, where it is in sight even
  // when the columns are long: an empty element as wide as the board's
  // content scrolls together with the board, both ways.
  function topScrollbar(board) {
    var bar = board.querySelector("[data-plan-scrollbar]");
    var grid = board.querySelector(".plan-grid");
    if (!bar || !grid || bar.dataset.ready) return;
    bar.dataset.ready = "1";
    var inner = bar.firstElementChild;
    function size() {
      inner.style.width = grid.scrollWidth + "px";
      bar.style.width = grid.clientWidth + "px";
      bar.hidden = grid.scrollWidth <= grid.clientWidth + 1;
      bar.scrollLeft = grid.scrollLeft;
    }
    // No "who started it" flag: scroll events of quick changes are merged
    // into one, which left a flag set and the next change unfollowed. Equal
    // positions end the round trip.
    function follow(from, to) {
      return function () {
        if (to.scrollLeft !== from.scrollLeft) to.scrollLeft = from.scrollLeft;
      };
    }
    bar.addEventListener("scroll", follow(bar, grid), { passive: true });
    grid.addEventListener("scroll", follow(grid, bar), { passive: true });
    if (window.ResizeObserver) {
      var observer = new ResizeObserver(size);
      observer.observe(grid);
      Array.prototype.forEach.call(grid.children, function (column) { observer.observe(column); });
    } else {
      window.addEventListener("resize", size);
    }
    size();
    board.classList.add("plan-top-scroll");
  }

  // A redrawn board keeps its sideways position (e.g. after a drop into a
  // series far right).
  var keptScroll = 0;
  document.addEventListener("htmx:beforeSwap", function (event) {
    var grid = document.querySelector("#plan-board .plan-grid");
    if (grid && event.detail.target && event.detail.target.id === "plan-board") keptScroll = grid.scrollLeft;
  });
  document.addEventListener("htmx:afterSwap", function (event) {
    var grid = document.querySelector("#plan-board .plan-grid");
    if (grid && keptScroll && event.detail.target && event.detail.target.id === "plan-board") {
      grid.scrollLeft = keptScroll;
    }
  });

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { init(); });
  else init();
  document.addEventListener("htmx:afterSettle", function () { init(); });
})();
