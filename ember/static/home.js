/* The home screen's Emergency button, the six lanes, and the step-by-step emergency screen. */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var MAX_BACK = 100;
  var TICK_MS = 500;
  var RING_EVERY_MS = 2500;
  var MAX_RINGS = 120;  // five minutes
  var KEPT = "ember-emergency";
  var ASK = "Ask Ember anything…";
  var NAMES = { food: "Food and water", health: "Health", shelter: "Shelter and power",
    repair: "Repair and tools", coding: "Coding and tech", lookup: "Look it up" };
  var RAW_KEEPS = ["think-toggle", "raw-toggle"];  // the only two that still do something in raw mode
  var state = { lane: "", raw: false, hidden: false, flow: null, trail: [], timers: {}, clock: 0, audio: null, awake: null };

  function ui() { return window.EmberUI; }

  /* ---------- the button and the lanes ---------- */
  function paint(guess) {
    $("sos-bar").classList.toggle("hidden", state.hidden || state.raw);
    paintRaw();
    document.querySelectorAll("#lanes [data-lane]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.dataset.lane === state.lane));
    });
    var home = document.querySelector(".main").classList.contains("home");
    var note = $("lane-note");
    note.textContent = "";
    if (state.raw) {
      note.appendChild(ui().el("span", "raw-on", "Raw model, no Ember checks"));
      var back = ui().el("button", "lane-off", "Turn Ember back on"); back.type = "button";
      back.addEventListener("click", function () { setRaw(false); });
      note.appendChild(back);
    } else if (state.lane && !home) {
      note.appendChild(ui().el("span", "", NAMES[state.lane] + " books first"));
      var off = ui().el("button", "lane-off", "Turn lane off"); off.type = "button"; off.title = "Treat every book the same";
      off.addEventListener("click", function () { setLane(""); });
      note.appendChild(off);
    } else if (guess && NAMES[guess]) {
      note.appendChild(ui().el("span", "", "Looks like " + NAMES[guess].toLowerCase() + ", so those books come first"));
    }
    note.classList.toggle("hidden", !note.firstChild);
    $("input").placeholder = state.raw ? "Ask the model directly…" : state.lane ? "Ask about " + NAMES[state.lane].toLowerCase() + "…" : ASK;
  }

  /* Raw: Ember is out of the way, so everything of Ember's is out of reach. */
  function paintRaw() {
    $("composer").classList.toggle("raw", state.raw);
    $("raw-toggle").checked = state.raw;
    document.querySelectorAll("#composer-opts input, #composer-opts select, #lanes button").forEach(function (c) {
      if (RAW_KEEPS.indexOf(c.id) < 0) c.disabled = state.raw;
    });
  }

  function setRaw(on) { state.raw = on; paint(); $("input").focus(); }

  function patch(body) {
    var id = ui().currentChat();
    if (id) ui().api("PATCH", "/api/conversations/" + id, body).catch(function (e) { console.warn(e); });
  }

  function dismiss() { state.hidden = true; patch({ sos_hidden: true }); paint(); }

  function setLane(lane) {
    state.lane = lane;
    patch({ lane: lane });
    paint();
  }

  function pickLane(lane) {
    setLane(state.lane === lane ? "" : lane);
    dismiss();
    $("input").focus();
  }

  function setHome(on) { document.querySelector(".main").classList.toggle("home", on); paint(); }

  function reset() { state.lane = ""; state.raw = false; state.hidden = false; setHome(true); }

  /* A saved chat: what it was left with. */
  function load(conv, count) {
    state.lane = NAMES[conv.lane] ? conv.lane : "";
    state.raw = !!conv.raw;
    state.hidden = count > 0 && !!conv.sos_hidden;
    setHome(count === 0);
  }

  /* The server has read the message. Once one sounds urgent, the button stays until its X is tapped. */
  function heard(ev) {
    state.hidden = !ev.sos;
    state.lane = NAMES[ev.lane] ? ev.lane : "";
    paint(ev.guess);
  }

  /* ---------- the emergency screen ---------- */
  function here() { return state.trail[state.trail.length - 1]; }

  function go(key, step) {
    if (state.trail.length >= MAX_BACK) state.trail.shift();
    state.trail.push({ key: key, step: step || 0 });
    draw();
  }

  function back() { if (state.trail.length > 1) state.trail.pop(); draw(); }

  function startOver() { state.trail = []; go(state.flow.start); }

  function button(text, cls, fn) {
    var b = ui().el("button", cls, text); b.type = "button";
    b.addEventListener("click", fn);
    return b;
  }

  function drawQuestion(box, node) {
    box.appendChild(ui().el("h2", "sos-ask", node.ask));
    var row = ui().el("div", node.choices.length > 3 ? "sos-answers sos-grid" : "sos-answers sos-few");
    node.choices.forEach(function (c) {
      row.appendChild(button(c.label, "btn", function () { go(c.to); }));
    });
    box.appendChild(row);
  }

  /* For someone in despair: the whole card at once. The phone comes last: it is most likely dead. */
  function drawGentle(box, card) {
    var body = ui().el("div", "body sos-gentle");
    var last = card.steps.length - 1;
    body.innerHTML = window.EmberMD.render(card.steps.slice(0, last).concat(card.alone, card.steps.slice(last)).join("\n\n"), {});
    box.appendChild(body);
    box.appendChild(ui().el("p", "muted small-text", card.note));
    var row = ui().el("div", "sos-answers");
    [["Call 988", "tel:988"], ["Text 988", "sms:988"]].forEach(function (l) {
      var a = ui().el("a", "btn", l[0]); a.href = l[1];
      row.appendChild(a);
    });
    box.appendChild(row);
  }

  function drawCard(box, at, card) {
    var end = card.steps.length - (card.alone.length ? 0 : 1);  // the page for when nobody can come is the last one
    var last = at.step === end, alone = at.step === card.steps.length;
    box.appendChild(ui().el("p", "muted small-text", "Field card: " + card.title));
    box.appendChild(ui().el("h2", "sos-count", alone ? "If nobody can come" : "Step " + (at.step + 1) + " of " + card.steps.length));
    var body = ui().el("div", "body sos-step" + (alone ? " sos-alone" : ""));
    body.innerHTML = window.EmberMD.render(alone ? "- " + card.alone.join("\n- ") : card.steps[at.step], {});
    box.appendChild(body);
    (card.timers[String(at.step)] || []).forEach(function (t, i) {
      box.appendChild(timerRow(card.title + "|" + at.step + "|" + i, t));
    });
    if (last) box.appendChild(ui().el("p", "muted small-text", ("From " + card.source + ". " + card.note).trim()));
    card.branches.forEach(function (more) {
      box.appendChild(button(more.label, "btn wide sos-branch", function () { showBranch(box, more); }));
    });
    var row = ui().el("div", "sos-answers");
    if (!last) row.appendChild(button("Next", "btn primary", function () { go(at.key, at.step + 1); }));
    box.appendChild(row);
    if (card.alone.length && at.step < card.steps.length - 1) {
      box.appendChild(button("Nobody can come: what to do", "btn wide sos-branch", function () { go(at.key, end); }));
    }
  }

  function showBranch(box, more) {
    var old = box.querySelector(".sos-more");
    if (old) old.remove();
    var body = ui().el("div", "body sos-more");
    body.appendChild(ui().el("h3", "", more.label));
    var text = ui().el("div", "");
    text.innerHTML = window.EmberMD.render(more.text, {});
    body.appendChild(text);
    box.appendChild(body);
    body.scrollIntoView({ block: "nearest" });
  }

  function draw() {
    var box = $("sos-body"), at = here();
    box.textContent = "";
    if (!state.flow) {
      box.appendChild(ui().el("p", "", "Ember can't load the emergency steps. Try 911 if any phone or radio works. If you saved the steps to this phone, open that file."));
      return;
    }
    $("sos-call").textContent = state.flow.call;
    var node = state.flow.nodes[at.key];
    if (node.ask) drawQuestion(box, node);
    else if (node.card && node.card.gentle) drawGentle(box, node.card);
    else if (node.card) drawCard(box, at, node.card);
    else box.appendChild(ui().el("h2", "sos-ask", node.end));
    $("sos-back").disabled = state.trail.length < 2;
    paintTimers();
  }

  /* ---------- timers: each one repeats a time written in its step ---------- */
  function clockText(seconds) {
    var s = Math.max(0, Math.round(seconds)), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
    return (h ? h + ":" + (m < 10 ? "0" : "") : "") + m + ":" + (s % 60 < 10 ? "0" : "") + (s % 60);
  }

  function reading(t) {
    var gone = (Date.now() - t.start) / 1000;
    var done = gone >= t.seconds;
    if (t.kind === "up") return { text: clockText(gone), done: done };
    return { text: done ? "Time is up" : clockText(t.seconds - gone), done: done };
  }

  function timerRow(id, spec) {
    var row = ui().el("div", "sos-timer");
    row.appendChild(ui().el("span", "", spec.label));
    var shown = ui().el("strong", "sos-time", clockText(spec.kind === "up" ? 0 : spec.seconds));
    shown.dataset.timer = id;
    row.appendChild(shown);
    row.appendChild(button(state.timers[id] ? "Reset" : "Start", "btn small", function () {
      if (state.timers[id]) delete state.timers[id];
      else startTimer(id, spec);
      draw();
    }));
    return row;
  }

  function startTimer(id, spec) {
    state.timers[id] = { label: spec.label, seconds: spec.seconds, kind: spec.kind, start: Date.now(), rings: 0, rangAt: 0 };
    if (!state.clock) state.clock = setInterval(paintTimers, TICK_MS);
    readySound();
    stayAwake();
  }

  /* Phones only allow sound that a tap has started, so the speaker is opened when a timer starts. */
  function readySound() {
    try {
      if (!state.audio) state.audio = new window.AudioContext();
      if (state.audio.state === "suspended") state.audio.resume().catch(function (e) { console.warn(e); });
    } catch (e) { console.warn(e); }
  }

  /* A locked phone stops its timers, so the screen stays on while one runs. */
  function stayAwake() {
    if (state.awake || !navigator.wakeLock || !state.clock || document.hidden) return;
    navigator.wakeLock.request("screen").then(function (lock) {
      state.awake = lock;
      lock.addEventListener("release", function () { state.awake = null; });
      if (!state.clock) lock.release();
    }).catch(function (e) { console.warn(e); });
  }

  function ring() {
    if (navigator.vibrate) navigator.vibrate([400, 200, 400]);
    if (!state.audio) return;
    try {
      var tone = state.audio.createOscillator();
      tone.frequency.value = 880;
      tone.connect(state.audio.destination);
      tone.start();
      tone.stop(state.audio.currentTime + 0.6);
    } catch (e) { console.warn(e); }
  }

  /* Rings until someone taps it, for up to five minutes. */
  function ringIfDue(t, done) {
    if (!done || t.rings >= MAX_RINGS || Date.now() - t.rangAt < RING_EVERY_MS) return;
    t.rings += 1;
    t.rangAt = Date.now();
    ring();
  }

  function chip(t, now) {
    var ringing = now.done && t.rings < MAX_RINGS;
    var b = button(t.label + " · " + now.text + (ringing ? " · tap to silence" : ""), "sos-chip" + (now.done ? " done" : ""),
      function () { t.rings = MAX_RINGS; paintTimers(); });
    b.disabled = !ringing;
    return b;
  }

  function paintTimers() {
    var strip = $("sos-running"), ids = Object.keys(state.timers);
    strip.textContent = "";
    ids.forEach(function (id) {
      var t = state.timers[id], now = reading(t);
      ringIfDue(t, now.done);
      strip.appendChild(chip(t, now));
      var shown = document.querySelector('[data-timer="' + id + '"]');
      if (shown) { shown.textContent = now.text; shown.classList.toggle("done", now.done); }
    });
    if (ids.length) return;
    clearInterval(state.clock);
    state.clock = 0;
    if (state.awake) state.awake.release();
  }

  /* The steps are kept on this device, so a page that is open still has them when the server is gone. */
  function kept() {
    try { return JSON.parse(localStorage.getItem(KEPT)); } catch (e) { console.warn(e); return null; }
  }

  function fetchFlow() {
    return ui().api("GET", "/api/emergency").then(function (d) {
      state.flow = d;
      try { localStorage.setItem(KEPT, JSON.stringify(d)); } catch (e) { console.warn(e); }
    }, function (e) {
      console.warn(e);
      var old = kept();
      if (!state.flow && old && old.nodes && old.nodes[old.start]) state.flow = old;
    });
  }

  /* Opens where it was left, so that closing it by accident loses nothing. */
  async function open() {
    $("sos-dlg").showModal();
    if (!state.flow) await fetchFlow();
    if (state.flow && !state.trail.length) startOver();
    else draw();
  }

  function wire() {
    $("sos-open").addEventListener("click", open);
    $("sos-x").addEventListener("click", dismiss);
    $("raw-toggle").addEventListener("change", function () { setRaw(this.checked); });
    $("sos-back").addEventListener("click", back);
    $("sos-again").addEventListener("click", function () { if (state.flow) startOver(); });
    $("sos-close").addEventListener("click", function () { $("sos-dlg").close(); });
    document.addEventListener("visibilitychange", stayAwake);
    document.querySelectorAll("#lanes [data-lane]").forEach(function (b) {
      b.addEventListener("click", function () { pickLane(b.dataset.lane); });
    });
  }

  wire();
  window.EmberHome = { reset: reset, load: load, heard: heard, prefetch: fetchFlow, open: open,
    lane: function () { return state.lane; }, raw: function () { return state.raw; }, started: function () { setHome(false); } };
})();
