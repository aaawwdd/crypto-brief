"""
content/ と data/ から、完成したサイトを public/ に作る。
python build.py
"""
import json
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from html import escape
from math import ceil
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(__file__))
from common import (ROOT, PUBLIC_DIR, STATIC_FILES, DATA_DIR, IMAGES_DIR, load_articles,  # noqa: E402
                    load_briefings, load_config, now_jst, read_json)
from glossary import REDIRECTS_PATH, group_of, load_glossary, norm  # noqa: E402
from weekly import load_weeklies, short_range  # noqa: E402
from visuals import (article_visual, briefing_visual, chart_svg, detect_coin, figure_thumb, fng_color,  # noqa: E402
                     fng_gauge, fng_label, has_chart, is_late, is_price_story, mini_spark, posted_label,
                     spark_jpy, spark_thumb)
from guides import load_guides  # noqa: E402

PER_PAGE = 20
cfg = load_config()
SITE = cfg["site_name"]
SITE_JA = cfg.get("site_name_ja", "")
TAGLINE = cfg["site_tagline"]
URL = cfg["site_url"].rstrip("/")
CATS = cfg["categories"]
UPDATE_TIMES = cfg.get("update_times", "")
IMG_BASE = (cfg.get("image_base_url") or "").rstrip("/")
X_ACCOUNT = (cfg.get("x_account") or "").lstrip("@")
AD_FILE = ROOT / "ad.html"
AD = AD_FILE.read_text(encoding="utf-8").strip() if AD_FILE.exists() else ""
AD = "" if AD.startswith("<!--") and AD.endswith("-->") else AD
WEEK = "月火水木金土日"


def asset_ver(name):
    """CSS/JSを変えたら、スマホに古いものが残らないよう URL に目印を付ける。"""
    import hashlib
    f = ROOT / name
    return hashlib.md5(f.read_bytes()).hexdigest()[:8] if f.exists() else "0"


CSS_V, JS_V = asset_ver("style.css"), asset_ver("app.js")
SLOT_JA = {"am": "朝のまとめ", "noon": "昼のまとめ", "pm": "夜のまとめ"}


# ---------------------------------------------------------------- 小道具
def e(s):
    return escape(str(s), quote=True)


def dt(iso):
    return datetime.fromisoformat(iso)


def fmt_time(iso):
    d = dt(iso)
    return f"{d.month}/{d.day}({WEEK[d.weekday()]}) {d:%H:%M}"


def fmt_date_long(d):
    return f"{d.year}年{d.month}月{d.day}日({WEEK[d.weekday()]})"


def fmt_price(v):
    if v >= 1000:
        return f"{v:,.0f}"
    if v >= 1:
        return f"{v:,.1f}"
    return f"{v:.4f}"


def time_tag(iso):
    return f'<time datetime="{e(iso)}" data-rel>{fmt_time(iso)}</time>'


def write(path, html):
    out = PUBLIC_DIR / path.lstrip("/")
    if out.suffix == "":
        out = out / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")


def article_url(a):
    return f"/news/{a['id']}/"


COIN_SLUG = {"ripple": "xrp"}


def coin_url(c):
    cid = c.get("id") or ""
    return f"/coin/{COIN_SLUG.get(cid, cid)}/"


def briefing_url(b):
    return f"/briefing/{b['id']}/"


def slot_label(b):
    return SLOT_JA.get(b["slot"], "まとめ")


def change_span(ch, extra=""):
    k = "up" if ch > 0 else "down" if ch < 0 else "flat"
    arrow = "▲" if ch > 0 else "▼" if ch < 0 else "―"
    return f'<span class="q-ch {k} {extra}">{arrow}{abs(ch):.2f}%</span>'


def ad_block():
    if not AD:
        return ""
    return f'<div class="ad"><span class="ad-label">スポンサーリンク</span>{AD}</div>'


# ---------------------------------------------------------------- 画像
def image_src(key):
    """画像のURL。R2/独自ドメインを使う場合は image_base_url、それ以外は /img/。"""
    if not key:
        return None
    if IMG_BASE:
        return f"{IMG_BASE}/{key}"
    return f"/img/{key}" if (IMAGES_DIR / key).exists() else None


def abs_url(src):
    return src if src.startswith("http") else f"{URL}{src}"


def media(a, eager=False):
    src = image_src(a.get("image"))
    if not src:
        return article_visual(a, SITE)
    load = 'fetchpriority="high"' if eager else 'loading="lazy"'
    return f'<img src="{e(src)}" alt="{e(a["title"])}" width="1200" height="675" {load} decoding="async">'


# ---------------------------------------------------------------- 部品
def ticker(prices):
    if not prices or not prices.get("coins"):
        return ""
    items = "".join(
        f'<a class="tk" href="{coin_url(c)}" data-coin="{e(c["id"])}"><b>{e(c["symbol"])}</b>'
        f'<span class="tk-name">{e(c["name"])}</span>'
        f'<span class="q-px">¥{fmt_price(c["jpy"])}</span>{change_span(c["change_24h"])}</a>'
        for c in prices["coins"])
    group = f'<div class="tk-group">{items * 2}</div>'
    hidden = group.replace('class="tk-group"', 'class="tk-group" aria-hidden="true"').replace('<a class="tk"', '<a tabindex="-1" class="tk"')
    return f"""<div class="ticker">
  <div class="tk-label"><span class="pulse"></span>MARKETS</div>
  <div class="tk-viewport"><div class="tk-track">{group}{hidden}</div></div>
  <div class="tk-time q-time">{fmt_time(prices['updated'])} 時点・24h比</div>
</div>"""


def chip(cat):
    return f'<a class="chip chip-{e(cat)}" href="/category/{e(cat)}/">{e(CATS.get(cat, cat))}</a>'


def badge(a):
    out = '<span class="hot">重要</span>' if a.get("importance") == 3 else ""
    if a.get("official"):
        out += '<span class="official">公式発表</span>'
    return out


def three(lines, cls="three"):
    return f'<ul class="{cls}">' + "".join(f"<li>{e(s)}</li>" for s in lines) + "</ul>"


def thumb(a):
    """一覧の小さな画像: 価格ニュースは実際のチャート、数字が核心なら数字、ほかは文字なしの画像。
    どれも無ければ空(文字だけのカードにする)。"""
    if is_price_story(a):
        return spark_thumb(a["coin"], show_change=not is_late(a))
    if a.get("key_figure"):
        return figure_thumb(a["key_figure"], a["category"])
    t = image_src(a.get("thumb"))
    if t:
        return f'<img src="{e(t)}" alt="" width="240" height="240" loading="lazy" decoding="async">'
    if has_chart(a):
        return spark_thumb(a["coin"], show_change=not is_late(a))
    return ""


def card(a):
    t = thumb(a)
    pic = f'<a class="thumb" href="{article_url(a)}" tabindex="-1" aria-hidden="true">{t}</a>' if t else ""
    more = ' ・ <a class="has-detail" href="' + article_url(a) + '">詳しく読む →</a>' if a.get("detail") else ""
    return f"""<article class="card{'' if t else ' no-thumb'}">
  <div class="card-head">
    <div class="meta">{badge(a)}{chip(a['category'])}{time_tag(a['published'])}</div>
    <h3 class="card-title"><a href="{article_url(a)}">{e(a['title'])}</a></h3>
  </div>
  {pic}
  <div class="card-body">
    {three(a['summary'])}
    <div class="src">出典 {e(a['source_name'])}{more}</div>
  </div>
</article>"""


def card_list(items):
    out = []
    for i, a in enumerate(items):
        out.append(card(a))
        if AD and i % 6 == 5:
            out.append(ad_block())
    return "\n".join(out)


def lead_story(a):
    return f"""<article class="lead">
  <a class="lead-visual" href="{article_url(a)}" tabindex="-1" aria-hidden="true">{article_chart(a) if is_price_story(a) else media(a, eager=True)}</a>
  <div class="lead-body">
    <div class="kicker">TOP STORY</div>
    <div class="meta">{badge(a)}{chip(a['category'])}{time_tag(a['published'])}</div>
    <h2 class="lead-title"><a href="{article_url(a)}">{e(a['title'])}</a></h2>
    {three(a['summary'])}
    <div class="src">出典 {e(a['source_name'])}</div>
  </div>
</article>"""


def briefing_card(b):
    return f"""<section class="brief">
  <a class="brief-visual" href="{briefing_url(b)}" tabindex="-1" aria-hidden="true">{briefing_visual(b, SITE)}</a>
  <div class="brief-body">
    <div class="kicker gold">{slot_label(b)}</div>
    <h2 class="brief-title"><a href="{briefing_url(b)}">{e(b['headline'])}</a></h2>
    {three(b['lines'])}
    <a class="more" href="{briefing_url(b)}">まとめのニュース {len(b['article_ids'])}本を読む →</a>
  </div>
</section>"""


def section_head(ja, en):
    return f'<div class="section-head"><h2>{e(ja)}</h2><span>{e(en)}</span></div>'


def share_bar(title, path):
    url = f"{URL}{path}"
    u, t = quote(url, safe=""), quote(f"{title} | {SITE}", safe="")
    via = f"&via={X_ACCOUNT}" if X_ACCOUNT else ""
    hatena = "https://b.hatena.ne.jp/entry/" + ("s/" + url[8:] if url.startswith("https://") else url[7:])
    return f"""<div class="share">
  <span class="share-label">シェア</span>
  <a class="sh sh-x" href="https://twitter.com/intent/tweet?text={t}&url={u}{via}" target="_blank" rel="noopener">X</a>
  <a class="sh sh-line" href="https://social-plugins.line.me/lineit/share?url={u}" target="_blank" rel="noopener">LINE</a>
  <a class="sh sh-hb" href="{e(hatena)}" target="_blank" rel="noopener">はてブ</a>
  <button class="sh sh-copy" type="button" data-copy="{e(url)}">リンクをコピー</button>
</div>"""


def pagination(base, page, total_pages):
    if total_pages <= 1:
        return ""

    def link(p):
        return base if p == 1 else f"{base}page/{p}/"

    parts = []
    if page > 1:
        parts.append(f'<a href="{link(page - 1)}">← 新しい記事</a>')
    parts.append(f"<span>{page} / {total_pages}</span>")
    if page < total_pages:
        parts.append(f'<a href="{link(page + 1)}">過去の記事 →</a>')
    return f'<nav class="pager">{"".join(parts)}</nav>'


def guide_box(ctx):
    items = "".join(f'<li><a href="/guide/{e(g["slug"])}/">{e(g["title"])}</a></li>' for g in ctx.get("guides", [])[:6])
    if not items:
        return ""
    return f'<div class="box guide-box"><h3>初心者ガイド</h3><ul class="sb-list">{items}</ul><a class="small-link" href="/guide/">ガイド一覧 →</a></div>'


def glossary_box(ctx):
    terms = sorted(ctx.get("glossary", []), key=lambda t: t.get("created", ""), reverse=True)[:8]
    if not terms:
        return ""
    chips = "".join(f'<a href="/glossary/{e(t["slug"])}/">{e(t["word"])}</a>' for t in terms)
    return (f'<div class="box gl-box"><h3>用語集</h3><div class="gl-chips">{chips}</div>'
            f'<a class="small-link" href="/glossary/">用語集をすべて見る →</a></div>')


def sidebar(ctx):
    cats = "".join(f'<li><a href="/category/{k}/">{e(v)}</a></li>' for k, v in CATS.items())
    arch = "".join(f'<li><a href="/archive/{m}/">{m[:4]}年{int(m[5:])}月</a></li>' for m in ctx["months"][:12])
    briefs = "".join(f'<li><a href="{briefing_url(b)}"><span class="sb-kicker">{slot_label(b)} {e(b["date"][5:].replace("-", "/"))}</span>'
                     f'{e(b["headline"])}</a></li>' for b in ctx["briefings"][:5])
    important = "".join(f'<li><a href="{article_url(a)}">{e(a["title"])}</a></li>' for a in ctx["important"][:5])
    return f"""<aside class="side">
  <form class="side-search" action="/search/" role="search"><input name="q" type="search" placeholder="ニュースを検索" aria-label="ニュースを検索"><button type="submit">検索</button></form>
  {f'<div class="box"><h3>重要ニュース</h3><ul class="sb-list">{important}</ul></div>' if important else ''}
  {f'<div class="box"><h3>朝・昼・夜のまとめ</h3><ul class="sb-list">{briefs}</ul><a class="small-link" href="/briefing/">一覧へ →</a> <a class="small-link" href="/weekly/">週間まとめ →</a></div>' if briefs else ''}
  {ad_block()}
  {guide_box(ctx)}
  {glossary_box(ctx)}
  <div class="box policy">
    <h3>編集方針</h3>
    <ul class="checks">
      <li>すべての記事に出典元を明記</li>
      <li>「急落」「暴落」などの表現は実際の変動率で判定</li>
      <li>特定銘柄の売買推奨はしません</li>
    </ul>
    <a class="small-link" href="/about/">詳しく見る →</a>
  </div>
  <div class="box"><h3>カテゴリー</h3><ul class="sb-cats">{cats}</ul></div>
  <div class="box"><h3>アーカイブ</h3><ul class="sb-cats">{arch}</ul></div>
</aside>"""


ICON_SEARCH = ('<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><circle cx="11" cy="11" r="6.5" fill="none" '
               'stroke="currentColor" stroke-width="2"/><path d="M16 16l4.5 4.5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>')
ICON_MOON = ('<svg class="ic-moon" viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z" '
             'fill="currentColor"/></svg>')
ICON_SUN = ('<svg class="ic-sun" viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><circle cx="12" cy="12" r="4.5" fill="currentColor"/>'
            + "".join(f'<path d="M12 2.5v2.5" stroke="currentColor" stroke-width="2" stroke-linecap="round" transform="rotate({d} 12 12)"/>'
                      for d in range(0, 360, 45)) + "</svg>")
# 表示前にテーマを決める(画面がちらつかないよう <head> で実行)
THEME_JS = ('<script>try{var t=localStorage.getItem("cb-theme");if(t==="dark"||t==="light")'
            'document.documentElement.setAttribute("data-theme",t)}catch(e){}</script>')


def section_of(path):
    if path.startswith(("/market/", "/coin/")):
        return "market"
    if path.startswith(("/briefing/", "/weekly/")):
        return "brief"
    for key in ("guide", "glossary", "tools"):
        if path.startswith(f"/{key}/"):
            return key
    if path == "/" or path.startswith(("/page/", "/category/", "/news/", "/archive/")):
        return "news"
    return ""


def site_nav(ctx, path):
    cur = section_of(path)

    def on(key):
        return ' is-on' if cur == key else ''
    cats = "".join(f'<a href="/category/{k}/">{e(v)}</a>' for k, v in CATS.items())
    coins = "".join(f'<a href="{coin_url(c)}">{e(c["name"])}<small>{e(c["symbol"])}</small></a>'
                    for c in (ctx.get("prices") or {}).get("coins", []))
    lp = ctx.get("live_paths") or set()
    live = ((f'<a class="dd-sub" href="/market/fear-greed/">恐怖・強欲指数</a>' if "/market/fear-greed/" in lp else "") +
            (f'<a class="dd-sub" href="/market/halving/">半減期カウントダウン</a>' if "/market/halving/" in lp else ""))
    return f"""<nav class="catnav" aria-label="メニュー"><div class="wrap nav-row">
  <details class="dd"><summary class="nav-i{on('news')}">ニュース</summary>
    <div class="dd-menu"><a class="dd-all" href="/">新着ニュース(すべて)</a>{cats}</div></details>
  <details class="dd"><summary class="nav-i{on('market')}">相場</summary>
    <div class="dd-menu"><a class="dd-all" href="/market/">価格一覧・今日の市場</a>{coins}{live}</div></details>
  <a class="nav-i{on('brief')}" href="/briefing/">まとめ</a>
  <a class="nav-i{on('guide')}" href="/guide/">ガイド</a>
  <a class="nav-i{on('glossary')}" href="/glossary/">用語集</a>
  <a class="nav-i{on('tools')}" href="/tools/crypto-tax/">税金計算</a>
</div></nav>"""


def page(title, body, ctx, *, desc=None, path="/", head_extra="", noindex=False, og_image=None, og_type="website"):
    full_title = f"{title} | {SITE}" if title != SITE else f"{SITE}({SITE_JA})| {TAGLINE}"
    desc = desc or f"{SITE}({SITE_JA})は、海外・国内の暗号資産ニュースを3行で要約。{UPDATE_TIMES}"
    og_image = og_image or f"{URL}/og-default.jpg"
    robots = ('<meta name="robots" content="noindex">' if noindex
              else '<meta name="robots" content="max-image-preview:large">')
    extra = ""
    if cfg.get("google_site_verification"):
        extra += f'<meta name="google-site-verification" content="{e(cfg["google_site_verification"])}">\n'
    if X_ACCOUNT:
        extra += f'<meta name="twitter:site" content="@{e(X_ACCOUNT)}">\n'
    analytics = ""
    if cfg.get("cf_web_analytics_token"):
        analytics = ('<script defer src="https://static.cloudflareinsights.com/beacon.min.js" '
                     f'data-cf-beacon=\'{{"token": "{e(cfg["cf_web_analytics_token"])}"}}\'></script>')
    x_link = f'<a href="https://x.com/{e(X_ACCOUNT)}" target="_blank" rel="noopener">X(旧Twitter)でフォロー</a>' if X_ACCOUNT else ""
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
{THEME_JS}
<title>{e(full_title)}</title>
<meta name="description" content="{e(desc)}">
{robots}
<link rel="canonical" href="{URL}{e(path)}">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(desc)}">
<meta property="og:type" content="{og_type}">
<meta property="og:site_name" content="{e(SITE)}">
<meta property="og:url" content="{URL}{e(path)}">
<meta property="og:image" content="{e(og_image)}">
<meta property="og:locale" content="ja_JP">
<meta name="twitter:card" content="summary_large_image">
{extra}<meta name="theme-color" content="#0b1730">
<link rel="icon" href="/icon-192.png" sizes="192x192" type="image/png">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="alternate" type="application/rss+xml" title="{e(SITE)}" href="/feed.xml">
<link rel="stylesheet" href="/style.css?v={CSS_V}">
<script src="/app.js?v={JS_V}" defer></script>
{head_extra}
</head>
<body>
<a class="skip" href="#main">本文へスキップ</a>
<div class="utility"><div class="wrap"><span>{fmt_date_long(now_jst())}</span><span class="u-right"><span class="u-times">{e(UPDATE_TIMES)}</span>
<a class="u-btn" href="/search/" aria-label="ニュースを検索">{ICON_SEARCH}<span>検索</span></a>
<button class="u-btn theme-btn" type="button" aria-label="ダークモードに切り替え">{ICON_MOON}{ICON_SUN}<span class="tb-text">表示</span></button></span></div></div>
<header class="masthead">
  <div class="wrap brand-row">
    <a class="brand" href="/" aria-label="{e(SITE)} トップへ">
      <span class="brand-en">{e(SITE)}</span>
      <span class="brand-ja">{e(SITE_JA)}<i></i>{e(TAGLINE)}</span>
    </a>
  </div>
  {site_nav(ctx, path)}
</header>
{ticker(ctx['prices'])}
<div class="wrap layout"><main id="main">{body}</main>{sidebar(ctx)}</div>
<footer class="foot">
  <div class="wrap foot-grid">
    <div>
      <div class="foot-brand">{e(SITE)}</div>
      <p>{e(SITE_JA)} — {e(TAGLINE)}<br>{e(UPDATE_TIMES)}</p>
    </div>
    <div class="foot-links">
      <a href="/about/">このサイトについて・運営者情報</a>
      <a href="/guide/">初心者ガイド</a>
      <a href="/glossary/">暗号資産用語集</a>
      <a href="/tools/crypto-tax/">仮想通貨の税金シミュレーター</a>
      <a href="/weekly/">週間まとめ</a>
      <a href="/contact/">お問い合わせ</a>
      <a href="/privacy/">プライバシーポリシー</a>
      <a href="/market/">暗号資産の価格一覧</a>
      <a href="/about/#policy">編集方針・AIの使い方</a>
      <a href="/briefing/">朝・昼・夜のまとめ</a>
      <a href="/feed.xml">RSS</a>
      {x_link}
    </div>
  </div>
  <div class="wrap">
    <p class="disclaimer">当サイトの記事は、海外・国内の報道をもとにAIで要約し、編集方針に沿って掲載しています。投資の勧誘や助言を目的としたものではありません。暗号資産は価格変動が大きく、元本を失う可能性があります。投資判断はご自身の責任で行ってください。正確な内容は各出典元の記事をご確認ください。記事画像はAIによるイメージです。価格データ: CoinGecko / 恐怖・強欲指数: Alternative.me</p>
    <p class="copy">© {now_jst().year} {e(SITE)}</p>
  </div>
</footer>
{analytics}
</body>
</html>"""


# ---------------------------------------------------------------- ページ群
def pick_lead(articles):
    """最新の更新回の中で、いちばん重要な記事をトップに。"""
    if not articles:
        return None
    latest = [a for a in articles if a.get("batch") == articles[0].get("batch")] or articles[:1]
    return max(latest, key=lambda a: (a.get("importance", 1), a["published"]))


def build_home(articles, ctx):
    lead = pick_lead(articles)
    rest = [a for a in articles if a is not lead]
    total = max(1, ceil(len(rest) / PER_PAGE))
    for p in range(1, total + 1):
        chunk = rest[(p - 1) * PER_PAGE: p * PER_PAGE]
        if p == 1:
            top = ""
            if lead:
                top = ('<section class="lead-grid">' + lead_story(lead) +
                       (briefing_card(ctx["briefings"][0]) if ctx["briefings"] else "") + "</section>")
            body = (f"<h1 class='sr-only'>{e(SITE)} - {e(TAGLINE)}</h1>" + top + market_panel(ctx) +
                    section_head("新着ニュース", "LATEST") +
                    (card_list(chunk) or "<p class='empty'>まだ記事がありません。最初の自動更新をお待ちください。</p>"))
        else:
            body = section_head(f"新着ニュース({p}ページ目)", "LATEST") + card_list(chunk)
        body += pagination("/", p, total)
        path = "/" if p == 1 else f"/page/{p}/"
        og = image_src(lead.get("image")) if (p == 1 and lead) else None
        site_ld = ""
        if p == 1:   # Google検索に出るサイト名(ここが無いと workers.cloudflare.com などと表示される)
            site_ld = ('<script type="application/ld+json">' + json.dumps({
                "@context": "https://schema.org", "@type": "WebSite", "name": SITE,
                "alternateName": [n for n in (SITE_JA, URL.split("//", 1)[-1].lower()) if n],
                "url": f"{URL}/"}, ensure_ascii=False) + "</script>")
        write(path, page(SITE if p == 1 else f"新着ニュース({p}ページ目)", body, ctx, path=path,
                         og_image=abs_url(og) if og else None, head_extra=site_ld))


def build_list_pages(items, base, title, en, desc, ctx):
    total = max(1, ceil(len(items) / PER_PAGE))
    for p in range(1, total + 1):
        chunk = items[(p - 1) * PER_PAGE: p * PER_PAGE]
        body = (f"<div class='page-head'><span>{e(en)}</span><h1>{e(title)}</h1></div>" +
                (card_list(chunk) or "<p class='empty'>まだ記事がありません。</p>") +
                pagination(base, p, total))
        path = base if p == 1 else f"{base}page/{p}/"
        t = title if p == 1 else f"{title}({p}ページ目)"
        write(path, page(t, body, ctx, desc=desc, path=path))


_LINK_RE = re.compile(r"<a\b[^>]*>.*?</a>", re.S)


def term_pairs(glossary):
    """(本文に出てくる言葉, slug) 長い言葉から順に。"""
    pairs = []
    for t in glossary:
        for w in [t["word"]] + list(t.get("aliases") or []):
            if len(w) >= 2:
                pairs.append((w, t["slug"]))
    return sorted(pairs, key=lambda p: -len(p[0]))


def _find_outside_links(h, word):
    """リンクの外にある最初の出現位置。英字の言葉は単語の途中では一致させない。"""
    pos = 0
    for m in list(_LINK_RE.finditer(h)) + [None]:
        end = m.start() if m else len(h)
        seg = h[pos:end]
        i = seg.find(word)
        while i >= 0:
            before = seg[i - 1] if i > 0 else " "
            after = seg[i + len(word)] if i + len(word) < len(seg) else " "
            if not (word[0].isascii() and before.isascii() and before.isalnum()) and \
               not (word[-1].isascii() and after.isascii() and after.isalnum()):
                return pos + i
            i = seg.find(word, i + 1)
        if m:
            pos = m.end()
    return -1


def link_terms(paras, pairs, limit=3, skip=()):
    """本文の中の用語を、最初の1回だけ用語集へリンクする(1記事に最大 limit 個)。"""
    out = [e(p) for p in paras]
    used, count = set(skip), 0
    for w, slug in pairs:
        if count >= limit:
            break
        if slug in used:
            continue
        ew = e(w)
        for i, h in enumerate(out):
            pos = _find_outside_links(h, ew)
            if pos >= 0:
                out[i] = h[:pos] + f'<a class="gl-link" href="/glossary/{slug}/">{ew}</a>' + h[pos + len(ew):]
                used.add(slug)
                count += 1
                break
    return out


READ_CHARS_PER_MIN = 500  # 日本語を読む速さの目安(1分あたりの文字数)


def read_minutes(a):
    """記事本文(3行・なぜ重要・詳しく・背景・用語メモ)の文字数から、読むのにかかる時間(分)を出す。"""
    detail = a.get("detail") or []
    if isinstance(detail, str):
        detail = [detail]
    n = (sum(len(x) for x in a.get("summary", [])) + sum(len(x) for x in detail) + len(a.get("why") or "")
         + len(a.get("background") or "") + len((a.get("term") or {}).get("meaning", "")))
    return max(1, ceil(n / READ_CHARS_PER_MIN))


def crumb_ld(*items):
    """検索結果に「サイト › 区分 › ページ」の経路を出すための構造化データ(BreadcrumbList)。"""
    return {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i, "name": name, "item": f"{URL}{path}"}
        for i, (name, path) in enumerate(items, 1)]}


def ld_tag(*objs):
    return "".join(f'<script type="application/ld+json">{json.dumps(o, ensure_ascii=False)}</script>' for o in objs)


def build_article(a, related, newer, older, ctx):
    tags = "".join(f'<span class="tag">#{e(t)}</span>' for t in a.get("tags", []))
    rel = "".join(f'<li><a href="{article_url(r)}"{"" if thumb(r) else " class=\"no-thumb\""}><span class="rel-thumb">{thumb(r)}</span>'
                  f'<span class="rel-text">{e(r["title"])}<time>{fmt_time(r["published"])}</time></span></a></li>'
                  for r in related)
    src = image_src(a.get("image"))
    top_visual, sub_visual = "", ""
    if is_price_story(a):
        top_visual = ('<figure class="hero">' + article_chart(a) +
                      "<figcaption>記事作成時点の実際の価格推移(円建て、価格データ: CoinGecko)" +
                  ("。見出しの値動きは元記事の時点の情報です" if a.get("price_note") else "") +
                  "</figcaption></figure>")
    elif src:
        sub_visual = (f'<figure class="hero hero-sub">{media(a)}'
                      f"<figcaption>{photo_caption(a)}</figcaption></figure>")
    kf = a.get("key_figure")
    mini_chart = ""
    if has_chart(a) and not is_price_story(a):
        mini_chart = (f'<figure class="side-chart">{article_chart(a)}'
                      f'<figcaption>参考: {e(a["coin"]["symbol"])}の7日間の価格推移(記事作成時点、CoinGecko)</figcaption></figure>')
    figure = (f'<div class="kf"><div class="kf-label-top">数字で見る</div><div class="kf-num">{e(kf["value"])}'
              f'<span>{e(kf.get("unit", ""))}</span></div><div class="kf-label">{e(kf.get("label", ""))}</div></div>'
              if kf else "")
    gl_by_word = ctx.get("gl_by_word", {})
    term_slug = gl_by_word.get(norm((a.get("term") or {}).get("word", "")))
    detail = ""
    if a.get("detail"):
        paras = link_terms(a["detail"], ctx.get("gl_pairs", []), skip={term_slug} if term_slug else ())
        detail = '<section class="detail"><h2>詳しく</h2>' + "".join(f"<p>{p}</p>" for p in paras) + "</section>"
    why = (f'<div class="point"><div class="point-label">なぜ重要?</div><p>{e(a["why"])}</p></div>'
           if a.get("why") else "")
    bg = (f'<div class="point point-bg"><div class="point-label">背景・日本への影響</div><p>{e(a["background"])}</p></div>'
          if a.get("background") else "")
    term = (f'<div class="term"><span class="term-label">用語メモ</span><strong>{e(a["term"]["word"])}</strong>'
            f'<span>{e(a["term"].get("meaning", ""))}'
            + (f' <a class="term-more" href="/glossary/{term_slug}/">用語集で詳しく →</a>' if term_slug else "")
            + '</span></div>' if a.get("term") else "")
    nav = ""
    if newer or older:
        nav = ('<nav class="prevnext">' +
               (f'<a class="pn-prev" href="{article_url(older)}"><span>← 前の記事</span>{e(older["title"])}</a>' if older else "<span></span>") +
               (f'<a class="pn-next" href="{article_url(newer)}"><span>次の記事 →</span>{e(newer["title"])}</a>' if newer else "<span></span>") +
               "</nav>")
    ld = {
        "@context": "https://schema.org", "@type": "NewsArticle",
        "headline": a["title"][:110], "datePublished": a["added"], "dateModified": a["added"],
        "description": " ".join(a["summary"]), "mainEntityOfPage": f"{URL}{article_url(a)}",
        "author": {"@type": "Organization", "name": SITE, "url": URL},
        "publisher": {"@type": "Organization", "name": SITE, "logo": {"@type": "ImageObject", "url": f"{URL}/icon-512.png"}},
        "isBasedOn": a["source_url"],
    }
    if a.get("detail"):
        ld["articleBody"] = " ".join(a["detail"])
    if src:
        ld["image"] = [abs_url(src)]
    body = f"""<nav class="crumb"><a href="/">トップ</a><span>›</span><a href="/category/{e(a['category'])}/">{e(CATS.get(a['category'], ''))}</a></nav>
<article class="post">
  <div class="meta">{badge(a)}{chip(a['category'])}{time_tag(a['published'])}</div>
  <h1>{e(a['title'])}</h1>
  <div class="byline"><span>出典 {e(a['source_name'])}</span><a class="ai-badge" href="/about/#policy" title="AIの使い方と編集方針">AI要約</a><span class="read-time">約{read_minutes(a)}分で読めます</span></div>
  {top_visual}
  <div class="three-box">
    <div class="three-label">3行でわかる</div>
    {three(a['summary'])}
  </div>
  {why}{term}{figure}{detail}{bg}{mini_chart}{sub_visual}
  <a class="source-btn" href="{e(a['source_url'])}" target="_blank" rel="noopener nofollow">元記事を読む({e(a['source_name'])})<span>↗</span></a>
  <div class="tags">{tags}</div>
  {share_bar(a['title'], article_url(a))}
  {learn_links(a, ctx)}
  {ad_block()}
  {trust_box(a, src)}
</article>
{nav}
<section class="related">{section_head("関連ニュース", "RELATED")}<ul>{rel or '<li class="empty">まだありません</li>'}</ul></section>"""
    crumbs = [("トップ", "/")]
    if CATS.get(a["category"]):
        crumbs.append((CATS[a["category"]], f"/category/{a['category']}/"))
    crumbs.append((a["title"][:60], article_url(a)))
    head = ld_tag(ld, crumb_ld(*crumbs))
    write(article_url(a), page(a["title"], body, ctx, desc=" ".join(a["summary"])[:120], path=article_url(a),
                               head_extra=head, og_image=abs_url(src) if src else None, og_type="article"))


def article_chart(a):
    """記事の7日間チャート。掲載が元記事より大きく遅れた記事は、24時間の変動率を出さず掲載時点と書く。"""
    if is_late(a):
        return chart_svg(a["coin"], posted_label(a), show_change=False)
    return chart_svg(a["coin"])


def photo_caption(a):
    """記事画像の説明。実際の写真なら撮影者と Pexels へのリンク、AIなら「イメージ画像(AI生成)」。"""
    cr = a.get("image_credit") or {}
    if cr.get("source") == "Pexels":
        name = (f'<a href="{e(cr["url"])}" target="_blank" rel="noopener">{e(cr.get("name") or "撮影者")}</a>'
                if cr.get("url") else e(cr.get("name") or ""))
        return f'写真: {name} / <a href="https://www.pexels.com/ja-jp/" target="_blank" rel="noopener">Pexels</a>'
    return "イメージ画像(AI生成)"


def fmt_full(iso):
    d = dt(iso)
    return f"{d.year}年{d.month}月{d.day}日({WEEK[d.weekday()]}) {d:%H:%M}"


def trust_box(a, src):
    """記事の下の「この記事について」: どこの情報を、どう作り、いつ載せたか。"""
    rows = [("情報源", f'<a href="{e(a["source_url"])}" target="_blank" rel="noopener nofollow">{e(a["source_name"])}</a>'
                      f'<span class="tr-sub">原題: {e(a["original_title"])}</span>'),
            ("作成方法", '出典元の報道をAIで日本語に要約し、<a href="/about/#policy">編集方針</a>に沿って掲載しています。'
                        '値動きを表す言葉は実際の変動率で確認しています。'),
            ("日時", f'元記事 <time datetime="{e(a["published"])}">{fmt_full(a["published"])}</time>'
                    f'<span class="tr-sub">当サイト掲載 <time datetime="{e(a["added"])}">{fmt_full(a["added"])}</time></span>')]
    if has_chart(a):
        rows.append(("価格データ", "CoinGecko(記事作成時点・円換算)"))
    if src and not is_price_story(a):
        cr = a.get("image_credit") or {}
        rows.append(("画像", f"{photo_caption(a)}(記事の場面そのものではありません)" if cr
                     else "AIで生成したイメージです(実際の場面や人物ではありません)"))
    dl = "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in rows)
    return f"""<aside class="trust" aria-label="この記事について">
  <div class="trust-h">この記事について</div>
  <dl>{dl}</dl>
  <p class="trust-note">投資の勧誘や助言を目的としたものではありません。投資判断の際は必ず元記事などの一次情報をご確認ください。内容の誤りにお気づきの場合は<a href="/contact/">お知らせください</a>(<a href="/about/#corrections">訂正の方針</a>)。</p>
</aside>"""


def build_briefings(briefings, by_id, ctx):
    for b in briefings:
        items = [by_id[i] for i in b["article_ids"] if i in by_id]
        og = image_src(b.get("image"))
        body = f"""<nav class="crumb"><a href="/">トップ</a><span>›</span><a href="/briefing/">まとめ</a></nav>
<article class="post">
  <div class="kicker gold">{slot_label(b)} · {e(b['date'])}</div>
  <h1>{e(b['headline'])}</h1>
  <figure class="hero">{briefing_visual(b, SITE)}<figcaption>{e(b['created'][11:16])}時点の各コインの24時間変動率(円建て)。価格データ: CoinGecko</figcaption></figure>
  <div class="three-box"><div class="three-label">今回の流れ</div>{three(b['lines'])}</div>
  {share_bar(b['headline'], briefing_url(b))}
</article>
{section_head("このまとめのニュース", "STORIES")}{card_list(items)}"""
        write(briefing_url(b), page(f"{b['headline']}【{slot_label(b)}】", body, ctx,
                                    desc=" ".join(b["lines"])[:120], path=briefing_url(b),
                                    og_image=abs_url(og) if og else None,
                                    head_extra=ld_tag(crumb_ld(("トップ", "/"), ("まとめ", "/briefing/"),
                                                               (b["headline"][:60], briefing_url(b))))))
    rows = "".join(f'<li><a href="{briefing_url(b)}"><span class="rel-thumb">{briefing_visual(b, SITE)}</span>'
                   f'<span class="rel-text"><span class="sb-kicker">{slot_label(b)} {e(b["date"])}</span>'
                   f'{e(b["headline"])}</span></a></li>' for b in briefings[:90])
    wk = load_weeklies()
    wk_box = (f'<a class="wk-banner" href="/weekly/{wk[0]["id"]}/"><span>週間まとめ {e(short_range(wk[0]))}</span>'
              f'<b>{e(wk[0]["title"])}</b></a>' if wk else "")
    body = (f"<div class='page-head'><span>BRIEFINGS</span><h1>朝・昼・夜のまとめ</h1></div>{wk_box}"
            f"<section class='related'><ul>{rows or '<li class=empty>まだありません</li>'}</ul></section>")
    write("/briefing/", page("朝・昼・夜のまとめ一覧", body, ctx, path="/briefing/"))


def fmt_yen_big(v):
    if v is None:
        return "—"
    if v >= 1e12:
        n = v / 1e12
        return f"{n:,.0f}兆円" if n >= 100 else f"{n:,.1f}兆円"
    if v >= 1e8:
        return f"{v / 1e8:,.0f}億円"
    return f"{v:,.0f}円"


def fmt_count(v):
    if v >= 1e8:
        return f"{v / 1e8:,.1f}億"
    if v >= 1e4:
        return f"{v / 1e4:,.0f}万"
    return f"{v:,.0f}"


def gl_link(ctx, label, *words):
    """用語集に載っていれば、ラベルを用語集へのリンクにする。"""
    for w in words:
        slug = ctx.get("gl_by_word", {}).get(norm(w))
        if slug:
            return f'<a class="mkt-term" href="/glossary/{slug}/">{e(label)}</a>'
    return e(label)


def market_panel(ctx, more=True):
    m = ctx.get("market") or {}
    fng, g = m.get("fng"), m.get("global")
    if not fng and not g:
        return ""
    tiles = []
    if fng:
        v = int(fng["value"])
        sub = " ・ ".join(x for x in (f"前日 {fng['prev']}" if fng.get("prev") is not None else "",
                                       f"1週間前 {fng['week']}" if fng.get("week") is not None else "") if x)
        tiles.append(f"""<div class="mkt-tile mkt-fng">
  <span class="mkt-label">{gl_link(ctx, "恐怖・強欲指数", "恐怖・強欲指数", "恐怖強欲指数", "Fear & Greed Index")}</span>
  <div class="fng-wrap">{fng_gauge(v)}<div class="fng-val"><b>{v}</b><span style="color:{fng_color(v)}">{fng_label(v)}</span></div></div>
  <small>{e(sub)}</small>
  <a class="mkt-sub" href="/market/fear-greed/">推移を見る →</a>
</div>""")
    if g:
        ch = g.get("change_24h") or 0
        dom = g.get("btc_dominance") or 0
        tiles.append(f"""<div class="mkt-tile">
  <span class="mkt-label">{gl_link(ctx, "暗号資産の時価総額", "時価総額")}</span>
  <b class="mkt-num" data-g="cap">{fmt_yen_big(g.get("market_cap_jpy"))}</b>
  {change_span(ch, 'mkt-ch" data-g="cap-ch')}<small>24時間の変化</small>
</div>
<div class="mkt-tile">
  <span class="mkt-label">{gl_link(ctx, "BTCドミナンス", "ビットコイン・ドミナンス", "BTCドミナンス", "ドミナンス")}</span>
  <b class="mkt-num" data-g="dom">{dom:.1f}%</b>
  <div class="mkt-bar"><i data-g="dom-bar" style="width:{min(dom, 100):.1f}%"></i></div><small>時価総額全体に占めるビットコインの割合</small>
</div>
<div class="mkt-tile">
  <span class="mkt-label">{gl_link(ctx, "24時間の取引高", "取引高", "出来高")}</span>
  <b class="mkt-num" data-g="vol">{fmt_yen_big(g.get("volume_jpy"))}</b><small>暗号資産全体・円換算</small>
</div>""")
    when = fmt_time(m["updated"]) + " 時点" if m.get("updated") else ""
    link = '<a class="mkt-more" href="/market/">価格一覧 →</a>' if more else ""
    return f"""<section class="mkt" aria-labelledby="mkt-h">
  <div class="mkt-head"><h2 id="mkt-h">今日の市場</h2><span>MARKET OVERVIEW</span>{link}</div>
  <div class="mkt-grid">{"".join(tiles)}</div>
  <p class="mkt-src"><span data-g="time">{e(when)}</span> ・ データ: CoinGecko{"、" + '<a href="https://alternative.me/crypto/fear-and-greed-index/" target="_blank" rel="noopener">Alternative.me</a>(恐怖・強欲指数は1日1回更新)' if fng else ""}</p>
</section>"""


def build_market(articles, ctx):
    prices = ctx["prices"]
    rows = ""
    if prices:
        rows = "".join(
            f'<tr data-coin="{e(c["id"])}"><th><a href="{coin_url(c)}"><b>{e(c["symbol"])}</b><span>{e(c["name"])}</span></a></th>'
            f'<td class="q-px">¥{fmt_price(c["jpy"])}</td><td>{change_span(c["change_24h"])}</td>'
            f'<td class="m-spark">{mini_spark(c)}</td></tr>'
            for c in prices["coins"])
    news = [a for a in articles if a["category"] in ("market", "bitcoin", "altcoin")][:10]
    body = f"""<div class='page-head'><span>MARKETS</span><h1>暗号資産の価格一覧(円建て)</h1></div>
{market_panel(ctx, more=False)}
<div class="market">
  <table><thead><tr><th>銘柄</th><th>価格</th><th>24時間</th><th class="m-spark">7日間</th></tr></thead><tbody>{rows}</tbody></table>
  <p class="market-note"><span class="q-time">{fmt_time(prices['updated']) + ' 時点・24h比' if prices else ''}</span> ページを開いている間、約2分ごとに自動更新します。銘柄名を押すとチャートと関連ニュースを見られます。価格データ: CoinGecko</p>
</div>
<div class="mkt-links">{'<a href="/market/fear-greed/"><b>恐怖・強欲指数</b><span>今日の値と推移グラフ</span></a>' if "/market/fear-greed/" in (ctx.get("live_paths") or set()) else ""}{'<a href="/market/halving/"><b>半減期カウントダウン</b><span>次の半減期まであと何日?</span></a>' if "/market/halving/" in (ctx.get("live_paths") or set()) else ""}</div>
{section_head("相場のニュース", "MARKET NEWS")}{card_list(news)}"""
    write("/market/", page("暗号資産の価格一覧(円建て)・今日の相場", body, ctx, path="/market/",
                           desc="ビットコイン・イーサリアム・XRPなど主要な暗号資産の円建て価格と24時間の値動き、最新の相場ニュース。"))


# ---------------------------------------------------------------- コインのページ
COIN_INFO = {
    "bitcoin": {
        "about": ("2009年に運用が始まった、最初の暗号資産です。発行上限は2,100万枚で、約4年ごとの「半減期」に新しく発行されるペースが半分になります。"
                  "取引の承認にはプルーフ・オブ・ワーク(PoW)という仕組みを使い、暗号資産の中で時価総額が最も大きい銘柄です。"),
        "words": ["半減期", "プルーフ・オブ・ワーク", "マイニング", "ビットコインETF", "ドミナンス"],
        "alias": ["ビットコイン", "BTC", "Bitcoin"]},
    "ethereum": {
        "about": ("2015年に始まったブロックチェーン「イーサリアム」で使われる暗号資産(ETH)です。スマートコントラクトという自動で動くプログラムを実行でき、"
                  "DeFi(分散型金融)やNFT、ステーブルコインの多くがこの上で動いています。2022年に承認の仕組みをプルーフ・オブ・ステーク(PoS)へ移行しました。"),
        "words": ["スマートコントラクト", "DeFi", "プルーフ・オブ・ステーク", "ステーキング", "レイヤー2"],
        "alias": ["イーサリアム", "ETH", "Ethereum", "イーサ"]},
    "ripple": {
        "about": ("2012年に運用が始まった「XRP Ledger」で使われる暗号資産です。国際送金のように、速く安くお金を送る用途を主な目的として設計されました。"
                  "米リップル社が開発に深く関わっており、日本ではSBIグループがリップル社と提携していることでも知られています。"),
        "words": ["国際送金", "ステーブルコイン", "ブリッジ通貨"],
        "label": "XRP(リップル)",
        "alias": ["XRP", "リップル", "エックスアールピー", "Ripple"]},
    "solana": {
        "about": ("2020年に本格的に動き始めたブロックチェーン「ソラナ」で使われる暗号資産(SOL)です。処理が速く手数料が安いのが特徴で、"
                  "DeFiやNFT、ミームコインの取引が活発です。過去には大規模なネットワーク停止を経験したこともあります。"),
        "words": ["ミームコイン", "DeFi", "ステーキング", "NFT"],
        "alias": ["ソラナ", "SOL", "Solana"]},
    "dogecoin": {
        "about": ("2013年に、柴犬のネットミームをモチーフにして生まれた暗号資産です。発行上限がなく、毎年一定の量が新しく発行されます。"
                  "著名人の発言などをきっかけに、価格が大きく動きやすいことで知られています。"),
        "words": ["ミームコイン", "マイニング", "時価総額"],
        "alias": ["ドージコイン", "DOGE", "Dogecoin", "ドージ"]},
}


def coin_articles(c, articles, n=12):
    info = COIN_INFO.get(c["id"], {})
    words = [w.lower() for w in info.get("alias", [c["name"], c["symbol"]])]
    out = []
    for a in articles:
        if (a.get("coin") or {}).get("symbol") == c["symbol"]:
            out.append(a)
        else:
            text = (a["title"] + " " + " ".join(a.get("tags", []))).lower()
            if any((re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", text) if w.isascii() else w in text) for w in words):
                out.append(a)
        if len(out) >= n:
            break
    return out


def coin_stats(c):
    st = c.get("stats") or {}
    rows = []
    if st.get("market_cap"):
        rank = f'<span class="cs-sub">時価総額ランキング {st["market_cap_rank"]}位</span>' if st.get("market_cap_rank") else ""
        rows.append(("時価総額", f"{fmt_yen_big(st['market_cap'])}{rank}"))
    if st.get("total_volume"):
        rows.append(("24時間の取引高", fmt_yen_big(st["total_volume"])))
    if st.get("high_24h") and st.get("low_24h"):
        rows.append(("24時間の高値・安値", f"¥{fmt_price(st['high_24h'])} / ¥{fmt_price(st['low_24h'])}"))
    spark = spark_jpy(c)
    if st.get("change_7d") is not None:
        rows.append(("7日間の変動", change_span(round(st["change_7d"], 2))))
    elif len(spark) >= 2 and spark[0]:
        rows.append(("7日間の変動", change_span(round((spark[-1] / spark[0] - 1) * 100, 2))))
    if st.get("ath"):
        when = ""
        if st.get("ath_date"):
            d = st["ath_date"][:10]
            when = f"{int(d[:4])}年{int(d[5:7])}月{int(d[8:10])}日"
        below = (f'<span class="cs-sub">{when}{" ・ " if when else ""}現在は最高値から{abs(st["ath_change_percentage"]):.1f}%下</span>'
                 if st.get("ath_change_percentage") is not None and st["ath_change_percentage"] < 0 else
                 (f'<span class="cs-sub">{when}</span>' if when else ""))
        rows.append(("過去最高値", f"¥{fmt_price(st['ath'])}{below}"))
    if st.get("circulating_supply"):
        cap = f'<span class="cs-sub">発行上限 {fmt_count(st["max_supply"])} {e(c["symbol"])}</span>' if st.get("max_supply") else '<span class="cs-sub">発行上限なし</span>'
        rows.append(("流通量", f"{fmt_count(st['circulating_supply'])} {e(c['symbol'])}{cap}"))
    if not rows:
        return ""
    return '<dl class="coin-stats">' + "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in rows) + "</dl>"


def build_coins(articles, ctx):
    prices = ctx.get("prices") or {}
    coins = prices.get("coins", [])
    for c in coins:
        info = COIN_INFO.get(c["id"], {})
        label = info.get("label") or f"{c['name']}({c['symbol']})"
        path = coin_url(c)
        news = coin_articles(c, articles)
        chips = "".join(f'<a href="/glossary/{slug}/">{e(w)}</a>' for w in info.get("words", [])
                        for slug in [ctx.get("gl_by_word", {}).get(norm(w))] if slug)
        others = "".join(f'<a href="{coin_url(o)}"><b>{e(o["symbol"])}</b>{e(o["name"])}</a>' for o in coins if o is not c)
        about = (f'<section class="coin-about"><h2>{e(c["name"])}とは</h2><p>{e(info["about"])}</p>'
                 + (f'<div class="gl-chips">{chips}</div>' if chips else "") + "</section>") if info else ""
        when = fmt_time(prices["updated"]) if prices.get("updated") else ""
        body = f"""<nav class="crumb"><a href="/">トップ</a><span>›</span><a href="/market/">相場</a><span>›</span><span>{e(c['name'])}</span></nav>
<article class="post coin-page">
  <div class="coin-top">
    <div class="coin-id"><span class="coin-sym">{e(c['symbol'])}</span>
      <h1>{e(label)}の価格・チャートと最新ニュース</h1></div>
    <div class="coin-px" data-coin="{e(c['id'])}"><b class="q-px">¥{fmt_price(c['jpy'])}</b>{change_span(c['change_24h'])}
      <small class="q-time">{e(when)} 時点・24h比</small></div>
  </div>
  {chart_svg(c, "最新")}
  {coin_stats(c)}
  {about}
  <p class="coin-note">価格はページを開いている間、約2分ごとに自動更新します。チャートと統計は{e(when)}時点(円換算)。データ: CoinGecko。
  このページは情報提供を目的としたもので、売買を勧めるものではありません。</p>
</article>
{section_head(f"{c['name']}の最新ニュース", "NEWS")}
{card_list(news) or "<p class='empty'>関連するニュースはまだありません。</p>"}
<section class="coin-others"><h2>ほかの銘柄</h2><div class="coin-links">{others}</div></section>"""
        crumbs = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "トップ", "item": f"{URL}/"},
            {"@type": "ListItem", "position": 2, "name": "相場", "item": f"{URL}/market/"},
            {"@type": "ListItem", "position": 3, "name": c["name"], "item": f"{URL}{path}"}]}
        write(path, page(f"{label}の価格・チャート・最新ニュース【円建て】", body, ctx, path=path,
                         desc=f"{label}の円建て価格と7日間のチャート、時価総額などのデータ、最新ニュースをまとめて確認できます。",
                         head_extra=f'<script type="application/ld+json">{json.dumps(crumbs, ensure_ascii=False)}</script>'))


def build_search(articles, ctx):
    body = """<div class='page-head'><span>SEARCH</span><h1>ニュースを検索</h1></div>
<div class="search-box"><input id="search-input" type="search" placeholder="例: ETF 税金 ソラナ" aria-label="キーワード" autofocus></div>
<p id="search-info" class="search-info">読み込み中…</p>
<ul id="search-results" class="search-results"></ul>"""
    write("/search/", page("ニュースを検索", body, ctx, path="/search/", noindex=True))
    index = [{"u": article_url(a), "t": a["title"], "s": " ".join(a["summary"])[:140],
              "c": CATS.get(a["category"], ""), "g": " ".join(a.get("tags", [])),
              "d": fmt_time(a["published"])} for a in articles[:3000]]
    (PUBLIC_DIR / "search.json").write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


# ---------------------------------------------------------------- X 投稿準備ページ(運営者用)
SHARE_PATH = "/" + (cfg.get("share_page") or "x-kit").strip("/") + "/"
# タグは2つまで(多すぎるとXでスパム扱いされやすい)。毎回同じにならないよう、記事ごとに選ぶ
CAT_TAG = {"bitcoin": "ビットコイン", "altcoin": "アルトコイン", "regulation": "暗号資産規制",
           "etf": "ビットコインETF", "market": "ビットコイン", "tech": "Web3", "japan": "暗号資産"}
# 広すぎて誰も検索しない言葉・サイトのカテゴリー名はタグにしない
GENERIC_TAGS = {"仮想通貨", "暗号資産", "クリプト", "crypto", "ニュース", "日本", "米国", "価格", "株価",
                "相場", "市況", "規制", "取引所", "セキュリティ", "市場動向", "市場", "投資", "金融", "経済"} | {re.sub(r"[^\w]", "", v) for v in CATS.values()}


def topic_tag(a):
    """記事に合った具体的なタグ1つ。AIが付けたタグ → カテゴリーの順で選ぶ。"""
    for t in (a.get("tags") or []):
        t = str(t).strip()
        if re.fullmatch(r"\w{2,15}", t) and t not in GENERIC_TAGS and not t.isdigit():
            return t                                  # 「S&P」のように記号入りはタグが途切れるので使わない
    return CAT_TAG.get(a.get("category"), "ビットコイン")


def post_tags(a):
    """価格のニュースは $BTC(タップで価格が出る)+ #仮想通貨、ほかは #具体的なタグ + #仮想通貨。"""
    coin = a.get("coin") or {}
    if is_price_story(a) and coin.get("symbol"):
        return f"${coin['symbol']} #仮想通貨"
    return f"#{topic_tag(a)} #仮想通貨"


def x_len(text):
    """X の文字数の数え方: 日本語などは2、英数字は1、URLは23。"""
    n = 0
    for ch in text:
        n += 1 if ord(ch) < 0x1100 else 2
    return n


def fit_post(head, bullets, tags, url, limit=280):
    """見出しは必ず残し、要約の行を短くしたり減らしたりして X の上限(URL込み)に収める。"""
    def compose(h, bl, t):
        parts = [h] + ([""] + bl if bl else []) + (["", t] if t else [])
        return "\n".join(parts)

    budget = limit - 24            # URL(23) と改行(1)の分
    bl = [f"・{b}" for b in bullets if b]
    while bl and x_len(compose(head, bl, tags)) > budget:
        last = bl[-1].rstrip("…")
        if len(last) > 22 and not re.search(r"[0-9０-９]", last):   # 数字の入った行は途中で切らずに行ごと外す
            bl[-1] = last[:-4].rstrip("、。 ") + "…"
        else:
            bl.pop()
    if x_len(compose(head, bl, tags)) > budget:
        tags = ""
    while x_len(compose(head, bl, tags)) > budget and len(head) > 12:
        head = head[:-3] + "…"
    return compose(head, bl, tags) + "\n" + url


def article_post(a):
    head = ("【重要】" if a.get("importance") == 3 else "") + a["title"]
    return fit_post(head, a["summary"][:2], post_tags(a), f"{URL}{article_url(a)}")


def briefing_post(b, lead=None):
    icon = {"am": "☀️", "noon": "🕛", "pm": "🌙"}.get(b["slot"], "")
    tags = f"#{topic_tag(lead)} #仮想通貨" if lead else "#ビットコイン #仮想通貨"
    return fit_post(f"{icon}{slot_label(b)}|{b['headline']}", b["lines"][:3], tags,
                    f"{URL}{briefing_url(b)}")


def share_item(kind, key, label, title, text):
    intent = "https://x.com/intent/post?text=" + quote(text, safe="")
    return f"""<div class="kit" data-kit="{e(key)}">
  <div class="kit-head"><span class="kit-kind">{e(kind)}</span><span class="kit-done">✓ 投稿済み</span></div>
  <div class="kit-title">{e(title)}</div>
  <pre class="kit-text">{e(text)}</pre>
  <div class="kit-actions">
    <a class="sh sh-x" href="{e(intent)}" target="_blank" rel="noopener" data-mark="{e(key)}">Xに投稿</a>
    <button class="sh sh-copy" type="button" data-copy="{e(text)}">文章をコピー</button>
    <span class="kit-label">{e(label)}</span>
  </div>
</div>"""


def weekly_url(w):
    return f"/weekly/{w['id']}/"


def weekly_note_text(w, by_id):
    """note に貼る原稿(サイトの週間まとめへの入口になる短い版)。"""
    lines = [w["lead"], "", "■今週の注目ニュース"]
    n = 0
    for p in w["picks"]:
        a = by_id.get(p["id"])
        if not a:
            continue
        n += 1
        lines += [f"{n}. {a['title']}", p["comment"], ""]
    if w.get("next_week"):
        lines += ["■来週の注目点", w["next_week"], ""]
    lines += [f"それぞれのニュースの詳しい解説は、こちらにまとめています。",
              f"{URL}{weekly_url(w)}", "",
              f"{SITE}では、毎日7時・12時・18時に暗号資産ニュースを3行で届けています。",
              f"{URL}/",
              "※この記事は情報提供を目的としたもので、投資の勧誘ではありません。"]
    return "\n".join(lines)


def weekly_post(w, by_id):
    titles = [by_id[p["id"]]["title"] for p in w["picks"] if p["id"] in by_id][:3]
    return fit_post(f"📅週間まとめ({short_range(w)})|{w['title']}", titles, "#仮想通貨 #暗号資産",
                    f"{URL}{weekly_url(w)}")


def build_weekly(weeklies, by_id, ctx):
    for w in weeklies:
        path = weekly_url(w)
        rank = ""
        for i, p in enumerate([p for p in w["picks"] if p["id"] in by_id], 1):
            a = by_id[p["id"]]
            rank += (f'<li class="wk-item"><span class="wk-no">{i}</span><div class="wk-body">'
                     f'<div class="meta">{badge(a)}{chip(a["category"])}<span class="wk-date">{fmt_time(a["added"])}</span></div>'
                     f'<h3><a href="{article_url(a)}">{e(a["title"])}</a></h3><p>{e(p["comment"])}</p></div></li>')
        prices = ""
        if w.get("prices"):
            cells = "".join(
                f'<li><span>{e(c["symbol"])}</span><b class="{"up" if c["change_7d"] > 0 else "down" if c["change_7d"] < 0 else ""}">'
                f'{"+" if c["change_7d"] > 0 else ""}{c["change_7d"]:.1f}%</b></li>' for c in w["prices"])
            prices = (f'<div class="wk-prices"><div class="three-label">価格の動き</div><ul>{cells}</ul>'
                      f'<p class="tool-small">まとめ作成時点({e(w["created"][5:10].replace("-", "/"))})までの7日間の変動率(円建て)。価格データ: CoinGecko</p></div>')
        nxt = (f'<div class="point"><div class="point-label">来週の注目点</div><p>{e(w["next_week"])}</p></div>'
               if w.get("next_week") else "")
        body = f"""<nav class="crumb"><a href="/">トップ</a><span>›</span><a href="/weekly/">週間まとめ</a></nav>
<article class="post weekly">
  <div class="kicker gold">WEEKLY · {e(short_range(w))}</div>
  <h1>{e(w['title'])}</h1>
  <div class="three-box"><div class="three-label">今週の流れ</div><p class="wk-lead">{e(w['lead'])}</p></div>
  {prices}
  <section class="wk-rank"><h2>今週の注目ニュース</h2><ol>{rank}</ol></section>
  {nxt}
  {share_bar(f"週間まとめ|{w['title']}", path)}
  {ad_block()}
  <p class="note">この週間まとめはAIを使って作成し、編集方針に沿って公開しています。投資の助言ではありません。</p>
</article>"""
        og = image_src(w.get("image"))
        write(path, page(f"{w['title']}【週間まとめ {short_range(w)}】", body, ctx, path=path, og_type="article",
                         desc=w["lead"][:120], og_image=abs_url(og) if og else None,
                         head_extra=ld_tag(crumb_ld(("トップ", "/"), ("週間まとめ", "/weekly/"), (w["title"][:60], path)))))
    rows = "".join(f'<li><a href="{weekly_url(w)}"><span class="rel-text"><span class="sb-kicker">{e(short_range(w))}</span>'
                   f'{e(w["title"])}</span></a></li>' for w in weeklies)
    body = (f"<div class='page-head'><span>WEEKLY</span><h1>週間まとめ</h1></div>"
            f"<p class='guide-intro'>1週間の暗号資産ニュースから、重要なものを5〜7本選んでポイントをまとめています。毎週日曜の夕方に更新します。</p>"
            f"<section class='related wk-list'><ul>{rows or '<li class=empty>まだありません</li>'}</ul></section>")
    write("/weekly/", page("週間まとめ|1週間の暗号資産ニュースを3分で", body, ctx, path="/weekly/",
                           desc="1週間の暗号資産(仮想通貨)ニュースから重要なものを選び、ポイントをやさしくまとめています。毎週更新。"))


def build_x_next(articles, briefings, weeklies=()):
    """X 自動投稿用: 直近の時間帯で投稿する1本を決めて /x-kit/next.json に書く。
    優先: 日曜夜は週間まとめ → その回のまとめ → (問題があれば/無ければ)市況レポート。"""
    import x_post
    runlog = read_json(DATA_DIR / "run_log.json") or {}
    if not runlog:
        return None
    key = max(runlog)
    by_id = {a["id"]: a for a in articles}
    held = x_post.hold_ids()
    out = {"slot": key, "date": key[:10], "made": now_jst().isoformat(timespec="minutes"),
           "kind": "", "text": "", "image": "", "alt": "", "link": "", "ok": False, "reason": "", "skipped": []}

    def pick(kind, text, img_key, alt, link):
        out.update(kind=kind, text=text, image=abs_url(image_src(img_key)) if img_key else "", alt=alt, link=link)

    w = weeklies[0] if weeklies else None
    if w and key.endswith("-pm") and str(w.get("created", ""))[:10] == key[:10]:
        probs = [f"{p['id']}: {m}" for p in w["picks"] if p["id"] in by_id
                 for m in x_post.article_problems(by_id[p["id"]], held)]
        if probs:
            out["skipped"].append({"kind": "weekly", "id": w["id"], "problems": probs})
        else:
            pick("weekly", weekly_post(w, by_id), w.get("image"), f"週間まとめ: {w['title']}", f"{URL}{weekly_url(w)}")
    b = next((b for b in briefings if b["id"] == key), None)
    if not out["kind"] and b:
        probs = x_post.briefing_problems(b, by_id, held)
        if probs:
            out["skipped"].append({"kind": "briefing", "id": b["id"], "problems": probs})
        else:
            lead = next((by_id[i] for i in b.get("article_ids", []) if i in by_id), None)
            img = b.get("image") or (lead or {}).get("image")
            pick("briefing", briefing_post(b, lead), img, f"{slot_label(b)}: {b['headline']}", f"{URL}{briefing_url(b)}")
    if not out["kind"]:
        note = x_post.load_note(key)
        if note and note.get("snapshot", {}).get("btc_jpy"):
            pick("market", x_post.market_post(note, URL), note.get("image"), x_post.market_alt(note), f"{URL}/market/")
        else:
            out["reason"] = "この時間帯の市況レポートがまだありません"
    if out["kind"]:
        if not out["image"]:
            out["reason"] = "画像がありません"
        elif x_post.x_len(out["text"]) > 280:
            out["reason"] = f"文字数オーバー({x_post.x_len(out['text'])})"
        else:
            out["ok"] = True
    (PUBLIC_DIR / SHARE_PATH.strip("/")).mkdir(parents=True, exist_ok=True)
    (PUBLIC_DIR / SHARE_PATH.strip("/") / "next.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def next_preview(nx):
    """運営者ページの一番上: 次に自動で X に出る投稿。"""
    if not nx:
        return ""
    kind = {"weekly": "週間まとめ", "briefing": "まとめ", "market": "市況レポート"}.get(nx["kind"], "なし")
    state = ("<b class='nx-ok'>自動投稿される予定</b>" if nx["ok"]
             else f"<b class='nx-ng'>自動投稿しない: {e(nx['reason'])}</b>")
    skipped = "".join(f"<li>{e(sk['kind'])} {e(sk['id'])}: " + e(" / ".join(sk["problems"][:4])) + "</li>" for sk in nx["skipped"])
    img = f'<img class="note-img" src="{e(nx["image"])}" alt="{e(nx["alt"])}" loading="lazy">' if nx["image"] else ""
    return f"""<section class="kit nx"><div class="kit-head"><span class="kit-kind">次の自動投稿(X)</span><span>{e(nx['slot'])} ・ {e(kind)}</span></div>
  <p class="tool-small">{state}。朝・昼・夜の更新の約20分後に、予約作業がこの内容を Buffer から投稿します。点検で問題のあるまとめは使わず、市況レポートに切り替えます。</p>
  {f"<ul class='tool-small nx-skip'>{skipped}</ul>" if skipped else ""}
  {img}<pre class="kit-text">{e(nx['text'])}</pre>
</section>"""


def build_share_kit(articles, briefings, ctx, weeklies=()):
    since = (now_jst() - timedelta(hours=26)).isoformat()
    recent = [a for a in articles if a["added"] >= since]
    recent.sort(key=lambda a: (a.get("importance", 1), a["added"]), reverse=True)
    items = []
    by_id = {a["id"]: a for a in articles}
    for b in briefings[:3]:
        lead = next((by_id[i] for i in b.get("article_ids", []) if i in by_id), None)
        items.append(share_item("まとめ", f"b-{b['id']}", fmt_time(b["created"]), b["headline"], briefing_post(b, lead)))
    note = ""
    if weeklies:
        w = weeklies[0]
        items.insert(0, share_item("週間まとめ", f"w-{w['id']}", short_range(w), w["title"], weekly_post(w, by_id)))
        ntext = weekly_note_text(w, by_id)
        wimg = image_src(w.get("image"))
        note_img = (f'<div class="kit-title">見出し画像(note の推奨サイズ 1280×670)</div>'
                    f'<img class="note-img" src="{e(wimg)}" alt="" width="1280" height="670" loading="lazy">'
                    f'<div class="kit-actions"><a class="sh sh-copy" href="{e(wimg)}" download="note-{e(w["id"])}.jpg">画像をダウンロード</a></div>'
                    if wimg else "")
        ntitle = f"{w['title']}|暗号資産 週間ニュース({short_range(w)})"
        note = f"""<section class="kit note-kit"><div class="kit-head"><span class="kit-kind">note用の原稿</span></div>
  <p class="tool-small">note の「投稿」→「テキスト」を開き、タイトルと本文をそれぞれ貼り付けてください。最後のリンクからサイトに来てもらう入口になります。週1回(日曜の夜〜月曜)の投稿がおすすめです。</p>
  {note_img}
  <div class="kit-title">タイトル</div><pre class="kit-text">{e(ntitle)}</pre>
  <div class="kit-actions"><button class="sh sh-copy" type="button" data-copy="{e(ntitle)}">タイトルをコピー</button></div>
  <div class="kit-title">本文</div><pre class="kit-text">{e(ntext)}</pre>
  <div class="kit-actions"><button class="sh sh-copy" type="button" data-copy="{e(ntext)}">本文をコピー</button></div>
</section>"""
    for a in recent[:12]:
        kind = "重要ニュース" if a.get("importance") == 3 else "ニュース"
        items.append(share_item(kind, f"a-{a['id']}", fmt_time(a["added"]), a["title"], article_post(a)))
    try:   # X 自動投稿の準備で問題が起きても、サイトの更新は止めない
        nx = build_x_next(articles, briefings, weeklies)
    except Exception as ex:
        print(f"[warn] X 自動投稿の準備でエラー: {ex}")
        nx = None
    body = f"""<div class='page-head'><span>X KIT</span><h1>X 投稿準備(運営者用)</h1></div>
{next_preview(nx)}
<div class="prose kit-guide">
<p>「Xに投稿」を押すと、文章とリンクが入った状態でXの投稿画面が開きます。内容を確認して投稿してください。押した項目には「投稿済み」が付きます(このブラウザだけに記録)。</p>
<p>おすすめ: まとめは毎回、ニュースは「重要」を中心に1日3〜5本。同じ時間に連続投稿せず、少し間をあけると読まれやすくなります。</p>
</div>
{''.join(items) or "<p class='empty'>直近24時間の記事はまだありません。</p>"}
{note}"""
    write(SHARE_PATH, page("X 投稿準備", body, ctx, path=SHARE_PATH, noindex=True))



def build_guides(guides, ctx):
    for g in guides:
        path = f"/guide/{g['slug']}/"
        toc = ""
        if len(g["toc"]) >= 3:
            toc = ('<nav class="guide-toc"><div class="toc-label">目次</div><ol>' +
                   "".join(f'<li><a href="#{hid}">{e(t)}</a></li>' for hid, t in g["toc"]) + "</ol></nav>")
        others = "".join(f'<li><a href="/guide/{e(o["slug"])}/">{e(o["title"])}</a></li>' for o in guides if o is not g)
        ld = json.dumps({
            "@context": "https://schema.org", "@type": "Article", "headline": g["title"][:110],
            "description": g["description"], "dateModified": g["updated"], "mainEntityOfPage": f"{URL}{path}",
            "author": {"@type": "Organization", "name": SITE, "url": URL},
            "publisher": {"@type": "Organization", "name": SITE},
        }, ensure_ascii=False)
        body = f"""<nav class="crumb"><a href="/">トップ</a><span>›</span><a href="/guide/">初心者ガイド</a></nav>
<article class="post guide">
  <div class="kicker gold">GUIDE</div>
  <h1>{e(g['title'])}</h1>
  <div class="byline"><span>最終更新 {e(g['updated_ja'])}</span><span>{e(SITE)} 編集部</span></div>
  <p class="guide-lead">{e(g['description'])}</p>
  {toc}
  <div class="prose-body">{g['html']}</div>
  {share_bar(g['title'], path)}
  {ad_block()}
  <p class="note">この記事は一般的な情報の提供を目的としたもので、投資・税務・法律に関する助言ではありません。制度は変更されることがあるため、最新の情報は金融庁・国税庁などの公式発表や専門家にご確認ください。</p>
</article>
{f'<section class="related">{section_head("ほかのガイド", "GUIDES")}<ul class="guide-others">{others}</ul></section>' if others else ''}"""
        write(path, page(g["title"], body, ctx, desc=g["description"][:120], path=path, og_type="article",
                         head_extra=f'<script type="application/ld+json">{ld}</script>'
                         + ld_tag(crumb_ld(("トップ", "/"), ("初心者ガイド", "/guide/"), (g["title"][:60], path)))))
    cards = "".join(f'<a class="guide-card" href="/guide/{e(g["slug"])}/"><strong>{e(g["title"])}</strong>'
                    f'<span>{e(g["description"])}</span><em>最終更新 {e(g["updated_ja"])}</em></a>' for g in guides)
    body = (f"<div class='page-head'><span>GUIDES</span><h1>初心者ガイド</h1></div>"
            f"<p class='guide-intro'>暗号資産の税金や制度、取引所の選び方など、知っておきたい基本をまとめました。</p>"
            f"<div class='guide-grid'>{cards or '<p class=empty>準備中です。</p>'}</div>")
    write("/guide/", page("初心者ガイド", body, ctx, path="/guide/",
                          desc="暗号資産の税金・ETF・取引所の選び方など、初心者が知っておきたい基本をわかりやすく解説。"))


def term_mentions(t, articles, n=6):
    words = [t["word"]] + list(t.get("aliases") or [])
    hits = []
    for a in articles:
        text = " ".join([a["title"], " ".join(a.get("summary") or []), " ".join(a.get("detail") or []),
                         a.get("background") or "", a.get("why") or "", (a.get("term") or {}).get("word", "")])
        if any(w in text for w in words):
            hits.append(a)
            if len(hits) >= n:
                break
    return hits


def build_glossary(terms, articles, ctx):
    by_word = ctx.get("gl_by_word", {})
    gl_url = f"{URL}/glossary/"
    for t in terms:
        path = f"/glossary/{t['slug']}/"
        w = t["word"]
        news = term_mentions(t, articles, n=8)
        words_all = [w] + list(t.get("aliases") or [])
        live = ""
        if any(x in ("半減期", "ビットコイン半減期", "Halving") for x in words_all) and HALVING_PATH in (ctx.get("live_paths") or set()):
            live = '<div class="box learn-box"><h3>ライブデータ</h3><ul><li><a href="/market/halving/">ビットコイン半減期カウントダウン(次はいつ?)</a></li></ul></div>'
        elif any(x in ("恐怖・強欲指数", "恐怖強欲指数", "Fear & Greed Index") for x in words_all):
            live = '<div class="box learn-box"><h3>ライブデータ</h3><ul><li><a href="/market/fear-greed/">恐怖・強欲指数(今日の値と推移)</a></li></ul></div>'
        news_html = live
        rel = []
        for r in t.get("related") or []:
            slug = by_word.get(norm(r))
            if slug and slug != t["slug"] and slug not in [x[1] for x in rel]:
                rel.append((r, slug))
        sec = lambda h, body, cls="": (f'<section class="gl-sec {cls}"><h2>{h}</h2><p>{e(body)}</p></section>' if body else "")
        if news:
            news_html += (f'<section class="gl-news"><h2>「{e(w)}」が出てくる最近のニュース</h2><ul>' +
                         "".join(f'<li><a href="{article_url(a)}"><span>{fmt_time(a["published"])}</span>{e(a["title"])}</a></li>'
                                 for a in news) + "</ul></section>")
        rel_html = ""
        if rel:
            rel_html = ('<section class="gl-rel"><h2>関連する用語</h2><div class="gl-chips">' +
                        "".join(f'<a href="/glossary/{s}/">{e(r)}</a>' for r, s in rel) + "</div></section>")
        alias = f' ・ 別の言い方: {e("、".join(t["aliases"]))}' if t.get("aliases") else ""
        ld = json.dumps([
            {"@context": "https://schema.org", "@type": "DefinedTerm", "name": w, "description": f'{t["short"]} {t["meaning"]}',
             "url": f"{URL}{path}", "inDefinedTermSet": {"@type": "DefinedTermSet", "name": f"{SITE} 暗号資産用語集", "url": gl_url}},
            {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "トップ", "item": f"{URL}/"},
                {"@type": "ListItem", "position": 2, "name": "用語集", "item": gl_url},
                {"@type": "ListItem", "position": 3, "name": w, "item": f"{URL}{path}"}]},
        ], ensure_ascii=False)
        body = f"""<nav class="crumb"><a href="/">トップ</a><span>›</span><a href="/glossary/">用語集</a><span>›</span><span>{e(w)}</span></nav>
<article class="post gl-term">
  <div class="kicker gold">GLOSSARY</div>
  <h1>{e(w)}とは?</h1>
  <div class="gl-yomi">{('よみ: ' + e(t['yomi'])) if t.get('yomi') else ''}{alias}</div>
  <div class="gl-short"><span>ひとことで言うと</span><p>{e(t['short'])}</p></div>
  {sec(f"{e(w)}の意味", t['meaning'])}
  {sec("仕組み・具体例", t.get('how'))}
  {sec("注意点", t.get('caution'), "gl-caution")}
  {sec("日本では", t.get('japan'))}
  {news_html}
  {rel_html}
  {share_bar(f"{w}とは?", path)}
  {ad_block()}
  <p class="note">この用語解説はAIを使って作成した一般的な情報で、投資の助言ではありません。制度や数字は変わることがあるため、最新の情報は金融庁・国税庁などの公式発表をご確認ください。</p>
</article>
<p class="gl-back"><a href="/glossary/">← 用語集の一覧へ</a></p>"""
        write(path, page(f"{w}とは?意味・仕組みをわかりやすく解説", body, ctx, path=path, og_type="article",
                         desc=f'{w}とは、{t["short"]} {t["meaning"]}'[:120],
                         head_extra=f'<script type="application/ld+json">{ld}</script>'))

    # 統合して無くなった用語の古いURL → まとめ先へ転送
    alive = {t["slug"] for t in terms}
    for old, new in (read_json(REDIRECTS_PATH, {}) or {}).items():
        if old not in alive and new in alive:
            to = f"/glossary/{new}/"
            write(f"/glossary/{old}/", f'<!doctype html><html lang="ja"><head><meta charset="utf-8">'
                  f'<meta name="robots" content="noindex"><link rel="canonical" href="{URL}{to}">'
                  f'<meta http-equiv="refresh" content="0; url={to}"><title>移動しました</title></head>'
                  f'<body><p><a href="{to}">こちらへ移動しました</a></p></body></html>')

    # 一覧(50音順)
    groups = {}
    for t in terms:
        groups.setdefault(group_of(t), []).append(t)
    order = sorted(groups, key=lambda g: g[1])
    jump = "".join(f'<a href="#g-{g[0]}">{g[0]}</a>' for g in order)
    week_ago = (now_jst() - timedelta(days=7)).isoformat()
    recent_slugs = []
    for a in articles:
        if a["added"] < week_ago:
            break
        s_ = by_word.get(norm((a.get("term") or {}).get("word", "")))
        if s_ and s_ not in recent_slugs:
            recent_slugs.append(s_)
    by_slug = {t["slug"]: t for t in terms}
    recent = "".join(f'<a href="/glossary/{s_}/">{e(by_slug[s_]["word"])}</a>' for s_ in recent_slugs[:12])
    lists = "".join(
        f'<section class="gl-group" id="g-{g[0]}"><h2>{g[0]}{"" if g[0] == "英数" else "行"}</h2><ul class="gl-list">' +
        "".join(f'<li data-k="{e(" ".join([t["word"], t.get("yomi", ""), *t.get("aliases", [])]).lower())}">'
                f'<a href="/glossary/{e(t["slug"])}/"><strong>{e(t["word"])}</strong><span>{e(t["short"])}</span></a></li>'
                for t in groups[g]) + "</ul></section>" for g in order)
    body = f"""<div class='page-head'><span>GLOSSARY</span><h1>暗号資産(仮想通貨)用語集</h1></div>
<p class="guide-intro">ニュースに出てくる暗号資産の言葉を、初心者向けにやさしく解説します。ニュースに新しい言葉が出てくるたびに、少しずつ増えていきます。(現在 {len(terms)} 語)</p>
<div class="gl-tools"><input type="search" placeholder="用語をしぼり込む(例: ステーキング)" aria-label="用語をしぼり込む" data-filter="#gl-all"></div>
{f'<div class="box gl-recent"><h3>最近のニュースに出てきた用語</h3><div class="gl-chips">{recent}</div></div>' if recent else ''}
{f'<nav class="gl-jump" aria-label="50音">{jump}</nav>' if jump else ''}
<div id="gl-all">{lists or '<p class="empty">準備中です。毎日少しずつ増えていきます。</p>'}</div>"""
    write("/glossary/", page("暗号資産(仮想通貨)用語集|初心者向けにわかりやすく解説", body, ctx, path="/glossary/",
                             desc="ビットコイン、ステーキング、DeFiなど、暗号資産(仮想通貨)の用語を初心者向けにわかりやすく解説。ニュースに出てくる新しい言葉も毎日追加。"))


TAX_PATH = "/tools/crypto-tax/"


def build_tools(ctx):
    """仮想通貨の税金シミュレーター(総合課税と、2028年からの見込みの分離課税20%を比べる)。"""
    path = TAX_PATH
    brackets = [("195万円未満", "5%", "0円"), ("195万円以上330万円未満", "10%", "9万7,500円"),
                ("330万円以上695万円未満", "20%", "42万7,500円"), ("695万円以上900万円未満", "23%", "63万6,000円"),
                ("900万円以上1,800万円未満", "33%", "153万6,000円"), ("1,800万円以上4,000万円未満", "40%", "279万6,000円"),
                ("4,000万円以上", "45%", "479万6,000円")]
    rows = "".join(f"<tr><td>{a}</td><td>{b}</td><td>{c}</td></tr>" for a, b, c in brackets)
    ld = json.dumps([
        {"@context": "https://schema.org", "@type": "WebPage", "name": "仮想通貨の税金シミュレーター",
         "description": "暗号資産の利益にかかる税金を、今の総合課税と2028年からの見込みの分離課税20%で比較できる無料の計算ツール。",
         "url": f"{URL}{path}", "inLanguage": "ja"},
        {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "トップ", "item": f"{URL}/"},
            {"@type": "ListItem", "position": 2, "name": "税金シミュレーター", "item": f"{URL}{path}"}]},
    ], ensure_ascii=False)
    body = f"""<nav class="crumb"><a href="/">トップ</a><span>›</span><span>税金シミュレーター</span></nav>
<article class="post tool">
  <div class="kicker gold">TOOL</div>
  <h1>仮想通貨の税金シミュレーター</h1>
  <p class="tool-lead">暗号資産(仮想通貨)の利益にかかる税金の目安を計算します。<strong>今のルール(総合課税)</strong>と、<strong>2028年から始まる見込みの分離課税(20%)</strong>を並べて比べられます。入力した数字はこの画面の中だけで計算され、どこにも送信されません。</p>
  <p class="tool-season">2026年分の確定申告は<strong>2027年2月16日(火)〜3月15日(月)</strong>です。申告の流れは<a href="/guide/crypto-tax/">税金と確定申告ガイド</a>にまとめています。</p>

  <div class="calc" id="calc">
    <div class="calc-mode" role="group" aria-label="入力のしかた">
      <button type="button" class="on" data-mode="income">年収から(目安)</button>
      <button type="button" data-mode="taxable">課税所得から(正確)</button>
    </div>
    <label class="calc-f" data-for="income">給与の年収(額面)
      <span class="unit-in"><input type="number" id="c-income" inputmode="decimal" min="0" step="10" value="500"><em>万円</em></span></label>
    <label class="calc-f" data-for="taxable" hidden>課税される所得金額
      <small>源泉徴収票の「給与所得控除後の金額」から「所得控除の額の合計額」を引いた金額</small>
      <span class="unit-in"><input type="number" id="c-taxable" inputmode="decimal" min="0" step="10" value="300"><em>万円</em></span></label>
    <label class="calc-f">暗号資産の1年間の利益
      <small>売ったり、ほかの暗号資産と交換したりして確定した利益(手数料などを引いた後)</small>
      <span class="unit-in"><input type="number" id="c-gain" inputmode="decimal" step="10" value="100"><em>万円</em></span></label>

    <div class="calc-out" aria-live="polite">
      <p class="calc-base">課税所得<span id="o-basis"></span>: <b id="o-taxable">-</b> ・ 所得税の税率 <b id="o-rate">-</b></p>
      <div class="calc-cards">
        <div class="calc-card now"><span>今のルール(総合課税)</span><b id="o-now">-</b><small id="o-now-d"></small></div>
        <div class="calc-card future"><span>2028年〜の見込み(分離課税)</span><b id="o-sep">-</b><small>利益 × 20.315%</small></div>
      </div>
      <p class="calc-diff" id="o-diff"></p>
      <ul class="calc-notes" id="o-notes"></ul>
    </div>
  </div>

  <section class="gl-sec"><h2>計算のしくみ</h2>
  <p><strong>今のルール(総合課税)</strong>では、暗号資産の利益は「雑所得」として給与などと合算され、所得が多いほど税率が上がります。所得税(5〜45%)に、所得税額の2.1%(復興特別所得税など)と、住民税10%が加わります。このツールでは、暗号資産の利益があることで増える税金だけを計算しています。</p>
  <p><strong>分離課税</strong>では、ほかの所得と分けて一律20.315%(所得税15%・住民税5%と、所得税額の2.1%)になります。所得税率が5%や10%の方は、今のルールの方が税金が少なくなる場合があります。</p>
  </section>

  <section class="gl-sec"><h2>所得税の税率(速算表)</h2>
  <div class="table-wrap"><table class="info-table"><thead><tr><th>課税される所得金額</th><th>税率</th><th>控除額</th></tr></thead><tbody>{rows}</tbody></table></div>
  <p class="tool-small">所得税額 = 課税所得 × 税率 − 控除額。2027年からは復興特別所得税(1.1%)と防衛特別所得税(1%)の合計で、所得税額の2.1%という負担は変わりません。</p>
  </section>

  <section class="gl-sec"><h2>2028年からの分離課税のポイント</h2>
  <ul class="tool-list">
    <li>2026年3月に改正所得税法が成立。適用は、金融商品取引法の改正が施行された<strong>翌年の1月1日以後</strong>の売却からで、<strong>2028年1月からが有力</strong>です(まだ確定ではありません)。</li>
    <li>対象は、国内の登録業者を通じて売った暗号資産です。海外の取引所やDEX(分散型取引所)での売却は、今と同じ総合課税のままです。</li>
    <li>分離課税の分の損失は、3年間繰り越せるようになります。今のルールでは、損失を翌年に繰り越すことはできません。</li>
    <li>2026年・2027年の取引には、今のルール(総合課税)が使われます。</li>
  </ul>
  <p class="tool-small">詳しくは <a href="/guide/crypto-tax/">暗号資産の税金ガイド</a>、言葉の意味は用語集の <a href="/glossary/">「分離課税」「総合課税」「雑所得」</a> もどうぞ。</p>
  </section>

  <section class="gl-sec gl-caution"><h2>計算の前提と注意</h2>
  <ul class="tool-list">
    <li>この計算は<strong>目安</strong>です。実際の税額は、ほかの所得、各種控除、住民税の計算方法の違いなどで変わります。正確な金額は税務署や税理士にご確認ください。</li>
    <li>「年収から」の計算では、給与所得控除を法律の計算式で、社会保険料を年収の15%、基礎控除を62万円として課税所得を推定しています。所得が少ない方は基礎控除が上乗せされるため、実際の税金はこれより少なくなる場合があります。</li>
    <li>会社員で、給与以外の所得が年20万円以下なら、所得税の確定申告は不要です。ただし住民税の申告は必要です。</li>
  </ul>
  <p class="tool-small">参考: <a href="https://www.nta.go.jp/publication/pamph/shotoku/kakuteishinkokukankei/kasoutuka/index.htm" rel="noopener" target="_blank">国税庁「暗号資産等に関する税務上の取扱い」</a> ・ <a href="https://www.nta.go.jp/taxes/shiraberu/taxanswer/shotoku/1900.htm" rel="noopener" target="_blank">国税庁 No.1900</a> ・ <a href="https://www.fsa.go.jp/news/r7/sonota/20251226-2/01.pdf" rel="noopener" target="_blank">金融庁「令和8年度税制改正について」</a></p>
  </section>
  {share_bar("仮想通貨の税金シミュレーター", path)}
  {ad_block()}
</article>
<script>
(function () {{
  var B = [[1950000, .05, 0], [3300000, .10, 97500], [6950000, .20, 427500], [9000000, .23, 636000],
           [18000000, .33, 1536000], [40000000, .40, 2796000], [Infinity, .45, 4796000]];
  function itax(x) {{ x = Math.max(0, Math.floor(x / 1000) * 1000);
    for (var i = 0; i < B.length; i++) if (x < B[i][0]) return Math.max(0, x * B[i][1] - B[i][2]); }}
  function rate(x) {{ for (var i = 0; i < B.length; i++) if (x < B[i][0]) return B[i][1]; }}
  function kyuyoKojo(s) {{
    var k = s <= 1800000 ? 0 : s <= 3600000 ? s * .3 + 80000 : s <= 6600000 ? s * .2 + 440000 :
            s <= 8500000 ? s * .1 + 1100000 : 1950000;
    return Math.min(s, Math.max(690000, k)); }}
  function fromIncome(s) {{ return Math.max(0, s - kyuyoKojo(s) - s * .15 - 620000); }}
  function yen(v) {{ return Math.round(v).toLocaleString("ja-JP") + "円"; }}
  function man(v) {{ return (Math.round(v / 1000) / 10).toLocaleString("ja-JP") + "万円"; }}
  var $ = function (id) {{ return document.getElementById(id); }}, mode = "income";
  function num(id) {{ var v = parseFloat($(id).value); return isFinite(v) ? v * 10000 : 0; }}
  function calc() {{
    var T = mode === "income" ? fromIncome(num("c-income")) : Math.max(0, num("c-taxable"));
    var C = num("c-gain"), notes = [];
    $("o-basis").textContent = mode === "income" ? "の目安" : "";
    $("o-taxable").textContent = man(T);
    if (C <= 0) {{
      $("o-rate").textContent = Math.round(rate(T) * 100) + "%";
      $("o-now").textContent = "0円"; $("o-sep").textContent = "0円"; $("o-now-d").textContent = "";
      $("o-diff").textContent = "利益がない(マイナス)場合、暗号資産の税金はかかりません。";
      notes.push("今のルールでは、損失を給与などの所得と相殺したり、翌年に繰り越したりはできません。");
    }} else {{
      var inc = (itax(T + C) - itax(T)) * 1.021, res = C * .10, now = inc + res, sep = C * .20315;
      $("o-rate").textContent = Math.round(rate(T) * 100) + "%" + (rate(T + C) > rate(T) ? "→" + Math.round(rate(T + C) * 100) + "%" : "");
      $("o-now").textContent = yen(now);
      $("o-now-d").textContent = "所得税など " + yen(inc) + " + 住民税 " + yen(res) + "(利益の" + (now / C * 100).toFixed(1) + "%)";
      $("o-sep").textContent = yen(sep);
      var d = now - sep;
      $("o-diff").textContent = Math.abs(d) < 1 ? "どちらのルールでも、税金はほぼ同じです。" :
        d > 0 ? "分離課税になると、約" + yen(d) + "少なくなる計算です。" :
                "この所得なら、今のルールの方が約" + yen(-d) + "少ない計算です。";
      if (C <= 200000 && mode === "income")
        notes.push("会社員で給与以外の所得が年20万円以下なら、所得税の確定申告は不要です(住民税の申告は必要)。");
      if (d < 0) notes.push("所得税率が低い方は、一律20.315%の分離課税の方が負担が大きくなることがあります。");
    }}
    if (mode === "income") notes.push("課税所得は年収からの推定です。源泉徴収票があれば「課税所得から」の方が正確です。");
    $("o-notes").innerHTML = notes.map(function (n) {{ return "<li>" + n + "</li>"; }}).join("");
  }}
  document.querySelectorAll(".calc-mode button").forEach(function (b) {{
    b.addEventListener("click", function () {{
      mode = b.getAttribute("data-mode");
      document.querySelectorAll(".calc-mode button").forEach(function (x) {{ x.classList.toggle("on", x === b); }});
      document.querySelectorAll(".calc-f[data-for]").forEach(function (f) {{ f.hidden = f.getAttribute("data-for") !== mode; }});
      calc();
    }});
  }});
  ["c-income", "c-taxable", "c-gain"].forEach(function (id) {{ $(id).addEventListener("input", calc); }});
  calc();
}})();
</script>"""
    write(path, page("仮想通貨の税金シミュレーター|総合課税と2028年からの分離課税20%を比較", body, ctx, path=path,
                     desc="暗号資産(仮想通貨)の利益にかかる税金を無料で計算。今の総合課税(最大55%)と、2028年から始まる見込みの分離課税20.315%を年収・利益から比較できます。",
                     head_extra=f'<script type="application/ld+json">{ld}</script>'))


def build_static_pages(ctx):
    about = f"""<div class='page-head'><span>ABOUT</span><h1>このサイトについて</h1></div>
<div class="prose">
<p>{e(SITE)}({e(SITE_JA)})は、忙しい人が通勤中の3分で暗号資産(仮想通貨)の動きをつかめるよう、海外・国内の主要ニュースを3行に要約して届けるニュースサイトです。{e(UPDATE_TIMES)}。</p>
<h2 id="policy">編集方針</h2>
<ul>
<li>海外の主要メディアの報道をもとに、AIを使って日本語で要約しています。</li>
<li>宣伝記事・プレスリリース・「おすすめ銘柄」型の記事は掲載しません。</li>
<li>すべての記事に出典元を明記し、元記事へのリンクを掲載しています。</li>
<li>見出しで値動きを表す言葉は、実際の24時間変動率に基づいて使います(2〜5%:上昇・下落/5〜10%:急騰・急落/10%以上:暴騰・暴落)。</li>
<li>特定の銘柄の売買を勧めることはしません。</li>
<li>記事の画像は、無料で商用利用が認められた写真サイト(Pexels)の写真か、AIで生成したイメージです。人が写った写真や報道機関の写真は使いません。画像内の変動率は記事作成時点の実際の数値です。</li>
</ul>
<h2 id="ai">AIの使い方</h2>
<ul>
<li>AIが行うこと: ニュースの選別、日本語での要約(3行・詳しく)、見出し、用語の説明、イメージ画像の作成。</li>
<li>自動で確認していること: 見出しの値動きの表現を実際の価格データと照合、宣伝記事やプレスリリースの除外、同じニュースの重複掲載の防止、すべての記事への出典リンクの掲載。</li>
<li>元の報道にない数字や事実は書かないようAIに指示していますが、誤りが含まれる可能性があります。重要な判断の前には必ず元記事をご確認ください。</li>
</ul>
<h2 id="corrections">訂正の方針</h2>
<p>記事の内容に誤りが見つかった場合は、確認のうえ速やかに修正します。誤りにお気づきの際は、該当ページのURLを添えて<a href="/contact/">お問い合わせ</a>からお知らせください。</p>
<h2 id="data">データの出典</h2>
<ul>
<li>暗号資産の価格・時価総額・取引高: <a href="https://www.coingecko.com/" target="_blank" rel="noopener">CoinGecko</a></li>
<li>恐怖・強欲指数(Crypto Fear &amp; Greed Index): <a href="https://alternative.me/crypto/fear-and-greed-index/" target="_blank" rel="noopener">Alternative.me</a></li>
</ul>
<h2 id="operator">運営者情報</h2>
<table class="info-table">
<tr><th>サイト名</th><td>{e(SITE)}({e(SITE_JA)})</td></tr>
<tr><th>運営</th><td>{e(SITE)} 編集部</td></tr>
<tr><th>URL</th><td>{e(URL)}/</td></tr>
<tr><th>お問い合わせ</th><td><a href="/contact/">お問い合わせページ</a></td></tr>
</table>
<h2>広告について</h2>
<p>当サイトは広告およびアフィリエイトプログラムによる収益で運営しています。アフィリエイトリンクを含む記事には「PR」と表示します。</p>
<h2>免責事項</h2>
<p>当サイトの情報の正確性には注意を払っていますが、その内容を保証するものではありません。当サイトの情報を利用したことによる損害について、一切の責任を負いかねます。</p>
</div>"""
    privacy = f"""<div class='page-head'><span>PRIVACY</span><h1>プライバシーポリシー</h1></div>
<div class="prose">
<h2>広告の配信について</h2>
<p>当サイトでは第三者配信の広告サービスを利用しています。広告配信事業者は、ユーザーの興味に応じた広告を表示するためにCookieを使用することがあります。Cookieはブラウザの設定で無効にできます。</p>
<h2>アクセス解析について</h2>
<p>当サイトでは、サービス向上のためアクセス解析ツール(Cloudflare Web Analytics など)を利用する場合があります。データは匿名で収集され、個人を特定するものではありません。</p>
<h2>外部サービスについて</h2>
<p>価格表示のため、閲覧時にCoinGeckoのAPIへ接続します。表示モード(ライト/ダーク)の選択は、閲覧中のブラウザ内にのみ保存します。</p>
<h2>著作権について</h2>
<p>当サイトの要約記事は各出典元の報道を参考に独自に作成したものです。元記事の著作権は各出典元に帰属します。</p>
<p>制定日: {now_jst():%Y年%m月%d日}</p>
</div>"""
    contact_url = (cfg.get("contact_url") or "").strip()
    if contact_url:
        how = (f'<p>下のボタンからお問い合わせフォームを開いてください。内容を確認のうえ、必要に応じてご返信します。</p>'
               f'<p><a class="source-btn" href="{e(contact_url)}" target="_blank" rel="noopener">お問い合わせフォームを開く<span>↗</span></a></p>')
    elif X_ACCOUNT:
        how = (f'<p>現在、お問い合わせは X(旧Twitter)のダイレクトメッセージで受け付けています。</p>'
               f'<p><a class="source-btn" href="https://x.com/{e(X_ACCOUNT)}" target="_blank" rel="noopener">@{e(X_ACCOUNT)} にメッセージを送る<span>↗</span></a></p>')
    else:
        how = '<p>お問い合わせフォームは現在準備中です。</p>'
    contact = f"""<div class='page-head'><span>CONTACT</span><h1>お問い合わせ</h1></div>
<div class="prose">
<p>{e(SITE)} へのご意見・記事内容の誤りのご指摘・広告掲載などのご相談はこちらからお願いします。</p>
{how}
<h2>ご注意</h2>
<ul>
<li>個別の銘柄の売買や投資判断に関するご相談にはお答えできません。</li>
<li>記事の誤りのご指摘には、該当ページのURLを添えていただけると助かります。</li>
</ul>
</div>"""
    write("/contact/", page("お問い合わせ", contact, ctx, path="/contact/"))
    write("/about/", page("このサイトについて・運営者情報", about, ctx, path="/about/"))
    write("/privacy/", page("プライバシーポリシー", privacy, ctx, path="/privacy/"))
    nf = ("<div class='page-head'><span>404</span><h1>ページが見つかりません</h1></div>"
          "<p>お探しのページは移動または削除された可能性があります。</p><p><a href='/'>トップページへ戻る</a> ・ <a href='/search/'>ニュースを検索</a></p>")
    (PUBLIC_DIR / "404.html").write_text(page("ページが見つかりません", nf, ctx, noindex=True), encoding="utf-8")



# ---------------------------------------------------------------- 恐怖・強欲指数 / 半減期
FNG_PATH = "/market/fear-greed/"
HALVING_PATH = "/market/halving/"
FNG_CLS = {"extreme fear": "極度の恐怖", "fear": "恐怖", "neutral": "中立", "greed": "強欲", "extreme greed": "極度の強欲"}
FNG_ORDER = ["extreme fear", "fear", "neutral", "greed", "extreme greed"]
FNG_COL = {"extreme fear": "#d9434b", "fear": "#ee8a3a", "neutral": "#9aa3b2", "greed": "#5cbf87", "extreme greed": "#16a06a"}
FNG_CREDIT = ('<p class="src-credit">データ: <a href="https://alternative.me/crypto/fear-and-greed-index/" target="_blank" '
              'rel="noopener">Alternative.me「Crypto Fear &amp; Greed Index」</a>(1日1回更新)</p>')


def fng_cls_of(row):
    c = (row[2] if len(row) > 2 else "") or ""
    return c if c in FNG_CLS else None


def fng_line_svg(rows, w=640, h=200, pad=28):
    """推移の折れ線(0〜100)。背景に5つのゾーンの帯。"""
    if len(rows) < 2:
        return ""
    n = len(rows)
    x = lambda i: pad + (w - pad - 8) * i / (n - 1)
    y = lambda v: 8 + (h - 8 - 22) * (1 - v / 100)
    bands = ""
    for lo, hi, key in ((0, 25, "extreme fear"), (25, 45, "fear"), (45, 55, "neutral"), (55, 75, "greed"), (75, 100, "extreme greed")):
        bands += f'<rect x="{pad}" y="{y(hi):.1f}" width="{w - pad - 8}" height="{y(lo) - y(hi):.1f}" fill="{FNG_COL[key]}" opacity=".10"/>'
    grid = "".join(f'<text x="{pad - 6}" y="{y(v) + 4:.1f}" text-anchor="end" class="sv-axis">{v}</text>' for v in (0, 25, 50, 75, 100))
    pts = " ".join(f"{x(i):.1f},{y(r[1]):.1f}" for i, r in enumerate(rows))
    first, last = rows[0][0], rows[-1][0]
    labels = (f'<text x="{pad}" y="{h - 4}" class="sv-axis">{first[:4]}/{int(first[5:7])}/{int(first[8:])}</text>'
              f'<text x="{w - 8}" y="{h - 4}" text-anchor="end" class="sv-axis">{last[:4]}/{int(last[5:7])}/{int(last[8:])}</text>')
    lx, ly = x(n - 1), y(rows[-1][1])
    return (f'<svg class="fng-line" viewBox="0 0 {w} {h}" role="img" aria-label="恐怖・強欲指数の推移 {first}〜{last}" '
            f'xmlns="http://www.w3.org/2000/svg">{bands}{grid}<polyline points="{pts}" fill="none" class="sv-line" stroke-width="2"/>'
            f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="4" class="sv-dot"/>{labels}</svg>')


def fng_bars_svg(rows, w=640, h=150):
    """直近30日の棒グラフ(色はその日の分類)。"""
    if not rows:
        return ""
    n = len(rows)
    bw = (w - 16) / n
    out = ""
    for i, r in enumerate(rows):
        bh = (h - 30) * r[1] / 100
        col = FNG_COL.get(fng_cls_of(r) or "", "#9aa3b2")
        out += (f'<rect x="{8 + i * bw + 1:.1f}" y="{h - 20 - bh:.1f}" width="{max(bw - 2, 1):.1f}" height="{bh:.1f}" fill="{col}" rx="1.5">'
                f'<title>{r[0]} {r[1]}</title></rect>')
    first, last = rows[0][0], rows[-1][0]
    return (f'<svg class="fng-bars" viewBox="0 0 {w} {h}" role="img" aria-label="直近30日の恐怖・強欲指数" xmlns="http://www.w3.org/2000/svg">{out}'
            f'<text x="8" y="{h - 4}" class="sv-axis">{int(first[5:7])}/{int(first[8:])}</text>'
            f'<text x="{w - 8}" y="{h - 4}" text-anchor="end" class="sv-axis">{int(last[5:7])}/{int(last[8:])}</text></svg>')


def fng_jdate(d):
    return f"{int(d[:4])}年{int(d[5:7])}月{int(d[8:])}日"


def build_fear_greed(ctx):
    m = ctx.get("market") or {}
    hist = read_json(DATA_DIR / "fng_history.json", []) or []
    fng = m.get("fng") or {}
    if not hist and not fng:
        return False
    if hist:
        today_row = hist[-1]
    else:
        today_row = [fng["date"], int(fng["value"]), fng.get("cls") or ""]
    v, day = today_row[1], today_row[0]
    cls = fng_cls_of(today_row) or {"極度の恐怖": "extreme fear", "恐怖": "fear", "中立": "neutral",
                                     "強欲": "greed", "極度の強欲": "extreme greed"}[fng_label(v)]
    label = FNG_CLS[cls]
    by_day = {r[0]: r for r in hist}

    def ago(days):
        d = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")
        return by_day.get(d)
    tiles = ""
    for name, days in (("昨日", 1), ("1週間前", 7), ("1か月前", 30), ("1年前", 365)):
        r = ago(days)
        if r:
            c = fng_cls_of(r)
            tiles += (f'<div class="fg-tile"><span>{name}</span><b>{r[1]}</b>'
                      f'<em style="color:{FNG_COL.get(c or "", "#9aa3b2")}">{FNG_CLS.get(c, fng_label(r[1]))}</em></div>')
    # いまのゾーンが何日続いているか
    streak = 0
    for r in reversed(hist):
        if fng_cls_of(r) == cls:
            streak += 1
        else:
            break
    stats = ""
    year = [r for r in hist if r[0] > (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=365)).strftime("%Y-%m-%d")]
    if len(year) >= 30:
        hi = max(year, key=lambda r: r[1])
        lo = min(year, key=lambda r: r[1])
        avg = sum(r[1] for r in year) / len(year)
        avg30 = sum(r[1] for r in hist[-30:]) / len(hist[-30:])
        stats = f"""<table class="fg-table"><tbody>
<tr><th>直近30日の平均</th><td>{avg30:.0f}</td></tr>
<tr><th>直近1年の平均</th><td>{avg:.0f}</td></tr>
<tr><th>直近1年の最高</th><td>{hi[1]}({fng_jdate(hi[0])})</td></tr>
<tr><th>直近1年の最低</th><td>{lo[1]}({fng_jdate(lo[0])})</td></tr>
{f'<tr><th>「{label}」が続いている日数</th><td>{streak}日</td></tr>' if streak else ''}
</tbody></table>"""
    dist = ""
    classed = [r for r in hist if fng_cls_of(r)]
    if len(classed) >= 100:
        total = len(classed)
        bars = ""
        for k in FNG_ORDER:
            cnt = sum(1 for r in classed if r[2] == k)
            pct = cnt / total * 100
            bars += (f'<div class="fg-dist-row"><span>{FNG_CLS[k]}</span><div class="fg-dist-bar"><i style="width:{pct:.1f}%;background:{FNG_COL[k]}"></i></div>'
                     f'<b>{pct:.0f}%</b><small>{cnt:,}日</small></div>')
        dist = (f'<h2>これまでの分布({fng_jdate(classed[0][0])}〜)</h2>'
                f'<p>記録が残っている{total:,}日のうち、それぞれの分類だった日の割合です。</p><div class="fg-dist">{bars}</div>')
    charts = ""
    if len(hist) >= 30:
        charts += f'<h2>直近30日の動き</h2><div class="fg-chart">{fng_bars_svg(hist[-30:])}</div>'
    if len(year) >= 60:
        charts += f'<h2>直近1年の推移</h2><div class="fg-chart">{fng_line_svg(year)}</div>'
    if charts:
        charts += FNG_CREDIT
    gl = gl_link(ctx, "恐怖・強欲指数の用語解説", "恐怖・強欲指数", "恐怖強欲指数", "Fear & Greed Index")
    body = f"""<nav class="crumb"><a href="/">トップ</a><span>›</span><a href="/market/">相場</a></nav>
<div class='page-head'><span>FEAR &amp; GREED INDEX</span><h1>暗号資産の恐怖・強欲指数(今日の値と推移)</h1></div>
<p class="guide-intro">ビットコイン市場の「投資家の気分」を0〜100の数字で表した指標です。0に近いほど不安が強く(恐怖)、100に近いほど楽観的(強欲)とされます。毎日の値と、これまでの推移をまとめました。</p>
<section class="fg-now">
  <div class="fg-main">{fng_gauge(v)}<div class="fng-val"><b>{v}</b><span style="color:{FNG_COL[cls]}">{label}</span></div></div>
  <p class="fg-date">{fng_jdate(day)}の値</p>
  <div class="fg-tiles">{tiles}</div>
  {FNG_CREDIT}
</section>
{charts}
{stats and '<h2>数字で見る</h2>' + stats}
{dist}
<h2>恐怖・強欲指数とは</h2>
<p>米国のAlternative.meが毎日公表している指標で、ビットコインの市場心理を数字にしたものです。0〜24が「極度の恐怖」、100に近づくほど「極度の強欲」と分類されます。値が大きく下がっているときは不安が広がっている状態、大きく上がっているときは楽観が広がっている状態といえます。</p>
<h2>何から計算しているの?</h2>
<p>Alternative.meは、次の要素を組み合わせて計算していると説明しています。</p>
<ul class="fg-list">
<li><b>値動きの大きさ</b>(25%):最近の価格変動や下落の幅</li>
<li><b>勢いと取引量</b>(25%):取引の勢いと出来高</li>
<li><b>SNSの反応</b>(15%):ビットコインに関する投稿の量や反応</li>
<li><b>アンケート</b>(15%):現在は休止中</li>
<li><b>ドミナンス</b>(10%):暗号資産全体に占めるビットコインの割合</li>
<li><b>検索の動向</b>(10%):ビットコイン関連の検索の増え方</li>
</ul>
<h2>見るときの注意</h2>
<p>この指数は「今の市場の雰囲気」を表すもので、この先の値動きを予想するものではありません。「恐怖」が長く続くこともあれば、「強欲」のまま上昇が続くこともあります。売買の判断は、ご自身の状況やほかの情報もあわせて行ってください。当サイトは投資の助言をしていません。</p>
<div class="box learn-box"><h3>あわせて見る</h3><ul>
<li><a href="/market/">今日の市場と価格一覧</a></li>
<li><a href="{coin_url({"id": "bitcoin"})}">ビットコインの価格と最新ニュース</a></li>
{f'<li><a href="{HALVING_PATH}">ビットコイン半減期カウントダウン</a></li>' if HALVING_PATH in (ctx.get("live_paths") or set()) else ''}
</ul>{f'<p class="learn-gl">{gl}</p>' if gl and 'href' in gl else ''}</div>"""
    ld = {"@context": "https://schema.org", "@type": "WebPage", "name": "暗号資産の恐怖・強欲指数(今日の値と推移)",
          "url": f"{URL}{FNG_PATH}", "dateModified": m.get("updated") or now_jst().isoformat(timespec="minutes"),
          "publisher": {"@type": "Organization", "name": SITE, "url": URL}}
    write(FNG_PATH, page(f"恐怖・強欲指数(Fear & Greed Index)今日は{v}「{label}」|推移とグラフ", body, ctx, path=FNG_PATH,
                         desc=f"暗号資産(ビットコイン)の恐怖・強欲指数の今日の値は{v}({label})。昨日・1週間前との比較、30日と1年の推移グラフ、これまでの分布をまとめています。",
                         head_extra=ld_tag(ld, crumb_ld(("トップ", "/"), ("相場", "/market/"), ("恐怖・強欲指数", FNG_PATH)))))
    return True


HALVINGS = [  # (回, 日付, ブロック高, 前の報酬, 後の報酬)
    (1, "2012年11月28日", 210_000, "50", "25"),
    (2, "2016年7月9日", 420_000, "25", "12.5"),
    (3, "2020年5月11日", 630_000, "12.5", "6.25"),
    (4, "2024年4月20日", 840_000, "6.25", "3.125"),
]


def build_halving(ctx):
    ch = (ctx.get("market") or {}).get("chain") or {}
    if not ch.get("height"):
        return False
    h = int(ch["height"])
    nxt = (h // 210_000 + 1) * 210_000
    left = nxt - h
    done = (h - (nxt - 210_000)) / 210_000 * 100
    base = dt(ch["checked"])
    eta = base + timedelta(seconds=left * 600)
    avg = float(ch.get("avg_block_sec") or 600)
    eta_recent = base + timedelta(seconds=left * avg)
    n_next = nxt // 210_000
    reward_now = 50 / (2 ** (nxt // 210_000 - 1))
    reward_next = reward_now / 2
    fmt_r = lambda r: f"{r:.8f}".rstrip("0").rstrip(".")
    jd = lambda d: f"{d.year}年{d.month}月{d.day}日"
    rows = "".join(f"<tr><td>{n}回目</td><td>{d}</td><td>{b:,}</td><td>{p} → {q} BTC</td></tr>" for n, d, b, p, q in HALVINGS)
    rows += (f'<tr class="hv-next"><td>{n_next}回目(予想)</td><td>{jd(eta)}ごろ</td><td>{nxt:,}</td>'
             f'<td>{fmt_r(reward_now)} → {fmt_r(reward_next)} BTC</td></tr>')
    same = abs((eta_recent - eta).days) < 7
    pace = ("" if same else
            f'<p class="hv-pace">直近のブロックは平均約{avg / 60:.1f}分ごとに生まれています。このペースが続くと<b>{jd(eta_recent)}ごろ</b>になる計算です。</p>')
    body = f"""<nav class="crumb"><a href="/">トップ</a><span>›</span><a href="/market/">相場</a></nav>
<div class='page-head'><span>BITCOIN HALVING</span><h1>ビットコイン半減期カウントダウン</h1></div>
<p class="guide-intro">ビットコインの新しい発行ペースが半分になる「半減期」まで、あと何ブロック・何日かを自動で計算しています。サイトの更新(1日3回)のたびに最新のブロック高に合わせて計算し直します。</p>
<section class="hv-now">
  <p class="hv-label">次の半減期({n_next}回目)の予想日</p>
  <p class="hv-date">{jd(eta)}ごろ</p>
  <p class="hv-count" data-countdown="{eta.isoformat(timespec='minutes')}">あと約{max(0, (eta - base).days)}日</p>
  <div class="hv-bar" aria-label="今の期間の進み具合 {done:.1f}%"><i style="width:{done:.1f}%"></i></div>
  <div class="hv-nums">
    <div><span>今のブロック高</span><b>{h:,}</b></div>
    <div><span>半減期のブロック高</span><b>{nxt:,}</b></div>
    <div><span>残りブロック</span><b>{left:,}</b></div>
    <div><span>1ブロックの報酬</span><b>{fmt_r(reward_now)} → {fmt_r(reward_next)} BTC</b></div>
  </div>
  <p class="src-credit">ブロック高: {e(ch.get("source") or "mempool.space")}({fmt_time(ch["checked"])} 時点)。予想日は1ブロック10分として計算した目安で、実際の日付は前後します。</p>
  {pace}
</section>
<h2>半減期とは</h2>
<p>ビットコインは、取引の記録(ブロック)を新しく作った人(マイナー)に、報酬として新しいビットコインが発行される仕組みです。この報酬が<b>21万ブロックごとに半分</b>になるのが半減期です。1ブロックはおよそ10分で作られるので、約4年に1回やってきます。</p>
<p>半分になるのは「新しく発行されるビットコインの量」です。ビットコインの価格や、すでに持っているビットコインの数が半分になるわけではありません。</p>
<h2>これまでの半減期</h2>
<div class="tbl-wrap"><table class="hv-table"><thead><tr><th>回</th><th>日付</th><th>ブロック高</th><th>1ブロックの報酬</th></tr></thead><tbody>{rows}</tbody></table></div>
<p>発行の上限は約2,100万枚と決められていて、半減期をくり返しながら発行のペースがゆっくりになっていきます。</p>
<h2>半減期と価格の関係</h2>
<p>半減期は新しく出回るビットコインの量が減るできごとなので、毎回大きな注目を集めます。ただし、価格は需要や金利、規制など多くの要因で動くため、半減期のあとに価格が必ず上がる(または下がる)と決まっているわけではありません。当サイトは投資の助言をしていません。</p>
<div class="box learn-box"><h3>あわせて見る</h3><ul>
<li><a href="{coin_url({"id": "bitcoin"})}">ビットコインの価格と最新ニュース</a></li>
<li><a href="{FNG_PATH}">恐怖・強欲指数(今日の値と推移)</a></li>
<li><a href="/glossary/">暗号資産の用語集</a></li>
</ul></div>"""
    ld = {"@context": "https://schema.org", "@type": "WebPage", "name": "ビットコイン半減期カウントダウン",
          "url": f"{URL}{HALVING_PATH}", "dateModified": ch["checked"],
          "publisher": {"@type": "Organization", "name": SITE, "url": URL}}
    write(HALVING_PATH, page(f"ビットコイン半減期カウントダウン|次は{eta.year}年{eta.month}月ごろ(あと{left:,}ブロック)", body, ctx,
                             path=HALVING_PATH,
                             desc=f"ビットコインの次の半減期({n_next}回目)は{jd(eta)}ごろの見込み。今のブロック高{h:,}から残り{left:,}ブロック。これまでの半減期の日付と報酬、仕組みをやさしく解説。",
                             head_extra=ld_tag(ld, crumb_ld(("トップ", "/"), ("相場", "/market/"), ("半減期カウントダウン", HALVING_PATH)))))
    return True


# 記事の下に出す「あわせて読みたい」。記事の内容に合うページを最大3つ
LEARN_RULES = [
    (("分離課税",), ("/guide/crypto-separate-tax/", "20%分離課税はいつから?わかりやすく解説")),
    (("確定申告", "課税", "税金", "税制", "国税庁"), ("/guide/crypto-tax/", "仮想通貨の税金と確定申告ガイド")),
    (("確定申告", "課税", "税金", "税制", "利益"), (TAX_PATH, "税金シミュレーターで自分の税額を計算")),
    (("ステーブルコイン", "USDC", "USDT", "JPYC", "テザー"), ("/guide/stablecoin/", "ステーブルコインとは?種類と日本のルール")),
    (("ETF",), ("/guide/bitcoin-etf/", "ビットコインETFとは?")),
    (("半減期", "マイニング", "マイナー", "ハッシュレート"), (HALVING_PATH, "ビットコイン半減期カウントダウン")),
    (("恐怖", "強欲", "投資家心理", "センチメント", "市場心理"), (FNG_PATH, "恐怖・強欲指数(今日の値と推移)")),
    (("取引所", "口座", "金融庁", "登録"), ("/guide/how-to-choose-exchange/", "暗号資産取引所の選び方")),
]


def learn_links(a, ctx):
    text = " ".join([a["title"], " ".join(a.get("summary") or []), " ".join(a.get("detail") or []),
                     a.get("background") or "", a.get("why") or ""])
    guides_alive = ctx.get("guide_paths") or set()
    out = []
    coin = a.get("coin") or {}
    for c in (ctx.get("prices") or {}).get("coins", []):
        if coin and c["symbol"] == coin.get("symbol"):
            out.append((coin_url(c), f"{c['name']}の価格と最新ニュース"))
            break
    for words, (path, label) in LEARN_RULES:
        if len(out) >= 3:
            break
        if path.startswith("/guide/") and path not in guides_alive:
            continue
        if path in (FNG_PATH, HALVING_PATH) and path not in (ctx.get("live_paths") or set()):
            continue
        if any(w in text for w in words) and path not in [p for p, _ in out]:
            out.append((path, label))
    if (len(out) < 2 and a["category"] in ("market", "bitcoin", "altcoin") and FNG_PATH not in [p for p, _ in out]
            and FNG_PATH in (ctx.get("live_paths") or set())):
        out.append((FNG_PATH, "恐怖・強欲指数(今日の値と推移)"))
    if not out:
        return ""
    return ('<div class="box learn-box"><h3>あわせて読みたい</h3><ul>' +
            "".join(f'<li><a href="{p}">{e(l)}</a></li>' for p, l in out[:3]) + "</ul></div>")


def build_feeds(articles, briefings, terms=()):
    def u(loc, lastmod=None):
        lm = f"<lastmod>{lastmod}</lastmod>" if lastmod else ""
        return f"<url><loc>{URL}{loc}</loc>{lm}</url>"

    today = now_jst().isoformat(timespec="minutes")
    urls = [u("/", today), u("/market/", today), u("/briefing/", today), u("/about/"), u("/privacy/"),
            u("/contact/"), u("/guide/")]
    urls += [u(f"/guide/{g['slug']}/", g["updated"] or None) for g in load_guides(ROOT)]
    urls += [u(TAX_PATH, "2026-12-28")]
    urls += [u(p, today) for p in (FNG_PATH, HALVING_PATH) if (PUBLIC_DIR / p.strip("/") / "index.html").exists()]
    prices = read_json(DATA_DIR / "prices.json") or {}
    urls += [u(coin_url(c), today) for c in prices.get("coins", [])]
    weeklies = load_weeklies()
    if weeklies:
        urls += [u("/weekly/", weeklies[0]["created"])] + [u(weekly_url(w), w["created"]) for w in weeklies]
    urls += [u("/glossary/", today)] + [u(f"/glossary/{t['slug']}/", t.get("updated")) for t in terms]
    urls += [u(f"/category/{k}/", today) for k in CATS]
    urls += [u(article_url(a), a["added"]) for a in articles]
    urls += [u(briefing_url(b), b["created"]) for b in briefings]
    (PUBLIC_DIR / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(urls) + "</urlset>", encoding="utf-8")

    # Googleニュース用(直近48時間)
    cutoff = now_jst() - timedelta(hours=48)
    news = "".join(
        f"<url><loc>{URL}{article_url(a)}</loc><news:news><news:publication><news:name>{e(SITE)}</news:name>"
        f"<news:language>ja</news:language></news:publication><news:publication_date>{a['added']}</news:publication_date>"
        f"<news:title>{e(a['title'])}</news:title></news:news></url>"
        for a in articles if dt(a["added"]) >= cutoff)
    (PUBLIC_DIR / "sitemap-news.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">' + news + "</urlset>", encoding="utf-8")
    key = (cfg.get("indexnow_key") or "").strip()
    if re.fullmatch(r"[A-Za-z0-9-]{8,128}", key):   # IndexNow の確認用ファイル(このサイトの持ち主だと証明する)
        (PUBLIC_DIR / f"{key}.txt").write_text(key, encoding="utf-8")
    (PUBLIC_DIR / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nDisallow: /search/\nSitemap: {URL}/sitemap.xml\nSitemap: {URL}/sitemap-news.xml\n",
        encoding="utf-8")

    items = []
    for a in articles[:50]:
        src = image_src(a.get("image"))
        enc = f'<enclosure url="{e(abs_url(src))}" type="image/jpeg" length="0"/>' if src else ""
        items.append(
            f"<item><title>{e(a['title'])}</title><link>{URL}{article_url(a)}</link>"
            f"<guid>{URL}{article_url(a)}</guid><pubDate>{dt(a['added']).strftime('%a, %d %b %Y %H:%M:%S %z')}</pubDate>"
            f"<description>{e(' / '.join(a['summary']))}</description>{enc}</item>")
    (PUBLIC_DIR / "feed.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{e(SITE)}</title>'
        f"<link>{URL}/</link><description>{e(TAGLINE)}</description><language>ja</language>{''.join(items)}</channel></rss>",
        encoding="utf-8")


def write_article_redirects(dups):
    """同じ出来事の2本目以降として外した記事の古いURL → 残した記事へ転送(共有されたリンクが切れないように)。"""
    for a in dups:
        to = f"/news/{a['duplicate_of']}/"
        write(f"/news/{a['id']}/", f'<!doctype html><html lang="ja"><head><meta charset="utf-8">'
              f'<meta name="robots" content="noindex"><link rel="canonical" href="{URL}{to}">'
              f'<meta http-equiv="refresh" content="0; url={to}"><title>移動しました</title></head>'
              f'<body><p><a href="{to}">同じ出来事の記事へ移動しました</a></p></body></html>')


def main():
    articles = load_articles()
    dups = [a for a in articles if a.get("duplicate_of")]   # 同じ出来事の2本目以降(一覧・検索・地図には出さない)
    articles = [a for a in articles if not a.get("duplicate_of")]
    briefings = load_briefings()
    prices = read_json(DATA_DIR / "prices.json")
    for a in articles:  # 古い形式の記事にも対応
        if "coin" not in a:
            c = detect_coin(a["title"], prices["coins"] if prices else [])
            a["coin"] = {"symbol": c["symbol"], "name": c["name"], "change_24h": None} if c else None
    by_id = {a["id"]: a for a in articles}
    months = sorted({a["published"][:7] for a in articles}, reverse=True)
    week_ago = (now_jst() - timedelta(days=7)).isoformat()
    important = [a for a in articles if a.get("importance") == 3 and a["added"] >= week_ago]
    guides = load_guides(ROOT)
    terms = load_glossary()
    gl_by_word = {}
    for t in terms:
        for w in [t["word"]] + list(t.get("aliases") or []):
            gl_by_word.setdefault(norm(w), t["slug"])
    ctx = {"prices": prices, "market": read_json(DATA_DIR / "market.json"), "months": months, "briefings": briefings, "important": important, "guides": guides,
           "glossary": terms, "gl_by_word": gl_by_word, "gl_pairs": term_pairs(terms),
           "guide_paths": {f"/guide/{g['slug']}/" for g in guides}}
    mk = ctx["market"] or {}
    ctx["live_paths"] = ({FNG_PATH} if (mk.get("fng") or (DATA_DIR / "fng_history.json").exists()) else set()) | \
                        ({HALVING_PATH} if (mk.get("chain") or {}).get("height") else set())

    if PUBLIC_DIR.exists():
        shutil.rmtree(PUBLIC_DIR)
    PUBLIC_DIR.mkdir()
    for name in STATIC_FILES:
        if (ROOT / name).exists():
            shutil.copy(ROOT / name, PUBLIC_DIR / name)
        else:
            print(f"[warn] {name} が見つかりません(アップロード漏れ?)")
    if IMAGES_DIR.exists() and not IMG_BASE:
        shutil.copytree(IMAGES_DIR, PUBLIC_DIR / "img", ignore=shutil.ignore_patterns(".gitkeep"))

    build_home(articles, ctx)
    for key, name in CATS.items():
        build_list_pages([a for a in articles if a["category"] == key], f"/category/{key}/",
                         name, "CATEGORY", f"{name}に関する最新の暗号資産ニュースを3行で要約。", ctx)
    for m in months:
        build_list_pages([a for a in articles if a["published"].startswith(m)], f"/archive/{m}/",
                         f"{m[:4]}年{int(m[5:])}月のニュース", "ARCHIVE",
                         f"{m[:4]}年{int(m[5:])}月の暗号資産ニュース一覧。", ctx)
    for i, a in enumerate(articles):
        related = [r for r in articles if r["category"] == a["category"] and r["id"] != a["id"]][:4]
        newer = articles[i - 1] if i > 0 else None
        older = articles[i + 1] if i + 1 < len(articles) else None
        build_article(a, related, newer, older, ctx)
    build_briefings(briefings, by_id, ctx)
    build_market(articles, ctx)
    build_coins(articles, ctx)
    build_fear_greed(ctx)
    build_halving(ctx)
    write_article_redirects(dups)
    build_search(articles, ctx)
    weeklies = load_weeklies()
    build_weekly(weeklies, by_id, ctx)
    build_share_kit(articles, briefings, ctx, weeklies)
    build_guides(guides, ctx)
    build_glossary(terms, articles, ctx)
    build_tools(ctx)
    build_static_pages(ctx)
    build_feeds(articles, briefings, terms)

    n = sum(1 for f in PUBLIC_DIR.rglob("*") if f.is_file())
    print(f"サイトを作成しました: 記事 {len(articles)} 件 / ファイル {n} 個")
    if n > 18000:
        print("[注意] ファイル数が Cloudflare Pages 無料枠の上限(20,000)に近づいています。README の「容量が増えたら」を参照。")


if __name__ == "__main__":
    main()
