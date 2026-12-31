/* Lists in the chat box. Shift+Enter in "1. first" starts "2. ", an empty item ends the list,
   Tab moves an item in and Shift+Tab moves it back out. Everywhere else both keys do what they always did. */
(function () {
  "use strict";
  var ITEM = /^([ \t]*)(?:(\d{1,3})([.)])|([-*•]))([ \t]+)/;
  var STEP = "   ";

  function read(line) {
    var m = ITEM.exec(line);
    return m && { indent: m[1], number: m[2] ? Number(m[2]) : 0, mark: m[3] || m[4], gap: m[5], body: line.slice(m[0].length) };
  }
  function write(it) { return it.indent + (it.number || "") + it.mark + it.gap + it.body; }

  /* The item above on the same level, or null when this one starts a list of its own. */
  function above(lines, at, indent) {
    for (var i = at - 1; i >= 0; i--) {
      var it = read(lines[i]);
      if (!it || it.indent.length < indent.length) return null;
      if (it.indent.length === indent.length) return it;
    }
    return null;
  }

  /* The items below that carry straight on from `expect` move by `by`. A number typed out of order is left alone. */
  function shift(lines, at, indent, expect, by) {
    for (var i = at + 1; i < lines.length; i++) {
      var it = read(lines[i]);
      if (!it || it.indent.length < indent.length) return;
      if (it.indent.length > indent.length) continue;
      if (it.number !== expect) return;
      expect += 1;
      it.number += by;
      lines[i] = write(it);
    }
  }

  function next(lines, at, col) {
    var it = read(lines[at]), start = lines[at].length - (it ? it.body.length : 0);
    if (!it || col < start) return null;
    if (!it.body.trim()) {
      if (it.indent) return move(lines, at, col, true);
      lines[at] = "";
      return { line: at, col: 0 };
    }
    var fresh = { indent: it.indent, number: it.number && it.number + 1, mark: it.mark, gap: it.gap, body: lines[at].slice(col).trimStart() };
    lines[at] = lines[at].slice(0, col);
    lines.splice(at + 1, 0, write(fresh));
    if (it.number) shift(lines, at + 1, it.indent, it.number + 1, 1);
    return { line: at + 1, col: write(fresh).length - fresh.body.length };
  }

  function move(lines, at, col, out) {
    var it = read(lines[at]), was = lines[at].length;
    if (!it || (out ? !it.indent : !above(lines, at, it.indent))) return null;
    var old = { indent: it.indent, number: it.number };
    it.indent = out ? it.indent.slice(0, Math.max(0, it.indent.length - STEP.length)) : it.indent + STEP;
    var before = above(lines, at, it.indent);
    if (before) { it.mark = before.mark; it.number = before.number && before.number + 1; }
    else if (it.number) it.number = 1;
    lines[at] = write(it);
    if (out && it.number) shift(lines, at, it.indent, it.number, 1);
    if (!out && old.number) shift(lines, at, old.indent, old.number + 1, -1);
    return { line: at, col: Math.max(0, col + lines[at].length - was) };
  }

  /* What a key does to the text: { text, caret }, or null to leave the key alone. */
  function edit(text, start, end, key, shifted) {
    if (start !== end || (key !== "Tab" && !(key === "Enter" && shifted))) return null;
    var head = text.slice(0, start).split("\n"), lines = text.split("\n");
    var at = head.length - 1, col = head[at].length;
    var to = key === "Enter" ? next(lines, at, col) : move(lines, at, col, shifted);
    if (!to) return null;
    return { text: lines.join("\n"), caret: lines.slice(0, to.line).join("\n").length + (to.line ? 1 : 0) + to.col };
  }

  /* Only the part that changed is typed in, so that Ctrl+Z takes it back in one step. */
  function put(box, old, made) {
    var a = 0, z = 0, room = Math.min(old.length, made.text.length);
    while (a < room && old[a] === made.text[a]) a++;
    while (z < room - a && old[old.length - 1 - z] === made.text[made.text.length - 1 - z]) z++;
    var fresh = made.text.slice(a, made.text.length - z);
    box.setSelectionRange(a, old.length - z);
    if (!document.execCommand(fresh ? "insertText" : "delete", false, fresh)) {
      box.setRangeText(fresh, a, old.length - z);
      box.dispatchEvent(new Event("input"));
    }
    box.setSelectionRange(made.caret, made.caret);
  }

  function onKey(ev) {
    if (ev.isComposing || ev.ctrlKey || ev.altKey || ev.metaKey) return;
    var made = edit(this.value, this.selectionStart, this.selectionEnd, ev.key, ev.shiftKey);
    if (!made) return;
    ev.preventDefault();
    put(this, this.value, made);
  }

  if (typeof document === "undefined") { globalThis.emberListKey = edit; return; }  // the test runs it without a page
  document.getElementById("input").addEventListener("keydown", onKey);
})();
