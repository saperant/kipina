// Patrols in rankings and selections: a selection's box is usable only when
// the patrol is in the selection's ranking, and each series has "all" boxes.
// The server enforces the rule too; everything works without this file.
(function () {
  "use strict";

  function selectionsOf(box) {
    return box.closest("tr").querySelectorAll('input[data-ranking="' + box.dataset.column + '"]');
  }

  function syncAll(body, column) {
    var all = body.querySelector('input[data-all="' + column + '"]');
    var boxes = body.querySelectorAll('input[data-column="' + column + '"]:not(:disabled)');
    var on = Array.prototype.filter.call(boxes, function (b) { return b.checked; }).length;
    all.checked = boxes.length > 0 && on === boxes.length;
    all.indeterminate = on > 0 && on < boxes.length;
    all.disabled = boxes.length === 0;
  }

  function syncBody(body) {
    body.querySelectorAll("input[data-all]").forEach(function (all) {
      all.hidden = false;
      syncAll(body, all.dataset.all);
    });
  }

  function rankingChanged(box) {
    selectionsOf(box).forEach(function (s) {
      s.disabled = !box.checked;
      if (!box.checked) s.checked = false;
    });
  }

  document.addEventListener("change", function (event) {
    var box = event.target;
    var body = box.closest("table.matrix tbody");
    if (!body) return;
    if (box.dataset.all) {
      body.querySelectorAll('input[data-column="' + box.dataset.all + '"]:not(:disabled)')
        .forEach(function (b) { b.checked = box.checked; if (!b.dataset.ranking) rankingChanged(b); });
    } else if (!box.dataset.ranking) {
      rankingChanged(box);
    }
    syncBody(body);
  });

  function init() { document.querySelectorAll("table.matrix tbody").forEach(syncBody); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
