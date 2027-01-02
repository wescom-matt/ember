/* Ember front end. Plain JS, no framework, no network calls except to this server. */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var MD = window.EmberMD;
  var RENDER_MS = 120;
  var MAX_STREAM_EVENTS = 200000;
  var SEND_GAP_MS = 400;
  var TOAST_MS = 8000;
  var BUSY_POLL_MS = 800;
  var BUSY_POLL_MAX = 800;
  var MAX_ATTACH = 4;
  var SHORT_CHARS = 16000, LONG_CHARS = 280000, MAX_TEXT_BYTES = 1200000;
  var MAX_EDGE = 1024;
  var JPEG_QUALITY = 0.82;
  var state = { caps: { exec: false }, targets: [], hosts: [], hostPin: "auto", me: null, models: [], defaultModel: "", kbs: [], chats: [], current: null, abort: null, sending: false, polling: false, lastSend: 0, searchTimer: 0, busyTimer: 0, pendingImages: [], pendingTexts: [] };

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  function errorDetail(data, status) {
    if (data && typeof data.detail === "string") return data.detail;
    if (data && Array.isArray(data.detail)) {
      return data.detail.map(function (item) {
        var loc = (item && item.loc) || [];
        var field = loc.filter(function (part) { return part !== "body"; }).join(".");
        var msg = (item && item.msg) || "invalid";
        return field ? (field + ": " + msg) : msg;
      }).join("; ") || ("request failed (" + status + ")");
    }
    return "request failed (" + status + ")";
  }

  function apiError(data, status) {
    var err = new Error(errorDetail(data, status));
    err.status = status;
    return err;
  }

  async function api(method, path, body) {
    if (window.EMBER_DEMO) return window.EMBER_DEMO.api(method, path, body);
    var opts = { method: method, headers: { "X-Ember": "1" }, credentials: "same-origin" };
    if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    var res = await fetch(path, opts);
    var data;
    try { data = await res.json(); } catch { data = null; }
    if (res.status === 401 && path !== "/api/login") { showLogin(); throw new Error("sign in required"); }
    if (!res.ok) throw apiError(data, res.status);
    return data;
  }

  window.EmberUI = {
    el: el, api: api,
    currentChat: function () { return state.current; },
    isAdmin: function () { return !!(state.me && state.me.is_admin); },
    showApp: showApp, showLogin: showLogin, loadChats: loadChats, newChat: newChat, copyText: copyText, toast: toast,
    openSidebar: openSidebar, stop: stopTurn, answering: function () { return !!(state.abort || state.sending); }
  };

  /* ---------- views ---------- */
  function showLogin() {
    state.me = null;
    $("app-view").classList.add("hidden");
    $("setup-view").classList.add("hidden");
    $("login-view").classList.remove("hidden");
    if (window.EmberAccount && window.EmberAccount.openFromHash) window.EmberAccount.openFromHash();
    else $("login-user").focus();
  }

  async function showApp(me) {
    state.me = me;
    if (window.history && window.history.replaceState) {
      window.history.replaceState(null, "", location.pathname + location.search);
    }
    if (me && me.needs_setup && window.EmberAccount && window.EmberAccount.showSetup) {
      await window.EmberAccount.showSetup();
      return;
    }
    $("setup-view").classList.add("hidden");
    $("login-view").classList.add("hidden");
    $("app-view").classList.remove("hidden");
    $("me-name").textContent = me.username;
    $("admin-btn").classList.toggle("hidden", !me.is_admin);
    var models = loadModels().then(function () { window.EmberReady.warm(); });
    await Promise.all([models, loadKbs(), loadChats(), loadTargets(), loadProjectPicker(), loadSshKey(), loadMemory()]);
    newChat();
    window.EmberHome.prefetch();
  }

  async function loadModels() {
    try {
      var d = await api("GET", "/api/models");
      state.models = d.models; state.defaultModel = d.default;
    } catch (e) { state.models = []; state.defaultModel = ""; notice("Ollama is not responding: " + e.message); }
    var sel = $("model-select");
    try { state.bench = await api("GET", "/api/models/info"); } catch { state.bench = { results: [] }; }
    sel.textContent = "";
    state.models.forEach(function (m) {
      var b = benchFor(m.name);
      var bits = [m.name.replace(/:latest$/, "")];
      if (m.parameter_size) bits.push(m.parameter_size);
      if (m.label) bits.push(m.label);
      if (m.vision) bits.push("Vision");
      if (m.ctx) bits.push((m.ctx / 1024) + "k");
      if (m.fit) bits.push(m.fit);
      if (m.name === state.defaultModel) bits.push("default");
      var o = el("option", "", bits.join(" · "));
      o.value = m.name;
      if (m.good_for) o.dataset.good = m.good_for;
      var hint = [];
      if (b && b.short) hint.push("about " + b.short.gen_tok_s + " tokens/s");
      if (m.fit) hint.push(m.fit);
      if (m.vision) hint.push("Vision");
      if (hint.length) o.title = hint.join(" · ");
      sel.appendChild(o);
    });
    sel.value = state.defaultModel;
    showModel();
    fillCtx(0);
    showModelWarn();
  }

  function showModel() { if (window.EmberModels) window.EmberModels.sync(); }

  function benchFor(name) {
    var base = String(name || "").replace(/:latest$/, "");
    return ((state.bench && state.bench.results) || []).filter(function (r) { return r.model === base && !r.error; })[0] || null;
  }

  function ctxLabel(n) { return (n / 1024) + "K"; }

  function currentModel() {
    var name = $("model-select").value;
    return (state.models || []).filter(function (m) { return m.name === name; })[0] || null;
  }

  /* Sizes the chosen model supports. 0 is automatic. */
  function fillCtx(want) {
    var sel = $("ctx-select"), m = currentModel();
    var keep = want === undefined ? Number(sel.value) || 0 : want;
    sel.textContent = "";
    var auto = el("option", "", "Auto" + (m && m.ctx ? " " + ctxLabel(m.ctx) : ""));
    auto.value = "0";
    sel.appendChild(auto);
    ((m && m.ctx_choices) || []).forEach(function (n) {
      var o = el("option", "", ctxLabel(n));
      o.value = String(n);
      sel.appendChild(o);
    });
    sel.value = String(keep);
    if (sel.selectedIndex < 0) sel.value = "0";
    showCtxNote();
  }

  function showCtxNote() {
    var box = $("ctx-note"), m = currentModel(), big = parseFloat(m && m.parameter_size) > 10;
    var n = Number($("ctx-select").value) || (big ? m.ctx : 0), hide = !big && n <= 8192;
    box.classList.toggle("hidden", hide);
    if (hide) return;
    var rate = m && m.read_rates && m.read_rates[n];
    var secs = rate ? Math.round(n * 0.75 / rate) : 0;
    var time = !rate ? "much slower on this model" :
      "about " + (secs < 90 ? secs + " seconds" : Math.round(secs / 60) + " minutes") + " to read when full (estimate for the P1)";
    if (big) time += ", then writes slowly. Nobody else can get an answer meanwhile. You can leave and come back, or press Stop";
    box.textContent = (big ? "Slow model. " : "") + ctxLabel(n) + " context: uses more memory and is " + (rate ? "slower to start: " : "") + time +
      ". Changing the size reloads the model.";
  }

  async function saveCtx() {
    showCtxNote();
    if (!state.current) return;
    try { await api("PATCH", "/api/conversations/" + state.current, { ctx: Number($("ctx-select").value) }); }
    catch (e) { notice(e.message); }
  }

  function showModelWarn() {
    var box = $("model-warn"), name = $("model-select").value, m = /-(\d+)k(:|$)/.exec(name || "");
    var big = m && Number(m[1]) >= 8;
    box.classList.toggle("hidden", !big);
    if (!big) return;
    var b8 = benchFor(name), b4 = benchFor("qwen3.5-9b-4k"), B = state.bench || {};
    var t = "Bigger memory (" + m[1] + "k): it fits more code and history, but long turns are slower. Use it when 4k runs out.";
    if (b8 && b4 && b8.full && b4.full) {
      t += " Sample on the P1 (" + (B.hardware || "") + ", " + (B.date || "") + "): a full 4k turn takes ~" + b4.full.ttft_s + " s to the first word, a full 8k turn ~" +
        b8.full.ttft_s + " s; writing ~" + b4.full.gen_tok_s + " vs ~" + b8.full.gen_tok_s + " tokens/s. Actual speed varies.";
    }
    box.textContent = t;
  }

  async function loadProjectPicker() {
    var sel = $("project-select"); sel.textContent = "";
    var o = el("option", "", "No project"); o.value = ""; sel.appendChild(o);
    try {
      var d = await api("GET", "/api/projects");
      d.projects.forEach(function (p) { var q = el("option", "", p.name); q.value = p.name; sel.appendChild(q); });
    } catch (e) { console.warn(e); }
  }

  function showBudget(u, code) {
    var box = $("budget");
    box.textContent = "";
    if (!u || !u.ctx) return;
    var k = function (n) { return n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n); };
    var parts = [["sys", u.system], ["notes", u.notes], ["code/refs", u.refs], ["history", u.history], ["reply", u.reply]];
    var used = Math.max(0, u.total - (u.reply || 0)), full = Math.min(100, Math.round(100 * used / u.ctx));
    var bar = el("span", "gauge" + (full >= 75 ? " high" : ""));
    var fill = el("span", "gauge-fill");
    fill.style.width = Math.max(2, full) + "%";
    bar.appendChild(fill);
    box.appendChild(bar);
    box.appendChild(document.createTextNode("Context " + full + "% of " + ctxLabel(u.ctx) + " used"));
    box.title = "About " + k(used) + " of " + k(u.ctx) + " tokens, with room kept for the reply. When it fills up, older messages are " +
      "shortened to a summary and looked up again when you ask about them. " +
      parts.filter(function (p) { return p[1]; }).map(function (p) { return p[0] + " " + k(p[1]); }).join(" · ") +
      (code && code.length ? " · code: " + code.map(function (c) { return c.path.split("/").pop() + ":" + c.start; }).join(", ") : "");
  }

  async function loadKbs() {
    var d = await api("GET", "/api/kbs");
    state.kbs = d.kbs;
    window.EmberWork.library(d.library_port);
    var sel = $("kb-select");
    sel.textContent = "";
    d.kbs.forEach(function (k) { var o = el("option", "", k.label); o.value = k.id; o.title = k.description; sel.appendChild(o); });
    sel.value = d.default;
    state.defaultKb = d.default;
  }

  async function loadChats() {
    var q = $("chat-search").value.trim();
    var d = await api("GET", "/api/conversations" + (q ? "?q=" + encodeURIComponent(q) : ""));
    state.chats = d.conversations;
    renderChatList();
  }

  function renderChatList() {
    var list = $("chat-list");
    list.textContent = "";
    list.appendChild(el("div", "list-label", $("chat-search").value.trim() ? "Search results" : "Recent"));
    if (!state.chats.length) list.appendChild(el("div", "list-label", "No chats yet"));
    state.chats.forEach(function (c) {
      var row = el("div", "chat-item" + (state.current === c.id ? " active" : ""));
      var open = el("button", "t", c.title); open.type = "button";
      if (state.current === c.id) open.setAttribute("aria-current", "true");
      row.appendChild(open);
      var acts = el("span", "acts");
      var ren = el("button", "", "Rename"); ren.type = "button"; ren.title = "Rename";
      var del = el("button", "", "Delete"); del.type = "button"; del.title = "Delete";
      var save = el("button", "", "Save"); save.type = "button"; save.title = "Save this chat as a file";
      save.addEventListener("click", function (ev) { ev.stopPropagation(); saveChatFile(c); });
      [ren, save, del].forEach(function (b) { b.setAttribute("aria-label", b.textContent + ": " + c.title); acts.appendChild(b); });
      row.appendChild(acts);
      row.addEventListener("click", function () { openChat(c.id); });
      ren.addEventListener("click", function (ev) { ev.stopPropagation(); renameChat(c); });
      del.addEventListener("click", function (ev) { ev.stopPropagation(); deleteChat(c); });
      list.appendChild(row);
    });
  }

  function newChat() {
    if (state.abort || state.sending) return;
    if (window.EmberCode) window.EmberCode.close();
    state.current = null;
    $("messages").textContent = "";
    $("empty").classList.remove("hidden");
    $("chat-title").textContent = "New chat";
    $("model-select").value = state.defaultModel;
    showModel();
    fillCtx(0);
    $("kb-select").value = state.defaultKb || "none";
    $("exec-toggle").checked = false;
    $("invest-toggle").checked = false;
    $("invest-write").checked = false;
    document.querySelectorAll("[data-auto]").forEach(function (box) { box.checked = false; });
    $("project-select").value = ""; $("steps-toggle").checked = false;
    $("survival-toggle").checked = false; showBudget(null);
    clearAttach();
    window.EmberHome.reset();
    state.hostPin = "auto"; fillHostPill();
    syncExecControls(); syncInvest(); showModelWarn();
    renderChatList();
    closeSidebar();
    loadDraft();
    $("input").focus();
    window.EmberReady.warm();
  }

  async function openChat(id) {
    if (state.abort) return;
    if (state.sending && !state.polling) return;
    if (window.EmberCode) window.EmberCode.close();
    var d = await api("GET", "/api/conversations/" + id);
    state.current = id;
    window.EmberReady.clear();
    $("chat-title").textContent = d.conversation.title;
    if (state.models.some(function (m) { return m.name === d.conversation.model; })) $("model-select").value = d.conversation.model;
    showModel();
    fillCtx(d.conversation.ctx || 0);
    $("kb-select").value = d.conversation.kb;
    $("exec-toggle").checked = !!d.conversation.exec_on && state.caps.exec;
    state.restoring = true;
    $("invest-toggle").checked = !!d.conversation.invest_on;
    $("invest-write").checked = !!d.conversation.invest_write;
    var investAutoOn = String(d.conversation.invest_auto || "").split(",").filter(Boolean);
    document.querySelectorAll("[data-auto]").forEach(function (box) {
      box.checked = investAutoOn.indexOf(box.dataset.auto) >= 0;
    });
    state.restoring = false;
    $("project-select").value = d.conversation.project || ""; $("steps-toggle").checked = !!d.conversation.small_steps;
    $("survival-toggle").checked = !!d.conversation.survival;
    state.hostPin = d.conversation.host_pin || "auto";
    fillHostPill();
    showBudget(null); showModelWarn();
    if (d.conversation.target_id && state.targets.some(function (t) { return t.id === d.conversation.target_id; })) {
      $("target-select").value = String(d.conversation.target_id);
    }
    syncExecControls();
    syncInvest();
    renderConversation(d);
    window.EmberHome.load(d.conversation, d.messages.length);
    renderChatList();
    closeSidebar();
    loadDraft();
    scrollDown(true);
    if (d.conversation.busy) showBusyReply();
  }

  function renderConversation(d) {
    var box = $("messages");
    box.textContent = "";
    $("empty").classList.toggle("hidden", d.messages.length > 0);
    var actions = d.actions || [], offers = d.offers || [], asked = 0, how = null;
    d.messages.forEach(function (m) {
      if (m.role === "user") {
        addUser(m.content, m.images, d.conversation.id);
        asked = m.id;
        how = m;
        var mine = actions.filter(function (x) { return x.after_message_id === m.id; });
        if (mine.length) {
          var holder = el("div", "msg assistant");
          mine.forEach(function (x) { holder.appendChild(actionCard(x)); });
          box.appendChild(holder);
        }
      } else {
        var a = addAssistant();
        finishAssistant(a, m.content, m.thinking, m.sources, m.model, how);
        offers = offers.filter(function (o) {  // each under the reply to the message it came from
          if (o.message_id !== asked) return true;
          window.EmberRecords.place(a.extra, o);
          return false;
        });
      }
    });
    if (offers.length) {
      var rest = el("div", "msg assistant");
      offers.forEach(function (o) { window.EmberRecords.place(rest, o); });
      box.appendChild(rest);
    }
    window.EmberWork.foldAll(box);
  }

  function showBusyReply() {
    var a = addAssistant();
    a.status.textContent = "Still answering… Press Stop to cancel.";
    setSending(true);
    state.sending = true;
    state.polling = true;
    pollBusy(0, a);
  }

  function pollBusy(n, a) {
    clearTimeout(state.busyTimer);
    if (n >= BUSY_POLL_MAX) {
      a.status.textContent = "The reply is taking too long. Press Stop, then try again.";
      return;
    }
    state.busyTimer = setTimeout(function () {
      if (!state.current) return;
      api("GET", "/api/conversations/" + state.current).then(function (d) {
        if (d.conversation.busy) { pollBusy(n + 1, a); return; }
        state.polling = false;
        state.sending = false;
        setSending(false);
        openChat(state.current);
      }, function (e) { notice(e.message); state.polling = false; state.sending = false; setSending(false); });
    }, BUSY_POLL_MS);
  }

  function dropLastUser() {
    var rows = document.querySelectorAll("#messages .msg.user");
    if (rows.length) rows[rows.length - 1].remove();
  }

  async function recoverChat(id) {
    if (!id) return;
    state.abort = null;
    state.sending = false;
    state.polling = false;
    setSending(false);
    try { await openChat(id); } catch (e) { if (e.name !== "TypeError") notice(e.message); }
  }

  async function renameChat(c) {
    var t = window.prompt("Rename chat", c.title);
    if (t === null || !t.trim()) return;
    await api("PATCH", "/api/conversations/" + c.id, { title: t.trim().slice(0, 120) });
    if (state.current === c.id) $("chat-title").textContent = t.trim();
    await loadChats();
  }

  async function deleteChat(c) {
    if (state.current === c.id && (state.abort || state.sending)) { toast("Stop the answer first."); return; }
    try {
      await api("DELETE", "/api/conversations/" + c.id);
      if (state.current === c.id) newChat();
      await loadChats();
      toast("Chat deleted.", "Undo", function () {
        api("POST", "/api/deleted-chats/" + c.id + "/restore").then(loadChats).catch(function (e) { toast(e.message); });
      });
    } catch (e) { toast(e.message); }
  }

  function saveChatFile(c) {
    var a = el("a");
    a.href = "/api/conversations/" + c.id + "/export";
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  /* A short message that goes away by itself, with at most one thing to press. */
  function toast(text, label, fn) {
    var box = $("toast");
    clearTimeout(state.toastTimer);
    box.textContent = "";
    box.appendChild(el("span", "", text));
    if (label) {
      var b = el("button", "btn small", label); b.type = "button";
      b.addEventListener("click", function () { box.classList.add("hidden"); fn(); });
      box.appendChild(b);
    }
    box.classList.remove("hidden");
    state.toastTimer = setTimeout(function () { box.classList.add("hidden"); }, TOAST_MS);
  }

  /* What was typed but not sent, kept for each chat until this tab closes. */
  function draftKey(id) { return "ember-draft-" + (state.me ? state.me.id : 0) + "-" + (id || "new"); }

  function saveDraft() {
    try {
      if ($("input").value) window.sessionStorage.setItem(draftKey(state.current), $("input").value);
      else window.sessionStorage.removeItem(draftKey(state.current));
    } catch (e) { console.warn(e); }
  }

  function clearDraft(key) { try { window.sessionStorage.removeItem(key); } catch (e) { console.warn(e); } }

  function loadDraft() {
    try { $("input").value = window.sessionStorage.getItem(draftKey(state.current)) || ""; } catch (e) { console.warn(e); }
    autosize();
  }

  /* ---------- messages ---------- */
  function scrollDown(force) {
    var s = $("scroller");
    if (force || s.scrollHeight - s.scrollTop - s.clientHeight < 160) s.scrollTop = s.scrollHeight;
  }

  function notice(text, parent) {
    var n = el("div", "notice", text);
    (parent || $("messages")).appendChild(n);
  }

  function addUser(text, pics, convId) {
    var row = el("div", "msg user");
    var bubble = el("div", "bubble");
    if (pics && pics.length) bubble.appendChild(msgPics(pics, convId || state.current));
    if (text) bubble.appendChild(document.createTextNode(text));
    if (text && text.length > 6000) { bubble.classList.add("long"); bubble.tabIndex = 0; }
    row.appendChild(bubble);
    var foot = el("div", "msg-foot"), edit = el("button", "", "Edit"); edit.type = "button";
    edit.addEventListener("click", function () { editMessage(row); });
    foot.appendChild(edit);
    row.appendChild(foot);
    $("messages").appendChild(row);
  }

  /* The words in a sent message as they are shown now, so anything Ember blanked out stays out. */
  function messageText(row) {
    return Array.prototype.filter.call(row.querySelector(".bubble").childNodes, function (n) { return n.nodeType === 3; })
      .map(function (n) { return n.textContent; }).join("");
  }

  function editMessage(row) {
    if (state.abort || state.sending || row.querySelector(".msg-edit")) return;
    var form = el("div", "msg-edit"), box = el("textarea"), acts = el("div", "act-btns");
    var go = el("button", "btn small primary", "Send"), no = el("button", "btn small", "Cancel");
    var parts = [row.querySelector(".bubble"), row.querySelector(".msg-foot")];
    var close = function () { form.remove(); parts.forEach(function (p) { p.classList.remove("hidden"); }); };
    go.type = "button"; no.type = "button";
    box.value = messageText(row); box.maxLength = LONG_CHARS; box.setAttribute("aria-label", "Edit your message");
    go.addEventListener("click", function () { if (box.value.trim()) replay(row, box.value.trim(), close); });
    no.addEventListener("click", close);
    acts.appendChild(go); acts.appendChild(no); form.appendChild(box); form.appendChild(acts);
    parts.forEach(function (p) { p.classList.add("hidden"); });
    row.appendChild(form);
    box.focus();
  }

  /* Send a message again from its place in the chat. It and everything after it are replaced. */
  async function replay(row, text, done) {
    if (state.abort || state.sending || !state.current) return;
    var id = state.current, rows = Array.prototype.slice.call(document.querySelectorAll("#messages .msg.user"));
    var at = rows.indexOf(row), later = rows.length - 1 - at;
    if (later > 0 && !window.confirm("This replaces everything after this message in the chat (" + later + (later === 1 ? " later message" : " later messages") + " and the answers). Go on?")) return;
    state.sending = true;
    try {
      var d = await api("GET", "/api/conversations/" + id);
      var mine = d.messages.filter(function (m) { return m.role === "user"; });
      if (mine.length !== rows.length) throw new Error("This chat changed. Open it again, then try once more.");
      if ($("invest-toggle").checked && !window.EmberHome.raw()) await saveInvest();
      if (done) done();
      while (row.nextSibling) row.nextSibling.remove();
      row.remove();
      addUser(text, mine[at].images, id);
      scrollDown(true);
      await streamReply(id, text, mine[at].id);
    } catch (e) {
      state.sending = false;
      setSending(false);
      toast(e.message);
    }
  }

  function tryAgain(row) {
    var asked = row.previousElementSibling;
    while (asked && !asked.classList.contains("user")) asked = asked.previousElementSibling;
    if (asked) replay(asked, messageText(asked));
  }

  function msgPics(pics, convId) {
    var box = el("div", "msg-pics");
    (pics || []).slice(0, MAX_ATTACH).forEach(function (p) {
      var a = el("a");
      a.href = "/api/conversations/" + convId + "/images/" + p.id;
      a.target = "_blank";
      a.rel = "noopener";
      var img = el("img");
      img.alt = "Attached image";
      img.src = a.href;
      a.appendChild(img);
      box.appendChild(a);
    });
    return box;
  }

  function addAssistant() {
    var row = el("div", "msg assistant");
    var a = { row: row, status: el("div", "status"), thoughts: null, acts: el("div", ""), body: el("div", "body"), extra: el("div", ""), text: "", think: "", sources: [] };
    row.appendChild(a.status); row.appendChild(a.acts); row.appendChild(a.body); row.appendChild(a.extra);
    $("messages").appendChild(row);
    return a;
  }

  function phase(name) { if (window.EmberSmall) window.EmberSmall.phase(name); }

  /* The thinking text stays folded; its summary line shows that work is going on. */
  function startThink(a) {
    var start = Date.now();
    var tick = function () {
      a.thinkSecs = Math.round((Date.now() - start) / 1000);
      a.thinkLabel = "Thinking… " + a.thinkSecs + "s";
      if (a.thoughts) a.thoughts.firstChild.textContent = a.thinkLabel;
      if (!a.row.isConnected) clearInterval(a.thinkTimer);
    };
    setStatus(a, "");
    tick();
    setThinking(a, a.think);
    a.thoughts.classList.add("busy");
    a.thinkTimer = setInterval(tick, 1000);
    phase("Thinking");
  }

  function stopThink(a) {
    if (!a.thinkTimer) return;
    clearInterval(a.thinkTimer);
    a.thinkTimer = 0;
    a.thinkLabel = "Thought for " + a.thinkSecs + "s";
    if (a.thoughts) { a.thoughts.firstChild.textContent = a.thinkLabel; a.thoughts.classList.remove("busy"); }
  }

  function retry(text) {
    if (state.abort || state.sending) return;
    $("input").value = text;
    autosize();
    send();
  }

  /* A plain error with a way to try again. */
  function errorNotice(parent, message, text) {
    var n = el("div", "notice error-box");
    var label = el("span", "", message);
    n.appendChild(label);
    if (text) {
      var b = el("button", "btn small retry", "Tap to retry"); b.type = "button";
      b.addEventListener("click", function () { n.remove(); retry(text); });
      n.appendChild(b);
    }
    parent.appendChild(n);
    if (window.EmberSmall) window.EmberSmall.check().then(function () {
      if (!window.EmberSmall.ollamaUp()) label.textContent = "Ollama isn't answering.";
    });
  }

  function setThinking(a, text) {
    if (!text) return;
    if (!a.thoughts) {
      a.thoughts = el("details", "thoughts");
      a.thoughts.appendChild(el("summary", "", a.thinkLabel || "Thoughts"));
      a.thoughts.appendChild(el("div", ""));
      a.row.insertBefore(a.thoughts, a.body);
    }
    a.thoughts.lastChild.textContent = text;
  }

  /* The best passage at once, while the model is still reading: something to go on, and to check the answer against. */
  function peek(a) {
    var top = a.sources.filter(function (s) { return s.near; })[0];
    var link = top && window.EmberWork.pageLink(top, top.title);
    if (!link || a.text || a.row.querySelector(".peek")) return;
    var line = el("div", "peek muted small-text", "Reading ");
    line.appendChild(link);
    a.row.insertBefore(line, a.status);
  }

  /* how: { lane, guess, raw }, as the question was sent. */
  function finishAssistant(a, text, thinking, sources, model, how) {
    stopThink(a);
    a.status.remove();
    var reading = a.row.querySelector(".peek");
    if (reading) reading.remove();  // the source list below the answer has the same link
    setThinking(a, thinking);
    a.body.innerHTML = MD.render(text, { highlight: true });
    window.EmberWork.answer(a.extra, text, sources, how);
    var foot = el("div", "msg-foot");
    var copy = el("button", "", "Copy"); copy.type = "button";
    copy.addEventListener("click", function () { copyText(text, copy); });
    foot.appendChild(copy);
    var again = el("button", "", "Try again"); again.type = "button";
    again.addEventListener("click", function () { tryAgain(a.row); });
    foot.appendChild(again);
    if (model) foot.appendChild(el("span", "", model.replace(/:latest$/, "")));
    a.extra.insertBefore(foot, a.extra.firstChild);
  }

  function copyText(text, btn) {
    var done = function () { var o = btn.textContent; btn.textContent = "Copied"; setTimeout(function () { btn.textContent = o; }, 1200); };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done, function (e) { console.warn("copy failed", e); });
      return;
    }
    var ta = el("textarea"); ta.value = text; document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); done(); } catch (e) { console.warn("copy failed", e); }
    ta.remove();
  }

  /* ---------- sending ---------- */
  async function ensureChat() {
    if (state.current) return state.current;
    var c = await api("POST", "/api/conversations", { model: $("model-select").value, kb: $("kb-select").value, ctx: Number($("ctx-select").value) || 0 });
    state.current = c.id;
    return c.id;
  }

  function clock(s) { return s < 60 ? s + " s" : Math.floor(s / 60) + " min " + (s % 60) + " s"; }

  /* "about 3 min. 34s" was a fixed guess with the seconds waited behind it, and looked stuck. */
  function waiting(text, waited, eta) {
    if (!eta || /from disk/.test(text)) return text + " " + clock(waited) + " so far";
    if (waited < eta) return "Reading the chat. First words in about " + clock(eta - waited);
    return "Still reading, longer than expected. " + clock(waited) + " so far";
  }

  /* While waiting on the model, spin and count seconds: Ollama reports no load progress. */
  function setStatus(a, text, busy, eta) {
    clearInterval(a.busyTimer);
    a.busyTimer = 0;
    a.status.classList.toggle("busy", !!busy);
    a.status.textContent = text;
    if (text) phase(/from disk/.test(text) ? "Loading model" : /Thinking/.test(text) ? "Thinking" : "Working");
    if (!busy) return;
    var start = Date.now();
    a.busyTimer = setInterval(function () {
      if (!a.status.isConnected) { clearInterval(a.busyTimer); return; }
      a.status.textContent = waiting(text, Math.round((Date.now() - start) / 1000), eta || 0);
    }, 1000);
  }

  function handleEvent(a, ev) {
    if (ev.type === "status") setStatus(a, ev.text, ev.busy, ev.eta);
    else if (ev.type === "token") { a.text += ev.t; stopThink(a); setStatus(a, ""); phase("Writing"); }
    else if (ev.type === "rewrite") { a.text = ev.text; }  // the model went round in circles; the repeats are gone
    else if (ev.type === "think") { a.think += ev.t; if (!a.thinkTimer) startThink(a); }
    else if (ev.type === "sources") { a.sources = ev.sources || []; peek(a); }
    else if (ev.type === "notice") notice(ev.text, a.extra);
    else if (ev.type === "error") errorNotice(a.extra, ev.message, a.question);
    else if (ev.type === "redact_user") {
      var bubbles = document.querySelectorAll("#messages .msg.user .bubble");
      if (bubbles.length) bubbles[bubbles.length - 1].textContent = ev.content || "";
    } else if (ev.type === "title" && ev.title) $("chat-title").textContent = ev.title;
    else if (ev.type === "host") { showHostEvent(ev); }
    else if (ev.type === "action" || ev.type === "confirm") { setStatus(a, ""); placeAction(a, ev.action); }
    else if (ev.type === "paused") { a.paused = true; setStatus(a, ""); }
    else if (ev.type === "budget") showBudget(ev.usage, ev.code);
    else if (ev.type === "small_talk") window.EmberReady.warm(true);
    else if (ev.type === "record_offer") window.EmberRecords.place(a.extra, ev.offer);
    else if (ev.type === "plan") {
      a.plan = el("ol", "plan");
      (ev.steps || []).forEach(function (s) { a.plan.appendChild(el("li", "", s)); });
      a.extra.appendChild(a.plan);
    } else if (ev.type === "progress" && a.plan && a.plan.children[ev.index]) {
      a.plan.children[ev.index].className = ev.status;
      setStatus(a, "Step " + (ev.index + 1) + " of " + ev.total + (ev.status === "done" ? " done" : "…"));
    }
  }

  function placeAction(a, action) {
    var old = document.querySelector('.act[data-id="' + action.id + '"]');
    var card = actionCard(action);
    if (old) old.replaceWith(card); else a.acts.appendChild(card);
  }

  async function readStream(res, a) {
    var reader = res.body.getReader(), dec = new TextDecoder(), buf = "", last = 0;
    for (var n = 0; n < MAX_STREAM_EVENTS; n++) {
      var r = await reader.read();
      if (r.done) break;
      buf += dec.decode(r.value, { stream: true });
      var lines = buf.split("\n");
      buf = lines.pop();
      lines.forEach(function (line) {
        if (!line.trim()) return;
        var ev = JSON.parse(line);
        if (ev && ev.type === "ping") return;
        handleEvent(a, ev);
      });
      var t = Date.now();
      if (t - last > RENDER_MS) {
        last = t;
        setThinking(a, a.think);
        a.body.innerHTML = MD.render(a.text, { highlight: false });
        scrollDown(false);
      }
    }
  }

  function streamReply(id, text, replaceFrom) {
    var raw = window.EmberHome.raw();
    var investOn = !raw && $("invest-toggle").checked;
    var canRun = !raw && !investOn && !!state.caps.exec;
    var commandsOn = canRun && $("exec-toggle").checked && !!$("target-select").value;
    var pin = $("host-pill").value || state.hostPin || "auto";
    var pics = (replaceFrom ? [] : state.pendingImages || []).slice(0, MAX_ATTACH).map(function (p) {
      return { mime: p.mime, data: p.data };
    });
    return streamInto("/api/conversations/" + id + "/messages", {
      content: text, model: $("model-select").value, ctx: Number($("ctx-select").value) || 0, kb: $("kb-select").value, think: $("think-toggle").checked,
      exec: commandsOn, investigate: investOn, host_pin: pin,
      target_id: commandsOn ? Number($("target-select").value) : (pin !== "auto" && pin !== "0" ? Number(pin) : null),
      project: $("project-select").value, small_steps: canRun && $("steps-toggle").checked,
      survival: $("survival-toggle").checked, lane: window.EmberHome.lane(), raw: raw, images: pics, replace_from: replaceFrom || null
    }, true);
  }

  async function showFailure(a) {
    if (a.row && a.row.parentNode) a.row.remove();
    await recoverChat(state.current);
    errorNotice($("messages"), a.failure, a.question);
    var shown = document.querySelectorAll("#messages .msg.user .bubble");
    var kept = shown.length && shown[shown.length - 1].textContent === a.question;
    if (a.question && !kept && !$("input").value) { $("input").value = a.question; autosize(); }  // never lose what was typed
    scrollDown(true);
    loadChats().catch(function (err) { console.warn(err); });
  }

  /* The chat is already answering: put the text back and wait for that reply. */
  function alreadyBusy(a, message, payload, addedUser) {
    if (a.row && a.row.parentNode) a.row.remove();
    if (addedUser) {
      dropLastUser();
      if (payload && payload.content) { $("input").value = payload.content; autosize(); }
    }
    notice(message);
    showBusyReply();
    state.abort = null;
    scrollDown(false);
  }

  function endReply(a, model) {
    if (a.paused && !a.text) { a.status.remove(); a.body.remove(); }
    else if (a.paused) { a.status.remove(); a.body.innerHTML = MD.render(a.text, { highlight: true }); }
    else finishAssistant(a, a.text || (a.think ? "" : "_(no reply)_"), a.think, a.sources, model, a.how);
    window.EmberWork.foldAll($("messages"));
    state.abort = null;
    state.sending = false;
    setSending(false);
    $("sr-status").textContent = "";
    setTimeout(function () { $("sr-status").textContent = "Ember has answered."; }, 100);
    scrollDown(false);
    loadChats().catch(function (e) { console.warn(e); });
  }

  async function streamInto(url, payload, addedUser) {
    if (window.EMBER_DEMO) return;
    var a = addAssistant();
    a.status.textContent = "Starting…";
    a.question = payload.images && payload.images.length ? "" : payload.content;
    a.how = { lane: payload.lane, raw: payload.raw };
    state.abort = new AbortController();
    setSending(true);
    var model = $("model-select").value;
    try {
      var res = await fetch(url, {
        method: "POST", credentials: "same-origin", signal: state.abort.signal,
        headers: { "Content-Type": "application/json", "X-Ember": "1" },
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        var d = await res.json().catch(function () { return {}; });
        throw apiError(d, res.status);
      }
      var home = res.headers.get("X-Ember-Home");
      if (home) { a.how.guess = JSON.parse(home).guess; window.EmberHome.heard(JSON.parse(home)); }
      await readStream(res, a);
    } catch (e) {
      if (e.status === 409) { alreadyBusy(a, e.message, payload, addedUser); return; }
      if (e.name === "AbortError") notice("Stopped.", a.extra);
      else {
        a.failure = e.name === "TypeError" ? "Can't reach Ember. Check the connection." : e.message;
        if (state.current) { await showFailure(a); return; }
      }
    }
    endReply(a, model);
  }

  async function stopTurn() {
    if (state.abort) state.abort.abort();
    var id = state.current;
    if (!id) { state.sending = false; setSending(false); return; }
    try { await api("POST", "/api/conversations/" + id + "/stop"); }
    catch (e) { console.warn(e); }
    if (!state.abort) {
      state.sending = false;
      setSending(false);
      openChat(id).catch(function (e) { console.warn(e); });
    }
  }

  async function send(ev) {
    if (ev) ev.preventDefault();
    if (state.abort || state.sending) { stopTurn(); return; }
    var now = Date.now();
    if (now - state.lastSend < SEND_GAP_MS) return;
    var input = $("input"), text = withTexts(input.value.trim());
    var pending = state.pendingImages || [];
    if (!text && !pending.length) return;
    if (!roomFor(text)) return;
    if (!$("model-select").value) { notice("No model available. Is Ollama running?"); return; }
    state.sending = true;
    state.lastSend = now;
    var sentFrom = draftKey(state.current);
    try {
      var id = await ensureChat();
      if ($("invest-toggle").checked && !window.EmberHome.raw()) await saveInvest();
      input.value = ""; autosize(); clearDraft(sentFrom);
      $("empty").classList.add("hidden");
      window.EmberHome.started();
      addUser(text || "[image]", pending.map(function (p, i) { return { id: "local-" + i, mime: p.mime, preview: p.preview }; }), id);
      var lastPics = document.querySelectorAll("#messages .msg.user .msg-pics img");
      pending.forEach(function (p, i) { if (lastPics[lastPics.length - pending.length + i]) lastPics[lastPics.length - pending.length + i].src = p.preview; });
      scrollDown(true);
      if (!$("invest-toggle").checked && state.chats.every(function (c) { return c.id !== id; })) {
        $("chat-title").textContent = (text || "Image").slice(0, 60);
      }
      var reply = streamReply(id, text);
      clearAttach();
      await reply;
    } catch (e) {
      state.sending = false;
      setSending(false);
      notice(e.message);
    }
  }

  function setSending(on) {
    var b = $("send-btn");
    if (on) window.EmberReady.clear();
    b.classList.toggle("stop", on);
    b.title = on ? "Stop" : "Send (Enter)";
    b.setAttribute("aria-label", on ? "Stop the answer" : "Send");
    b.querySelector("use").setAttribute("href", on ? "#i-stop" : "#i-up");
    phase(on ? "Working" : "");
    if (!on && window.EmberSmall) window.EmberSmall.check();
  }

  function autosize() {
    var t = $("input");
    t.style.height = "auto";
    t.style.height = Math.min(t.scrollHeight, 220) + "px";
  }

  /* What was typed, then each attached text file under its name. */
  function withTexts(typed) {
    return [typed].concat(state.pendingTexts.map(function (f) { return "[File: " + f.name + "]\n" + f.text; }))
      .filter(Boolean).join("\n\n");
  }

  /* The longest message a context takes. The server decides; this only offers the size that fits. */
  function charsFor(ctx) { return Math.max(SHORT_CHARS, Math.min(LONG_CHARS, Math.floor(ctx * 0.55 * 3.5))); }

  function roomFor(text) {
    var m = currentModel(), now = Number($("ctx-select").value) || (m && m.ctx) || 8192;
    if (text.length <= charsFor(now)) return true;
    var fits = ((m && m.ctx_choices) || []).filter(function (n) { return n > now && text.length <= charsFor(n); })[0];
    var size = "That is about " + Math.round(text.length / 3500) + "K tokens, too much for a " + ctxLabel(now) + " context.";
    if (!fits) { toast(size + " Pick a smaller model with a bigger Context, or send less."); return false; }
    toast(size, "Use " + ctxLabel(fits), function () { $("ctx-select").value = String(fits); saveCtx(); });
    return false;
  }

  async function takeText(file) {
    if (state.pendingTexts.length >= MAX_ATTACH) throw new Error("At most 4 text files.");
    if (file.size > MAX_TEXT_BYTES) throw new Error(file.name + " is too big. The most Ember can read at once is about 280,000 characters.");
    var text = await file.text();
    if (text.indexOf("\u0000") >= 0) throw new Error(file.name + " is not a text file.");
    if (!text.trim()) throw new Error(file.name + " is empty.");
    if (withTexts("").length + text.length > LONG_CHARS) throw new Error(file.name + " is too long. The most Ember can read at once is about 280,000 characters.");
    state.pendingTexts.push({ name: file.name.slice(0, 100), text: text.replace(/\r\n/g, "\n") });
  }

  function textChip(f, i) {
    var chip = el("div", "attach-text", f.name + " · about " + Math.max(1, Math.round(f.text.length / 3500)) + "K tokens ");
    var rm = el("button", "", "×"); rm.type = "button"; rm.setAttribute("aria-label", "Remove " + f.name);
    rm.addEventListener("click", function () { state.pendingTexts.splice(i, 1); renderAttach(); });
    chip.appendChild(rm);
    return chip;
  }

  function clearAttach() {
    state.pendingImages = [];
    state.pendingTexts = [];
    renderAttach();
  }

  function renderAttach() {
    var row = $("attach-row");
    if (!row) return;
    row.textContent = "";
    var pics = state.pendingImages || [];
    row.classList.toggle("hidden", !pics.length && !state.pendingTexts.length);
    state.pendingTexts.forEach(function (f, i) { row.appendChild(textChip(f, i)); });
    pics.forEach(function (p, i) {
      var box = el("div", "attach-thumb");
      var img = el("img"); img.alt = "Attached image"; img.src = p.preview;
      var rm = el("button", "", "×"); rm.type = "button"; rm.title = "Remove image";
      rm.addEventListener("click", function () { state.pendingImages.splice(i, 1); renderAttach(); });
      box.appendChild(img); box.appendChild(rm); row.appendChild(box);
    });
  }

  function onPaste(ev) {
    var items = ev.clipboardData && ev.clipboardData.items;
    if (!items) return;
    var files = [];
    for (var i = 0; i < items.length && i < 8; i++) {
      if (items[i].type && items[i].type.indexOf("image/") === 0) {
        var f = items[i].getAsFile();
        if (f) files.push(f);
      }
    }
    if (files.length) { ev.preventDefault(); takeFiles(files); }
  }

  async function takeFiles(list) {
    var files = Array.prototype.slice.call(list || [], 0, MAX_ATTACH);
    for (var i = 0; i < files.length; i++) {
      var isText = files[i].type.indexOf("image/") !== 0;
      if (!isText && state.pendingImages.length >= MAX_ATTACH) { notice("At most 4 images."); break; }
      try { if (isText) await takeText(files[i]); else state.pendingImages.push(await resizeImage(files[i])); }
      catch (e) { toast(e.message || "Could not read that file."); }
    }
    renderAttach();
  }

  function resizeImage(file) {
    return new Promise(function (resolve, reject) {
      if (!file || (file.type && file.type.indexOf("image/") !== 0 && file.type !== "")) {
        reject(new Error("Attach a JPEG, PNG, or WebP image.")); return;
      }
      var url = URL.createObjectURL(file);
      var img = new Image();
      img.onload = function () {
        try { resolve(drawResized(img)); }
        catch (e) { reject(e); }
        URL.revokeObjectURL(url);
      };
      img.onerror = function () { URL.revokeObjectURL(url); reject(new Error("Could not read that image.")); };
      img.src = url;
    });
  }

  function drawResized(img) {
    var w = img.naturalWidth || img.width, h = img.naturalHeight || img.height;
    if (!w || !h) throw new Error("Could not read that image.");
    var scale = Math.min(1, MAX_EDGE / Math.max(w, h));
    var cw = Math.max(1, Math.round(w * scale)), ch = Math.max(1, Math.round(h * scale));
    var canvas = document.createElement("canvas");
    canvas.width = cw; canvas.height = ch;
    var ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("Could not resize that image.");
    ctx.drawImage(img, 0, 0, cw, ch);
    var dataUrl = canvas.toDataURL("image/jpeg", JPEG_QUALITY);
    var comma = dataUrl.indexOf(",");
    return { mime: "image/jpeg", data: dataUrl.slice(comma + 1), preview: dataUrl };
  }

  /* ---------- admin ---------- */
  function adminMsg(t) { $("admin-msg").textContent = t; }

  async function loadUsers() {
    var d = await api("GET", "/api/admin/users");
    var body = $("users-body");
    body.textContent = "";
    d.users.forEach(function (u) { body.appendChild(userRow(u)); });
  }

  function userRow(u) {
    var tr = el("tr");
    tr.appendChild(el("td", "", u.username + (state.me && u.id === state.me.id ? " (you)" : "")));
    ["is_admin", "is_active", "can_exec"].forEach(function (field) {
      var td = el("td"), cb = el("input");
      cb.type = "checkbox"; cb.checked = !!u[field];
      cb.addEventListener("change", function () { patchUser(u, field, cb); });
      td.appendChild(cb); tr.appendChild(td);
    });
    var td = el("td"), pw = el("input"), set = el("button", "btn small", "Set password");
    pw.type = "password"; pw.placeholder = "new password"; pw.minLength = 10; pw.maxLength = 256; pw.autocomplete = "new-password";
    pw.className = "hidden";
    set.type = "button";
    set.addEventListener("click", function () {
      if (pw.classList.contains("hidden")) { pw.classList.remove("hidden"); pw.focus(); return; }
      resetPassword(u, pw);
    });
    td.appendChild(pw); td.appendChild(set); tr.appendChild(td);
    return tr;
  }

  async function patchUser(u, field, cb) {
    var body = {}; body[field] = cb.checked;
    try { await api("PATCH", "/api/admin/users/" + u.id, body); adminMsg("Saved " + u.username + "."); }
    catch (e) { cb.checked = !cb.checked; adminMsg(e.message); }
  }

  async function resetPassword(u, input) {
    try {
      await api("PATCH", "/api/admin/users/" + u.id, { password: input.value });
      input.value = ""; input.classList.add("hidden");
      adminMsg("Password set for " + u.username + ". Their other sessions were signed out.");
      if (state.me && u.id === state.me.id) showLogin();
    } catch (e) { adminMsg(e.message); }
  }

  async function addUserSubmit(ev) {
    ev.preventDefault();
    try {
      await api("POST", "/api/admin/users", { username: $("nu-name").value.trim(), password: $("nu-pass").value, is_admin: $("nu-admin").checked });
      adminMsg("Added " + $("nu-name").value.trim() + ".");
      $("add-user").reset();
      await loadUsers();
    } catch (e) { adminMsg(e.message); }
  }

  async function changePassword(ev) {
    ev.preventDefault();
    try {
      await api("POST", "/api/me/password", { current: $("pw-cur").value, new: $("pw-new").value });
      $("pw-form").reset();
      $("pw-dlg").close();
      showLogin();
      $("login-error").textContent = "Password changed. Sign in again.";
    } catch (e) { $("pw-msg").textContent = e.message; }
  }

  /* ---------- login ---------- */
  async function login(ev) {
    ev.preventDefault();
    $("login-error").textContent = "";
    try {
      var me = await api("POST", "/api/login", { username: $("login-user").value.trim(), password: $("login-pass").value });
      $("login-pass").value = "";
      var full = await api("GET", "/api/me");
      await showApp(full || me);
    } catch (e) {
      $("login-error").textContent = e.message;
      if ($("login-error").scrollIntoView) $("login-error").scrollIntoView({ block: "nearest" });
    }
  }

  async function logout() {
    try { await api("POST", "/api/logout"); } catch (e) { console.warn(e); }
    try { window.sessionStorage.clear(); } catch (e) { console.warn(e); }
    if (window.history && window.history.replaceState) window.history.replaceState(null, "", location.pathname);
    showLogin();
  }

  /* ---------- commands (phase 2) ---------- */
  function fmtTime(sec) {
    if (!sec) return "";
    var d = new Date(sec * 1000);
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) + " " +
      d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  }

  async function loadTargets() {
    var d;
    try { d = await api("GET", "/api/targets"); } catch { d = { targets: [], exec: false }; }
    state.caps = d; state.targets = d.targets || []; state.hosts = d.hosts || [];
    var sel = $("target-select");
    sel.textContent = "";
    state.targets.forEach(function (t) {
      var o = el("option", "", t.name + (t.kind === "local" ? " (this computer)" : " · " + t.host));
      o.value = String(t.id); sel.appendChild(o);
    });
    var show = !!d.exec && state.targets.length > 0;
    $("exec-wrap").classList.toggle("hidden", !show);
    if (!show) $("exec-toggle").checked = false;
    fillHostPill();
    syncExecControls();
  }

  function fillHostPill() {
    var sel = $("host-pill");
    if (!sel) return;
    var show = !!state.caps.exec;
    sel.classList.toggle("hidden", !show);
    if (!show) return;
    var keep = state.hostPin || "auto";
    sel.textContent = "";
    (state.hosts.length ? state.hosts : [{ id: "auto", label: "Auto" }]).forEach(function (h) {
      var o = el("option", "", h.id === "auto" ? "Auto" : h.label);
      o.value = String(h.id); sel.appendChild(o);
    });
    sel.value = keep;
    if (!sel.value) sel.value = "auto";
    state.hostPin = sel.value;
  }

  function showHostEvent(ev) {
    if (ev.choices) state.hosts = ev.choices;
    if (ev.pin) state.hostPin = String(ev.pin);
    fillHostPill();
    if (ev.label) $("host-pill").title = "Acting on " + ev.label;
  }

  function saveHostPin() {
    state.hostPin = $("host-pill").value || "auto";
    if (!state.current) return;
    api("PATCH", "/api/conversations/" + state.current, { host_pin: state.hostPin })
      .catch(function (e) { console.warn(e); });
  }

  function syncExecControls() {
    $("target-select").classList.toggle("hidden", !$("exec-toggle").checked);
  }

  function investAuto() {
    var names = [];
    document.querySelectorAll("[data-auto]").forEach(function (box) { if (box.checked) names.push(box.dataset.auto); });
    return names;
  }

  function syncInvest() {
    var on = $("invest-toggle").checked;
    $("invest-panel").classList.toggle("hidden", !on);
    var autos = investAuto();
    $("invest-warn").classList.toggle("hidden", !on || !autos.length);
    $("invest-warn").textContent = "Auto-approve is on. Ember will run those commands in this chat without asking. That is a bad idea on a computer you care about.";
    if (on) { $("exec-toggle").checked = false; syncExecControls(); }
  }

  function saveInvest() {
    if (!state.current || state.restoring) return Promise.resolve();
    return api("PUT", "/api/conversations/" + state.current + "/investigate", {
      enabled: $("invest-toggle").checked, write_mode: $("invest-write").checked, auto: investAuto()
    });
  }

  function onAutoChange(box) {
    if (state.restoring) return;
    if (box.checked && !window.confirm("Auto-approve is a bad idea. Ember will run these commands in this chat without asking you first. Turn it on anyway?")) {
      box.checked = false;
    }
    syncInvest();
    saveInvest().catch(function (e) { notice(e.message); });
  }

  async function loadSshKey() {
    var d = await api("GET", "/api/me/ssh-key");
    state.sshPublic = d.public_key || "";
    $("invest-key-state").textContent = d.has_key ? "SSH key is ready. Copy it onto the other computer." : "No SSH key yet. A key is safer than a password.";
    $("invest-pub").textContent = state.sshPublic;
    $("invest-pub-wrap").classList.toggle("hidden", !d.has_key);
    $("invest-key-btn").textContent = d.has_key ? "Make a new SSH key" : "Make an SSH key";
  }

  async function makeSshKey() {
    if (state.sshPublic && !window.confirm("Replace the SSH key? Install the new public key on the other computer.")) return;
    await api("POST", "/api/me/ssh-key", {});
    await loadSshKey();
  }

  async function pasteSshKey() {
    var text = $("invest-paste-key").value.trim();
    if (text.length < 40) { notice("Paste the whole private key."); return; }
    if (!window.confirm("Save this private key on this computer, encrypted? It is not a chat password.")) return;
    await api("POST", "/api/me/ssh-key", { private_key: text });
    $("invest-paste-key").value = "";
    await loadSshKey();
  }

  async function forgetHost() {
    var host = window.prompt("Forget the saved key for which computer? Type its name or IP.", "");
    if (!host || !host.trim()) return;
    await api("POST", "/api/me/ssh-known/forget", { host: host.trim(), port: 22 });
    notice("Saved key forgotten for " + host.trim() + ".");
  }

  function investButtons(x) {
    var btns = el("div", "act-btns");
    var approve = el("button", "btn primary small", "Approve");
    var edit = el("input", "act-edit");
    edit.type = "text"; edit.value = x.command; edit.maxLength = 2000;
    edit.setAttribute("aria-label", "Edit the command");
    var runEdit = el("button", "btn small", "Run edited");
    var deny = el("button", "btn small", "Deny");
    approve.type = "button"; runEdit.type = "button"; deny.type = "button";
    approve.addEventListener("click", function () { decideInvest(x.id, "approve", ""); });
    runEdit.addEventListener("click", function () { decideInvest(x.id, "edit", edit.value); });
    deny.addEventListener("click", function () { decideInvest(x.id, "deny", ""); });
    btns.appendChild(approve); btns.appendChild(edit); btns.appendChild(runEdit); btns.appendChild(deny);
    return btns;
  }

  async function decideInvest(id, decision, command, wish) {
    if (state.abort || state.sending) return;
    var btns = document.querySelector('.act[data-id="' + id + '"] > .act-btns, .act[data-id="' + id + '"] > .act-ask');
    var a = addAssistant();
    a.status.textContent = "Starting…";
    state.sending = true;
    state.abort = new AbortController();
    setSending(true);
    try {
      var res = await fetch("/api/investigate/actions/" + id, {
        method: "POST", credentials: "same-origin", signal: state.abort.signal,
        headers: { "Content-Type": "application/json", "X-Ember": "1" },
        body: JSON.stringify({ decision: decision, command: command || "", wish: wish || "" })
      });
      if (!res.ok) {
        a.row.remove();
        var d = await res.json().catch(function () { return {}; });
        throw apiError(d, res.status);
      }
      if (btns) btns.remove();
      await readStream(res, a);
    } catch (e) {
      if (e.name !== "AbortError") notice(e.message, a.row.parentNode ? a.extra : $("messages"));
    } finally {
      if (a.row.parentNode) {
        if (a.paused && !a.text) { a.status.remove(); a.body.remove(); }
        else if (a.paused) { a.status.remove(); a.body.innerHTML = MD.render(a.text, { highlight: true }); }
        else finishAssistant(a, a.text || "_(no reply)_", a.think, a.sources, $("model-select").value);
      }
      window.EmberWork.foldAll($("messages"));
      state.abort = null;
      state.sending = false;
      setSending(false);
      scrollDown(false);
    }
  }

  function saveChatExec() {
    if (!state.current) return;
    api("PATCH", "/api/conversations/" + state.current, { exec_on: $("exec-toggle").checked, target_id: Number($("target-select").value) || null })
      .catch(function (e) { console.warn(e); });
  }

  function statusText(x) {
    if (x.status === "pending") return "waiting for you";
    if (x.status === "ran") {
      var bit = "exit " + x.exit_code + (x.mode === "confirmed" ? " · confirmed" : " · auto");
      if (x.duration_ms || x.duration_ms === 0) bit += " · " + x.duration_ms + " ms";
      return bit;
    }
    return x.status;
  }

  function actionCard(x) {
    var card = el("div", "act" + (x.risk === "risky" ? " risky" : ""));
    card.dataset.id = String(x.id);
    card.action = x;
    var head = el("div", "act-head");
    head.appendChild(el("span", "act-target", x.target));
    head.appendChild(el("span", "act-cmd", x.command));
    var ok = x.status === "ran" && x.exit_code === 0;
    head.appendChild(el("span", "act-status" + (ok ? " ok" : (x.status === "ran" || x.status === "failed" || x.status === "blocked" ? " bad" : "")), statusText(x)));
    card.appendChild(head);
    if (x.reason) card.appendChild(el("div", "act-why", x.reason));
    if (x.diff) {
      var dd = el("details", "diff"); dd.open = x.status === "pending";
      dd.appendChild(el("summary", "", "Changes"));
      dd.appendChild(window.EmberWork.diff(x.diff)); card.appendChild(dd);
    }
    if (x.risk === "risky" && x.risk_reasons && x.risk_reasons.length && !(x.practice && x.status === "pending")) card.appendChild(el("div", "act-risk", "Needs your OK: " + x.risk_reasons.join(", ")));
    if (x.status === "pending" && x.practice) {
      card.appendChild(window.EmberPractice.body(x.practice));
      card.appendChild(window.EmberPractice.buttons(x, function (decision, command, wish) {
        (x.kind === "investigate" ? decideInvest : decideCmd)(x.id, decision, command, wish);
      }));
    } else if (x.status === "pending" && x.kind === "investigate") {
      card.appendChild(investButtons(x));
    } else if (x.status === "pending") {
      card.appendChild(commandButtons(x));
    }
    if (x.output) card.appendChild(outputBlock(x));
    return card;
  }

  function commandButtons(x) {
    var btns = el("div", "act-btns");
    var approve = el("button", "btn primary small", "Approve");
    var edit = el("input", "act-edit");
    edit.type = "text"; edit.value = x.command; edit.maxLength = 2000;
    edit.setAttribute("aria-label", "Edit the command");
    var runEdit = el("button", "btn small", "Run edited");
    var deny = el("button", "btn small", "Deny");
    approve.type = "button"; runEdit.type = "button"; deny.type = "button";
    approve.addEventListener("click", function () { decideCmd(x.id, "approve", ""); });
    runEdit.addEventListener("click", function () { decideCmd(x.id, "edit", edit.value); });
    deny.addEventListener("click", function () { decideCmd(x.id, "deny", ""); });
    btns.appendChild(approve); btns.appendChild(edit); btns.appendChild(runEdit); btns.appendChild(deny);
    return btns;
  }

  function outputBlock(x) {
    var det = el("details");
    var preview = Number(x.preview_chars || 400);
    var longOut = x.output.length > preview || x.truncated;
    det.appendChild(el("summary", "", longOut ? "Output (expand)" : "Output"));
    var pre = el("pre", "", longOut ? x.output.slice(0, preview) : x.output);
    det.appendChild(pre);
    if (longOut) {
      var more = el("button", "btn small ghost", "Show full output"); more.type = "button";
      more.addEventListener("click", function () { pre.textContent = x.output; more.remove(); });
      det.appendChild(more);
    }
    if (x.output.length < preview) det.open = true;
    return det;
  }

  async function decideCmd(id, decision, command, wish) {
    if (state.abort || state.sending) return;
    var card = document.querySelector('.act[data-id="' + id + '"] > .act-btns, .act[data-id="' + id + '"] > .act-ask');
    if (card) card.remove();
    await streamInto("/api/actions/" + id + "/decide", { decision: decision, command: command || "", wish: wish || "" }, false);
  }

  function showTab(name) {
    document.querySelectorAll(".tab[data-tab]").forEach(function (t) { t.classList.toggle("active", t.dataset.tab === name); });
    ["users", "targets", "audit", "health"].forEach(function (n) { $("tab-" + n).classList.toggle("hidden", n !== name); });
    adminMsg("");
    var X = window.EmberExtras;
    var load = { users: function () { return Promise.all([loadUsers(), X && X.loadInvites()]); }, targets: loadExecAdmin, audit: loadAudit, health: X && X.loadHealth };
    load[name]().catch(function (e) { adminMsg(e.message); });
  }

  async function loadExecAdmin() {
    var d = await api("GET", "/api/admin/exec");
    $("master-toggle").checked = d.exec_enabled;
    $("master-label").textContent = d.exec_enabled ? "On" : "Off";
    var credName = {};
    d.credentials.forEach(function (c) { credName[c.id] = c.name; });
    var body = $("targets-body");
    body.textContent = "";
    d.targets.forEach(function (t) { body.appendChild(targetRow(t, credName)); });
    renderCreds(d.credentials);
    renderPresets(d.presets);
    syncTargetForm();
  }

  function targetRow(t, credName) {
    var tr = el("tr");
    tr.appendChild(el("td", "", t.name));
    var where = t.kind === "local" ? "This computer" : (t.kind === "printer" ? "printer " + t.host : t.username + "@" + t.host + ":" + t.port + " · " + t.os);
    tr.appendChild(el("td", "", where + " · roles: " + (t.roles || "general")));
    tr.appendChild(el("td", "", t.kind === "local" ? "—" : (credName[t.credential_id] || "none")));
    tr.appendChild(el("td", "fp", t.kind === "local" ? "—" : (t.host_fingerprint || "not seen yet")));
    var on = el("input"); on.type = "checkbox"; on.checked = !!t.enabled;
    on.addEventListener("change", function () { api("PATCH", "/api/admin/targets/" + t.id, { enabled: on.checked }).then(loadTargets, function (e) { adminMsg(e.message); }); });
    var tdOn = el("td"); tdOn.appendChild(on); tr.appendChild(tdOn);
    var td = el("td");
    [["Test", function () { testTarget(t); }], ["Reset key", function () { resetFp(t); }], ["Delete", function () { deleteTarget(t); }]].forEach(function (b) {
      if (b[0] === "Reset key" && t.kind === "local") return;
      var btn = el("button", "btn small" + (b[0] === "Delete" ? " danger" : ""), b[0]); btn.type = "button";
      btn.addEventListener("click", b[1]); td.appendChild(btn);
    });
    tr.appendChild(td);
    return tr;
  }

  function renderCreds(creds) {
    var box = $("creds-list"), sel = $("nt-cred");
    box.textContent = ""; sel.textContent = "";
    var none = el("option", "", "no credential"); none.value = ""; sel.appendChild(none);
    if (!creds.length) box.appendChild(el("div", "muted small-text", "No credentials yet."));
    creds.forEach(function (c) {
      var o = el("option", "", c.name + " (" + c.kind + ")"); o.value = String(c.id); sel.appendChild(o);
      var row = el("div", "cred");
      var head = el("div", "act-head");
      head.appendChild(el("strong", "", c.name));
      head.appendChild(el("span", "act-target", c.kind === "key" ? "SSH key" : "password (hidden)"));
      head.appendChild(el("span", "spacer"));
      if (c.public_key) { var cp = el("button", "btn small", "Copy public key"); cp.type = "button"; cp.addEventListener("click", function () { copyText(c.public_key, cp); }); head.appendChild(cp); }
      var del = el("button", "btn small danger", "Delete"); del.type = "button";
      del.addEventListener("click", function () { if (window.confirm("Delete credential " + c.name + "?")) api("DELETE", "/api/admin/credentials/" + c.id).then(loadExecAdmin, function (e) { adminMsg(e.message); }); });
      head.appendChild(del);
      row.appendChild(head);
      if (c.public_key) row.appendChild(el("div", "pub", c.public_key));
      box.appendChild(row);
    });
  }

  function syncTargetForm() {
    var kind = $("nt-kind").value, remote = kind !== "local";
    document.querySelectorAll("#add-target .ssh-only").forEach(function (n) { n.classList.toggle("hidden", !remote); });
    document.querySelectorAll("#add-target .login-only").forEach(function (n) { n.classList.toggle("hidden", kind !== "ssh"); });
    $("nt-host").placeholder = kind === "printer" ? "printer LAN IP" : "host or IP";
  }

  function renderPresets(presets) {
    var box = $("nt-presets"); box.textContent = "";
    (presets || []).forEach(function (p) {
      var b = el("button", "btn small ghost", p.name); b.type = "button"; b.title = "Fill the form for " + p.name;
      b.addEventListener("click", function () {
        $("nt-name").value = p.name; $("nt-kind").value = p.kind; $("nt-os").value = p.os || "linux";
        $("nt-roles").value = p.roles || "general"; $("nt-port").value = String(p.port || 22);
        if (p.username) $("nt-user").value = p.username;
        syncTargetForm(); $("nt-host").focus();
      });
      box.appendChild(b);
    });
  }

  async function setMaster() {
    var on = $("master-toggle").checked;
    if (on && !window.confirm("Turn on command running? Users allowed to run commands can let the model run them on enabled targets.")) { $("master-toggle").checked = false; return; }
    try { await api("PUT", "/api/admin/exec", { exec_enabled: on }); $("master-label").textContent = on ? "On" : "Off"; await loadTargets(); }
    catch (e) { $("master-toggle").checked = !on; adminMsg(e.message); }
  }

  async function addTarget(ev) {
    ev.preventDefault();
    var body = { name: $("nt-name").value.trim(), kind: $("nt-kind").value, host: $("nt-host").value.trim(),
      port: Number($("nt-port").value) || 22, username: $("nt-user").value.trim(), os: $("nt-os").value,
      credential_id: Number($("nt-cred").value) || null, roles: $("nt-roles").value.trim() || "general" };
    try { await api("POST", "/api/admin/targets", body); $("add-target").reset(); adminMsg("Target added. Use Test to check it."); await loadExecAdmin(); await loadTargets(); }
    catch (e) { adminMsg(e.message); }
  }

  async function addCred(ev) {
    ev.preventDefault();
    var body = { name: $("nc-name").value.trim(), kind: $("nc-kind").value };
    if (body.kind === "password") body.password = $("nc-pass").value;
    try {
      var c = await api("POST", "/api/admin/credentials", body);
      $("add-cred").reset(); $("nc-pass").classList.add("hidden");
      adminMsg(c.kind === "key" ? "Key made. Copy the public key into ~/.ssh/authorized_keys on the target." : "Password saved (encrypted).");
      await loadExecAdmin();
    } catch (e) { adminMsg(e.message); }
  }

  async function testTarget(t) {
    adminMsg("Testing " + t.name + "…");
    try { var r = await api("POST", "/api/admin/targets/" + t.id + "/test"); adminMsg((r.ok ? "OK: " : "Failed: ") + r.output); await loadExecAdmin(); }
    catch (e) { adminMsg(e.message); }
  }

  async function resetFp(t) {
    if (!window.confirm("Forget the saved host key for " + t.name + "? Only do this if the computer was reinstalled.")) return;
    try { await api("PATCH", "/api/admin/targets/" + t.id, { reset_fingerprint: true }); await loadExecAdmin(); } catch (e) { adminMsg(e.message); }
  }

  async function deleteTarget(t) {
    if (!window.confirm("Delete target " + t.name + "?")) return;
    try { await api("DELETE", "/api/admin/targets/" + t.id); await loadExecAdmin(); await loadTargets(); } catch (e) { adminMsg(e.message); }
  }

  async function loadAudit() {
    var d = await api("GET", "/api/admin/audit");
    var body = $("audit-body"), ev = $("events-body");
    body.textContent = ""; ev.textContent = "";
    d.actions.forEach(function (a) {
      var tr = el("tr");
      tr.appendChild(el("td", "", fmtTime(a.created_at)));
      tr.appendChild(el("td", "", a.username || "?"));
      tr.appendChild(el("td", "", a.target_name));
      var td = el("td"); td.appendChild(el("code", "", a.command)); tr.appendChild(td);
      tr.appendChild(el("td", "", a.risk === "risky" ? "risky" : "safe"));
      tr.appendChild(el("td", "", a.status === "ran" ? "exit " + a.exit_code + " · " + (a.mode === "confirmed" ? "confirmed" : "auto") : a.status));
      body.appendChild(tr);
    });
    if (!d.actions.length) { var e0 = el("tr"); e0.appendChild(el("td", "muted", "No commands yet.")); body.appendChild(e0); }
    d.events.forEach(function (e) {
      var tr = el("tr");
      [fmtTime(e.at), e.username || "—", e.event, e.detail].forEach(function (v) { tr.appendChild(el("td", "", v)); });
      ev.appendChild(tr);
    });
  }

  /* ---------- wiring ---------- */
  function openSidebar() { $("sidebar").classList.add("open"); $("scrim").classList.remove("hidden"); }
  function closeSidebar() { $("sidebar").classList.remove("open"); $("scrim").classList.add("hidden"); }

  function onCiteClick(ev) {
    var cite = ev.target.closest(".cite");
    if (cite) {
      ev.preventDefault();
      var msg = cite.closest(".msg"), det = msg && msg.querySelector(".sources");
      if (!det) return;
      det.open = true;
      var card = det.querySelector('.src[data-rank="' + cite.dataset.cite + '"]');
      if (card) card.scrollIntoView({ block: "nearest" });
      return;
    }
    var btn = ev.target.closest("[data-copy-code]");
    if (btn) copyText(btn.closest(".codeblock, .cmd").querySelector("code").textContent, btn);
  }

  function wire() {
    $("login-form").addEventListener("submit", login);
    $("logout-btn").addEventListener("click", logout);
    $("new-chat").addEventListener("click", newChat);
    $("composer").addEventListener("submit", send);
    $("attach-btn").addEventListener("click", function () { $("attach-file").click(); });
    $("attach-file").addEventListener("change", function () { takeFiles($("attach-file").files); $("attach-file").value = ""; });
    $("input").addEventListener("paste", onPaste);
    window.addEventListener("pagehide", function () { if (state.abort) state.abort.abort(); });
    $("input").addEventListener("input", function () { autosize(); saveDraft(); });
    $("input").addEventListener("keydown", function (ev) {
      if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); send(); }
    });
    $("chat-search").addEventListener("input", function () {
      clearTimeout(state.searchTimer);
      state.searchTimer = setTimeout(function () { loadChats().catch(function (e) { console.warn(e); }); }, 250);
    });
    $("messages").addEventListener("click", onCiteClick);
    $("menu-btn").addEventListener("click", openSidebar);
    $("scrim").addEventListener("click", closeSidebar);
    $("admin-btn").addEventListener("click", function () { adminMsg(""); $("admin-dlg").showModal(); showTab("users"); });
    document.querySelectorAll(".tab[data-tab]").forEach(function (t) { t.addEventListener("click", function () { showTab(t.dataset.tab); }); });
    $("master-toggle").addEventListener("change", setMaster);
    $("add-target").addEventListener("submit", addTarget);
    $("add-cred").addEventListener("submit", addCred);
    $("nt-kind").addEventListener("change", syncTargetForm);
    $("nc-kind").addEventListener("change", function () { $("nc-pass").classList.toggle("hidden", $("nc-kind").value !== "password"); });
    $("exec-toggle").addEventListener("change", function () {
      if ($("exec-toggle").checked) { $("invest-toggle").checked = false; syncInvest(); saveInvest().catch(function (e) { console.warn(e); }); }
      syncExecControls(); saveChatExec();
    });
    $("invest-toggle").addEventListener("change", function () { syncInvest(); saveInvest().catch(function (e) { notice(e.message); }); });
    $("invest-write").addEventListener("change", function () { saveInvest().catch(function (e) { notice(e.message); }); });
    document.querySelectorAll("[data-auto]").forEach(function (box) {
      box.addEventListener("change", function () { onAutoChange(box); });
    });
    $("invest-key-btn").addEventListener("click", function () { makeSshKey().catch(function (e) { notice(e.message); }); });
    $("invest-paste-btn").addEventListener("click", function () { pasteSshKey().catch(function (e) { notice(e.message); }); });
    $("invest-forget-btn").addEventListener("click", function () { forgetHost().catch(function (e) { notice(e.message); }); });
    $("invest-copy-key").addEventListener("click", function () { copyText($("invest-pub").textContent, $("invest-copy-key")); });
    $("model-select").addEventListener("change", function () { fillCtx(); showModelWarn(); });
    $("ctx-select").addEventListener("change", saveCtx);
    $("target-select").addEventListener("change", saveChatExec);
    $("host-pill").addEventListener("change", saveHostPin);
    $("memory-btn").addEventListener("click", function () { $("memory-dlg").showModal(); loadMemory().catch(function (e) { $("memory-msg").textContent = e.message; }); });
    $("memory-form").addEventListener("submit", saveMemory);
    $("pw-btn").addEventListener("click", function () { $("pw-msg").textContent = ""; $("pw-dlg").showModal(); });
    $("add-user").addEventListener("submit", addUserSubmit);
    $("pw-form").addEventListener("submit", changePassword);
    document.querySelectorAll("[data-close]").forEach(function (b) { b.addEventListener("click", function () { b.closest("dialog").close(); }); });
  }

  async function loadMemory() {
    var box = $("memory-list");
    if (!box) return;
    var d = await api("GET", "/api/memory");
    box.textContent = "";
    if (!d.items.length) box.appendChild(el("div", "muted small-text", "No saved notes yet."));
    d.items.forEach(function (item) { box.appendChild(memoryRow(item)); });
  }

  function memoryRow(item) {
    var row = el("div", "mem-item");
    row.appendChild(el("strong", "", item.title));
    row.appendChild(el("div", "", item.body));
    var acts = el("div", "acts");
    var edit = el("button", "btn small", "Edit"); edit.type = "button";
    var del = el("button", "btn small danger", "Delete"); del.type = "button";
    edit.addEventListener("click", function () { editMemory(item); });
    del.addEventListener("click", function () { deleteMemory(item); });
    acts.appendChild(edit); acts.appendChild(del); row.appendChild(acts);
    return row;
  }

  async function saveMemory(ev) {
    ev.preventDefault();
    try {
      await api("POST", "/api/memory", { title: $("mem-title").value.trim(), body: $("mem-body").value.trim() });
      $("memory-form").reset();
      $("memory-msg").textContent = "Saved.";
      await loadMemory();
    } catch (e) { $("memory-msg").textContent = e.message; }
  }

  async function editMemory(item) {
    var title = window.prompt("Title", item.title);
    if (title === null) return;
    var body = window.prompt("Note", item.body);
    if (body === null) return;
    try {
      await api("PATCH", "/api/memory/" + item.id, { title: title.trim(), body: body.trim() });
      await loadMemory();
    } catch (e) { $("memory-msg").textContent = e.message; }
  }

  async function deleteMemory(item) {
    if (!window.confirm("Delete this memory note?")) return;
    try { await api("DELETE", "/api/memory/" + item.id); await loadMemory(); }
    catch (e) { $("memory-msg").textContent = e.message; }
  }

  async function boot() {
    wire();
    api("GET", "/api/version").then(function (d) { $("version").textContent = "v" + d.version; }, function (e) { console.warn(e); });
    try {
      var me = await api("GET", "/api/me");
      await showApp(me);
    } catch {
      if (state.me === null) showLogin();
    }
  }

  async function demoStart() {
    var d = window.EMBER_DEMO;
    if (!d) return;
    if (d.view === "login") { showLogin(); return; }
    if (d.open) await openChat(d.open);
    if (d.view === "admin" || d.view === "targets" || d.view === "audit") { $("admin-btn").click(); showTab(d.view === "admin" ? "users" : d.view); }
    if (["radio", "printer", "parts", "hosts"].indexOf(d.view) >= 0 && window.EmberWorkshop) window.EmberWorkshop.open(d.view);
  }

  boot().then(demoStart, function (e) { console.warn(e); });
})();
