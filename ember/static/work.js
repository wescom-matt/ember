/* What Ember did, in one closed line that opens: what it read for an answer, and what it changed or ran. */
(function () {
  "use strict";
  var LANES = { food: "Food and water lane", health: "Health lane", shelter: "Shelter and power lane",
    repair: "Repair and tools lane", coding: "Coding and tech lane", lookup: "Look it up lane" };
  var CARD = /^\*\*([A-Z]\w+ card): ([^*\n]+)\*\*/;
  var CARD_FROM = /\n_(From [^\n]+)_(?:\n|$)/;
  var NO_CHANGE = "(no change";
  var libraryPort = 0;

  function el(tag, cls, text) { return window.EmberUI.el(tag, cls, text); }

  function count(n, one, many) { return n + " " + (n === 1 ? one : many || one + "s"); }

  /* ---------- what an answer was made from ---------- */
  function readLine(card, sources, lane) {
    var parts = [], books = {};
    sources.forEach(function (s) { books[s.source] = true; });
    if (LANES[lane]) parts.push(LANES[lane]);
    if (sources.length) {
      parts.push("read " + count(sources.length, "passage") + " from " + count(Object.keys(books).length, "book"));
    }
    if (card) parts.push("used the " + card[2] + " card");
    var line = parts.join(" · ");
    return line.charAt(0).toUpperCase() + line.slice(1);
  }

  /* A library page opens on the library's own server, an uploaded PDF from Ember. Both in a new tab. */
  function pageLink(s, text) {
    var path = String(s.path || ""), page = libraryPort && path.indexOf("/content/") === 0;
    if (!page && path.indexOf("/api/library/file/") !== 0) return null;
    var a = el("a", "page-link", text.replace(/^www\.\S+\s+-\s+(?=\S)/, ""));  // some titles start with a web address
    a.href = page ? "http://" + location.hostname + ":" + libraryPort + path : path;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.title = "Open this page in the library";
    return a;
  }

  function passage(s) {
    var box = el("div", "src");
    box.dataset.rank = String(s.rank);
    var head = el("div", "h", "[" + s.rank + "] ");
    head.appendChild(pageLink(s, s.title) || document.createTextNode(s.title));
    box.appendChild(head);
    box.appendChild(el("div", "m", s.source + (s.forum ? " · forum post" : "") + (s.section && s.section !== s.title ? " · " + s.section : "") +
      " · score " + Number(s.score).toFixed(3)));
    box.appendChild(el("div", "x", s.text));
    return box;
  }

  /* how: { lane: "health", guess: "", raw: false }, as the question was sent. guess: the lane Ember worked out. */
  function answer(box, text, sources, how) {
    how = how || {};
    if (how.raw) { box.appendChild(el("div", "raw-line", "Raw model · nothing added, nothing checked")); return; }
    var card = CARD.exec(text || ""), from = card && CARD_FROM.exec(text);
    sources = sources || [];
    if (!card && !sources.length) return;
    var d = el("details", "sources");
    d.appendChild(el("summary", "", readLine(card, sources, sources.length ? how.lane || how.guess : "")));
    if (card) {
      var c = el("div", "src");
      c.appendChild(el("div", "h", card[1] + ": " + card[2]));
      c.appendChild(el("div", "m", from ? from[1] : "Checked steps kept in Ember"));
      d.appendChild(c);
    }
    sources.forEach(function (s) { d.appendChild(passage(s)); });
    box.appendChild(d);
  }

  /* ---------- what was changed or run ---------- */
  function isAdd(line) { return line.charAt(0) === "+" && line.slice(0, 4) !== "+++ "; }
  function isDel(line) { return line.charAt(0) === "-" && line.slice(0, 4) !== "--- "; }

  function diff(text, cls) {
    var pre = el("pre", cls || "diff");
    String(text || "").split("\n").forEach(function (line) {
      pre.appendChild(el("span", isAdd(line) ? "d-add" : isDel(line) ? "d-del" : "", line + "\n"));
    });
    return pre;
  }

  /* things: [{ path, diff }] for files, [{}] for commands. */
  function tally(things) {
    var files = {}, runs = 0, add = 0, del = 0;
    things.forEach(function (t) {
      if (!t.diff || t.diff.indexOf(NO_CHANGE) === 0) { runs++; return; }
      files[t.path] = true;
      t.diff.split("\n").forEach(function (line) { if (isAdd(line)) add++; else if (isDel(line)) del++; });
    });
    return { files: Object.keys(files).length, runs: runs, add: add, del: del };
  }

  function summary(things) {
    var n = tally(things), parts = [], line = el("summary", "");
    if (n.files) parts.push("edited " + count(n.files, "file"));
    if (n.runs) parts.push("ran " + count(n.runs, "command"));
    var text = parts.join(", ");
    line.appendChild(el("span", "", text.charAt(0).toUpperCase() + text.slice(1)));
    if (n.files) {
      line.appendChild(el("span", "d-add", " +" + n.add));
      line.appendChild(el("span", "d-del", " −" + n.del));
    }
    return line;
  }

  function pathOf(x) {
    var name = /^\+\+\+ (.*?)(?: \(new\))?$/m.exec(x.diff || "");
    return name ? name[1] : x.command;
  }

  function finished(x) { return !!x && x.status === "ran" && x.exit_code === 0; }

  /* Put the finished cards of one reply behind one line. What waits or went wrong stays in sight. */
  function fold(box) {
    var old = null, cards = [];
    Array.prototype.forEach.call(box.children, function (c) { if (c.classList.contains("did")) old = c; });
    if (old) cards = Array.prototype.slice.call(old.querySelectorAll(".act"));
    Array.prototype.forEach.call(box.children, function (c) {
      if (c.classList.contains("act") && finished(c.action)) cards.push(c);
    });
    if (!cards.length) return;
    var all = el("details", "did");
    all.open = !!old && old.open;
    all.appendChild(summary(cards.map(function (c) { return { path: pathOf(c.action), diff: c.action.diff }; })));
    cards.forEach(function (c) {
      c.querySelectorAll("details.diff").forEach(function (d) { d.open = true; });
      all.appendChild(c);
    });
    if (old) old.remove();
    box.insertBefore(all, box.firstChild);
  }

  function foldAll(root) {
    var boxes = [];
    root.querySelectorAll(".act").forEach(function (c) {
      var box = c.parentNode;
      if (!box.classList.contains("did") && boxes.indexOf(box) < 0) boxes.push(box);
    });
    boxes.forEach(fold);
  }

  /* The Code tab: the steps that are done, each file with its red and green lines. */
  function steps(list) {
    var done = (list || []).filter(function (s) { return s.status === "applied"; });
    if (!done.length) return null;
    var all = el("details", "did");
    all.appendChild(summary(done.map(function (s) { return { path: s.path, diff: s.kind === "edit" ? s.diff : "" }; })));
    done.forEach(function (s) {
      all.appendChild(el("p", "muted", s.kind === "edit" ? s.path : "Ran: " + s.command));
      if (s.kind === "edit") all.appendChild(diff(s.diff, "code-diff"));
    });
    return all;
  }

  window.EmberWork = { pageLink: pageLink, library: function (port) { libraryPort = port || 0; }, answer: answer, diff: diff, foldAll: foldAll, steps: steps };
}());
