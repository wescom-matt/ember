/* The home screen's Emergency button, the six lanes, and the step-by-step emergency screen. */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var MAX_BACK = 100;
  var TICK_MS = 500;
  var ASK = "Ask Ember anything…";
  var NAMES = { food: "Food and water", health: "Health", shelter: "Shelter and power",
    repair: "Repair and tools", coding: "Coding and tech", lookup: "Look it up" };
  var state = { lane: "", hidden: false, flow: null, trail: [], timers: {}, clock: 0 };

  function ui() { return window.EmberUI; }

  /* ---------- the button and the lanes ---------- */
  function paint(guess) {
    $("sos-bar").classList.toggle("hidden", state.hidden);
    document.querySelectorAll("#lanes [data-lane]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.dataset.lane === state.lane));
    });
    var home = document.querySelector(".main").classList.contains("home");
    var note = $("lane-note");
    note.textContent = "";
    if (state.lane && !home) {
      note.appendChild(ui().el("span", "", "Searching: " + NAMES[state.lane]));
      var off = ui().el("button", "lane-off", "Search everything"); off.type = "button";
      off.addEventListener("click", function () { setLane(""); });
      note.appendChild(off);
    } else if (guess && NAMES[guess]) {
      note.appendChild(ui().el("span", "", "Looks like: " + NAMES[guess] + " (searched everything)"));
    }
    note.classList.toggle("hidden", !note.firstChild);
    $("input").placeholder = state.lane ? "Ask about " + NAMES[state.lane].toLowerCase() + "…" : ASK;
  }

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

  function reset() { state.lane = ""; state.hidden = false; setHome(true); }

  /* A saved chat: what it was left with. */
  function load(conv, count) {
    state.lane = NAMES[conv.lane] ? conv.lane : "";
    state.hidden = count > 0 && !!conv.sos_hidden;
    setHome(count === 0);
  }

  /* The server has read the message: an urgent one brings the button back, any other puts it away. */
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
    var row = ui().el("div", "sos-answers");
    row.appendChild(button("Yes", "btn sos-yes", function () { go(node.yes); }));
    row.appendChild(button("No", "btn sos-no", function () { go(node.no); }));
    box.appendChild(row);
  }

  function drawCard(box, at, card) {
    var last = at.step === card.steps.length - 1;
    box.appendChild(ui().el("p", "muted small-text", "Field card: " + card.title));
    box.appendChild(ui().el("h2", "sos-count", "Step " + (at.step + 1) + " of " + card.steps.length));
    var body = ui().el("div", "body sos-step");
    body.innerHTML = window.EmberMD.render(card.steps[at.step], {});
    box.appendChild(body);
    (card.timers[String(at.step)] || []).forEach(function (t, i) {
      box.appendChild(timerRow(card.title + "|" + at.step + "|" + i, t));
    });
    if (last) box.appendChild(ui().el("p", "muted small-text", "From " + card.source + ". " + card.note));
    card.branches.forEach(function (more) {
      box.appendChild(button(more.label, "btn wide sos-branch", function () { showBranch(box, more); }));
    });
    var row = ui().el("div", "sos-answers");
    if (!last) row.appendChild(button("Next", "btn primary", function () { go(at.key, at.step + 1); }));
    box.appendChild(row);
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
      box.appendChild(ui().el("p", "", "Ember can't load the emergency steps. Call 911 if any phone or radio can reach help."));
      return;
    }
    $("sos-call").textContent = state.flow.call;
    var node = state.flow.nodes[at.key];
    if (node.ask) drawQuestion(box, node);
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
      else state.timers[id] = { label: spec.label, seconds: spec.seconds, kind: spec.kind, start: Date.now(), rang: false };
      if (!state.clock) state.clock = setInterval(paintTimers, TICK_MS);
      draw();
    }));
    return row;
  }

  function ring() {
    if (navigator.vibrate) navigator.vibrate([400, 200, 400]);
    try {
      var audio = new window.AudioContext(), tone = audio.createOscillator();
      tone.frequency.value = 880;
      tone.connect(audio.destination);
      tone.start();
      tone.stop(audio.currentTime + 0.6);
      tone.onended = function () { audio.close(); };
    } catch (e) { console.warn(e); }
  }

  function paintTimers() {
    var strip = $("sos-running"), ids = Object.keys(state.timers);
    strip.textContent = "";
    ids.forEach(function (id) {
      var t = state.timers[id], now = reading(t);
      if (now.done && !t.rang) { t.rang = true; ring(); }
      strip.appendChild(ui().el("span", "sos-chip" + (now.done ? " done" : ""), t.label + " · " + now.text));
      var shown = document.querySelector('[data-timer="' + id + '"]');
      if (shown) { shown.textContent = now.text; shown.classList.toggle("done", now.done); }
    });
    if (!ids.length && state.clock) { clearInterval(state.clock); state.clock = 0; }
  }

  function fetchFlow() {
    return ui().api("GET", "/api/emergency").then(function (d) { state.flow = d; }, function (e) { console.warn(e); });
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
    $("sos-back").addEventListener("click", back);
    $("sos-again").addEventListener("click", function () { if (state.flow) startOver(); });
    $("sos-close").addEventListener("click", function () { $("sos-dlg").close(); });
    document.querySelectorAll("#lanes [data-lane]").forEach(function (b) {
      b.addEventListener("click", function () { pickLane(b.dataset.lane); });
    });
  }

  wire();
  window.EmberHome = { reset: reset, load: load, heard: heard, prefetch: fetchFlow, open: open,
    lane: function () { return state.lane; }, started: function () { setHome(false); } };
})();
