// Result entry by several people at once: #entry-sync polls for changes
// (htmx, every 5 s while the tab is visible) and the response swaps in the
// grid's cells out of band. A cell being edited is never replaced: neither
// the focused one nor one with typed but unsaved text.
(function () {
  "use strict";
  document.addEventListener("htmx:oobBeforeSwap", function (event) {
    var target = event.detail.target;
    if (!target || !target.id || target.id.indexOf("cell-") !== 0) return;
    var input = target.querySelector("input:not([type=hidden])");
    var busy = target.contains(document.activeElement) ||
      (input && !input.disabled && input.value !== input.defaultValue);
    if (busy) event.detail.shouldSwap = false;
  });
})();
