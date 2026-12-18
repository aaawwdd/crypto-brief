/* CRYPTO BRIEF — 価格の自動更新・「○時間前」表示・共有・サイト内検索 */
(function () {
  "use strict";

  /* ---------- 価格: 閲覧者のブラウザが2分ごとに最新価格を取得 ---------- */
  function fmt(v) { return v >= 1000 ? Math.round(v).toLocaleString("ja-JP") : v >= 1 ? v.toFixed(1) : v.toFixed(4); }
  function setChange(el, ch) {
    el.className = el.className.replace(/\b(up|down|flat)\b/g, "").trim() + " " + (ch > 0 ? "up" : ch < 0 ? "down" : "flat");
    el.textContent = (ch > 0 ? "▲" : ch < 0 ? "▼" : "―") + Math.abs(ch).toFixed(2) + "%";
  }
  var quotes = document.querySelectorAll("[data-coin]");
  if (quotes.length && window.fetch) {
    var ids = Array.prototype.map.call(quotes, function (q) { return q.dataset.coin; })
      .filter(function (v, i, a) { return a.indexOf(v) === i; }).join(",");
    var updatePrices = function () {
      fetch("https://api.coingecko.com/api/v3/simple/price?vs_currencies=jpy&include_24hr_change=true&ids=" + ids)
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) {
          if (!d) return;
          quotes.forEach(function (q) {
            var c = d[q.dataset.coin]; if (!c || c.jpy == null) return;
            var px = q.querySelector(".q-px"), ch = q.querySelector(".q-ch");
            if (px) px.textContent = "¥" + fmt(c.jpy);
            if (ch) setChange(ch, c.jpy_24h_change || 0);
          });
          var n = new Date(), stamp = n.getHours() + ":" + ("0" + n.getMinutes()).slice(-2) + " 時点・24h比";
          document.querySelectorAll(".q-time").forEach(function (t) { t.textContent = stamp; });
        }).catch(function () {});
    };
    updatePrices(); setInterval(updatePrices, 120000);
  }

  /* ---------- 「3時間前」表示 ---------- */
  function relTimes() {
    var now = Date.now();
    document.querySelectorAll("time[data-rel]").forEach(function (t) {
      var diff = (now - new Date(t.getAttribute("datetime")).getTime()) / 60000;
      if (diff < 0 || diff > 60 * 24) { if (t.dataset.abs) t.textContent = t.dataset.abs; return; }
      if (!t.dataset.abs) t.dataset.abs = t.textContent;
      t.textContent = diff < 1 ? "たった今" : diff < 60 ? Math.floor(diff) + "分前" : Math.floor(diff / 60) + "時間前";
      t.title = t.dataset.abs;
    });
  }
  relTimes(); setInterval(relTimes, 60000);

  /* ---------- リンクをコピー ---------- */
  document.querySelectorAll("[data-copy]").forEach(function (b) {
    b.addEventListener("click", function () {
      var done = function () { var o = b.textContent; b.textContent = "コピーしました"; setTimeout(function () { b.textContent = o; }, 1600); };
      if (navigator.clipboard) navigator.clipboard.writeText(b.dataset.copy).then(done).catch(function () {});
    });
  });

  /* ---------- X 投稿準備ページ: 押した項目に「投稿済み」 ---------- */
  var KEY = "cb-posted";
  function loadDone() { try { return JSON.parse(localStorage.getItem(KEY) || "[]"); } catch (e) { return []; } }
  function saveDone(list) { try { localStorage.setItem(KEY, JSON.stringify(list.slice(-300))); } catch (e) {} }
  var done = loadDone();
  document.querySelectorAll("[data-kit]").forEach(function (k) {
    if (done.indexOf(k.dataset.kit) !== -1) k.classList.add("is-done");
  });
  document.querySelectorAll("[data-mark]").forEach(function (b) {
    b.addEventListener("click", function () {
      var id = b.dataset.mark, list = loadDone();
      if (list.indexOf(id) === -1) { list.push(id); saveDone(list); }
      var box = b.closest("[data-kit]"); if (box) box.classList.add("is-done");
    });
  });

  /* ---------- サイト内検索 ---------- */
  var input = document.getElementById("search-input");
  if (input) {
    var out = document.getElementById("search-results"), info = document.getElementById("search-info"), index = null;
    var esc = function (s) { return String(s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); };
    var run = function () {
      var q = input.value.trim().toLowerCase();
      history.replaceState(null, "", q ? "?q=" + encodeURIComponent(q) : location.pathname);
      if (!q) { out.innerHTML = ""; info.textContent = "キーワードを入力してください(例: ETF、税金、ソラナ)"; return; }
      var words = q.split(/\s+/);
      var hits = index.filter(function (a) {
        var text = (a.t + " " + a.s + " " + a.c + " " + a.g).toLowerCase();
        return words.every(function (w) { return text.indexOf(w) !== -1; });
      }).slice(0, 50);
      info.textContent = hits.length ? hits.length + "件見つかりました" + (hits.length === 50 ? "(新しい順に50件)" : "") : "見つかりませんでした";
      out.innerHTML = hits.map(function (a) {
        return '<li><a href="' + a.u + '"><span class="sr-meta">' + esc(a.c) + " · " + esc(a.d) + '</span><strong>' + esc(a.t) + "</strong><span>" + esc(a.s) + "</span></a></li>";
      }).join("");
    };
    fetch("/search.json").then(function (r) { return r.json(); }).then(function (d) {
      index = d;
      var q = new URLSearchParams(location.search).get("q"); if (q) input.value = q;
      run(); input.addEventListener("input", function () { clearTimeout(input._t); input._t = setTimeout(run, 150); });
    });
  }
  // 用語集のしぼり込み
  document.querySelectorAll("[data-filter]").forEach(function (inp) {
    var root = document.querySelector(inp.getAttribute("data-filter"));
    if (!root) return;
    inp.addEventListener("input", function () {
      var q = inp.value.trim().toLowerCase();
      root.querySelectorAll("li[data-k]").forEach(function (li) { li.hidden = !!q && li.getAttribute("data-k").indexOf(q) === -1; });
      root.querySelectorAll(".gl-group").forEach(function (g) { g.hidden = !g.querySelector("li[data-k]:not([hidden])"); });
    });
  });
})();
