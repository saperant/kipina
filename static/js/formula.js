// Formula highlighting, like the formula bar of a spreadsheet:
// each pair of brackets (and the function name before it) gets a colour by
// nesting depth, the pair at the caret is highlighted, unmatched brackets
// and commas outside a call or a list (0,5 typed for 0.5) are red, variables (inputs, sub-tasks) bold and parameter names italic.
//
// Editable fields (textarea.formula, input.formula) get a highlighted copy
// behind a transparent field: the field still does all the editing, so
// keyboard use, undo and form posting are unchanged. Read-only formulas
// (pre.formula, code.formula) are highlighted in place.
(function () {
  "use strict";
  var DEPTHS = 6;
  var TOKEN = /(\s+)|(\d+(?:\.\d+)?)|([\p{L}_][\p{L}\p{N}_]*(?:\.[\p{L}\p{N}_]+)*|\.[\p{L}\p{N}_]+(?:\.[\p{L}\p{N}_]+)*)|([()[\]])|([\s\S])/gu;
  var PARAMETER_LINE = /^\s*([\p{L}_][\p{L}\p{N}_]*)\s*=/gmu;

  function tokenize(text, perLine) {
    var tokens = [], match, stack = [], previous = null;
    TOKEN.lastIndex = 0;
    while ((match = TOKEN.exec(text))) {
      var token = { text: match[0], start: match.index };
      if (match[1] !== undefined) {
        token.kind = "space";
        if (perLine && match[1].indexOf("\n") !== -1) closeAll(stack);
      } else if (match[2] !== undefined) token.kind = "num";
      else if (match[3] !== undefined) token.kind = "name";
      else if (match[4] !== undefined) {
        token.kind = "bracket";
        var ch = match[4];
        if (ch === "(" || ch === "[") {
          token.depth = stack.length % DEPTHS;
          // "[" is a list and "(" after a name, number, ")" or "]" a call:
          // commas separate there. Any other "(" only groups.
          token.separates = ch === "[" || !!previous && (previous.kind === "name" ||
            previous.kind === "num" || previous.text === ")" || previous.text === "]");
          stack.push(token);
        } else {
          var open = stack.pop();
          if (open && (open.text === "(") === (ch === ")")) {
            token.depth = open.depth;
            token.pair = open;
            open.pair = token;
          } else {
            token.bad = true;
            if (open) open.bad = true;
          }
        }
      } else {
        token.kind = "op";
        // Outside a call or a list a comma is never right (0,25 typed for
        // 0.25): the decimal separator is a point; scoring.parser.stray_comma.
        // Parameter lines are left alone: template fragments vary.
        var inner = stack[stack.length - 1];
        if (match[5] === "," && !(inner && inner.separates) && !perLine) token.bad = true;
      }
      tokens.push(token);
      if (token.kind !== "space") previous = token;
    }
    closeAll(stack);
    // A name directly before "(" is a function: colour it with its brackets.
    for (var i = 0; i < tokens.length; i++) {
      if (tokens[i].kind !== "name") continue;
      var j = i + 1;
      while (j < tokens.length && tokens[j].kind === "space") j++;
      if (j < tokens.length && tokens[j].text === "(") {
        tokens[i].kind = "fn";
        tokens[i].bracket = tokens[j];
      }
    }
    return tokens;
  }

  function closeAll(stack) {
    while (stack.length) stack.pop().bad = true;
  }

  function render(target, text, options) {
    options = options || {};
    var tokens = tokenize(text, options.perLine);
    var parameters = options.parameters || {};
    var caret = options.caret;
    var active = null;
    if (caret !== undefined && caret !== null) {
      tokens.forEach(function (t) {
        if (t.kind === "bracket" && t.pair && (t.start === caret || t.start + 1 === caret)) {
          if (!active || t.start + 1 === caret) active = t;
        }
      });
    }
    var fragment = document.createDocumentFragment();
    tokens.forEach(function (t, index) {
      var cls = null, tag = "span";
      if (t.kind === "bracket") {
        cls = t.bad ? "f-bad" : "f-b f-d" + t.depth;
        if (active && (t === active || t === active.pair)) cls += " f-match";
      } else if (t.kind === "fn") {
        cls = t.bracket.bad ? "f-fn" : "f-fn f-d" + t.bracket.depth;
      } else if (t.kind === "name") {
        var next = tokens[index + 1], next2 = tokens[index + 2];
        var defines = options.perLine && (next && next.text === "=" || next && next.kind === "space" && next2 && next2.text === "=");
        if (parameters[t.text] || defines) cls = "f-param";
        else { tag = "b"; cls = "f-var"; }
      } else if (t.kind === "num") cls = "f-num";
      else if (t.bad) cls = "f-bad";
      if (!cls) {
        fragment.appendChild(document.createTextNode(t.text));
        return;
      }
      var el = document.createElement(tag);
      el.className = cls;
      if (t.bad) el.title = "?";
      el.textContent = t.text;
      fragment.appendChild(el);
    });
    // a trailing newline needs something after it to take up a line
    fragment.appendChild(document.createTextNode(text.slice(-1) === "\n" ? " " : ""));
    target.replaceChildren(fragment);
  }

  // Parameter names defined in the same sub-task (textarea "name = value" lines).
  function parameterNames(field) {
    var scope = field.closest("[data-subtask]");
    var names = {};
    if (!scope) return names;
    var source = scope.querySelector("textarea[name$='-parameters']");
    if (!source) return names;
    var match;
    PARAMETER_LINE.lastIndex = 0;
    while ((match = PARAMETER_LINE.exec(source.value))) names[match[1]] = true;
    return names;
  }

  var COPIED = ["fontFamily", "fontSize", "fontWeight", "lineHeight", "letterSpacing",
    "paddingTop", "paddingRight", "paddingBottom", "paddingLeft",
    "borderTopWidth", "borderRightWidth", "borderBottomWidth", "borderLeftWidth",
    "borderTopLeftRadius", "borderTopRightRadius", "borderBottomLeftRadius", "borderBottomRightRadius",
    "textIndent", "tabSize"];

  function enhance(field) {
    if (field.dataset.formulaReady) return;
    field.dataset.formulaReady = "1";
    var single = field.tagName === "INPUT";
    var wrapper = document.createElement("div");
    wrapper.className = "formula-edit" + (single ? " formula-single" : "");
    var mirror = document.createElement("pre");
    mirror.className = "formula-hl";
    mirror.setAttribute("aria-hidden", "true");
    field.parentNode.insertBefore(wrapper, field);
    wrapper.appendChild(mirror);
    wrapper.appendChild(field);
    field.classList.add("formula-field");

    function layout() {
      var style = getComputedStyle(field);
      COPIED.forEach(function (name) { mirror.style[name] = style[name]; });
      mirror.style.width = field.offsetWidth + "px";
      mirror.style.height = field.offsetHeight + "px";
    }
    function update() {
      var focused = document.activeElement === field;
      render(mirror, field.value, {
        perLine: /-parameters$/.test(field.name),
        parameters: parameterNames(field),
        caret: focused && field.selectionStart === field.selectionEnd ? field.selectionStart : null,
      });
      sync();
    }
    function sync() {
      mirror.scrollTop = field.scrollTop;
      mirror.scrollLeft = field.scrollLeft;
    }
    field.addEventListener("input", update);
    field.addEventListener("scroll", sync);
    field.addEventListener("focus", update);
    field.addEventListener("blur", update);
    ["keyup", "click", "select"].forEach(function (name) { field.addEventListener(name, update); });
    document.addEventListener("selectionchange", function () {
      if (document.activeElement === field) update();
    });
    if (window.ResizeObserver) new ResizeObserver(layout).observe(field);
    // parameters change what is a parameter name in the template
    if (/-parameters$/.test(field.name)) {
      field.addEventListener("input", function () {
        var scope = field.closest("[data-subtask]");
        var template = scope && scope.querySelector("textarea[name$='-formula']");
        if (template) template.dispatchEvent(new Event("input"));
      });
    }
    layout();
    update();
  }

  function init(root) {
    (root || document).querySelectorAll("textarea.formula, input.formula").forEach(enhance);
    (root || document).querySelectorAll("pre.formula, code.formula").forEach(function (el) {
      if (!el.dataset.formulaReady) {
        el.dataset.formulaReady = "1";
        var parameters = {};
        (el.dataset.parameters || "").split(/\s+/).forEach(function (name) {
          if (name) parameters[name] = true;
        });
        render(el, el.textContent, { parameters: parameters, perLine: "parameterList" in el.dataset });
      }
    });
  }

  window.kipinaFormula = { tokenize: tokenize, render: render, init: init };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { init(); });
  else init();
  document.addEventListener("htmx:afterSettle", function (event) { init(event.target); });
})();
