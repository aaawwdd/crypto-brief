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

  /* ---------- 今日の市場: 時価総額・ドミナンス・取引高も2分ごとに ---------- */
  var gEls = document.querySelectorAll("[data-g]");
  if (gEls.length && window.fetch) {
    var yen = function (v) {
      if (v >= 1e12) { var n = v / 1e12; return (n >= 100 ? Math.round(n).toLocaleString("ja-JP") : n.toFixed(1)) + "兆円"; }
      return Math.round(v / 1e8).toLocaleString("ja-JP") + "億円";
    };
    var g = function (k) { return document.querySelector('[data-g="' + k + '"]'); };
    var updateGlobal = function () {
      fetch("https://api.coingecko.com/api/v3/global")
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) {
          d = d && d.data; if (!d || !d.total_market_cap) return;
          if (g("cap") && d.total_market_cap.jpy) g("cap").textContent = yen(d.total_market_cap.jpy);
          if (g("vol") && d.total_volume.jpy) g("vol").textContent = yen(d.total_volume.jpy);
          var dom = d.market_cap_percentage && d.market_cap_percentage.btc;
          if (dom && g("dom")) g("dom").textContent = dom.toFixed(1) + "%";
          if (dom && g("dom-bar")) g("dom-bar").style.width = Math.min(dom, 100).toFixed(1) + "%";
          var ch = d.market_cap_change_percentage_24h_usd;
          if (ch != null && g("cap-ch")) setChange(g("cap-ch"), ch);
          var n = new Date();
          if (g("time")) g("time").textContent = n.getHours() + ":" + ("0" + n.getMinutes()).slice(-2) + " 時点";
        }).catch(function () {});
    };
    setTimeout(updateGlobal, 1500); setInterval(updateGlobal, 120000);
  }

  /* ---------- ダークモードの切りかえ(選んだモードはこのブラウザに保存) ---------- */
  var root = document.documentElement, tb = document.querySelector(".theme-btn");
  var mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  var isDark = function () { var t = root.getAttribute("data-theme"); return t ? t === "dark" : !!(mq && mq.matches); };
  var syncBtn = function () {
    if (!tb) return;
    var d = isDark();
    tb.setAttribute("aria-pressed", d ? "true" : "false");
    tb.setAttribute("aria-label", d ? "ライトモードに切り替え" : "ダークモードに切り替え");
    var t = tb.querySelector(".tb-text"); if (t) t.textContent = d ? "ライト" : "ダーク";
  };
  if (tb) {
    tb.addEventListener("click", function () {
      var next = isDark() ? "light" : "dark";
      root.setAttribute("data-theme", next);
      try { localStorage.setItem("cb-theme", next); } catch (e) {}
      syncBtn();
    });
    if (mq && mq.addEventListener) mq.addEventListener("change", syncBtn);
    syncBtn();
  }

  /* ---------- メニュー: 1つ開いたら他を閉じる・外を押したら閉じる ---------- */
  var dds = document.querySelectorAll(".dd");
  dds.forEach(function (d) {
    d.addEventListener("toggle", function () {
      if (d.open) dds.forEach(function (o) { if (o !== d) o.open = false; });
    });
  });
  document.addEventListener("click", function (ev) {
    dds.forEach(function (d) { if (d.open && !d.contains(ev.target)) d.open = false; });
  });
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") dds.forEach(function (d) { if (d.open) { d.open = false; d.querySelector("summary").focus(); } });
  });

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

  /* ---------- 半減期カウントダウン(予想日までの残り時間) ---------- */
  function countdowns() {
    document.querySelectorAll("[data-countdown]").forEach(function (el) {
      var ms = new Date(el.getAttribute("data-countdown")).getTime() - Date.now();
      if (!(ms > 0)) return;
      var m = Math.floor(ms / 60000), d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60);
      el.textContent = "あと約" + d + "日" + h + "時間";
    });
  }
  countdowns(); setInterval(countdowns, 60000);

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
