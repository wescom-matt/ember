/* Records: shared equipment, inventory, places and service, plus private people and notes. */
(function () {
  "use strict";
  var U = window.EmberUI, $ = function (id) { return document.getElementById(id); };
  var el = U.el, api = U.api;
  var LABEL = { equipment: "Equipment", item: "Inventory", place: "Places", service: "Service history", person: "People", note: "Notes" };
  var SHARED = ["equipment", "item", "place", "service"];
  var state = { items: [], editing: 0 };
  var FIELDS = ["name", "aliases", "qty", "location", "details"];

  function msg(t) { $("rec-msg").textContent = t || ""; }
  function button(label, fn, cls) { var b = el("button", "btn small" + (cls ? " " + cls : ""), label); b.type = "button"; b.addEventListener("click", fn); return b; }
  function fail(e) { msg(e.message); }

  function reset() {
    state.editing = 0;
    $("rec-form").reset();
    $("rec-shared").disabled = false;
    $("rec-save").textContent = "Add record";
    $("rec-cancel").classList.add("hidden");
    syncShared();
  }

  function syncShared() {
    if (!state.editing) $("rec-shared").checked = SHARED.indexOf($("rec-kind").value) >= 0;
  }

  async function load() {
    var deleted = $("rec-deleted").checked;
    var d = await api("GET", "/api/records" + (deleted ? "?deleted=true" : ""));
    state.items = d.items;
    draw();
  }

  function draw() {
    var box = $("rec-list"), want = $("rec-find").value.trim().toLowerCase(), last = "";
    box.textContent = "";
    var shown = state.items.filter(function (r) {
      return !want || [r.name, r.aliases, r.details, r.location].join(" ").toLowerCase().indexOf(want) >= 0;
    });
    if (!shown.length) box.appendChild(el("div", "muted small-text", "No records" + (want ? " match." : " yet.")));
    shown.forEach(function (r) {
      if (r.kind !== last) { box.appendChild(el("h4", "", LABEL[r.kind] || r.kind)); last = r.kind; }
      box.appendChild(row(r));
    });
  }

  function row(r) {
    var card = el("div", "mem-item");
    card.appendChild(el("strong", "", r.name + (r.qty ? " × " + r.qty : "")));
    if (r.details) card.appendChild(el("div", "", r.details));
    var meta = [r.shared ? "Shared" : "Only you"];
    if (r.location) meta.push("at " + r.location);
    if (r.aliases) meta.push("also: " + r.aliases);
    if (r.links.length) meta.push("linked: " + r.links.join(", "));
    meta.push("last change by " + (r.updated_by_name || "?"));
    card.appendChild(el("div", "muted small-text", meta.join(" · ")));
    var acts = el("div", "acts");
    if (!r.deleted) {
      acts.appendChild(button("Edit", function () { edit(r); }));
      acts.appendChild(button("Delete", function () { drop(r); }, "danger"));
    }
    acts.appendChild(button("History", function () { history(r, card); }));
    card.appendChild(acts);
    return card;
  }

  function edit(r) {
    state.editing = r.id;
    $("rec-kind").value = r.kind;
    FIELDS.forEach(function (f) { $("rec-" + f).value = r[f] || ""; });
    $("rec-links").value = r.links.join(", ");
    $("rec-shared").checked = !!r.shared;
    $("rec-shared").disabled = !r.mine;
    $("rec-save").textContent = "Save changes";
    $("rec-cancel").classList.remove("hidden");
    $("rec-name").focus();
  }

  async function drop(r) {
    if (!window.confirm("Delete '" + r.name + "'? You can restore it later.")) return;
    try { await api("DELETE", "/api/records/" + r.id); msg("Deleted. Tick 'Show deleted' to restore it."); await load(); }
    catch (e) { fail(e); }
  }

  async function history(r, card) {
    var old = card.querySelector(".rec-history");
    if (old) { old.remove(); return; }
    try {
      var d = await api("GET", "/api/records/" + r.id + "/history"), box = el("div", "rec-history");
      d.items.forEach(function (h) {
        var line = el("div", "small-text", new Date(h.at * 1000).toLocaleString() + " · " + h.action + " by " + (h.by || "?"));
        if (h.before) {
          line.appendChild(button("Restore previous", async function () {
            try { await api("POST", "/api/records/" + r.id + "/restore/" + h.id); msg("Restored."); await load(); }
            catch (e) { fail(e); }
          }));
        }
        box.appendChild(line);
      });
      card.appendChild(box);
    } catch (e) { fail(e); }
  }

  async function save(ev) {
    ev.preventDefault();
    var body = { kind: $("rec-kind").value, shared: $("rec-shared").checked };
    FIELDS.forEach(function (f) { body[f] = $("rec-" + f).value.trim(); });
    body.links = $("rec-links").value.split(",").map(function (s) { return s.trim(); }).filter(Boolean);
    try {
      if (state.editing) await api("PATCH", "/api/records/" + state.editing, body);
      else await api("POST", "/api/records", body);
      reset();
      msg("Saved.");
      await load();
    } catch (e) { fail(e); }
  }

  $("records-btn").addEventListener("click", function () { msg(""); reset(); $("records-dlg").showModal(); load().catch(fail); });
  $("rec-form").addEventListener("submit", save);
  $("rec-cancel").addEventListener("click", reset);
  $("rec-kind").addEventListener("change", syncShared);
  $("rec-find").addEventListener("input", draw);
  $("rec-deleted").addEventListener("change", function () { load().catch(fail); });
})();
