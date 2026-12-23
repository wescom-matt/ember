/* Create account, recovery, setup wizard, and account settings. */
(function () {
  "use strict";
  var U = window.EmberUI;
  var $ = function (id) { return document.getElementById(id); };
  var el = U.el, api = U.api;
  var questions = [];
  var CARDS = { "login-form": "", "signup-form": "#create-account", "forgot-pw-form": "#forgot-password", "forgot-user-form": "#forgot-username" };

  function showAuthError(id, text) {
    var node = $(id);
    if (!node) return;
    node.textContent = text;
    if (node.scrollIntoView) node.scrollIntoView({ block: "nearest" });
  }

  function clearAuthHash() {
    if (window.history && window.history.replaceState) {
      window.history.replaceState(null, "", location.pathname + location.search);
    }
  }

  function showCard(id) {
    Object.keys(CARDS).forEach(function (formId) {
      $(formId).classList.toggle("hidden", formId !== id);
    });
    ["login-error", "signup-error", "fp-error", "fu-error"].forEach(function (errId) {
      var node = $(errId);
      if (node) node.textContent = "";
    });
    if (id === "signup-form") loadSignupMode();
    if (id === "login-form") $("login-user").focus();
  }

  function openFromHash() {
    var wanted = "login-form";
    Object.keys(CARDS).forEach(function (formId) {
      if (CARDS[formId] && location.hash === CARDS[formId]) wanted = formId;
    });
    showCard(wanted);
  }

  function go(hash, card, ev) {
    if (ev) ev.preventDefault();
    if (hash) location.hash = hash;
    else if (window.history && window.history.replaceState) window.history.replaceState(null, "", location.pathname);
    showCard(card);
  }

  function fillQuestionSelect(sel, keep) {
    sel.textContent = "";
    if (keep) {
      var stay = el("option", "", "Keep the current question");
      stay.value = "";
      sel.appendChild(stay);
    }
    questions.forEach(function (text) {
      var opt = el("option", "", text);
      opt.value = text;
      sel.appendChild(opt);
    });
    var custom = el("option", "", "Write your own");
    custom.value = "custom";
    sel.appendChild(custom);
  }

  function watchCustom(sel, wrap) {
    sel.addEventListener("change", function () {
      wrap.classList.toggle("hidden", sel.value !== "custom");
    });
  }

  function loadQuestions() {
    return api("GET", "/api/account/questions").then(function (data) {
      questions = data.questions || [];
      fillQuestionSelect($("su-question"), false);
      fillQuestionSelect($("ac-question"), true);
    }, function () { questions = []; });
  }

  function loadSignupMode() {
    return api("GET", "/api/signup/info").then(function (d) {
      $("su-invite-wrap").classList.toggle("hidden", !d.invite);
      $("su-invite").required = d.invite;
      $("su-note").textContent = d.invite ? "You need an invite code from an admin." : "You can use it right away.";
    }, function (err) { console.warn(err); });
  }

  function signup(ev) {
    ev.preventDefault();
    $("signup-error").textContent = "";
    var body = {
      username: $("su-user").value.trim(), password: $("su-pass").value,
      display_name: $("su-name").value.trim(), email: $("su-email").value.trim(),
      question: $("su-question").value, custom_question: $("su-custom").value, answer: $("su-answer").value,
      invite: $("su-invite").value.trim()
    };
    api("POST", "/api/signup", body).then(function () {
      $("su-pass").value = "";
      $("su-answer").value = "";
      $("su-invite").value = "";
      return api("GET", "/api/me");
    }).then(function (me) { clearAuthHash(); return U.showApp(me); }, function (err) {
      showAuthError("signup-error", err.message);
    });
  }

  function forgotPassword(ev) {
    ev.preventDefault();
    $("fp-error").textContent = "";
    if ($("fp-step2").classList.contains("hidden")) {
      api("POST", "/api/recover/password/start", { username: $("fp-user").value.trim() }).then(function (data) {
        $("fp-question").textContent = data.question;
        $("fp-step2").classList.remove("hidden");
        $("fp-submit").textContent = "Set new password";
        $("fp-answer").focus();
      }, function (err) { showAuthError("fp-error", err.message); });
      return;
    }
    api("POST", "/api/recover/password", {
      username: $("fp-user").value.trim(), answer: $("fp-answer").value, password: $("fp-pass").value
    }).then(function () {
      $("fp-pass").value = "";
      $("fp-answer").value = "";
      $("fp-step2").classList.add("hidden");
      $("fp-submit").textContent = "Continue";
      go("", "login-form");
      $("login-error").textContent = "Password changed. Sign in with the new one.";
    }, function (err) { showAuthError("fp-error", err.message); });
  }

  function forgotUsername(ev) {
    ev.preventDefault();
    $("fu-error").textContent = "";
    $("fu-result").textContent = "";
    if ($("fu-step2").classList.contains("hidden")) {
      api("POST", "/api/recover/username/start", { email: $("fu-email").value.trim() }).then(function (data) {
        $("fu-question").textContent = data.question;
        $("fu-step2").classList.remove("hidden");
        $("fu-submit").textContent = "Show username";
        $("fu-answer").focus();
      }, function (err) { showAuthError("fu-error", err.message); });
      return;
    }
    api("POST", "/api/recover/username", { email: $("fu-email").value.trim(), answer: $("fu-answer").value }).then(function (data) {
      $("fu-answer").value = "";
      $("fu-result").textContent = "Username: " + data.username;
      $("fu-submit").classList.add("hidden");
    }, function (err) { showAuthError("fu-error", err.message); });
  }

  function fillIdentity(sel, identities, current) {
    sel.textContent = "";
    var mine = el("option", "", "My own name and email");
    mine.value = "";
    sel.appendChild(mine);
    (identities || []).forEach(function (item) {
      var opt = el("option", "", item.label);
      opt.value = String(item.id);
      sel.appendChild(opt);
    });
    sel.value = current ? String(current) : "";
    if (sel.value === "" && current) sel.value = "";
  }

  function fillRepos(box, repos, seeAll) {
    box.textContent = "";
    if (!repos.length) {
      box.appendChild(el("p", "muted", "No projects in the folder yet."));
      return;
    }
    repos.forEach(function (repo) {
      var label = el("label", "");
      var cb = el("input");
      cb.type = "checkbox";
      cb.value = repo.name;
      cb.checked = !!seeAll || !!repo.chosen;
      label.appendChild(cb);
      var text = el("span", "", repo.name + (repo.branch ? " (on " + repo.branch + ")" : ""));
      label.appendChild(text);
      if (repo.remote) label.appendChild(el("span", "remote", repo.remote));
      box.appendChild(label);
    });
  }

  function syncSeeAll(box, toggle) {
    var all = !!(toggle && toggle.checked);
    box.querySelectorAll("input[type=checkbox]").forEach(function (cb) {
      if (all) cb.checked = true;
      cb.disabled = all;
    });
  }

  function collectRepos(box) {
    var names = [];
    box.querySelectorAll("input[type=checkbox]").forEach(function (cb) {
      if (cb.checked && names.length < 40) names.push(cb.value);
    });
    return names;
  }

  function paint(prefix, data) {
    $(prefix + "-name").value = data.display_name || "";
    $(prefix + "-email").value = data.email || "";
    fillIdentity($(prefix + "-as"), data.identities || [], data.commit_as_id);
    fillRepos($(prefix + "-repos"), data.repos || [], !!data.see_all_repos);
    var wrap = $(prefix + "-all-wrap");
    if (wrap) {
      wrap.classList.toggle("hidden", !data.can_see_all);
      var all = $(prefix + "-all");
      all.checked = !!data.see_all_repos;
      all.onchange = function () { syncSeeAll($(prefix + "-repos"), all); };
      syncSeeAll($(prefix + "-repos"), all);
    }
    var current = $(prefix + "-current");
    if (current) current.textContent = data.question ? "Current question: " + data.question : "No security question set yet.";
    var root = $(prefix + "-root");
    if (root) root.textContent = data.root_error || "";
  }

  function payload(prefix) {
    var wrap = $(prefix + "-all-wrap");
    var all = $(prefix + "-all");
    var seeAll = !!(wrap && all && !wrap.classList.contains("hidden") && all.checked);
    var body = {
      display_name: $(prefix + "-name").value.trim(),
      email: $(prefix + "-email").value.trim(),
      commit_as_id: $(prefix + "-as").value ? Number($(prefix + "-as").value) : null,
      repos: collectRepos($(prefix + "-repos")),
      see_all_repos: seeAll,
      question: "", custom_question: "", answer: ""
    };
    var question = $(prefix + "-question");
    if (question) {
      body.question = question.value;
      body.custom_question = $(prefix + "-custom") ? $(prefix + "-custom").value : "";
      body.answer = $(prefix + "-answer") ? $(prefix + "-answer").value : "";
    }
    return body;
  }

  function showSetup() {
    $("app-view").classList.add("hidden");
    $("login-view").classList.add("hidden");
    $("setup-view").classList.remove("hidden");
    $("setup-error").textContent = "";
    return api("GET", "/api/account").then(function (data) {
      paint("setup", data);
    }, function (err) { $("setup-error").textContent = err.message; });
  }

  function saveSetup(ev) {
    ev.preventDefault();
    $("setup-error").textContent = "";
    api("PUT", "/api/account", payload("setup")).then(function () {
      return api("GET", "/api/me");
    }).then(function (me) { return U.showApp(me); }, function (err) {
      $("setup-error").textContent = err.message;
    });
  }

  function openAccount() {
    $("ac-error").textContent = "";
    api("GET", "/api/account").then(function (data) {
      paint("ac", data);
      $("account-dlg").showModal();
    }, function (err) { $("ac-error").textContent = err.message; });
  }

  function saveAccount(ev) {
    ev.preventDefault();
    $("ac-error").textContent = "";
    api("PUT", "/api/account", payload("ac")).then(function (data) {
      paint("ac", data);
      $("ac-answer").value = "";
      $("ac-error").textContent = "Saved.";
    }, function (err) { $("ac-error").textContent = err.message; });
  }

  function resetRecovery() {
    $("fp-step2").classList.add("hidden");
    $("fp-submit").textContent = "Continue";
    $("fp-submit").classList.remove("hidden");
    $("fu-step2").classList.add("hidden");
    $("fu-submit").textContent = "Continue";
    $("fu-submit").classList.remove("hidden");
    $("fu-result").textContent = "";
  }

  $("show-signup").addEventListener("click", function (ev) { resetRecovery(); go("create-account", "signup-form", ev); });
  $("show-forgot-pw").addEventListener("click", function (ev) { resetRecovery(); go("forgot-password", "forgot-pw-form", ev); });
  $("show-forgot-user").addEventListener("click", function (ev) { resetRecovery(); go("forgot-username", "forgot-user-form", ev); });
  document.querySelectorAll("[data-auth]").forEach(function (btn) {
    btn.addEventListener("click", function () { resetRecovery(); go("", "login-form"); });
  });
  $("signup-form").addEventListener("submit", signup);
  $("forgot-pw-form").addEventListener("submit", forgotPassword);
  $("forgot-user-form").addEventListener("submit", forgotUsername);
  $("setup-form").addEventListener("submit", saveSetup);
  $("setup-logout").addEventListener("click", function () {
    api("POST", "/api/logout").then(function () {
      if (window.history && window.history.replaceState) window.history.replaceState(null, "", location.pathname);
      U.showLogin();
    }, function () { U.showLogin(); });
  });
  $("account-btn").addEventListener("click", openAccount);
  $("account-form").addEventListener("submit", saveAccount);
  watchCustom($("su-question"), $("su-custom-wrap"));
  watchCustom($("ac-question"), $("ac-custom-wrap"));
  loadQuestions();

  window.EmberAccount = { showSetup: showSetup, openFromHash: openFromHash };
})();
