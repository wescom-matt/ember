/* Oracle mode: write the question, answer what the small model asks, check the prompt, send it to the biggest model. */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var LOOK_MS = 10000;
  var SAVE_MS = 700;
  var MAX_QUESTION = 4000, MAX_ANSWER = 1000, MAX_PROMPT = 12000;
  var TITLE = document.title;
  var DOES = ["You write your question.", "The small model asks you up to three things that would change the answer.",
    "It searches the library and lists the pages that fit. Untick any that don't.",
    "It writes the full prompt. Change it, have it rebuilt, or send it as it is.",
    "The biggest model answers in a chat of its own. Keep using Ember; it tells you when the answer is ready."];
  var NEEDS = ["What is going on, or what you want to do", "What you have on hand", "What you have already tried",
    "What the answer should let you do"];
  var RAW = "Raw: Ember stays out of it. No questions, no library, no cards, no safety checks, and nothing is held back. " +
    "Only your words go to the model. The answer can be wrong or dangerous, and Ember will not warn you.";
  var state = { info: null, draft: null, timer: 0, save: 0, told: 0, asked: "" };

  function ui() { return window.EmberUI; }
  function el(tag, cls, text) { return ui().el(tag, cls, text); }
  function say(text) { $("oracle-msg").textContent = text || ""; }

  function button(text, cls, fn) {
    var b = el("button", cls, text); b.type = "button";
    b.addEventListener("click", fn);
    return b;
  }

  function list(tag, items) {
    var box = el(tag, "oracle-list");
    items.forEach(function (text) { box.appendChild(el("li", "", text)); });
    return box;
  }

  function field(id, label, value, rows, max) {
    var wrap = el("label", "oracle-field", label), t = el("textarea");
    t.id = id; t.rows = rows; t.maxLength = max; t.value = value;
    wrap.appendChild(t);
    return wrap;
  }

  function row(buttons) {
    var box = el("div", "oracle-foot");
    buttons.forEach(function (b) { box.appendChild(b); });
    return box;
  }

  function screen(parts) {
    var box = $("oracle-body");
    clearTimeout(state.save);
    say("");
    box.textContent = "";
    parts.forEach(function (p) { if (p) box.appendChild(p); });
    $("oracle-dlg").scrollTop = 0;
  }

  function head(step, title) {
    var box = el("div", "oracle-head");
    box.appendChild(el("span", "muted small-text", "Step " + step + " of 3"));
    box.appendChild(el("h4", "", title));
    return box;
  }

  function wait(text) {
    var line = el("p", "status busy", text), start = Date.now();
    screen([line]);
    var tick = setInterval(function () {
      if (!line.isConnected) { clearInterval(tick); return; }
      line.textContent = text + " " + Math.round((Date.now() - start) / 1000) + "s";
    }, 1000);
  }

  /* Every step goes the same way: wait, then the next screen, or back to this one with what went wrong. */
  function step(text, path, body, back, next) {
    wait(text);
    ui().api("POST", "/api/oracle" + path, body).then(function (d) {
      if (d.stop) { stopped(d, back, function () { step(text, path, Object.assign({}, body, { go_on: true }), back, next); }); return; }
      if (d.draft) state.draft = d.draft;
      next(d);
    }, function (e) { back(); say(e.message); });
  }

  /* ---------- what must not wait ---------- */
  function stopped(d, back, goOn) {
    var ask = button("Ask it in the chat now", "btn primary", function () {
      $("oracle-dlg").close();
      ui().ask(d.text).catch(function (e) { ui().toast(e.message); });
    });
    var parts = [];
    if (d.stop === "dose") {
      parts = [el("h4", "", "This one doesn't need to wait"), el("p", "", "Ember answers questions about dangerous amounts " +
        "right away in the normal chat, with the library's numbers and what to do if someone has had too much.")];
    } else if (d.stop === "urgent") {
      parts = [el("h4", "", "This sounds like it is happening now"), el("p", "", "The Oracle is far too slow for that.")];
    }
    if (d.card) {
      var card = el("div", "body oracle-card");
      card.innerHTML = window.EmberMD.render(d.card, {});
      parts.push(card);
    }
    var buttons = [ask];
    if (d.stop === "urgent") {
      buttons.push(button("Emergency steps", "btn danger", emergency));
      buttons.push(button("It is not happening now: go on", "btn", goOn));
    }
    if (d.stop !== "crisis") buttons.push(rawButton());  // from there, Back leads to the same box
    buttons.push(button("Back", "btn ghost", back));
    screen(parts.concat([row(buttons)]));
  }

  function emergency() { $("oracle-dlg").close(); window.EmberHome.open(); }

  /* The way out, from every step: the question again, with Raw already ticked. */
  function rawButton() {
    return button("Skip all this: ask raw", "btn ghost", function () {
      intro(state.draft ? state.draft.question : state.asked, true);
    });
  }

  function tickbox(id, text, on) {
    var wrap = el("label", "checkline"), box = el("input");
    box.type = "checkbox"; box.id = id; box.checked = on;
    wrap.appendChild(box); wrap.appendChild(el("span", "", text));
    return wrap;
  }

  /* ---------- 1: the question ---------- */
  function paintRaw() {
    var on = $("oracle-raw").checked;
    $("oracle-question").maxLength = on ? MAX_PROMPT : MAX_QUESTION;
    $("oracle-raw-note").classList.toggle("hidden", !on);
    $("oracle-raw-think").parentNode.classList.toggle("hidden", !on);
    $("oracle-next").textContent = on ? "Send raw" : "Next";
  }

  function intro(text, raw, note) {
    var usual = state.info && state.info.usual ? "roughly " + state.info.usual[0] + " to " + state.info.usual[1] + " minutes" : "many minutes";
    var lead = el("p", "", "For a hard question that is worth waiting for. The biggest model on this computer takes " + usual + " for one answer.");
    var hurt = el("p", "oracle-hurt", "Not for emergencies. ");
    hurt.appendChild(button("Someone is hurt or in danger", "oracle-link", emergency));
    var ask = field("oracle-question", "The more you tell it, the better: it can't ask you anything once it has started.",
      typeof text === "string" ? text : "", 5, raw ? MAX_PROMPT : MAX_QUESTION);
    var tick = tickbox("oracle-raw", "Raw: send my exact words straight to the big model", !!raw);
    var think = tickbox("oracle-raw-think", "Think it through first (slower, usually better)", true);
    var warn = el("p", "oracle-note", RAW), next = button("Next", "btn primary", sendQuestion);
    warn.id = "oracle-raw-note"; next.id = "oracle-next";
    tick.addEventListener("change", paintRaw);
    screen([note ? el("p", "oracle-note", note) : null, lead, hurt, el("h4", "", "What it does"), list("ol", DOES), el("h4", "", "What it needs from you"), list("ul", NEEDS), head(1, "Your question"), ask, tick, warn, think, row([next])]);
    paintRaw();
    if (raw) $("oracle-question").scrollIntoView({ block: "center" });
  }

  function sendQuestion() {
    var text = $("oracle-question").value.trim();
    if (!text) { say("Write your question first."); return; }
    state.asked = text;
    if ($("oracle-raw").checked) {
      step("Sending…", "/raw", { question: text, think: $("oracle-raw-think").checked }, function () { intro(text, true); },
        function (d) { sent(d, text); });
      return;
    }
    state.draft = null;
    step("The small model is reading your question…", "", { question: text }, function () { intro(text); }, questions);
  }

  /* ---------- 2: up to three things to ask ---------- */
  function questions() {
    var asked = state.draft.asked;
    var fields = asked.map(function (a, n) { return field("oracle-a" + n, a.ask, a.answer, 2, MAX_ANSWER); });
    screen([head(2, "A few questions first"), quote(state.draft.question),
      el("p", "muted small-text", "You can leave any of them empty.")].concat(fields, [row([
      button("Next", "btn primary", function () { sendAnswers(asked); }),
      button("Change the question", "btn ghost", function () { intro(state.draft.question); }), rawButton()])]));
  }

  function quote(text) { return el("p", "oracle-quote", text); }

  function sendAnswers(asked) {
    asked.forEach(function (a, n) { a.answer = $("oracle-a" + n).value.trim(); });
    step("Searching the library and writing the prompt…", "/" + state.draft.id + "/answers",
      { answers: asked.map(function (a) { return a.answer; }) }, questions, review);
  }

  /* ---------- 3: the prompt ---------- */
  function page(hit) {
    var box = el("div", "oracle-page"), tick = el("input"), more = el("details"), sum = el("summary");
    tick.type = "checkbox"; tick.checked = hit.on;
    tick.setAttribute("aria-label", "Use " + hit.title);
    tick.addEventListener("change", function () { hit.on = tick.checked; changed(); });
    sum.appendChild(el("span", "", hit.title));
    sum.appendChild(el("span", "muted small-text", " " + hit.source));
    more.appendChild(sum);
    more.appendChild(el("div", "oracle-text", hit.text));
    box.appendChild(tick); box.appendChild(more);
    return box;
  }

  function review(d) {
    var draft = state.draft, pages = el("div", "oracle-pages");
    draft.hits.forEach(function (h) { pages.appendChild(page(h)); });
    if (!draft.hits.length) pages.appendChild(el("p", "muted small-text", "No page in the library fits. The answer will come from the model's own memory, so check it with extra care."));
    var prompt = field("oracle-prompt", "The prompt. Change anything you like.", draft.prompt, 12, MAX_PROMPT);
    prompt.addEventListener("input", changed);
    var think = tickbox("oracle-think", "Think it through first (slower, usually better)", draft.think);
    think.addEventListener("change", changed);
    var time = el("p", "oracle-time"); time.id = "oracle-time";
    var note = draft.note || (d && d.helped === false ? "The small model did not answer in time, so part of this is standard text. You can still change it, rebuild it or send it." : "");
    screen([head(3, "Check the prompt"), note ? el("p", "oracle-note", note) : null, prompt,
      el("h4", "", "Library pages it will read"), pages, think, time, row([
        button("Send to the Oracle", "btn primary", sendPrompt), button("Rebuild", "btn", rebuild),
        button("Start over", "btn ghost", startOver), rawButton()]),
      el("p", "muted small-text", "Rebuild: the small model searches again and rewrites its own lines. Everything you typed stays.")]);
    cost();
  }

  function edited() {
    state.draft.prompt = $("oracle-prompt").value;
    state.draft.think = $("oracle-think").checked;
    return { prompt: state.draft.prompt, think: state.draft.think,
      picks: state.draft.hits.filter(function (h) { return h.on; }).map(function (h) { return h.rank; }) };
  }

  function cost() {
    var c = state.draft.cost && state.draft.cost[$("oracle-think").checked ? "think" : "quick"];
    if (!c) return;
    var over = c.used > c.room;
    $("oracle-time").textContent = over ? "That is more than it can read at once. Untick some pages or shorten the prompt."
      : "It will take about " + c.low + " to " + c.high + " minutes.";
    $("oracle-time").classList.toggle("over", over);
  }

  /* Keep every change, so that closing the window loses nothing. */
  function changed() {
    cost();
    clearTimeout(state.save);
    state.save = setTimeout(function () {
      var draft = state.draft, body = edited();
      if (!body.prompt.trim()) return;
      ui().api("POST", "/api/oracle/" + draft.id + "/cost", body).then(function (d) {
        draft.cost = d.cost;
        if (state.draft === draft && $("oracle-time")) cost();
      }, function (e) { say(e.message); });
    }, SAVE_MS);
  }

  function rebuild() {
    step("Searching again and rewriting the prompt…", "/" + state.draft.id + "/rebuild", edited(), review, review);
  }

  function sendPrompt() {
    step("Sending…", "/" + state.draft.id + "/send", edited(), review,
      function (d) { sent(d, state.draft.question); });
  }

  function sent(d, question) {
    var box = $("input");
    if (box.value.trim() === question) { box.value = ""; box.dispatchEvent(new Event("input")); }
    state.draft = null;
    $("oracle-dlg").close();
    ui().toast("The Oracle is at work. Keep using Ember; it tells you when the answer is ready.");
    state.info = Object.assign({}, state.info, { working: d.working, finished: null });
    paint();
    look();
    ui().loadChats().catch(function (e) { console.warn(e); });
  }

  function startOver() {
    var old = state.draft;
    state.draft = null;
    intro("");
    ui().api("DELETE", "/api/oracle/" + old.id).catch(function (e) { console.warn(e); });
  }

  /* ---------- the bar that says how it is going ---------- */
  function paint() {
    var bar = $("oracle-bar"), info = state.info || {}, w = info.working, f = info.finished;
    var inside = !!w && w.conversation_id === ui().currentChat();  // that chat says it itself
    bar.textContent = "";
    bar.classList.toggle("hidden", inside || (!w && !f));
    bar.classList.toggle("ready", !w && !!f);
    document.title = f && !w ? "Oracle's answer is ready · " + TITLE : TITLE;
    if (w) {
      bar.appendChild(el("span", "", "Oracle: " + w.phase.toLowerCase() + ", " + w.left));
      bar.appendChild(button("Open", "btn small", function () { open(w.conversation_id); }));
      bar.appendChild(button("Stop", "btn ghost small", function () { stop(w.conversation_id); }));
    } else if (f) {
      bar.appendChild(el("span", "", f.status === "done" ? "The Oracle has answered." : "The Oracle stopped before it was done."));
      bar.appendChild(button("Open", "btn small", function () { open(f.conversation_id); }));
      var x = button("×", "btn ghost small", function () { seen(f); });
      x.setAttribute("aria-label", "Hide");
      bar.appendChild(x);
    }
  }

  function open(id) { ui().openChat(id).catch(function (e) { ui().toast(e.message); }); }

  function stop(id) {
    ui().api("POST", "/api/conversations/" + id + "/stop").then(function () { setTimeout(check, 1000); },
      function (e) { ui().toast(e.message); });
  }

  function seen(f) {
    state.info.finished = null;
    paint();
    ui().api("POST", "/api/oracle/" + f.id + "/seen").catch(function (e) { console.warn(e); });
  }

  /* Another chat is on the screen (null: a new one). An answer that has been opened is no longer news. */
  function opened(id) {
    var f = state.info && state.info.finished;
    if (f && f.conversation_id === id) { seen(f); $("toast").classList.add("hidden"); } else paint();
  }

  function look() {
    clearTimeout(state.timer);
    if (state.info && state.info.working) state.timer = setTimeout(check, LOOK_MS);
  }

  function check() {
    return ui().api("GET", "/api/oracle").then(function (d) {
      var f = d.finished;
      state.info = d;
      if (f && f.conversation_id === ui().currentChat()) { opened(f.conversation_id); f = null; }
      paint();
      if (f && f.id !== state.told) {
        state.told = f.id;
        ui().toast(f.status === "done" ? "The Oracle has answered." : "The Oracle stopped before it was done.", "Open",
          function () { open(f.conversation_id); });
        ui().loadChats().catch(function (e) { console.warn(e); });
      }
      look();
    }, function (e) { console.warn(e); look(); });
  }

  function show() {
    var typed = $("input").value.trim();
    screen([el("p", "status busy", "One moment…")]);
    $("oracle-dlg").showModal();
    check().then(function () {
      state.draft = state.info && state.info.draft;
      if (!state.draft || window.EmberHome.raw()) intro(typed.slice(0, MAX_PROMPT), window.EmberHome.raw());
      else if (state.draft.raw) intro(state.draft.question, true, state.draft.note);
      else if (state.draft.prompt) review();
      else questions();
    });
  }

  $("oracle-btn").addEventListener("click", show);
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible" && state.info && state.info.working) check();
  });
  window.EmberOracle = { check: check, opened: opened };
})();
