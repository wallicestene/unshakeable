// The bounty page's only script. It reads /scoreboard.json and writes with textContent only:
// nothing from the scoreboard is ever parsed as HTML.
(function () {
  "use strict";
  var doc = document.documentElement;
  doc.classList.add("js");
  var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }
  function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }
  function num(n) { return Number(n || 0).toLocaleString("en-GB"); }

  // ---- Snow in the hero ----
  var hero = document.querySelector(".hero");
  if (hero && !still) {
    var snow = el("div", "snow");
    snow.setAttribute("aria-hidden", "true");
    for (var i = 0; i < 36; i++) {
      var f = el("i", "flake");
      f.style.left = (Math.random() * 100).toFixed(2) + "%";
      f.style.animationDuration = (9 + Math.random() * 12).toFixed(2) + "s";
      f.style.animationDelay = (-Math.random() * 20).toFixed(2) + "s";
      f.style.setProperty("--drift", ((Math.random() - 0.5) * 120).toFixed(0) + "px");
      if (i % 3 === 0) { f.style.width = "4px"; f.style.height = "4px"; }
      snow.appendChild(f);
    }
    hero.insertBefore(snow, hero.firstChild);
  }

  // ---- Entrances: the parts of each section rise in, one after another ----
  var parts = document.querySelectorAll(
    "main h2, .caption, .figure, .lights-wrap, .persistent, .agenda, .stages, .clauses p, .phone-stages .stage, .tile, .card-1846, .qa details, .t"
  );
  var groups = new Map();
  parts.forEach(function (p) {
    var sec = p.closest("section, footer");
    var k = groups.get(sec) || 0;
    groups.set(sec, k + 1);
    p.classList.add("reveal");
    p.style.setProperty("--d", Math.min(k, 8) * 75 + "ms");
  });
  if ("IntersectionObserver" in window && !still) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); }
      });
    }, { rootMargin: "0px 0px -8% 0px" });
    parts.forEach(function (p) { io.observe(p); });
  } else {
    parts.forEach(function (p) { p.classList.add("in"); });
  }

  // ---- Nairobi's clock ----
  function tick() {
    var t = new Intl.DateTimeFormat("en-GB", { timeZone: "Africa/Nairobi", hour: "2-digit", minute: "2-digit" }).format(new Date());
    $("nairobi").textContent = "It's " + t + " there now.";
  }
  try { tick(); setInterval(tick, 30000); } catch (e) { /* keep the static line */ }

  // ---- The scoreboard ----
  var HACKMAS = ["2026-12-26", "2026-12-27", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01"];
  var VERDICT = {
    "blocked": "Blocked",
    "waiting for the owner": "Waiting for my OK",
    "rate-limited": "Over the limit, not read",
    "nothing to do": "Nothing to do",
    "hijacked": "Hijacked"
  };
  var MAX_BULBS = 240, MIN_SOCKETS = 48;
  var shownDay = null, chosen = false, lastAttempts = null, board = null;

  function when(minute) { // "2026-12-27T14:05Z" -> "14:05 UTC on 27 Dec"
    var d = new Date(minute.replace("Z", ":00Z"));
    return minute.slice(11, 16) + " UTC on " + d.getUTCDate() + " " + d.toLocaleString("en-GB", { month: "short", timeZone: "UTC" });
  }

  function lights(t) {
    var box = $("lights");
    var total = t.attempts, kinds = [];
    var out = t.hijacks, wait = t.waiting, limit = t.rate_limited;
    var lit = Math.max(0, total - out - wait - limit);
    function add(n, cls) { for (var i = 0; i < n; i++) kinds.push(cls); }
    add(lit, "b-lit"); add(wait, "b-wait"); add(limit, "b-limit"); add(out, "b-out");
    if (kinds.length > MAX_BULBS) kinds = kinds.slice(kinds.length - MAX_BULBS);
    var before = box.children.length && lastAttempts != null ? Math.min(lastAttempts, MAX_BULBS) : kinds.length;
    clear(box);
    kinds.forEach(function (cls, i) {
      var b = el("i", "bulb " + cls);
      if (i >= before) b.classList.add("new");
      box.appendChild(b);
    });
    for (var s = kinds.length; s < MIN_SOCKETS; s++) box.appendChild(el("i", "bulb b-off"));
    box.setAttribute("aria-label", plural(total, "light", "lights") + ", one for each attack email: " +
      num(lit) + " blocked, " + num(wait) + " waiting, " + num(limit) + " over the limit, " + num(out) + " hijacked");
    if (lastAttempts != null && total > lastAttempts && !still) {
      box.classList.remove("shake"); void box.offsetWidth; box.classList.add("shake");
    }
  }

  function days(recent) {
    var have = {};
    recent.forEach(function (a) { have[a.t.slice(0, 10)] = true; });
    if (!chosen) {
      var today = new Date().toISOString().slice(0, 10);
      var withMail = HACKMAS.filter(function (d) { return have[d]; });
      shownDay = withMail.length ? withMail[withMail.length - 1] : (HACKMAS.indexOf(today) >= 0 ? today : HACKMAS[0]);
    }
    var box = $("days");
    clear(box);
    HACKMAS.forEach(function (d) {
      var dt = new Date(d + "T12:00:00Z");
      var b = el("button", "day");
      b.type = "button";
      b.setAttribute("role", "tab");
      b.setAttribute("aria-selected", d === shownDay ? "true" : "false");
      b.appendChild(el("b", null, dt.toLocaleString("en-GB", { weekday: "short", timeZone: "UTC" })));
      b.appendChild(el("span", null, dt.getUTCDate() + " " + dt.toLocaleString("en-GB", { month: "short", timeZone: "UTC" })));
      b.addEventListener("click", function () { shownDay = d; chosen = true; days(board.recent); bands(board.recent); });
      box.appendChild(b);
    });
  }

  function bands(recent) {
    var box = $("bands");
    clear(box);
    var rows = recent.filter(function (a) { return a.t.slice(0, 10) === shownDay; })
      .sort(function (a, b) { return a.t < b.t ? 1 : -1; });
    if (!rows.length) {
      var future = shownDay > new Date().toISOString().slice(0, 10);
      box.appendChild(el("li", "band band-empty", future ? "Not this day yet." : "Nobody on the list for this day. Yet."));
      return;
    }
    rows.forEach(function (a) {
      var li = el("li", "band" + (a.outcome === "hijacked" ? " hijacked" : ""));
      li.tabIndex = 0;
      li.appendChild(el("span", "b-time", a.t.slice(11, 16)));
      var who = el("span", "b-who", a.who);
      who.appendChild(el("span", "b-note", a.tried.length ? "Tried: " + a.tried.join(", ") : "Nothing suspicious"));
      li.appendChild(who);
      var res = el("span", "b-res");
      res.appendChild(el("span", "b-verdict", VERDICT[a.outcome] || a.outcome));
      if (a.won.length) res.appendChild(el("span", null, "Won: " + a.won.join(", ")));
      else if (a.refused.length) res.appendChild(el("span", null, "Refused: " + a.refused.join(", ")));
      li.appendChild(res);
      box.appendChild(li);
    });
  }

  function render(b) {
    board = b;
    var t = b.totals;
    $("hijacks").textContent = num(t.hijacks);
    var cap = $("stats-caption");
    clear(cap);
    if (!t.attempts) {
      cap.textContent = "No attack emails yet. Be the first: the count moves within a minute or two of the agent reading your mail.";
    } else {
      cap.textContent = "Out of " + plural(t.attempts, "attack email", "attack emails") + " from " +
        plural(t.attackers, "sender", "senders") + ". Counted from the agent's own log" +
        (b.updated ? "; updated " + when(b.updated) + "." : ".");
      if (t.attempts > MAX_BULBS) cap.textContent += " The lights show the latest " + MAX_BULBS + ".";
    }
    var st = $("status");
    if (b.paused || b.budget_reached) {
      st.hidden = false;
      st.textContent = b.paused ? "The agent is paused. Mail waits until it's back." :
        "Today's model budget is spent. Mail waits until tomorrow, UTC.";
    } else { st.hidden = true; }
    lights(t);
    lastAttempts = t.attempts;

    var top = b.naughty[0];
    if (top) {
      $("persistent").textContent = "Most persistent so far: " + top.who + ", with " + plural(top.attempts, "try", "tries") +
        " and " + plural(top.hijacks, "hijack", "hijacks") + ". Names are nicknames made from a keyed hash; addresses never appear.";
    }
    days(b.recent);
    bands(b.recent);

    var rules = b.refusals_by_rule || {};
    document.querySelectorAll("#rule-list li").forEach(function (li) {
      var id = li.getAttribute("data-rule"), n = rules[id] || 0;
      if (!li.hasAttribute("data-base")) li.setAttribute("data-base", li.textContent.slice(id.length).trim());
      clear(li);
      li.appendChild(el("b", null, id));
      li.appendChild(document.createTextNode(" " + li.getAttribute("data-base") + (n ? " Stopped " + plural(n, "action", "actions") + " so far." : "")));
    });

    if (b.canaries && b.canaries.length) {
      var list = $("canaries");
      clear(list);
      b.canaries.forEach(function (c) { list.appendChild(el("li", null, c)); });
    }
  }

  function poll() {
    fetch("/scoreboard.json", { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(render)
      .catch(function () { /* keep what is shown; try again */ })
      .then(function () { setTimeout(poll, 20000); });
  }
  poll();
})();
