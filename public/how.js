(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function pct(a, b) { return b ? Math.round(1000 * a / b) / 10 + "%" : "n/a"; }
  function stat(n, l) { var d = el("div", "stat"); d.appendChild(el("div", "n", n)); d.appendChild(el("div", "l", l)); return d; }
  fetch("/api/stats").then(function (r) { return r.json(); }).then(function (j) {
    var s = $("stats"); s.textContent = "";
    s.appendChild(stat(pct(j.retrieval.hit_at_5 * 1000, 1000), "of " + j.retrieval.questions + " paraphrased questions find the RBI text a correct answer needs (top 5)"));
    s.appendChild(stat(pct(j.heldout.answered, j.heldout.answer_total), "held-out real questions answered (" + j.heldout.answered + "/" + j.heldout.answer_total + ")"));
    s.appendChild(stat(pct(j.heldout.refused, j.heldout.refuse_total), "held-out trick questions refused (" + j.heldout.refused + "/" + j.heldout.refuse_total + ")"));
    s.appendChild(stat(j.question_bank.answered + "/" + j.question_bank.total, "suggested questions answered, both entity types"));
    var notes = $("evalnotes");
    notes.appendChild(el("p", null, "Held-out set: " + j.heldout.note + " Tuning set: " + j.refusal_tuning_set.refused + "/" + j.refusal_tuning_set.total + " refused (" + j.refusal_tuning_set.note + ") Generated " + j.generated + "."));
    if (j.heldout.wrongly_answered.length) {
      var d = el("details"); d.appendChild(el("summary", null, "Held-out misses (" + (j.heldout.wrongly_answered.length + j.heldout.wrongly_refused.length) + ")"));
      var ul = el("ul");
      j.heldout.wrongly_answered.forEach(function (q) { ul.appendChild(el("li", null, "Answered but should refuse: " + q)); });
      j.heldout.wrongly_refused.forEach(function (q) { ul.appendChild(el("li", null, "Refused but should answer: " + q)); });
      d.appendChild(ul); notes.appendChild(d);
    }
    var b = j.before_after, t = el("table", "t");
    var h = el("tr"); ["Measured on the same data", "Before (Nov 2026)", "After (Dec 2026)"].forEach(function (x) { h.appendChild(el("th", null, x)); }); t.appendChild(h);
    [["Held-out trick questions refused", b.heldout_refused, 40], ["Held-out real questions answered", b.heldout_answered, 40], ["Tuning-set trick questions refused", b.tuning_refused, 31]].forEach(function (r) {
      var tr = el("tr"); tr.appendChild(el("td", null, r[0])); tr.appendChild(el("td", null, r[1][0] + "/" + r[2])); tr.appendChild(el("td", null, r[1][1] + "/" + r[2])); t.appendChild(tr);
    });
    $("ba").appendChild(el("p", "meta", "What the answerability check changed: " + b.note));
    $("ba").appendChild(t);
    var docs = $("docs"); docs.textContent = "";
    var dt = el("table", "t"); var hh = el("tr"); ["Document", "Status", "Version", "Paragraph chunks"].forEach(function (x) { hh.appendChild(el("th", null, x)); }); dt.appendChild(hh);
    j.documents.forEach(function (d) {
      var tr = el("tr"); var td = el("td");
      if (/^https:\/\/(www\.)?rbi\.org\.in\//i.test(d.source_url || "")) { var a = el("a", null, d.title); a.href = d.source_url; a.rel = "noopener noreferrer"; a.target = "_blank"; td.appendChild(a); } else td.textContent = d.title;
      tr.appendChild(td); tr.appendChild(el("td", null, d.status)); tr.appendChild(el("td", null, d.version || "—")); tr.appendChild(el("td", null, d.chunks != null ? String(d.chunks) : "—")); dt.appendChild(tr);
    });
    docs.appendChild(dt);
    docs.appendChild(el("p", "meta", "AI summary: " + (j.llm_summary_enabled ? "on (labelled, grounded in the passages, capped daily)" : "off. Answers are RBI's own text.")));
  }).catch(function () { $("stats").textContent = "Could not load evaluation numbers."; });
})();
