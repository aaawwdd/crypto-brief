"""
ニュースを集めて、AIで日本語の3行要約と画像を作り、content/ に保存する。

使い方:
  python update.py          本番(GEMINI_API_KEY が必要)
  python update.py --demo   通信なしでサンプル記事を作る(見た目の確認用)

終了コード: 0=成功 / 3=AI要約に失敗(価格だけ更新。GitHubからメールで通知される)
"""
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

sys.path.insert(0, os.path.dirname(__file__))
from common import (BRIEFING_DIR, CONTENT_DIR, DATA_DIR, JST, load_articles,  # noqa: E402
                    load_config, now_jst, read_json, write_json)
import glossary  # noqa: E402
import weekly  # noqa: E402
from headline import check_against_price, enforce_headline_rules  # noqa: E402
from visuals import detect_coin, is_price_story  # noqa: E402
import imagegen  # noqa: E402

UA = "Mozilla/5.0 (compatible; crypto-brief-bot/1.0)"
SEEN_PATH = DATA_DIR / "seen.json"
PRICES_PATH = DATA_DIR / "prices.json"
MAX_AGE_HOURS = 36   # これより古いニュースは扱わない
TRANSIENT_CODES = (429, 500, 502, 503, 504)   # 時間が経てば直るエラー
FAIL_PATH = DATA_DIR / "ai_failures.json"     # 連続失敗の回数
ALERT_AFTER = 3                               # この回数(=約1日)続けて失敗したら知らせる


# 日本国内のニュース源。公的機関の発表は暗号資産関連のキーワードで絞り込む
JAPAN_FEEDS = [
    {"name": "金融庁", "url": "https://www.fsa.go.jp/fsaNewsListAll_rss2.xml", "official": True, "japan": True,
     "fetch_page": True, "max_age_hours": 168,
     "keywords": ["暗号資産", "仮想通貨", "ステーブルコイン", "電子決済手段", "ブロックチェーン", "Web3", "NFT", "トークン"]},
    {"name": "Cointelegraph", "url": "https://cointelegraph.com/rss/tag/japan", "japan": True, "max_age_hours": 168},
]


class AIError(Exception):
    def __init__(self, msg, transient=False):
        super().__init__(msg)
        self.transient = transient   # True = Google側の混雑など、時間が経てば直るもの


# ---------------------------------------------------------------- 通信
def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def http_post_json(url, payload, headers, timeout=120):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ---------------------------------------------------------------- RSS
def clean_text(s, limit=600):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def parse_date(s):
    if not s:
        return now_jst()
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return now_jst()
    if d.tzinfo is None:
        d = d.replace(tzinfo=JST)
    return d.astimezone(JST)


CONTENT_ENCODED = "{http://purl.org/rss/1.0/modules/content/}encoded"


def norm_link(url):
    """広告用の印(utm_ など)や # 以降を除いたリンク。同じ記事を2回載せないために使う。"""
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
    try:
        u = urlsplit(url.strip())
    except ValueError:
        return url
    q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not k.lower().startswith(("utm_", "ref"))]
    return urlunsplit((u.scheme, u.netloc.lower(), u.path.rstrip("/") or "/", urlencode(q), ""))


def fetch_feed(feed):
    """RSS 2.0 と Atom の両方に対応。"""
    root = None
    for attempt in (1, 2):
        try:
            root = ET.fromstring(http_get(feed["url"]))
            break
        except urllib.error.HTTPError as e:
            if e.code in TRANSIENT_CODES and attempt == 1:   # 一時的な断り(429 など)は少し待って1回だけ
                wait = 20
                try:
                    wait = min(60, max(5, int(e.headers.get("Retry-After") or 20)))
                except (TypeError, ValueError):
                    pass
                print(f"[info] {feed['name']} が混んでいます({e.code})。{wait}秒待ってやり直します")
                time.sleep(wait)
                continue
            print(f"[warn] {feed['name']} を取得できませんでした: {e}")
            return []
        except (urllib.error.URLError, ET.ParseError, TimeoutError, OSError) as e:
            print(f"[warn] {feed['name']} を取得できませんでした: {e}")
            return []
    if root is None:
        return []
    items = []
    atom = "{http://www.w3.org/2005/Atom}"
    for it in root.iter("item"):
        items.append({
            "title": clean_text(it.findtext("title"), 200),
            "link": (it.findtext("link") or "").strip(),
            "desc": clean_text(it.findtext("description")),
            # 全文を配信しているサイトもある(元記事ページが読めない時の予備)
            "full": clean_text(it.findtext(CONTENT_ENCODED) or it.findtext("description"), 4000),
            "date": parse_date(it.findtext("pubDate")),
            "source": feed["name"],
        })
    for it in root.iter(atom + "entry"):
        link_el = it.find(atom + "link")
        items.append({
            "title": clean_text(it.findtext(atom + "title"), 200),
            "link": link_el.get("href", "") if link_el is not None else "",
            "desc": clean_text(it.findtext(atom + "summary") or it.findtext(atom + "content")),
            "full": clean_text(it.findtext(atom + "content") or it.findtext(atom + "summary"), 4000),
            "date": parse_date(it.findtext(atom + "updated") or it.findtext(atom + "published")),
            "source": feed["name"],
        })
    items = [i for i in items if i["title"] and i["link"].startswith("http")]
    kws = feed.get("keywords")
    if kws:
        items = [i for i in items if any(k.lower() in (i["title"] + i["desc"]).lower() for k in kws)]
    for i in items:
        i["official"] = bool(feed.get("official"))
        i["japan"] = bool(feed.get("japan"))
        i["fetch_page"] = bool(feed.get("fetch_page"))
    return items


def fetch_page_text(url, limit=1500):
    """公的機関の発表ページ本文を少しだけ読む(RSS に概要が無いため)。"""
    try:
        raw = http_get(url, timeout=20)
    except (urllib.error.URLError, TimeoutError, OSError):
        return ""
    for enc in ("utf-8", "cp932", "euc-jp"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return ""
    text = re.sub(r"(?is)<(script|style|nav|header|footer)[^>]*>.*?</\1>", " ", text)
    return clean_text(text, limit)


def pick_new_items(cfg, seen):
    """各ソースの新着を集め、日本のニュースを優先しつつ、ソースが偏らないよう交互に選ぶ。"""
    feeds = list(cfg["feeds"]) + list(cfg.get("japan_feeds", JAPAN_FEEDS))
    now = now_jst()
    per_feed, japan = [], []
    for feed in feeds:
        oldest = now - timedelta(hours=feed.get("max_age_hours", MAX_AGE_HOURS))
        items = [i for i in fetch_feed(feed) if norm_link(i["link"]) not in seen and i["date"] >= oldest]
        items.sort(key=lambda i: i["date"], reverse=True)
        (japan if feed.get("japan") else per_feed).append(items)
        print(f"  {feed['name']}{'(日本)' if feed.get('japan') else ''}: 新着 {len(items)} 件")

    limit = cfg["max_articles_per_run"] + 4    # AIが重複や宣伝を除くので少し多めに
    picked, keys = [], set()

    def take(it):
        key = re.sub(r"\W", "", it["title"].lower())[:60]
        if key in keys or any(p["link"] == it["link"] for p in picked):
            return
        keys.add(key)
        if it.get("fetch_page") and not it["desc"]:
            it["desc"] = fetch_page_text(it["link"])
        picked.append(it)

    # 日本のニュースを最大2件まで先に確保
    jp = sorted([i for items in japan for i in items], key=lambda i: i["date"], reverse=True)
    for it in jp:
        if sum(1 for p in picked if p.get("japan")) >= 2:
            break
        take(it)
    while len(picked) < limit and any(per_feed):
        for items in per_feed:
            if items and len(picked) < limit:
                take(items.pop(0))
    return picked


# ---------------------------------------------------------------- 価格
def downsample(vals, n=42):
    """7日分(約168点)を42点(4時間ごと)に間引く。"""
    vals = [v for v in vals if isinstance(v, (int, float))]
    if len(vals) <= n:
        return [float(f"{v:.6g}") for v in vals]
    step = (len(vals) - 1) / (n - 1)
    return [float(f"{vals[round(i * step)]:.6g}") for i in range(n)]


def fetch_prices(cfg):
    ids = ",".join(c["id"] for c in cfg["coins"])
    key = os.environ.get("COINGECKO_API_KEY")
    suffix = f"&x_cg_demo_api_key={key}" if key else ""
    by_id = {}
    try:   # 現在値・24h変動・7日間の推移(チャート用)をまとめて取得
        rows = json.loads(http_get("https://api.coingecko.com/api/v3/coins/markets?vs_currency=jpy"
                                   f"&ids={ids}&sparkline=true&price_change_percentage=24h,7d{suffix}"))
        for r in rows:
            spark = downsample(((r.get("sparkline_in_7d") or {}).get("price")) or [])
            jpy = r.get("current_price")
            if len(spark) >= 2 and jpy and spark[-1] and jpy / spark[-1] > 30:   # 7日推移はドル建てで返るので円に直す
                spark = [float(f"{v * jpy / spark[-1]:.6g}") for v in spark]
            stats = {k: r.get(k) for k in ("market_cap", "market_cap_rank", "total_volume", "high_24h", "low_24h",
                                            "ath", "ath_change_percentage", "ath_date", "circulating_supply", "max_supply")}
            stats["change_7d"] = r.get("price_change_percentage_7d_in_currency")
            by_id[r["id"]] = {"jpy": jpy, "change": r.get("price_change_percentage_24h"), "spark": spark,
                              "stats": {k: v for k, v in stats.items() if v is not None}}
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError, OSError, KeyError, TypeError) as e:
        print(f"[warn] 価格(チャート用)を取得できませんでした: {e}")
    if not by_id:  # 予備: 現在値だけ取る
        try:
            raw = json.loads(http_get("https://api.coingecko.com/api/v3/simple/price"
                                      f"?ids={ids}&vs_currencies=jpy&include_24hr_change=true{suffix}"))
            by_id = {k: {"jpy": v.get("jpy"), "change": v.get("jpy_24h_change"), "spark": []} for k, v in raw.items()}
        except (urllib.error.URLError, json.JSONDecodeError, TimeoutError, OSError) as e:
            print(f"[warn] 価格を取得できませんでした: {e}")
            return read_json(PRICES_PATH)
    coins = []
    for c in cfg["coins"]:
        d = by_id.get(c["id"])
        if d and d.get("jpy") is not None:
            coins.append({**c, "jpy": d["jpy"], "change_24h": round(d.get("change") or 0, 2), "spark": d["spark"],
                          **({"stats": d["stats"]} if d.get("stats") else {})})
    if not coins:
        return read_json(PRICES_PATH)
    return {"updated": now_jst().isoformat(timespec="minutes"), "coins": coins}


MARKET_PATH = DATA_DIR / "market.json"
FNG_HISTORY_PATH = DATA_DIR / "fng_history.json"   # 恐怖・強欲指数の全期間 [[日付, 値, 分類], ...] 古い順
HALVING_EVERY = 210_000                               # ビットコインの半減期はこのブロック数ごと


def fetch_market(cfg):
    """「今日の市場」用: 恐怖・強欲指数(Alternative.me)と、暗号資産全体の時価総額など(CoinGecko)。
    取れなかった項目は前回の値を残す。"""
    old = read_json(MARKET_PATH, {}) or {}
    out = dict(old)
    try:
        d = json.loads(http_get("https://api.alternative.me/fng/?limit=8"))["data"]
        vals = [int(x["value"]) for x in d]
        out["fng"] = {"value": vals[0], "prev": vals[1] if len(vals) > 1 else None,
                      "week": vals[7] if len(vals) > 7 else None,
                      "cls": (d[0].get("value_classification") or "").lower() or None,
                      "date": datetime.fromtimestamp(int(d[0]["timestamp"]), JST).strftime("%Y-%m-%d")}
    except Exception as e:   # 外部サービスの不具合でニュース更新を止めない
        print(f"[warn] 恐怖・強欲指数を取得できませんでした: {e}")
    try:   # 全期間の推移(恐怖・強欲指数のページ用)。1日1回だけ取り直す
        hist = read_json(FNG_HISTORY_PATH, []) or []
        today_fng = (out.get("fng") or {}).get("date")
        if not hist or (today_fng and hist[-1][0] != today_fng):
            d = json.loads(http_get("https://api.alternative.me/fng/?limit=0"))["data"]
            rows = {}
            for x in d:
                day = datetime.fromtimestamp(int(x["timestamp"]), JST).strftime("%Y-%m-%d")
                rows[day] = [day, int(x["value"]), (x.get("value_classification") or "").lower()]
            if len(rows) > 30:
                write_json(FNG_HISTORY_PATH, [rows[k] for k in sorted(rows)])
    except Exception as e:
        print(f"[warn] 恐怖・強欲指数の推移を取得できませんでした: {e}")
    try:   # ビットコインのブロック高(半減期カウントダウン用)
        tip = int(http_get("https://mempool.space/api/blocks/tip/height").decode().strip())
        avg = 600.0
        try:
            da = json.loads(http_get("https://mempool.space/api/v1/difficulty-adjustment"))
            if 300_000 <= float(da.get("timeAvg") or 0) <= 1_200_000:   # ミリ秒。極端な値は使わない
                avg = float(da["timeAvg"]) / 1000
        except Exception:
            pass
        out["chain"] = {"height": tip, "avg_block_sec": round(avg, 1), "source": "mempool.space",
                        "checked": now_jst().isoformat(timespec="minutes")}
    except Exception as e:
        try:
            tip = int(http_get("https://blockchain.info/q/getblockcount").decode().strip())
            out["chain"] = {"height": tip, "avg_block_sec": 600.0, "source": "blockchain.com",
                            "checked": now_jst().isoformat(timespec="minutes")}
        except Exception as e2:
            print(f"[warn] ブロック高を取得できませんでした: {e} / {e2}")
    try:
        key = os.environ.get("COINGECKO_API_KEY")
        g = json.loads(http_get("https://api.coingecko.com/api/v3/global" + (f"?x_cg_demo_api_key={key}" if key else "")))["data"]
        out["global"] = {"market_cap_jpy": g["total_market_cap"]["jpy"], "volume_jpy": g["total_volume"]["jpy"],
                         "btc_dominance": round(g["market_cap_percentage"]["btc"], 2),
                         "eth_dominance": round(g["market_cap_percentage"].get("eth", 0), 2),
                         "change_24h": round(g.get("market_cap_change_percentage_24h_usd") or 0, 2)}
    except Exception as e:
        print(f"[warn] 市場全体のデータを取得できませんでした: {e}")
    if out != old:
        out["updated"] = now_jst().isoformat(timespec="minutes")
        write_json(MARKET_PATH, out)
    return out


# ---------------------------------------------------------------- 記事本文
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def _ld_article_body(html_text):
    """ニュースサイトの多くは検索エンジン向けに本文(articleBody)を埋め込んでいる。"""
    for block in re.findall(r'(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html_text):
        try:
            data = json.loads(block.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        stack = [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack.extend(d)
            elif isinstance(d, dict):
                body = d.get("articleBody")
                if isinstance(body, str) and len(body) >= 300:
                    return clean_text(body, 4000)
                stack.extend(v for v in d.values() if isinstance(v, (dict, list)))
    return ""


def _paragraphs(scope):
    paras = [clean_text(p, 2000) for p in re.findall(r"(?is)<p[^>]*>(.*?)</p>", scope)]
    return "\n".join(p for p in paras if len(p) >= 40 and "cookie" not in p.lower())


def fetch_article_text(url, limit=4000):
    """元記事の本文を読む。サイトには載せず、AIが正確に要約するための材料にだけ使う。
    戻り値: (本文, 読めなかった理由)"""
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": BROWSER_UA, "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9,ja;q=0.8"})
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read(3_000_000)
    except urllib.error.HTTPError as e:
        return "", f"HTTP {e.code}"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        return "", f"接続エラー {str(e)[:60]}"
    html_text = raw.decode("utf-8", "ignore")
    text = _ld_article_body(html_text)
    if len(text) < 300:
        html_text = re.sub(r"(?is)<(script|style|noscript|svg|nav|header|footer|aside|form)[^>]*>.*?</\1>", " ", html_text)
        arts = re.findall(r"(?is)<article[^>]*>(.*?)</article>", html_text)
        text = _paragraphs(max(arts, key=len)) if arts else ""
        if len(text) < 300:                       # <article> が無い・小さいサイトはページ全体から
            text = _paragraphs(html_text)
    text = text[:limit]
    return (text, "") if len(text) >= 300 else ("", "本文が見つからない")


# ---------------------------------------------------------------- AI要約
PROMPT = """あなたは日本の暗号資産ニュースサイト「{site}」の編集者です。
忙しい日本の会社員が通勤中に読む、短くて信頼できるニュース要約を作ります。

# 現在の価格(24時間変動率)
{prices}

# 選別(とても重要)
次のものは "skip": true にして要約しない:
- 宣伝・プレスリリース・スポンサー記事、「今買うべきコイン○選」「価格予想」のような記事
- 下の「最近掲載した記事」と同じ出来事を扱うもの、または今回の候補同士で重複するもの(良い方だけ残す)
- 日本の読者にとって価値が低いもの
- 暗号資産・ブロックチェーンに直接関係しない一般の経済ニュース(雇用・物価だけの話など。暗号資産の値動きや規制への影響が記事の中心なら残す)
残す記事は最大 {limit} 本。

# 日本のニュースの扱い(重要)
- 候補に【日本】と付いたものは日本に関するニュース。内容に価値があれば優先して残し、category は "japan" にする
- 【公的機関】(金融庁など)の発表は宣伝扱いせず、暗号資産に関係があれば残す。役所の硬い表現は、一般の人にわかる言葉に言い換える
- 日本語の元記事・発表文は、文章をそのまま使わず必ず自分の言葉で要約する

# 見出しの強さのルール(必ず守る)
値動きを表す言葉は、上の実際の変動率に合わせること。
- 2%未満: 「横ばい」「小動き」 / 2〜5%: 「上昇」「下落」 / 5〜10%: 「急騰」「急落」 / 10%以上: 「暴騰」「暴落」
価格に触れないニュースでは値動きの言葉を使わない。
元記事の数字が「今の24時間」以外の動き(前日・一時的・1週間など)の時は、見出しに期間を必ず書く。
  例:「ビットコイン、前日に8%反発」「イーサリアム、1週間で10%高」。今の変動と向きが逆なら、数字は見出しに入れない

# 見出しのコツ
- 30文字前後。数字・疑問形・【速報】などで興味を引く
  例:「ビットコイン、1日で7%急落 どこまで下がる?」「仮想通貨の税金20%へ 結局いつから?」
- 禁止: 売買を勧める表現(今すぐ買え、買い時、売り時)、断定的な予想(確実、必ず)、事実と違う誇張

# 要約のルール
- "summary": 3行。1行40〜60文字。体言止めや「〜した」で簡潔に
- "why": なぜ重要かを1文(60文字以内)。忙しい読者が「自分に関係ある」と分かる一言
- "term": 記事に出てくる、初心者がつまずきそうな用語を原則1つ選ぶ {{"word": "用語", "meaning": "40文字以内の説明"}}。本当に該当しない時だけ null
- 元記事の文章をそのまま訳さず、自分の言葉でまとめる。元の情報にない数字や事実を足さない
- "importance": 1〜3(3=市場全体や日本の規制に関わる大ニュース、1=小さな話題)

# 詳しい要約のルール(とても重要)
- "detail": その候補に「本文」がある場合だけ、本文の内容を使って3〜4段落・合計300〜500文字で詳しく要約する(段落ごとに1つの文字列)。本文が「(取得できず)」の候補は必ず [] にする
- 本文にない数字・事実・人物の発言は絶対に書かない。長い引用はせず、自分の言葉で書く
- "background": この出来事に至った経緯と、日本の読者・投資家への影響を2〜3文(150文字以内)。"why" と同じことを繰り返さない。一般的な知識で補ってよいが、不確かなことは書かない
- "key_figure": 記事の核心を表す数字が本文か概要にはっきり書かれていれば {{"value": "96億", "unit": "ドル", "label": "2026年のハッキング被害額"}}(label は20文字以内)。なければ null。数字は元の情報どおりに書く。key_figure の数字は summary か detail にも同じ値で必ず書く(書けないなら null)

# 画像の指示 "image_prompt"(英語)
記事の内容を象徴する、報道写真風のシーンを英語で1文。
- 実在の人物名・人物・顔は絶対に入れない(物・建物・風景・抽象で表現する)
- 文字・数字・ロゴ・旗の細部は入れない
- 画面・モニター・チャート・看板・書類・新聞・紙幣など、文字や数字が写り込みやすい物は入れない(物の形・光・建物・風景で表現する)
- 例: "a stack of gold coins on a dark marble desk with soft warm lights in the background"

# 写真の検索語 "photo_query"(英語)
無料の写真サイトで探す言葉を英語2〜4語で。物・建物・街・風景にする(人は入れない)。例: "tokyo skyline night", "bitcoin coin", "courthouse columns"

# 出力(JSONのみ)
{{
  "articles": [
    {{"index": 元の番号, "skip": false, "title": "興味を引く見出し", "plain_title": "事実だけの落ち着いた見出し(予備)",
      "summary": ["1行目", "2行目", "3行目"], "detail": ["段落1", "段落2", "段落3"], "background": "…",
      "key_figure": null, "why": "…", "term": {{"word": "…", "meaning": "…"}}, "importance": 2,
      "category": {categories} のどれか1つ, "tags": ["最大3つ"], "image_prompt": "…", "photo_query": "…"}}
  ],
  "briefing": {{"headline": "今回のまとめの見出し(30文字前後)", "lines": ["全体の流れを3行で", "", ""]}}
}}

# 最近掲載した記事(重複チェック用)
{recent}

# 今回の候補
{news}
"""


def format_prices(prices):
    if not prices:
        return "(取得できず。値動きの言葉は使わないこと)"
    return "\n".join(f"- {c['name']}({c['symbol']}): {c['jpy']:,.0f}円 / {c['change_24h']:+.2f}%"
                     for c in prices["coins"])


def summarize_with_gemini(cfg, items, prices):
    recent = "\n".join(f"- {a['original_title']} / {a['title']}" for a in load_articles()[:60]
                       if not a.get("duplicate_of")) or "(なし)"
    def mark(it):
        return ("【日本】" if it.get("japan") else "") + ("【公的機関】" if it.get("official") else "")
    news = "\n\n".join(
        f"[{n}] {mark(it)}{it['title']}\n出典: {it['source']}\n概要: {it['desc'] or '(なし)'}\n"
        f"本文: {(it.get('body') or '(取得できず)')[:3000]}"
        for n, it in enumerate(items))
    prompt = PROMPT.format(site=cfg["site_name"], prices=format_prices(prices), news=news, recent=recent,
                           limit=cfg["max_articles_per_run"], categories=list(cfg["categories"].keys()))
    return gemini_json(cfg, prompt)


def gemini_json(cfg, prompt, waits=(0, 30, 90), temperature=0.6):
    """Gemini に頼んで JSON を受け取る。混雑時は待ってやり直し、だめなら予備モデルで1回。"""
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise AIError("GEMINI_API_KEY が設定されていません。README の手順を確認してください。")
    primary = os.environ.get("GEMINI_MODEL") or cfg.get("gemini_model", "gemini-3.5-flash-lite")
    backup = cfg.get("gemini_fallback_model", "gemini-3.1-flash-lite")
    payload = {"contents": [{"parts": [{"text": prompt}]}],
               "generationConfig": {"responseMimeType": "application/json", "temperature": temperature}}

    def call(model):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        res = http_post_json(url, payload, {"x-goog-api-key": key})
        return json.loads(res["candidates"][0]["content"]["parts"][0]["text"])

    # 混雑(503)や一時的な制限(429)はよくあるので、待ってやり直す
    last = ""
    for attempt, wait in enumerate(waits, 1):
        if wait:
            print(f"  {wait}秒待ってやり直します…({attempt}/{len(waits)}回目)")
            time.sleep(wait)
        try:
            return call(primary)
        except urllib.error.HTTPError as e:
            last = f"Gemini API エラー {e.code}: {e.read().decode('utf-8', 'ignore')[:300]}"
            if e.code not in TRANSIENT_CODES:
                raise AIError(last)                      # キーや設定の問題 → すぐ知らせる
            print(f"[info] Gemini が混雑しています({e.code})")
        except (urllib.error.URLError, TimeoutError, OSError, KeyError, IndexError, json.JSONDecodeError) as e:
            last = f"Gemini との通信に失敗: {e}"
            print(f"[info] {last}")

    # 予備のモデルで1回だけ試す(予備が使えなくても、それだけでは知らせない)
    if backup and backup != primary:
        print(f"[info] 予備のモデル {backup} で試します")
        try:
            return call(backup)
        except urllib.error.HTTPError as e:
            print(f"[info] 予備モデルも使えませんでした({e.code})")
        except (urllib.error.URLError, TimeoutError, OSError, KeyError, IndexError, json.JSONDecodeError) as e:
            print(f"[info] 予備モデルも使えませんでした: {e}")
    raise AIError(last, transient=True)


IMAGE_CHECK_PROMPT = """この画像に、読める文字・数字・ロゴ・看板の文字・画面の表示・旗の模様のどれかが写っていますか。
にじんだ文字や、文字のように見える模様も「写っている」とします。JSONだけで答えてください: {"has_text": true か false, "what": "写っているもの(短く)"}"""


def image_has_text(cfg, img):
    """True: 文字などが写っている / False: 写っていない / None: 確かめられなかった(その時は画像を使う)"""
    key = os.environ.get("GEMINI_API_KEY")
    if not key or img is None:
        return None
    import base64
    import io as _io
    buf = _io.BytesIO()
    img.convert("RGB").resize((768, int(768 * img.height / img.width))).save(buf, "JPEG", quality=85)
    payload = {"contents": [{"parts": [{"text": IMAGE_CHECK_PROMPT},
                                       {"inline_data": {"mime_type": "image/jpeg",
                                                        "data": base64.b64encode(buf.getvalue()).decode()}}]}],
               "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
    model = os.environ.get("GEMINI_MODEL") or cfg.get("gemini_model", "gemini-3.5-flash-lite")
    try:
        res = http_post_json(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                             payload, {"x-goog-api-key": key}, timeout=60)
        ans = json.loads(res["candidates"][0]["content"]["parts"][0]["text"])
        if ans.get("has_text"):
            print(f"  [画像の点検] 文字などが写っています: {str(ans.get('what'))[:60]}")
        return bool(ans.get("has_text"))
    except Exception as e:   # 点検できなくても記事の作成は止めない
        print(f"[info] 画像の点検ができませんでした: {e}")
        return None


IMAGE_REGEN_PATH = DATA_DIR / "image_regen.json"


def regen_images(cfg):
    """運営者が指定した記事の画像を作り直す(文字が写っていた画像など)。失敗した分は次の回にもう一度。"""
    data = read_json(IMAGE_REGEN_PATH, {}) or {}
    ids = data.get("ids", [])
    if not ids:
        return
    left = []
    for aid in ids:
        files = list(CONTENT_DIR.rglob(f"{aid}.json"))
        if not files:
            continue
        a = read_json(files[0])
        a.pop("image_check", None)
        key = imagegen.make_article_image(a, None, cfg["site_name"], check=lambda im: image_has_text(cfg, im))
        if key:
            a["image"] = key
            print(f"  画像を作り直しました: {aid}")
        elif a.get("image_check") == "text":   # 2回とも文字が写った → 画像を外して図で表示
            a["image"], a["thumb"] = None, None
            print(f"  画像を外しました(文字が写るため): {aid}")
        else:
            left.append(aid)
            continue
        write_json(files[0], a)
    data["ids"] = left
    write_json(IMAGE_REGEN_PATH, data)


# ---------------------------------------------------------------- 保存
def slot_of(now):
    return "am" if now.hour < 11 else "noon" if now.hour < 16 else "pm"


RUNLOG_PATH = DATA_DIR / "run_log.json"   # どの時間帯(朝・昼・夜)の更新を済ませたか


def planned_slot(now):
    """GitHubの予約実行は数時間遅れることがある。遅れても「本来の時間帯」で記録する。
    戻り値: (本来の日時, 時間帯, 遅れた分数, 予約実行か)"""
    cron = ""
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule" and os.environ.get("GITHUB_EVENT_PATH"):
        try:
            cron = (read_json(os.environ["GITHUB_EVENT_PATH"], {}) or {}).get("schedule", "")
        except (OSError, ValueError):
            cron = ""
    m = re.match(r"\s*(\d+)\s+(\d+)\s", cron or "")
    if not m:
        return now, slot_of(now), 0, False
    planned = now.replace(hour=(int(m.group(2)) + 9) % 24, minute=int(m.group(1)), second=0, microsecond=0)
    if planned > now:
        planned -= timedelta(days=1)
    return planned, slot_of(planned), int((now - planned).total_seconds() // 60), True


SLOT = None   # 今回の (本来の日時, 時間帯)


def to_importance(v):
    try:
        return max(1, min(3, int(v)))
    except (TypeError, ValueError):
        return 1


def title_key(t):
    """見出しの比較用。空白と記号を除いて比べる。"""
    return re.sub(r"[\s、。,.!?!?「」『』()()・:：\-—〜~]", "", t or "")


def save_results(cfg, items, ai, prices):
    now = now_jst()
    day, slot = SLOT if SLOT else (now, slot_of(now))
    batch_id = f"{day:%Y-%m-%d}-{slot}"
    coins = prices["coins"] if prices else []
    saved = []
    seen_titles = {}   # 見出しが同じ記事は、同じ出来事を二重に載せたものとみなして載せない
    for old in load_articles()[:200]:
        if not old.get("duplicate_of"):
            seen_titles.setdefault(title_key(old["title"]), old["id"])
    for a in ai.get("articles", []):
        if a.get("skip") or len(saved) >= cfg["max_articles_per_run"]:
            continue
        try:
            it = items[int(a["index"])]
        except (KeyError, ValueError, IndexError, TypeError):
            continue
        summary = [s.strip() for s in a.get("summary", []) if isinstance(s, str) and s.strip()][:3]
        if len(summary) < 2:
            continue
        title = enforce_headline_rules(a.get("title", ""), a.get("plain_title") or it["title"], prices, cfg)
        plain = enforce_headline_rules(a.get("plain_title", ""), "", prices, cfg) if a.get("plain_title") else ""
        checked, price_note = check_against_price(title, plain, prices)
        if checked != title or price_note:
            print(f"  [見出しを確認] 今の価格と食い違うため{'差し替え' if checked != title else '注記を付加'}: {title} → {checked}")
        title = checked
        if title_key(title) in seen_titles:
            print(f"  [重複] 同じ見出しの記事がすでにあるので載せません: {title}(先の記事 {seen_titles[title_key(title)]})")
            continue
        coin = detect_coin(title, coins)
        term = a.get("term") if isinstance(a.get("term"), dict) and a["term"].get("word") else None
        detail = []
        if it.get("body"):   # 本文を読めた記事だけ「詳しく」を載せる(推測で書かせない)
            detail = [p.strip() for p in a.get("detail") or [] if isinstance(p, str) and p.strip()][:5]
        kf = a.get("key_figure")
        if not (isinstance(kf, dict) and str(kf.get("value", "")).strip() and len(str(kf.get("value"))) <= 12):
            kf = None
        else:
            kf = {"value": str(kf["value"]).strip(), "unit": str(kf.get("unit") or "").strip()[:10],
                  "label": str(kf.get("label") or "").strip()[:30]}
        article = {
            "id": f"{now:%Y%m%d}-{hashlib.sha1(it['link'].encode()).hexdigest()[:8]}",
            "published": it["date"].isoformat(timespec="minutes"),
            "added": now.isoformat(timespec="minutes"),
            "title": title,
            "summary": summary,
            "why": (a.get("why") or "").strip()[:90] or None,
            "detail": detail,
            "background": (a.get("background") or "").strip()[:200] or None,
            "key_figure": kf,
            "term": term,
            "importance": to_importance(a.get("importance")),
            "category": a.get("category") if a.get("category") in cfg["categories"] else "market",
            "tags": [t for t in a.get("tags", []) if isinstance(t, str)][:3],
            "source_name": it["source"],
            "official": bool(it.get("official")),
            "source_url": it["link"],
            "original_title": it["title"],
            "batch": batch_id,
            # 画像に載せる、記事作成時点のコインの実際の変動率
            "coin": ({"symbol": coin["symbol"], "name": coin["name"], "change_24h": coin["change_24h"],
                      "jpy": coin.get("jpy"), "spark": coin.get("spark") or []} if coin else None),
            "image": None,
        }
        if article["key_figure"]:
            import x_post
            if not x_post.card_matches(article):   # 本文・3行・見出しにない数字はカードに出さない
                print(f"  [数字カード] 本文にない数字なので外します: {kf['value']}{kf['unit']}({title})")
                article["key_figure"] = None
        if price_note:
            article["price_note"] = True   # 見出しの値動きは元記事の時点のもの
        if is_price_story(article):   # 価格のニュースは、実際の7日間チャートを画像にする
            article["image"] = imagegen.make_chart_image(article, cfg["site_name"])
        else:
            article["image"] = imagegen.make_article_image(article, a.get("image_prompt"), cfg["site_name"],
                                                           photo_query=a.get("photo_query"),
                                                           check=lambda im: image_has_text(cfg, im))
        write_json(CONTENT_DIR / f"{now:%Y}" / f"{now:%m}" / f"{article['id']}.json", article)
        saved.append(article["id"])
        seen_titles[title_key(title)] = article["id"]
        print(f"  ✓ {title}{'  [画像あり]' if article['image'] else ''}{'  [詳しく]' if detail else ''}")

    b = ai.get("briefing") or {}
    if saved and b.get("headline"):
        old = read_json(BRIEFING_DIR / f"{batch_id}.json") or {}
        ids = saved + [i for i in old.get("article_ids", []) if i not in saved]   # 同じ時間帯の分はまとめる
        brief = {
            "id": batch_id, "date": f"{day:%Y-%m-%d}", "slot": slot,
            "created": old.get("created") or now.isoformat(timespec="minutes"),
            "updated": now.isoformat(timespec="minutes"),
            "headline": enforce_headline_rules(b["headline"], "今回のニュースまとめ", prices, cfg),
            "lines": [s for s in b.get("lines", []) if isinstance(s, str) and s.strip()][:3],
            "article_ids": ids, "prices": [{k: v for k, v in c.items() if k != "spark"} for c in coins],
        }
        brief["image"] = imagegen.make_briefing_image(brief, cfg["site_name"])
        write_json(BRIEFING_DIR / f"{batch_id}.json", brief)
    return saved


def backfill_thumbs():
    """一覧用の小さな画像が無い以前の記事に、記事画像の文字が無い部分から作る(1回だけ)。"""
    if imagegen.r2_enabled() or not imagegen.Image:
        return 0
    n = 0
    for f in sorted(CONTENT_DIR.rglob("*.json")):
        a = read_json(f)
        if not a or "thumb" in a or not a.get("image") or is_price_story(a):
            continue
        a["thumb"] = imagegen.thumb_from_saved(a["image"])
        write_json(f, a)
        n += bool(a["thumb"])
    return n


def update_market_note(cfg):
    """X 用の市況レポート(実際の数字 + AIの短い見立て + 市況カード)を、この時間帯の分だけ作る。"""
    import x_post
    from visuals import spark_jpy
    prices, market = read_json(PRICES_PATH, {}) or {}, read_json(MARKET_PATH, {}) or {}
    planned, slot = SLOT or (now_jst(), slot_of(now_jst()))
    key = f"{planned:%Y-%m-%d}-{slot}"
    btc = next((c for c in prices.get("coins", []) if c.get("symbol") == "BTC"), {})
    ask_ai = ((lambda p: gemini_json(cfg, p, waits=(0, 20), temperature=0.4))
              if os.environ.get("GEMINI_API_KEY") else None)
    note = x_post.make_note(key, prices, market, ask_ai=ask_ai,
                            make_image=lambda k, snap: imagegen.make_market_image(k, snap, spark_jpy(btc), cfg["site_name"]))
    if note:
        print(f"市況レポート({key}): {note['comment']}({'AI' if note['comment_source'] == 'ai' else '定型文'})")


def update_glossary(cfg):
    """用語集を毎回少しずつ増やし、作った解説をAIで見直す(失敗してもニュース更新には影響させない)。"""
    merged = glossary.maintain()
    if merged:
        print(f"用語集: 重複の統合・修正を {merged} 件反映しました")
    review_glossary(cfg)
    terms = glossary.load_glossary()
    words = glossary.pending_words(terms, load_articles(), int(cfg.get("glossary_per_run", 8)))
    if not words:
        return
    print(f"用語集を作成中: {'、'.join(words)}")
    try:
        result = gemini_json(cfg, glossary.PROMPT.format(site=cfg["site_name"], words="\n".join(f"- {w}" for w in words)),
                             waits=(0, 20), temperature=0.3)
    except AIError as e:
        print(f"[info] 用語集は今回お休みします: {str(e)[:120]}")
        return
    n = glossary.save_terms(result, words, terms)
    print(f"用語集: {n} 語を追加(合計 {len(terms) + n} 語)")


def site_host(cfg):
    """画像に入れるサイトのアドレス(https:// と末尾の / を除く)。"""
    return (cfg.get("site_url") or "").split("://")[-1].rstrip("/")


def update_weekly(cfg):
    """週間まとめを作る(日曜の夕方以降は今週分、作り忘れは次の更新で先週分)。"""
    latest = (weekly.load_weeklies() or [None])[0]
    if latest and not latest.get("image"):          # 画像がまだ無い週間まとめに画像を付ける
        latest["image"] = imagegen.make_weekly_image(latest, cfg["site_name"], site_host(cfg))
        if latest["image"]:
            write_json(weekly.WEEKLY_DIR / f"{latest['id']}.json", latest)
    monday = weekly.target_monday(now_jst())
    wid = weekly.week_id(monday)
    if (weekly.WEEKLY_DIR / f"{wid}.json").exists():
        return
    cands = weekly.week_articles(load_articles(), monday)[:15]
    if len(cands) < 3:
        return
    print(f"週間まとめを作成中: {wid}({len(cands)} 本の候補)")
    prompt = weekly.PROMPT.format(site=cfg["site_name"], start=monday.isoformat(),
                                  end=(monday + timedelta(days=6)).isoformat(), items=weekly.prompt_items(cands))
    try:
        result = gemini_json(cfg, prompt, waits=(0, 20), temperature=0.4)
    except AIError as e:
        print(f"[info] 週間まとめは次の更新で作ります: {str(e)[:120]}")
        return
    w = weekly.save_weekly(result, cands, monday, read_json(PRICES_PATH, {}))
    if w:
        w["image"] = imagegen.make_weekly_image(w, cfg["site_name"], site_host(cfg))
        write_json(weekly.WEEKLY_DIR / f"{w['id']}.json", w)
    print(f"週間まとめ: {'作成しました ' + w['title'] if w else 'AIの答えが不十分なため、次の更新でやり直します'}")


def review_glossary(cfg):
    """まだ見直していない用語解説を、校閲役のAIがチェックして直す。"""
    items = glossary.to_review(glossary.load_glossary(), int(cfg.get("glossary_review_per_run", 10)))
    if not items:
        return
    try:
        result = gemini_json(cfg, glossary.REVIEW_PROMPT.format(items=glossary.review_items_json(items)),
                             waits=(0, 20), temperature=0.1)
    except AIError as e:
        print(f"[info] 用語集の見直しは今回お休みします: {str(e)[:120]}")
        return
    done, fixed = glossary.apply_reviews(result, items)
    print(f"用語集の見直し: {done} 語を確認し、{fixed} 語を修正")


def main():
    cfg = load_config()
    if "--demo" in sys.argv:
        from demo import make_demo
        make_demo(cfg)
        return 0
    global SLOT
    try:   # 「今日の市場」のデータは、ニュース取得を省く回でも更新する
        fetch_market(cfg)
    except Exception as e:
        print(f"[warn] 市場データでエラー: {e}")
    now = now_jst()
    planned, slot, late, scheduled = planned_slot(now)
    key = f"{planned:%Y-%m-%d}-{slot}"
    runlog = read_json(RUNLOG_PATH, {}) or {}
    if scheduled and late >= 20:
        print(f"[info] GitHubの予約実行が {late} 分遅れて始まりました(本来 {planned:%m/%d %H:%M})")
        done_at = runlog.get(key)
        if done_at and datetime.fromisoformat(done_at) >= planned - timedelta(minutes=10):
            print(f"この時間帯({key})はすでに更新済みのため、ニュース取得は省略します")
            return 0
    SLOT = (planned, slot)
    rc = run_news(cfg)
    if rc == 0:
        runlog[key] = now.isoformat(timespec="minutes")
        write_json(RUNLOG_PATH, dict(sorted(runlog.items())[-60:]))
        try:   # X 用の市況レポート(ニュースが無い回もこれで1日3回投稿できる)
            update_market_note(cfg)
        except Exception as e:
            print(f"[warn] 市況レポートの作成でエラー: {e}")
        try:
            regen_images(cfg)
        except Exception as e:
            print(f"[warn] 画像の作り直しでエラー: {e}")
    if rc == 0 and os.environ.get("GEMINI_API_KEY"):
        try:
            update_glossary(cfg)
        except Exception as e:   # 用語集の不具合でニュース更新を止めない
            print(f"[warn] 用語集の作成でエラー: {e}")
        try:
            update_weekly(cfg)
        except Exception as e:   # 週間まとめの不具合でニュース更新を止めない
            print(f"[warn] 週間まとめの作成でエラー: {e}")
    return rc


def run_news(cfg):

    print("価格を取得中…")
    prices = fetch_prices(cfg)
    if prices:
        write_json(PRICES_PATH, prices)

    removed = imagegen.prune_local_images(cfg.get("image_keep_days", 90))
    if removed:
        print(f"古い画像を {removed} 枚削除しました")
    print("AI画像:", "ON" if imagegen.ai_enabled() else "OFF(SVGで表示)",
          "/ 保存先:", "R2" if imagegen.r2_enabled() else "リポジトリ")

    made = backfill_thumbs()
    if made:
        print(f"以前の記事の一覧用画像を {made} 枚作りました")

    print("ニュースを取得中…")
    seen_list = read_json(SEEN_PATH, [])
    items = pick_new_items(cfg, {norm_link(u) for u in seen_list})
    if not items:
        print("新しいニュースはありませんでした。")
        return 0

    got = 0
    for it in items:
        if it.get("official"):
            it["body"] = it.get("desc", "")
            how = "公式ページ" if it["body"] else "なし"
        else:
            it["body"], why = fetch_article_text(it["link"])
            how = "元記事ページ"
            if not it["body"] and len(it.get("full") or "") >= 300:
                it["body"], how = it["full"], "RSSの全文"
            elif not it["body"]:
                how = f"読めず({why})"
        got += bool(it["body"])
        print(f"  本文 {it['source']}: {how}")
    print(f"元記事の本文を読めた記事: {got}/{len(items)} 件")
    print(f"{len(items)} 件をAIで選別・要約中…")
    try:
        ai = summarize_with_gemini(cfg, items, prices)
    except AIError as e:
        if not e.transient:
            print(f"[error] {e}")
            return 3
        fails = read_json(FAIL_PATH, {"count": 0}).get("count", 0) + 1
        write_json(FAIL_PATH, {"count": fails, "last": now_jst().isoformat(timespec="minutes"), "error": str(e)[:300]})
        if fails >= ALERT_AFTER:
            print(f"[error] Google AI の混雑が {fails} 回続いています。最後のエラー: {e}")
            return 3
        print(f"[warn] Google AI が混雑していたため今回は見送り({fails}回目)。"
              f"このニュースは次回の更新で処理します。{ALERT_AFTER}回続いたらメールで知らせます。")
        return 0
    if read_json(FAIL_PATH, {"count": 0}).get("count"):
        write_json(FAIL_PATH, {"count": 0})
    saved = save_results(cfg, items, ai, prices)

    seen_list += [i["link"] for i in items]       # スキップしたものも再度候補にしない
    write_json(SEEN_PATH, seen_list[-5000:])
    print(f"保存しました: {len(saved)} 件(候補 {len(items)} 件)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
