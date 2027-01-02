/* Ember markdown: small, safe renderer. All text is HTML-escaped first;
   only a fixed set of tags is produced. No raw HTML from the model is ever used. */
(function () {
  "use strict";
  var MAX_LINES = 20000;
  var LANG_ALIAS = { arduino: "cpp", ino: "cpp", "c++": "cpp", h: "c", sh: "bash", shell: "bash", zsh: "bash",
    py: "python", js: "javascript", ts: "typescript", yml: "yaml", conf: "ini", platformio: "ini", console: "bash" };

  function esc(s) {
    return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function inlineText(s) {
    var t = esc(s);
    t = t.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    t = t.replace(/__([^_\n]+)__/g, "<strong>$1</strong>");
    t = t.replace(/(^|[\s(])\*([^*\s][^*\n]*)\*/g, "$1<em>$2</em>");
    t = t.replace(/\[([^\]\n]{1,200})\]\((https?:\/\/[^\s)"']{1,500})\)/g,
      '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    t = t.replace(/\[(\d{1,2})\]/g, '<a class="cite" data-cite="$1" href="#">$1</a>');
    return t;
  }

  // A command to run gets a Copy button: one that has its line to itself, or a program with something after it.
  // `-S` and `eth0` in a sentence are only names, and stay plain.
  var RE_COMMAND = /^(?:sudo|apt(?:-get)?|snap|dpkg|pip3?|npm|python3?|bash|sh|systemctl|journalctl|docker|kubectl|git|ssh|scp|rsync|curl|wget|nmap|arp-scan|ping|ip|ss|df|du|ls|cat|tail|head|grep|find|cp|mv|rm|mkdir|chmod|chown|mount|umount|tar|nano|echo|ps|kill|pio|arduino-cli|esptool(?:\.py)?|chirpc|usbipd|wsl|winget|powershell|ipconfig|Get-\w+|Set-\w+|[~.]?\/[\w.\/-]+)\s+\S/;

  function codeSpan(code, alone) {
    var html = "<code>" + esc(code) + "</code>";
    if (!code.trim() || !(alone || RE_COMMAND.test(code.trim()))) return html;
    return '<span class="cmd">' + html + '<button type="button" data-copy-code title="Copy this command">Copy</button></span>';
  }

  function inline(s) {
    var parts = String(s).split("`");
    var alone = parts.length === 3 && !parts[0].trim() && !parts[2].trim();
    var out = "";
    for (var i = 0; i < parts.length; i++) {
      if (i % 2 === 1 && i < parts.length - 1) out += codeSpan(parts[i], alone);
      else if (i % 2 === 1) out += esc("`") + inlineText(parts[i]);
      else out += inlineText(parts[i]);
    }
    return out;
  }

  function codeBlock(lang, code, highlight) {
    var name = (lang || "").toLowerCase();
    var hl = LANG_ALIAS[name] || name;
    var body = esc(code);
    if (highlight && window.hljs) {
      try {
        if (hl && window.hljs.getLanguage(hl)) body = window.hljs.highlight(code, { language: hl, ignoreIllegals: true }).value;
      } catch (e) { console.warn("highlight failed", e); body = esc(code); }
    }
    return '<div class="codeblock"><div class="codehead"><span>' + esc(name || "code") +
      '</span><button type="button" data-copy-code>Copy</button></div><pre><code class="hljs">' + body + "</code></pre></div>";
  }

  function splitRow(line) {
    var s = line.trim();
    if (s.charAt(0) === "|") s = s.slice(1);
    if (s.charAt(s.length - 1) === "|") s = s.slice(0, -1);
    return s.split("|");
  }

  function table(rows) {
    var head = splitRow(rows[0]);
    var html = "<table><thead><tr>";
    for (var i = 0; i < head.length && i < 20; i++) html += "<th>" + inline(head[i].trim()) + "</th>";
    html += "</tr></thead><tbody>";
    for (var r = 2; r < rows.length; r++) {
      var cells = splitRow(rows[r]);
      html += "<tr>";
      for (var c = 0; c < cells.length && c < 20; c++) html += "<td>" + inline(cells[c].trim()) + "</td>";
      html += "</tr>";
    }
    return html + "</tbody></table>";
  }

  var RE_FENCE = /^\s*```\s*([\w+#.-]*)\s*$/;
  var RE_HEAD = /^(#{1,4})\s+(.*)$/;
  var RE_HR = /^\s*([-*_])(\s*\1){2,}\s*$/;
  var RE_QUOTE = /^\s*>\s?(.*)$/;
  var RE_UL = /^\s*[-*+]\s+(.*)$/;
  var RE_OL = /^\s*\d{1,4}[.)]\s+(.*)$/;
  var RE_SUB = /^\s{2,}[-*+]\s+(.*)$/;  // a bullet under a numbered item
  var RE_NOTE = /^_([^\n]+)_$/;  // a whole line in italics, such as the source under a card
  var RE_TSEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

  var RE_CODE = /^(?:def \w+\(|import [\w.]+(?: as \w+)?$|from [\w.]+ import |class \w+[(:]|#!\/|#include\s*[<"]|@echo off)/;
  var RE_GOES_ON = /^(?:\s|$|[#@)}\]]|(?:def|class|import|from|if|elif|else|for|while|try|except|finally|with|return|print|async|echo|do|done|then|fi|set|exit)\b|[\w.[\]"']+\s*[-+*/]?=|[\w.]+\()/;

  function bareCode(lines) {
    // A small model sometimes sends code without marking it. How many lines from the top are code, or 0.
    if (!RE_CODE.test(lines[0]) || lines.some(function (l) { return RE_FENCE.test(l); })) return 0;
    var n = 1;
    while (n < lines.length && RE_GOES_ON.test(lines[n])) n++;
    while (n > 1 && !lines[n - 1].trim()) n--;
    return n >= 3 ? n : 0;
  }

  function render(text, opts) {
    var highlight = !!(opts && opts.highlight);
    var lines = String(text || "").replace(/\r\n?/g, "\n").split("\n");
    if (lines.length > MAX_LINES) lines = lines.slice(0, MAX_LINES);
    var out = [], para = [], i = 0, m;
    function flush() { if (para.length) { out.push("<p>" + para.join("<br>") + "</p>"); para = []; } }
    var bare = bareCode(lines);
    if (bare) {
      out.push(codeBlock(/^(?:def|import|from|class) /.test(lines[0]) ? "python" : "", lines.slice(0, bare).join("\n"), highlight));
      i = bare;
    }
    while (i < lines.length) {
      var line = lines[i];
      if ((m = RE_FENCE.exec(line))) {
        flush();
        var lang = m[1], code = [];
        i++;
        while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) { code.push(lines[i]); i++; }
        out.push(codeBlock(lang, code.join("\n"), highlight));
        i++;
        continue;
      }
      if (line.indexOf("|") !== -1 && i + 1 < lines.length && RE_TSEP.test(lines[i + 1])) {
        flush();
        var rows = [];
        while (i < lines.length && lines[i].indexOf("|") !== -1) { rows.push(lines[i]); i++; }
        out.push(table(rows));
        continue;
      }
      if ((m = RE_HEAD.exec(line))) { flush(); out.push("<h" + m[1].length + (m[2].charAt(0) === "\u26a0" ? " class=\"warn\">" : ">") + inline(m[2]) + "</h" + m[1].length + ">"); i++; continue; }
      if (RE_HR.test(line)) { flush(); out.push("<hr>"); i++; continue; }
      if (RE_QUOTE.test(line)) {
        flush();
        var q = [];
        while (i < lines.length && (m = RE_QUOTE.exec(lines[i]))) { q.push(inline(m[1])); i++; }
        out.push("<blockquote>" + q.join("<br>") + "</blockquote>");
        continue;
      }
      if (RE_UL.test(line) || RE_OL.test(line)) {
        flush();
        var ordered = !RE_UL.test(line), re = ordered ? RE_OL : RE_UL, items = [];
        var first = ordered ? parseInt(line, 10) : 1;  // a command between two steps must not start the count again
        while (i < lines.length && (m = re.exec(lines[i]))) {
          var item = inline(m[1]), subs = [];
          i++;
          while (ordered && i < lines.length && (m = RE_SUB.exec(lines[i]))) { subs.push("<li>" + inline(m[1]) + "</li>"); i++; }
          items.push("<li>" + item + (subs.length ? "<ul>" + subs.join("") + "</ul>" : "") + "</li>");
        }
        var tag = ordered ? "ol" : "ul";
        out.push("<" + tag + (first > 1 ? ' start="' + first + '"' : "") + ">" + items.join("") + "</" + tag + ">");
        continue;
      }
      if (!line.trim()) { flush(); i++; continue; }
      m = RE_NOTE.exec(line);
      para.push(m ? "<em>" + inline(m[1]) + "</em>" : inline(line));
      i++;
    }
    flush();
    return out.join("\n");
  }

  window.EmberMD = { render: render, escape: esc };
})();
