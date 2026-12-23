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

  /* ---------- offers to save something said in a chat ---------- */
  var KIND_NAMES = { equipment: "Equipment", item: "Inventory item", place: "Place", service: "Service history", person: "Person", note: "Note" };
  var OFFER_FIELDS = [["name", "Name", 80], ["qty", "Quantity", 40], ["location", "Where it is", 80], ["details", "Details", 600], ["aliases", "Other words for it, with commas", 200]];

  function place(parent, offer) {
    var old = document.querySelector('.offer[data-offer="' + offer.id + '"]'), card = offerCard(offer);
    if (old) old.replaceWith(card); else parent.appendChild(card);
  }

  function offerCard(o) {
    var card = el("div", "act offer");
    card.dataset.offer = String(o.id);
    if (o.status !== "pending") {
      card.classList.add("settled");
      card.appendChild(el("div", "small-text", o.status === "saved" ? "✓ " + o.saved_as : "Not saved."));
      return card;
    }
    card.setAttribute("role", "group");
    card.setAttribute("aria-label", "Save to records?");
    card.appendChild(el("div", "muted small-text", "Save this to your records?"));
    card.appendChild(el("strong", "", o.title));
    o.lines.forEach(function (line) { card.appendChild(el("div", "small-text", line)); });
    if (o.action !== "delete") card.appendChild(el("div", "muted small-text", o.record.shared ? "Every login will see it." : "Only you will see it."));
    if (o.hint) card.appendChild(el("div", "notice", o.hint));
    var btns = el("div", "act-btns"), err = el("div", "notice");
    err.setAttribute("role", "alert");
    btns.appendChild(button(o.action === "delete" ? "Remove" : "Save", function () { answer(o, card, err, "save", card.querySelector("form")); }, "primary"));
    if (o.action !== "delete") btns.appendChild(button("Change", function () { this.remove(); card.insertBefore(offerForm(o), btns); card.querySelector("form input").focus(); }));
    btns.appendChild(button("Not now", function () { answer(o, card, err, "dismiss", null); }));
    card.appendChild(btns);
    card.appendChild(err);
    return card;
  }

  function offerForm(o) {
    var form = el("form", "rec-form");
    var kind = el("select"), lab = el("label", "small-text", "Kind");
    Object.keys(KIND_NAMES).forEach(function (k) { var x = el("option", "", KIND_NAMES[k]); x.value = k; kind.appendChild(x); });
    kind.name = "kind"; kind.value = o.record.kind;
    lab.appendChild(kind); form.appendChild(lab);
    OFFER_FIELDS.forEach(function (f) {
      var box = el(f[0] === "details" ? "textarea" : "input"), label = el("label", "small-text", f[1]);
      box.name = f[0]; box.maxLength = f[2]; box.value = o.record[f[0]] || "";
      label.appendChild(box); form.appendChild(label);
    });
    if (o.action === "add") {
      var share = el("label", "small-text"), tick = el("input");
      tick.type = "checkbox"; tick.name = "shared"; tick.checked = !!o.record.shared;
      share.appendChild(tick); share.appendChild(document.createTextNode(" Shared with every login"));
      form.appendChild(share);
      kind.addEventListener("change", function () { tick.checked = SHARED.indexOf(kind.value) >= 0; });
    }
    form.addEventListener("submit", function (ev) { ev.preventDefault(); form.parentNode.querySelector(".act-btns .primary").click(); });
    return form;
  }

  async function answer(o, card, err, decision, form) {
    var body = { decision: decision }, btns = card.querySelectorAll("button");
    if (form) {
      body.record = { kind: form.elements.kind.value };
      OFFER_FIELDS.forEach(function (f) { body.record[f[0]] = form.elements[f[0]].value.trim(); });
      if (form.elements.shared) body.record.shared = form.elements.shared.checked;
    }
    err.textContent = "";
    btns.forEach(function (b) { b.disabled = true; });
    try { card.replaceWith(offerCard(await api("POST", "/api/record-offers/" + o.id, body))); }
    catch (e) { err.textContent = e.message; btns.forEach(function (b) { b.disabled = false; }); }
  }

  window.EmberRecords = { place: place };

  $("records-btn").addEventListener("click", function () { msg(""); reset(); $("records-dlg").showModal(); load().catch(fail); });
  $("rec-form").addEventListener("submit", save);
  $("rec-cancel").addEventListener("click", reset);
  $("rec-kind").addEventListener("change", syncShared);
  $("rec-find").addEventListener("input", draw);
  $("rec-deleted").addEventListener("change", function () { load().catch(fail); });
})();
