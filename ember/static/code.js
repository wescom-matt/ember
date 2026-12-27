/* Code tab: plain-language plan, one step at a time, then send to Jenkins. */
(function () {
  "use strict";
  var U = window.EmberUI;
  var $ = function (id) { return document.getElementById(id); };
  var el = U.el, api = U.api;
  var settings = null, job = null, history = [], busy = false, editing = false, savedTitle = "", branchGen = 0;

  function msg(text) { $("code-msg").textContent = text || ""; }

  function button(label, fn, cls) {
    var b = el("button", "btn " + (cls || ""), label);
    b.type = "button";
    b.addEventListener("click", function () { run(fn); });
    return b;
  }

  function run(fn) {
    if (busy) return;
    busy = true;
    msg("Working… this can take a minute.");
    var pending;
    try { pending = fn(); } catch (err) { busy = false; msg(err.message); return; }
    Promise.resolve(pending).then(function (next) {
      busy = false;
      msg("");
      if (next && typeof next.id === "number" && next.status) { job = next; editing = next.status === "needs_you"; render(); }
    }, function (err) { busy = false; msg(err.message || "Something went wrong."); });
  }

  function opt(sel, value, label) {
    var node = el("option", "", label);
    node.value = value;
    sel.appendChild(node);
    return node;
  }

  function fillModels(sel, prefer) {
    sel.textContent = "";
    (settings.models || []).forEach(function (model) {
      opt(sel, model.name, model.name.replace(/:latest$/, ""));
    });
    var want = (prefer || "").replace(/:latest$/, "");
    var match = "";
    Array.prototype.forEach.call(sel.options, function (item) {
      if (item.value === prefer || item.value.replace(/:latest$/, "") === want) match = item.value;
    });
    if (match) sel.value = match;
  }

  function open() {
    savedTitle = $("chat-title").textContent;
    $("scroller").classList.add("hidden");
    $("composer").classList.add("hidden");
    $("code-view").classList.remove("hidden");
    $("chat-title").textContent = "Code";
    $("sidebar").classList.remove("open");
    $("scrim").classList.add("hidden");
    load().catch(function () { /* message already shown */ });
  }

  function close() {
    if ($("code-view").classList.contains("hidden")) return;
    $("code-view").classList.add("hidden");
    $("scroller").classList.remove("hidden");
    $("composer").classList.remove("hidden");
    if (savedTitle) $("chat-title").textContent = savedTitle;
  }

  function load() {
    msg("");
    return api("GET", "/api/code/settings").then(function (data) {
      settings = data;
      return api("GET", "/api/code/jobs");
    }).then(function (data) {
      history = data.jobs || [];
      render();
    }, function (err) { msg(err.message); throw err; });
  }

  function render() {
    var body = $("code-body");
    body.textContent = "";
    if (!settings) return;
    if (job) body.appendChild(renderJob());
    else body.appendChild(renderStart());
  }

  function renderStart() {
    var box = el("div", "");
    if (!settings.exec) {
      box.appendChild(el("p", "code-note", "Command running is off. You can make a plan, but applying it needs an admin to turn on the switch under Users & admin."));
    }
    if (settings.root_error) box.appendChild(el("p", "error", settings.root_error));
    if (settings.is_admin) box.appendChild(settingsBox());
    if ((settings.repos || []).length) box.appendChild(startForm());
    box.appendChild(historyList());
    return box;
  }

  function settingsBox() {
    var box = el("details", "code-card");
    box.appendChild(el("summary", "", "Project folder and models"));
    var root = el("input"); root.id = "code-root"; root.type = "text"; root.maxLength = 300;
    root.value = settings.repos_root || ""; root.placeholder = "/home/matt/repos";
    var remote = el("input"); remote.id = "code-remote"; remote.type = "text"; remote.maxLength = 40;
    remote.value = settings.git_remote || "origin";
    var planner = el("select"); planner.id = "code-set-planner";
    var worker = el("select"); worker.id = "code-set-worker";
    fillModels(planner, settings.planner_model);
    fillModels(worker, settings.worker_model);
    box.appendChild(labeled("Folder of projects", root));
    box.appendChild(el("p", "muted small-text", "Each project is a git checkout directly inside this folder."));
    box.appendChild(labeled("Git remote that Jenkins builds", remote));
    box.appendChild(labeled("Planner model (writes the plan)", planner));
    box.appendChild(labeled("Worker model (writes each step)", worker));
    box.appendChild(button("Save these settings", saveSettings, "primary"));
    return box;
  }

  function labeled(text, node) {
    var wrap = el("label", "", text);
    wrap.appendChild(node);
    return wrap;
  }

  function startForm() {
    var box = el("div", "");
    var repo = el("select"); repo.id = "code-repo";
    settings.repos.forEach(function (item) {
      opt(repo, item.name, item.name + (item.branch ? " (on " + item.branch + ")" : ""));
    });
    var branch = el("select"); branch.id = "code-branch";
    opt(branch, "", "Stay on the current branch");
    repo.addEventListener("change", function () { loadBranches(repo.value, branch); });
    var request = el("textarea"); request.id = "code-request"; request.maxLength = 4000;
    request.placeholder = "What should change? For example: add a hello function to main.py";
    var planner = el("select"); planner.id = "code-planner";
    var worker = el("select"); worker.id = "code-worker";
    fillModels(planner, settings.planner_model);
    fillModels(worker, settings.worker_model);
    box.appendChild(labeled("Which project?", repo));
    box.appendChild(labeled("Branch", branch));
    box.appendChild(labeled("What should change?", request));
    box.appendChild(labeled("Planner", planner));
    box.appendChild(labeled("Worker", worker));
    var actions = el("div", "code-actions");
    actions.appendChild(button("Make a plan", makePlan, "big primary"));
    box.appendChild(actions);
    loadBranches(repo.value, branch);
    return box;
  }

  function loadBranches(name, sel) {
    var gen = ++branchGen;
    var first = sel.options[0];
    sel.textContent = "";
    if (first) sel.appendChild(first);
    if (!name) return;
    api("GET", "/api/code/repos/" + encodeURIComponent(name)).then(function (data) {
      if (gen !== branchGen) return;
      (data.branches || []).forEach(function (name_) {
        if (name_ !== data.branch) opt(sel, name_, "Switch to " + name_);
      });
    }, function (err) { if (gen === branchGen) msg(err.message); });
  }

  function historyList() {
    var box = el("div", "");
    box.appendChild(el("h3", "", "Earlier"));
    if (!history.length) { box.appendChild(el("p", "muted", "No code changes yet.")); return box; }
    history.slice(0, 20).forEach(function (item) {
      var label = item.repo + " — " + (item.summary || item.request || item.status);
      var b = button(label.slice(0, 80), function () { return api("GET", "/api/code/jobs/" + item.id); }, "ghost wide left history-item");
      box.appendChild(b);
    });
    return box;
  }

  function saveSettings() {
    var planner = $("code-set-planner"), worker = $("code-set-worker");
    return api("PUT", "/api/code/settings", {
      repos_root: $("code-root").value.trim(),
      git_remote: ($("code-remote").value || "origin").trim(),
      planner_model: planner ? planner.value : "",
      worker_model: worker ? worker.value : ""
    }).then(function () { job = null; return load(); });
  }

  function makePlan() {
    var request = $("code-request").value.trim();
    if (!$("code-repo").value) throw new Error("Pick a project.");
    if (request.length < 3) throw new Error("Say what you want changed.");
    return api("POST", "/api/code/jobs", {
      repo: $("code-repo").value, request: request, branch: $("code-branch").value,
      planner_model: $("code-planner").value, worker_model: $("code-worker").value
    });
  }

  function renderJob() {
    var box = el("div", "");
    box.appendChild(button("Back to the list", function () { job = null; editing = false; render(); return null; }, "ghost"));
    box.appendChild(el("p", "muted", job.repo + " · branch " + (job.branch || "unknown")));
    box.appendChild(el("p", "", job.request || ""));
    if (job.summary) box.appendChild(el("p", "", job.summary));
    if (job.error) box.appendChild(el("p", job.status === "committed" ? "code-ok" : "error", job.error));
    var view = {
      awaiting_approval: renderPlan, needs_you: renderPlan, awaiting_fix: renderFix,
      ready: renderReady, failed: renderFailed, done: renderDone, committed: renderCommitted, rejected: renderRejected
    }[job.status];
    if (view) box.appendChild(view());
    else box.appendChild(el("p", "", job.status));
    return box;
  }

  function stepList() {
    var list = el("ol", "code-steps");
    (job.steps || []).forEach(function (step) {
      var text = (step.kind === "edit" ? "Change " + step.path : "Run a command") + " — " + step.summary;
      var item = el("li", step.status || "", text);
      list.appendChild(item);
    });
    return list;
  }

  function renderPlan() {
    var box = el("div", "");
    if (!editing && job.status === "awaiting_approval") {
      box.appendChild(stepList());
      var actions = el("div", "code-actions");
      actions.appendChild(button("Approve the plan", approve, "big primary"));
      var row = el("div", "code-row");
      row.appendChild(button("Change the plan", function () { editing = true; render(); return null; }, ""));
      row.appendChild(button("Stop", rejectJob, ""));
      actions.appendChild(row);
      box.appendChild(actions);
      return box;
    }
    var area = el("textarea"); area.id = "code-plan-text"; area.maxLength = 4000;
    area.value = job.plan_text || "1. edit src/main.py — what to change";
    box.appendChild(el("p", "muted", "One step per line. Example: 1. edit src/main.py — what to change"));
    box.appendChild(area);
    var actions2 = el("div", "code-actions");
    actions2.appendChild(button("Save this plan", savePlan, "big primary"));
    actions2.appendChild(button("Stop", rejectJob, ""));
    box.appendChild(actions2);
    return box;
  }

  function renderFix() {
    var box = el("div", "");
    var step = job.current || {};
    box.appendChild(el("p", "", "Suggested fix: " + (step.summary || "")));
    if (step.path) box.appendChild(el("p", "muted", "File: " + step.path));
    if (step.command) box.appendChild(el("pre", "code-diff", step.command));
    var actions = el("div", "code-actions");
    actions.appendChild(button("Use this fix", approve, "big primary"));
    actions.appendChild(button("Stop", rejectJob, ""));
    box.appendChild(actions);
    return box;
  }

  function renderReady() {
    var step = job.current || {};
    if (step.status === "pending") {
      var wait = el("div", "");
      wait.appendChild(el("p", "", "Step " + (job.step_index + 1) + " of " + job.step_count + ": " + (step.summary || "")));
      wait.appendChild(button("Write this step", prepare, "big primary"));
      return wait;
    }
    return renderProposed(step);
  }

  function renderProposed(step) {
    var card = el("div", "code-card" + (step.risk === "risky" ? " risky" : ""));
    var which = "Step " + (job.step_index + 1) + " of " + job.step_count;
    card.appendChild(el("p", "", which + ": " + (step.summary || "")));
    if (step.kind === "edit") {
      card.appendChild(el("p", "muted", "File: " + step.path));
      card.appendChild(window.EmberWork.diff(step.diff || "(no change to show)", "code-diff"));
    } else {
      card.appendChild(el("p", "muted", "Command"));
      card.appendChild(el("pre", "code-diff", step.command || ""));
    }
    if (step.risk === "risky" && (step.reasons || []).length) {
      card.appendChild(el("p", "code-note", "This needs your OK: " + step.reasons.join(" ")));
    }
    var blocked = !settings.exec;
    if (blocked) card.appendChild(el("p", "code-note", "Command running is off. An admin turns it on under Users & admin before this can run."));
    var actions = el("div", "code-actions");
    var label = step.kind === "edit" ? "Apply this change" : "Run this command";
    var go = button(label, applyStep, "big primary");
    if (blocked) go.disabled = true;
    actions.appendChild(go);
    var row = el("div", "code-row");
    row.appendChild(button("Skip this step", skipStep, ""));
    row.appendChild(button("Stop", rejectJob, ""));
    actions.appendChild(row);
    card.appendChild(actions);
    return card;
  }

  function renderFailed() {
    var box = el("div", "");
    box.appendChild(el("p", "", "This step did not work. You can ask for a fix."));
    if (job.current && job.current.output) box.appendChild(el("pre", "code-diff", job.current.output));
    var actions = el("div", "code-actions");
    actions.appendChild(button("Ask for a fix", askFix, "big primary"));
    var row = el("div", "code-row");
    row.appendChild(button("Skip this step", skipStep, ""));
    row.appendChild(button("Stop", rejectJob, ""));
    actions.appendChild(row);
    box.appendChild(actions);
    return box;
  }

  function renderDone() {
    var box = el("div", "");
    box.appendChild(el("p", "code-ok", "The steps are done."));
    var did = window.EmberWork.steps(job.steps);
    if (did) box.appendChild(did);
    var message = el("input"); message.id = "code-message"; message.type = "text"; message.maxLength = 200;
    message.value = (job.summary || "Update from Ember").slice(0, 200);
    box.appendChild(labeled("Message for this save", message));
    var remote = (settings && settings.git_remote) || "the remote";
    box.appendChild(el("p", "muted", "This saves the work on branch " + job.branch + " and sends it to " + remote + " so Jenkins can build it. It will not force-push."));
    var who = settings && settings.commit_as;
    box.appendChild(el("p", "muted", who ? "The commit is saved as " + who + "." : "Set your name and email under Account before saving."));
    var go = button("Commit and send to Jenkins", commitJob, "big primary");
    if (!settings.exec) {
      go.disabled = true;
      box.appendChild(el("p", "code-note", "Command running is off. An admin turns it on under Users & admin before sending."));
    }
    var actions = el("div", "code-actions");
    actions.appendChild(go);
    box.appendChild(actions);
    return box;
  }

  function renderCommitted() {
    var box = el("div", "");
    if (!job.error) box.appendChild(el("p", "code-ok", "Saved and sent to Jenkins."));
    var did = window.EmberWork.steps(job.steps);
    if (did) box.appendChild(did);
    box.appendChild(button("Start another change", function () { job = null; editing = false; return load(); }, "big primary"));
    return box;
  }

  function renderRejected() {
    return el("p", "", "Stopped. Nothing else will run.");
  }

  function approve() {
    return api("POST", "/api/code/jobs/" + job.id + "/approve").then(function (next) {
      if (next.status !== "ready") return next;
      msg("Writing the next step… this can take a minute.");
      return api("POST", "/api/code/jobs/" + next.id + "/prepare");
    });
  }

  function savePlan() { return api("POST", "/api/code/jobs/" + job.id + "/plan", { text: $("code-plan-text").value }); }
  function rejectJob() { return api("POST", "/api/code/jobs/" + job.id + "/reject"); }
  function prepare() { return api("POST", "/api/code/jobs/" + job.id + "/prepare"); }

  function applyStep() {
    return api("POST", "/api/code/jobs/" + job.id + "/apply", { confirm: true }).then(function (next) {
      var current = next.current || {};
      if (next.status === "ready" && current.status === "pending") {
        msg("Writing the next step… this can take a minute.");
        return api("POST", "/api/code/jobs/" + next.id + "/prepare");
      }
      return next;
    });
  }

  function skipStep() { return api("POST", "/api/code/jobs/" + job.id + "/skip"); }
  function askFix() { return api("POST", "/api/code/jobs/" + job.id + "/fix"); }

  function commitJob() {
    var message = $("code-message") ? $("code-message").value : "";
    return api("POST", "/api/code/jobs/" + job.id + "/commit", { message: message });
  }

  $("code-btn").addEventListener("click", open);
  $("code-back").addEventListener("click", close);
  window.EmberCode = { open: open, close: close };
})();
