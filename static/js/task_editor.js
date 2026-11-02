// Task editor: show the fields of each sub-task's chosen type.
// Without JavaScript all fields are shown; the server uses what the type needs.
(function () {
  "use strict";
  var FIXED = { kp: 1, rp: 1, ka: 1, ala: 2 };

  function update(fieldset) {
    var select = fieldset.querySelector("select[name$='-kind']:not([name*='-i'])");
    if (!select) return;
    var kind = select.value;
    fieldset.querySelectorAll("[data-kinds]").forEach(function (el) {
      el.hidden = el.getAttribute("data-kinds").split(" ").indexOf(kind) === -1;
    });
    var rows = fieldset.querySelectorAll("[data-input-row]");
    rows.forEach(function (row, index) {
      row.hidden = kind in FIXED && index >= FIXED[kind];
    });
    fieldset.querySelectorAll("input[name$='best_value'], input[name$='zero_value'], input[name$='correct']").forEach(function (input) {
      input.placeholder = kind === "ka" || kind === "ala" ? "h:mm:ss" : "";
    });
    var best = checked(fieldset, "best_mode"), zero = checked(fieldset, "zero_mode");
    show(fieldset, "best_value", best === "fixed");
    show(fieldset, "zero_value", zero === "fixed");
    show(fieldset, "zero_factor", zero === "median");
    var estimate = fieldset.querySelector("input[name$='-estimate']");
    show(fieldset, "correct", !!(estimate && estimate.checked));
  }

  function checked(fieldset, name) {
    var radio = fieldset.querySelector("input[name$='-" + name + "']:checked");
    return radio ? radio.value : null;
  }

  // Show or hide a field (its wrapper) without touching its value.
  function show(fieldset, name, visible) {
    var input = fieldset.querySelector("[name$='-" + name + "']");
    var wrapper = input && input.closest(".field");
    if (wrapper) wrapper.hidden = !visible;
  }

  function init() {
    document.querySelectorAll("[data-subtask]").forEach(function (fieldset) {
      update(fieldset);
      fieldset.addEventListener("change", function (event) {
        update(fieldset);
      });
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
