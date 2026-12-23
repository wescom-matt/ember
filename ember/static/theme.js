/* Light or dark, before the page is drawn. The choice is kept on this device only. */
(function () {
  "use strict";
  var KEY = "ember-theme", CHOICES = ["auto", "light", "dark"];
  var light = window.matchMedia("(prefers-color-scheme: light)");

  function saved() {
    try {
      var pick = window.localStorage.getItem(KEY);
      return CHOICES.indexOf(pick) >= 0 ? pick : "auto";
    } catch (e) { console.warn(e); return "auto"; }
  }

  function apply() {
    var pick = saved(), mode = pick === "auto" ? (light.matches ? "light" : "dark") : pick;
    document.documentElement.dataset.theme = mode;
    document.querySelector('meta[name="theme-color"]').content = mode === "light" ? "#ffffff" : "#0a0a0a";
  }

  function choose(pick) {
    try { window.localStorage.setItem(KEY, pick); } catch (e) { console.warn(e); }
    apply();
  }

  light.addEventListener("change", apply);
  apply();
  window.EmberTheme = { saved: saved, choose: choose };
})();
