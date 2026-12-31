/* Says in the chat which model is there, the moment Ember opens or a model is picked, and loads it. */
(function () {
  "use strict";
  var PAUSE_MS = 600;  // arrow keys run through the list one model at a time
  var COUNT_AFTER = 3;  // seconds; a quick load needs no clock
  var $ = function (id) { return document.getElementById(id); };
  var timer = 0, clock = 0, running = false, cleared = 0;

  function ui() { return window.EmberUI; }
  function small() { return window.EmberSmall; }
  function wanted() { return { model: $("model-select").value, ctx: Number($("ctx-select").value) || 0 }; }
  function same(a, b) { return a.model === b.model && a.ctx === b.ctx; }
  function iam(asked) { return "I'm " + asked.model.replace(/:latest$/, "") + ". "; }

  function say(text) {
    clearInterval(clock);
    var note = $("ready-note");
    note.textContent = text;
    note.classList.toggle("hidden", !text);
    if (text) note.scrollIntoView({ block: "nearest" });
  }

  /* The line comes first and the work after it, so nobody looks at an empty page. */
  function greet(asked) {
    if (!asked.model) return;
    // The list can be old, or name this model at another size, so only a finished load says "Ready."
    var text = iam(asked) + (small().has(asked.model) ? "One moment…" : "Loading… you can type now.");
    var began = Date.now();
    say(text);
    clock = setInterval(function () {
      var sec = Math.round((Date.now() - began) / 1000);
      if (sec > COUNT_AFTER) $("ready-note").textContent = text + " " + sec + "s";
    }, 1000);
  }

  async function load() {
    var asked = wanted(), done;
    if (!asked.model || running) return;  // the one that is running looks again when it is done
    running = true;
    small().busy(true);
    try { done = await ui().api("POST", "/api/models/load", asked); }
    catch (e) { console.warn(e); done = { state: "failed" }; }
    running = false;
    small().busy(false);
    small().check();
    if ($("ready-note").classList.contains("hidden")) return;  // a question was sent, or another chat opened
    if (!same(asked, wanted())) { load(); return; }
    say(iam(asked) + (done.state === "ready" ? "Ready." :
      done.state === "busy" ? "Ember is answering someone, so I'll load with your next question." :
        "I couldn't load. Pick another model, or try again."));
  }

  function picked() {
    clearTimeout(timer);
    greet(wanted());
    small().busy(true);  // the corner must not say Ready in the pause before the load
    timer = setTimeout(function () { if (!running) small().busy(false); load(); }, PAUSE_MS);
  }

  /* Ember was opened, a new chat was started, or only a hello was said. */
  async function warm(quiet) {
    var before = cleared;
    await small().check();  // which models are loaded; a few milliseconds
    if (before !== cleared || !small().ollamaUp()) return;  // a question was sent meanwhile, or the page says it is down
    if (quiet && small().has($("model-select").value)) return;
    greet(wanted());
    load();
  }

  $("model-select").addEventListener("change", picked);
  $("ctx-select").addEventListener("change", picked);
  window.EmberReady = { warm: warm, clear: function () { cleared++; clearTimeout(timer); if (!running) small().busy(false); say(""); } };
})();
