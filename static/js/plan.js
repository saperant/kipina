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

  var common = {
    animation: 150,
    delay: 150,
    delayOnTouchOnly: true, // touch: a short press starts dragging, a swipe scrolls
    filter: "button, select, input",
    preventOnFilter: false,
    ghostClass: "plan-ghost",
    chosenClass: "plan-chosen",
  };

  function init() {
    var board = document.getElementById("plan-board");
    if (!window.Sortable || !board) return;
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
          // checkpoints from the palette, this series' hidden tasks
          put: function (to, from, dragged) {
            if (from.el.dataset.palette !== undefined) {
              return !to.el.querySelector('[data-checkpoint="' + dragged.dataset.checkpoint + '"]');
            }
            return from.el.dataset.hiddenFor === to.el.dataset.series;
          },
        },
        onUpdate: function () { save(list); },
        onAdd: function () { save(list); },
      }));
    });
    board.querySelectorAll("[data-hidden-for]").forEach(function (list) {
      if (list.sortable) return;
      list.sortable = Sortable.create(list, Object.assign({}, common, {
        sort: false,
        group: { name: "hidden-" + list.dataset.hiddenFor, pull: true, put: false },
      }));
    });
    board.classList.add("plan-draggable");
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { init(); });
  else init();
  document.addEventListener("htmx:afterSettle", function () { init(); });
})();
