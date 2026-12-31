/* The card for a command that can take files away: what a practice run on a throwaway copy showed. */
(function () {
  "use strict";
  var U = window.EmberUI, el = U.el;
  var LISTS = [["deleted", "Would be deleted", "gone"], ["changed", "Would be changed or replaced", "chg"], ["moved", "Would be moved", "chg"], ["new", "New files", "made"]];
  var NONE = { deleted: "deletes nothing", changed: "changes or replaces nothing", "new": "makes no new files" };
  var FIRST = 8;

  function ago(sec) {
    var s = Math.max(0, Date.now() / 1000 - sec), steps = [[86400, "day"], [3600, "hour"], [60, "minute"]];
    for (var i = 0; i < steps.length; i++) {
      var n = Math.floor(s / steps[i][0]);
      if (n === 1 && steps[i][1] === "day") return "yesterday";
      if (n) return n + " " + steps[i][1] + (n === 1 ? "" : "s") + " ago";
    }
    return "just now";
  }

  function size(n) {
    var units = ["bytes", "KB", "MB", "GB"], i = 0;
    while (n >= 1000 && i < 3) { n /= 1000; i++; }
    return (i ? n.toFixed(n < 10 ? 1 : 0) : n) + " " + units[i];
  }

  function row(kind, x) {
    var r = el("div", "pr-file");
    r.appendChild(el("span", "pr-name", x.path.replace(/^\/home\/[^/]+\//, "~/") + (x.to ? " → " + x.to.replace(/^\/home\/[^/]+\//, "~/") : "")));
    var more = kind === "new" ? size(x.size) : size(x.size) + ", " + ago(x.mtime);
    if (kind === "changed" && x.size && x.now === 0) more = "left empty (" + size(x.size) + " now)";
    else if (kind === "changed" && x.grew) more = "added to, " + ago(x.mtime);
    r.appendChild(el("span", "pr-when", more));
    return r;
  }

  function list(kind, title, cls, part) {
    var box = el("div", "pr-list " + cls);
    box.appendChild(el("h4", "", title + " (" + part.total.toLocaleString("en-US") + ")"));
    var files = el("div", "pr-files");
    part.items.slice(0, FIRST).forEach(function (x) { files.appendChild(row(kind, x)); });
    var rest = part.items.slice(FIRST), unseen = part.total - part.items.length;
    if (rest.length || unseen) {
      var all = el("button", "btn small ghost", "Show " + (rest.length ? rest.length + " more" : "")); all.type = "button";
      var tail = unseen ? el("div", "muted", "and " + unseen.toLocaleString("en-US") + " more that are not listed here") : null;
      all.addEventListener("click", function () {
        all.remove();
        rest.forEach(function (x) { files.insertBefore(row(kind, x), tail); });
      });
      if (rest.length) files.appendChild(all);
      if (tail) files.appendChild(tail);
    }
    box.appendChild(files);
    return box;
  }

  function lines(p) {
    var box = el("div", "pr-list");
    box.appendChild(el("h4", "", p.deletes.length === 1 ? "It has one delete line" : "Its delete lines"));
    var files = el("div", "pr-files");
    p.deletes.forEach(function (d) {
      var r = el("div", "pr-file");
      r.appendChild(el("span", "pr-name", d.line));
      if (d.count >= 0) r.appendChild(el("span", "pr-when", "matches " + d.count.toLocaleString("en-US") + (d.count === 1 ? " file" : " files") + " now" + (d.newest ? ", newest " + ago(d.newest) : "")));
      files.appendChild(r);
    });
    box.appendChild(files);
    return box;
  }

  function warnings(p) {
    var box = el("div", "pr-warn");
    if (p.why) { box.appendChild(el("div", "", p.why + ", so Ember can't show for certain which files it would touch.")); return box; }
    box.appendChild(el("strong", "", "Look closely:"));
    p.warnings.forEach(function (w) { box.appendChild(el("div", "", w)); });
    return box;
  }

  function body(p) {
    var box = el("div", "pr");
    if (p.since) box.appendChild(el("div", "pr-warn", p.since));
    box.appendChild(el("div", "pr-head", p.head));
    if (p.state !== "cannot") box.appendChild(el("div", "pr-sub", "Ember did a practice run on a throwaway copy to see what happens."));
    if (p.why || p.warnings.length) box.appendChild(warnings(p));
    if (p.deletes.length) box.appendChild(lines(p));
    var none = [];
    LISTS.forEach(function (l) {
      if (p[l[0]].total) box.appendChild(list(l[0], l[1], l[2], p[l[0]]));
      else if (l[0] !== "moved") none.push(NONE[l[0]]);
    });
    if (p.state !== "cannot" && none.length) box.appendChild(el("div", "pr-sub", "It " + none.join(none.length > 2 ? ", " : " and ") + "."));
    p.scripts.forEach(function (s) {
      var d = el("details");
      d.appendChild(el("summary", "", "Show the script " + s.path));
      d.appendChild(el("pre", "", s.text));
      box.appendChild(d);
    });
    return box;
  }

  function button(text, cls, fn) {
    var b = el("button", "btn small" + (cls ? " " + cls : ""), text);
    b.type = "button";
    b.addEventListener("click", fn);
    return b;
  }

  /* Two ways to change it: tell Ember what should be different, or edit the command by hand. */
  function changer(x, decide) {
    var box = el("div", "pr-change hidden");
    var wish = el("input", "act-edit"), cmd = el("input", "act-edit");
    wish.type = cmd.type = "text";
    wish.maxLength = 500; cmd.maxLength = 2000;
    wish.placeholder = "What should be different?";
    wish.setAttribute("aria-label", "What should be different");
    cmd.value = x.command;
    cmd.setAttribute("aria-label", "Edit the command");
    var one = el("div", "act-btns"), two = el("div", "act-btns");
    one.appendChild(wish); one.appendChild(button("Tell Ember", "", function () { decide("fix", "", wish.value); }));
    two.appendChild(cmd); two.appendChild(button("Run edited", "", function () { decide("edit", cmd.value, ""); }));
    box.appendChild(one); box.appendChild(two);
    return { box: box, open: function () { box.classList.toggle("hidden"); if (!box.classList.contains("hidden")) wish.focus(); } };
  }

  /* The safe choice comes first and stands out: Cancel, or Fix when something looks off. */
  function buttons(x, decide) {
    var p = x.practice, wrap = el("div", "act-ask"), row1 = el("div", "act-btns"), change = changer(x, decide);
    var thing = p.scripts.length ? "the script" : "the command";
    var cancel = function (cls) { return button("Cancel", cls, function () { decide("deny", "", ""); }); };
    var go = function (text, cls) { return button(text, cls, function () { decide("approve", "", ""); }); };
    if (p.state === "cannot") {
      [cancel("primary"), button("Change " + thing, "", change.open), go(p.ok, "danger")].forEach(function (b) { row1.appendChild(b); });
    } else if (p.warnings.length) {
      [button("Fix " + thing, "primary", function () { decide("fix", "", ""); }), cancel(""), button("Change " + thing, "", change.open), go("Run it anyway", "danger")]
        .forEach(function (b) { row1.appendChild(b); });
    } else {
      [go(p.ok, "primary"), cancel(""), button("Change " + thing, "", change.open)].forEach(function (b) { row1.appendChild(b); });
    }
    wrap.appendChild(row1);
    wrap.appendChild(change.box);
    return wrap;
  }

  window.EmberPractice = { body: body, buttons: buttons };
})();
