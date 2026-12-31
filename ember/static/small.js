/* Small screens and at-a-glance state: status pill, loaded-model marks, options
   drawer, swipe for the chat list, and keeping the input above the keyboard. */
(function () {
  "use strict";
  var POLL_MS = 15000;
  var $ = function (id) { return document.getElementById(id); };
  var phase = "", loading = false, serverUp = true, ollamaUp = true, loaded = [];
  var phone = window.matchMedia("(max-width: 760px)");

  function render() {
    var pill = $("state-pill");
    var now = phase || (loading ? "Loading model" : "");
    var text = !serverUp || (!ollamaUp && !now) ? "Offline" : now || "Ready";
    pill.textContent = text;
    pill.dataset.state = text === "Ready" ? "ready" : text === "Offline" ? "offline" : "busy";
    pill.title = !serverUp ? "Can't reach Ember" : !ollamaUp ? "Ollama isn't answering" : text;
  }

  function markLoaded() {
    Array.prototype.forEach.call($("model-select").options, function (o) {
      var plain = o.textContent.replace(/^● /, "").replace(/ · loaded$/, "");
      var next = loaded.indexOf(o.value) >= 0 ? "● " + plain + " · loaded" : plain;
      if (o.textContent !== next) o.textContent = next;
    });
  }

  function check() {
    if ($("app-view").classList.contains("hidden")) return Promise.resolve();
    return fetch("/api/status", { credentials: "same-origin" }).then(function (res) {
      if (res.status === 401) return null;
      if (!res.ok) throw new Error("status " + res.status);
      return res.json();
    }).then(function (d) {
      serverUp = true;
      if (d) { ollamaUp = !!d.ollama; loaded = d.loaded || []; markLoaded(); }
      render();
    }).catch(function () { serverUp = false; render(); });
  }

  function setPhase(next) {
    if (next === phase) return;
    phase = next;
    render();
    if (next === "Writing" || next === "Thinking") check();  // the model is loaded by now
  }

  /* The visual viewport shrinks when a phone keyboard opens; the layout follows it. */
  function fitViewport() {
    var vv = window.visualViewport;
    if (!vv) return;
    var fit = function () {
      $("app-view").style.height = phone.matches ? Math.round(vv.height) + "px" : "";
      if (phone.matches) window.scrollTo(0, 0);
    };
    vv.addEventListener("resize", fit);
    phone.addEventListener("change", fit);
    fit();
  }

  /* Swipe right from the left edge opens the chat list; swipe left closes it. */
  function swipe() {
    var start = null;
    document.addEventListener("touchstart", function (ev) {
      var t = ev.touches[0];
      var open = $("sidebar").classList.contains("open");
      start = phone.matches && ev.touches.length === 1 && (open || t.clientX < 40) ? { x: t.clientX, y: t.clientY } : null;
    }, { passive: true });
    document.addEventListener("touchend", function (ev) {
      if (!start) return;
      var t = ev.changedTouches[0], dx = t.clientX - start.x, dy = t.clientY - start.y;
      start = null;
      if (Math.abs(dx) < 60 || Math.abs(dx) < 1.5 * Math.abs(dy)) return;
      var open = $("sidebar").classList.contains("open");
      if (dx > 0 && !open) $("menu-btn").click();
      else if (dx < 0 && open) $("scrim").click();
    }, { passive: true });
  }

  new MutationObserver(markLoaded).observe($("model-select"), { childList: true });
  new MutationObserver(check).observe($("app-view"), { attributes: true, attributeFilter: ["class"] });
  setInterval(function () { if (document.visibilityState === "visible") check(); }, POLL_MS);
  document.addEventListener("visibilitychange", function () { if (document.visibilityState === "visible") check(); });
  window.addEventListener("offline", function () { serverUp = false; render(); });
  window.addEventListener("online", check);
  swipe();
  fitViewport();
  render();
  check();
  window.EmberSmall = {
    phase: setPhase, check: check, ollamaUp: function () { return ollamaUp; },
    busy: function (on) { loading = on; render(); },  // a model is being loaded, with no question asked
    has: function (model) { return loaded.indexOf(model) >= 0; },
  };
})();
