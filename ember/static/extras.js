/* Recently deleted, help and what's new, admin health and invite codes, appearance,
   signing out other devices, and keyboard shortcuts. */
(function () {
  "use strict";
  var U = window.EmberUI, el = U.el, api = U.api;
  var $ = function (id) { return document.getElementById(id); };
  var SEEN = "ember-seen-version";

  function button(label, fn, cls) {
    var b = el("button", "btn small" + (cls ? " " + cls : ""), label);
    b.type = "button";
    b.addEventListener("click", fn);
    return b;
  }

  function tell(id) { return function (e) { $(id).textContent = e.message; }; }

  function size(n) {
    var units = ["bytes", "KB", "MB", "GB", "TB"], i = 0;
    while (n >= 1000 && i < units.length - 1) { n /= 1000; i++; }
    return (i && n < 10 ? n.toFixed(1) : Math.round(n)) + " " + units[i];
  }

  function when(sec) { return new Date(sec * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }); }

  /* ---------- recently deleted ---------- */
  async function loadTrash() {
    var d = await api("GET", "/api/deleted-chats"), box = $("trash-list");
    $("trash-msg").textContent = "";
    $("trash-note").textContent = "Deleted chats are kept for " + d.keep_days + " days, then removed for good.";
    box.textContent = "";
    if (!d.chats.length) box.appendChild(el("p", "muted", "Nothing here."));
    d.chats.forEach(function (c) { box.appendChild(trashRow(c)); });
  }

  function trashRow(c) {
    var row = el("div", "mem-item"), acts = el("div", "acts");
    row.appendChild(el("strong", "", c.title));
    row.appendChild(el("div", "muted small-text", c.days_left + (c.days_left === 1 ? " day left" : " days left")));
    acts.appendChild(button("Restore", function () {
      api("POST", "/api/deleted-chats/" + c.id + "/restore").then(loadTrash).then(U.loadChats).catch(tell("trash-msg"));
    }));
    acts.appendChild(button("Delete forever", function () {
      if (!window.confirm("Delete \"" + c.title + "\" forever? This cannot be undone.")) return;
      api("DELETE", "/api/deleted-chats/" + c.id).then(loadTrash).catch(tell("trash-msg"));
    }, "danger"));
    row.appendChild(acts);
    return row;
  }

  /* ---------- admin: health and backups ---------- */
  function fact(label, value, bad) {
    var row = el("div", "fact");
    row.appendChild(el("span", "muted", label));
    row.appendChild(el("span", bad ? "bad" : "", value));
    return row;
  }

  async function loadHealth() {
    var d = await api("GET", "/api/admin/health"), box = $("health-facts"), list = $("backup-list");
    var hours = Math.floor(d.up_seconds / 3600), low = d.disk_free < 0.1 * d.disk_total;
    box.textContent = "";
    box.appendChild(fact("Ember", "version " + d.version + ", running " + (hours < 48 ? hours + " h" : Math.floor(hours / 24) + " days")));
    box.appendChild(fact("AI models (Ollama)", d.ollama ? "answering" : "not answering", !d.ollama));
    box.appendChild(fact("Reference library (Qdrant)", d.library ? "answering" : "not answering", !d.library));
    box.appendChild(fact("Disk space", size(d.disk_free) + " free of " + size(d.disk_total), low));
    box.appendChild(fact("Database", size(d.db_size)));
    if (d.backup_error) box.appendChild(fact("Last backup failed", d.backup_error, true));
    list.textContent = "";
    if (!d.backups.length) list.appendChild(el("p", "bad", "No backups yet."));
    d.backups.forEach(function (b) { list.appendChild(fact(when(b.at), size(b.size))); });
    $("backup-note").textContent = "Made every night after 3 am and checked. The newest " + d.keep + " are kept, on this computer's own disk.";
  }

  function backupNow() {
    var b = $("backup-now");
    b.disabled = true;
    $("admin-msg").textContent = "Backing up…";
    api("POST", "/api/admin/backup").then(function (d) {
      $("admin-msg").textContent = "Backed up and checked: " + d.name;
      return loadHealth();
    }).catch(tell("admin-msg")).then(function () { b.disabled = false; });
  }

  /* ---------- admin: invite codes ---------- */
  async function loadInvites() {
    var d = await api("GET", "/api/admin/invites"), box = $("invite-list");
    $("invite-toggle").checked = d.invite;
    $("invite-new").disabled = !d.invite;
    $("invite-state").textContent = d.invite ? "Only someone with a code from you can create an account."
      : "Anyone on your network can create an account.";
    box.textContent = "";
    d.waiting.forEach(function (w) {
      var row = fact("Unused code, good until " + when(w.expires_at), "");
      row.appendChild(button("Cancel code", function () {
        api("DELETE", "/api/admin/invites/" + w.id).then(loadInvites).catch(tell("admin-msg"));
      }));
      box.appendChild(row);
    });
  }

  function newInvite() {
    api("POST", "/api/admin/invites").then(function (d) {
      var box = $("invite-code"), copy = button("Copy", function () { U.copyText(d.code, copy); });
      box.textContent = "";
      box.appendChild(el("code", "code-big", d.code));
      box.appendChild(copy);
      box.appendChild(el("p", "muted small-text", "Works once, for " + d.days + " days. It won't be shown again."));
      return loadInvites();
    }).catch(tell("admin-msg"));
  }

  function setInvite() {
    api("PUT", "/api/admin/signup", { invite: $("invite-toggle").checked }).then(loadInvites).catch(function (e) {
      $("invite-toggle").checked = !$("invite-toggle").checked;
      $("admin-msg").textContent = e.message;
    });
  }

  /* ---------- account: appearance and other devices ---------- */
  async function loadSessions() {
    var d = await api("GET", "/api/me/sessions");
    $("others-state").textContent = d.others ? "Signed in on " + d.others + " other device" + (d.others === 1 ? "" : "s") + " or browser" + (d.others === 1 ? "." : "s.")
      : "Not signed in anywhere else.";
    $("others-end").disabled = !d.others;
  }

  /* ---------- keys ---------- */
  function typing(node) { return !!node && (/^(INPUT|TEXTAREA|SELECT)$/.test(node.tagName) || node.isContentEditable); }

  function onKey(ev) {
    if ($("app-view").classList.contains("hidden") || document.querySelector("dialog[open]")) return;
    var plain = !ev.ctrlKey && !ev.metaKey && !ev.altKey, act = null;
    if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && ev.key.toLowerCase() === "k") act = function () { U.openSidebar(); $("chat-search").focus(); };
    else if (ev.altKey && !ev.ctrlKey && ev.code === "KeyN") act = U.newChat;
    else if (ev.key === "Escape" && U.answering()) act = U.stop;
    else if (plain && !typing(ev.target) && ev.key === "/") act = function () { $("input").focus(); };
    else if (plain && !typing(ev.target) && ev.key === "?") act = openHelp;
    if (!act) return;
    ev.preventDefault();
    act();
  }

  /* ---------- help and what's new ---------- */
  function openHelp() { $("help-dlg").showModal(); }

  function offerNews() {
    api("GET", "/api/version").then(function (d) {
      var seen = window.localStorage.getItem(SEEN);
      if (seen === d.version) return;
      window.localStorage.setItem(SEEN, d.version);
      U.toast("Ember is now version " + d.version + ".", "What's new", openHelp);
    }).catch(function (e) { console.warn(e); });
  }

  function whenSignedIn() {
    if ($("app-view").classList.contains("hidden")) return;
    watch.disconnect();
    offerNews();
  }

  $("trash-btn").addEventListener("click", function () { $("trash-dlg").showModal(); loadTrash().catch(tell("trash-msg")); });
  $("help-btn").addEventListener("click", openHelp);
  $("backup-now").addEventListener("click", backupNow);
  $("invite-new").addEventListener("click", newInvite);
  $("invite-toggle").addEventListener("change", setInvite);
  $("theme-pick").value = window.EmberTheme.saved();
  $("theme-pick").addEventListener("change", function () { window.EmberTheme.choose($("theme-pick").value); });
  $("account-btn").addEventListener("click", function () { loadSessions().catch(tell("others-state")); });
  $("others-end").addEventListener("click", function () {
    api("POST", "/api/me/sessions/end-others").then(loadSessions).catch(tell("others-state"));
  });
  document.addEventListener("keydown", onKey);
  var watch = new MutationObserver(whenSignedIn);
  watch.observe($("app-view"), { attributes: true, attributeFilter: ["class"] });
  whenSignedIn();
  window.EmberExtras = { loadHealth: loadHealth, loadInvites: loadInvites };
})();
