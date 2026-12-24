/* The model list with a second line saying what each model is good for. A plain <select> cannot show two lines,
   so this draws its own list. The hidden select stays the one place that holds the choice. */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var el = window.EmberUI.el, sel = $("model-select"), btn = $("model-btn"), list = $("model-list");
  var active = -1;

  function rows() { return Array.prototype.slice.call(list.children); }

  function split(text) {
    var at = text.indexOf(" · ");
    return at < 0 ? [text, ""] : [text.slice(0, at), text.slice(at + 3)];
  }

  function sync() {
    var o = sel.options[sel.selectedIndex], good = (o && o.dataset.good) || "";
    btn.textContent = "";
    btn.appendChild(el("span", "model-name", o ? split(o.textContent)[0] : "No model"));
    if (good) btn.appendChild(el("span", "model-good", good));
    btn.disabled = !sel.options.length;
  }

  function mark(n) {
    var all = rows();
    if (!all.length) return;
    active = Math.max(0, Math.min(all.length - 1, n));
    all.forEach(function (r, i) { r.classList.toggle("active", i === active); });
    list.setAttribute("aria-activedescendant", all[active].id);
    all[active].scrollIntoView({ block: "nearest" });
  }

  function close(back) {
    list.classList.add("hidden");
    btn.setAttribute("aria-expanded", "false");
    if (back) btn.focus();
  }

  function pick(n) {
    if (n >= 0 && n !== sel.selectedIndex) {
      sel.selectedIndex = n;
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    }
    sync();
    close(true);
  }

  function row(o, i) {
    var parts = split(o.textContent), r = el("div", "model-row");
    r.id = "model-row-" + i;
    r.setAttribute("role", "option");
    r.setAttribute("aria-selected", String(i === sel.selectedIndex));
    var top = el("div", "model-top");
    top.appendChild(el("span", "model-name", parts[0]));
    if (parts[1]) top.appendChild(el("span", "model-facts", parts[1]));
    r.appendChild(top);
    if (o.dataset.good) r.appendChild(el("div", "model-good", o.dataset.good));
    if (o.title) r.title = o.title;
    r.addEventListener("click", function () { pick(i); });
    return r;
  }

  function open() {
    list.textContent = "";
    Array.prototype.forEach.call(sel.options, function (o, i) { list.appendChild(row(o, i)); });
    list.classList.remove("hidden");
    btn.setAttribute("aria-expanded", "true");
    mark(sel.selectedIndex);
    list.focus();
  }

  function keys(e) {
    var move = { ArrowDown: active + 1, ArrowUp: active - 1, Home: 0, End: rows().length - 1 }[e.key];
    if (move !== undefined) mark(move);
    else if (e.key === "Enter" || e.key === " ") pick(active);
    else if (e.key === "Escape") { e.stopPropagation(); close(true); }
    else if (e.key === "Tab") { close(false); return; }
    else return;
    e.preventDefault();
  }

  btn.addEventListener("click", function () { if (list.classList.contains("hidden")) open(); else close(true); });
  btn.addEventListener("keydown", function (e) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); open(); }
  });
  list.addEventListener("keydown", keys);
  document.addEventListener("click", function (e) {
    if (!btn.contains(e.target) && !list.contains(e.target)) close(false);
  });
  sel.addEventListener("change", sync);
  new MutationObserver(sync).observe(sel, { childList: true, subtree: true, characterData: true });
  window.EmberModels = { sync: sync };
  sync();
})();
