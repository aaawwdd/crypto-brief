"""
記事ごとのアイキャッチ画像(SVG)を自動生成する。
・他社の写真を使わないので著作権の心配がない
・コインの記事には、その時点の実際の24時間変動率を表示する
・まとめには、実際の価格変動を棒グラフで表示する
"""
import hashlib
import re
from html import escape

CAT_STYLE = {
    # key: (英語ラベル, 大きな文字, アクセント色)
    "bitcoin": ("BITCOIN", "BTC", "#f7931a"),
    "altcoin": ("ALTCOINS", "ALT", "#a78bfa"),
    "regulation": ("POLICY & TAX", "POLICY", "#60a5fa"),
    "etf": ("ETF & INSTITUTIONS", "ETF", "#34d399"),
    "market": ("MARKETS", "MARKET", "#d4af6a"),
    "tech": ("TECHNOLOGY", "WEB3", "#22d3ee"),
    "japan": ("JAPAN", "JAPAN", "#fb7185"),
}
UP, DOWN = "#34d399", "#f87171"


def _seed(text):
    return int(hashlib.md5(text.encode()).hexdigest(), 16)


def detect_coin(title, coins):
    """見出しに出てくるコインを探す(最初に見つかったもの)。"""
    for c in coins or []:
        if c["name"] in title or re.search(rf"(?<![A-Za-z]){c['symbol']}(?![A-Za-z])", title):
            return c
    return None


def _pattern(uid, seed, accent):
    kind = seed % 3
    if kind == 0:  # 同心円
        rings = "".join(f'<circle cx="1050" cy="120" r="{r}" fill="none" stroke="{accent}" '
                        f'stroke-opacity="{0.28 - i * 0.04:.2f}" stroke-width="2"/>'
                        for i, r in enumerate(range(90, 420, 70)))
        return rings
    if kind == 1:  # 斜線
        lines = "".join(f'<line x1="{x}" y1="0" x2="{x - 380}" y2="675" stroke="{accent}" '
                        f'stroke-opacity=".10" stroke-width="2"/>' for x in range(700, 1700, 46))
        return lines
    # ドットグリッド
    dots = "".join(f'<circle cx="{x}" cy="{y}" r="3" fill="{accent}" fill-opacity=".22"/>'
                   for x in range(760, 1200, 40) for y in range(40, 400, 40))
    return dots


def article_visual(a, site_name):
    """記事のアイキャッチ(16:9)。"""
    label, big, accent = CAT_STYLE.get(a.get("category"), CAT_STYLE["market"])
    uid = "v" + a["id"].replace("-", "")
    seed = _seed(a["id"])
    coin = a.get("coin")
    if coin:
        big = coin["symbol"]
    size = 230 if len(big) <= 3 else 190 if len(big) <= 4 else 150 if len(big) <= 6 else 120

    badge = ""
    if coin and coin.get("change_24h") is not None:
        ch = coin["change_24h"]
        col = UP if ch > 0 else DOWN if ch < 0 else "#cbd5e1"
        arrow = "▲" if ch > 0 else "▼" if ch < 0 else "―"
        badge = (f'<g transform="translate(1140 560)">'
                 f'<text text-anchor="end" y="-86" font-size="26" letter-spacing="4" fill="#94a3b8" font-weight="600">24H</text>'
                 f'<text text-anchor="end" font-size="84" font-weight="800" fill="{col}">{arrow}{abs(ch):.2f}%</text></g>')

    return f"""<svg class="visual" viewBox="0 0 1200 675" role="img" aria-label="{escape(a['title'])}" xmlns="http://www.w3.org/2000/svg" preserveAspectRatio="xMidYMid slice">
<defs><linearGradient id="{uid}g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0b1730"/><stop offset="1" stop-color="#14284a"/></linearGradient>
<radialGradient id="{uid}r" cx=".85" cy=".15" r=".7"><stop offset="0" stop-color="{accent}" stop-opacity=".35"/><stop offset="1" stop-color="{accent}" stop-opacity="0"/></radialGradient></defs>
<rect width="1200" height="675" fill="url(#{uid}g)"/><rect width="1200" height="675" fill="url(#{uid}r)"/>
{_pattern(uid, seed, accent)}
<rect x="60" y="66" width="56" height="5" fill="{accent}"/>
<text x="60" y="122" font-size="30" font-weight="700" letter-spacing="6" fill="{accent}">{escape(label)}</text>
<text x="52" y="590" font-size="{size}" font-weight="800" letter-spacing="-4" fill="#fff" fill-opacity=".96">{escape(big)}</text>
{badge}
<text x="1140" y="122" text-anchor="end" font-size="24" font-weight="700" letter-spacing="5" fill="#fff" fill-opacity=".55">{escape(site_name)}</text>
</svg>"""


def briefing_visual(b, site_name):
    """まとめ用: 実際の24時間変動率の棒グラフ。"""
    uid = "b" + b["id"].replace("-", "")
    title = {"am": "MORNING BRIEF", "noon": "MIDDAY BRIEF"}.get(b["slot"], "EVENING BRIEF")
    coins = b.get("prices") or []
    rows = []
    if coins:
        mx = max(5.0, max(abs(c["change_24h"]) for c in coins))
        zero, half = 720, 270          # 0%の位置と、最大値までの長さ
        top, step = 190, min(80, 380 // max(1, len(coins)))
        for i, c in enumerate(coins):
            y = top + i * step
            ch = c["change_24h"]
            w = abs(ch) / mx * half
            col = UP if ch > 0 else DOWN if ch < 0 else "#cbd5e1"
            x = zero if ch >= 0 else zero - w
            tx, anchor = (zero + w + 14, "start") if ch >= 0 else (zero - w - 14, "end")
            rows.append(
                f'<text x="100" y="{y + 44}" font-size="42" font-weight="800" fill="#fff">{escape(c["symbol"])}</text>'
                f'<rect x="{x:.1f}" y="{y + 8}" width="{max(w, 3):.1f}" height="46" rx="4" fill="{col}"/>'
                f'<text x="{tx:.1f}" y="{y + 44}" font-size="36" font-weight="800" fill="{col}" text-anchor="{anchor}">{ch:+.2f}%</text>')
        rows.append(f'<line x1="720" y1="{top - 6}" x2="720" y2="{top + step * len(coins)}" stroke="#94a3b8" stroke-opacity=".5" stroke-width="2"/>')
    return f"""<svg class="visual" viewBox="0 0 1200 675" role="img" aria-label="{escape(b['headline'])}" xmlns="http://www.w3.org/2000/svg" preserveAspectRatio="xMidYMid meet">
<defs><linearGradient id="{uid}g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0b1730"/><stop offset="1" stop-color="#14284a"/></linearGradient></defs>
<rect width="1200" height="675" fill="url(#{uid}g)"/>
<rect x="60" y="66" width="56" height="5" fill="#d4af6a"/>
<text x="60" y="118" font-size="30" font-weight="700" letter-spacing="6" fill="#d4af6a">{title}</text>
<text x="1140" y="118" text-anchor="end" font-size="30" fill="#cbd5e1" font-weight="700">{escape(b['date'])}</text>
<text x="60" y="630" font-size="24" fill="#94a3b8" font-weight="600" letter-spacing="3">24H CHANGE · JPY</text>
<text x="1140" y="630" text-anchor="end" font-size="22" font-weight="700" letter-spacing="5" fill="#fff" fill-opacity=".45">{escape(site_name)}</text>
{''.join(rows)}
</svg>"""


# ---------------------------------------------------------------- 実データの小さな図(サイト内用)
PRICE_WORDS = re.compile(r"上昇|下落|急騰|急落|暴騰|暴落|横ばい|高値|安値|反発|反落|続伸|続落|値上がり|値下がり|万円|万ドル|ドル台|円台|相場")


def spark_jpy(coin):
    """7日間の推移を円建てにそろえる。CoinGecko の 7日推移はドル建てで返るので、
    最後の点が現在の円価格になるよう換算する(すでに円なら何もしない)。"""
    spark = [v for v in (coin or {}).get("spark") or [] if isinstance(v, (int, float))]
    jpy = (coin or {}).get("jpy")
    if len(spark) < 2 or not jpy or not spark[-1]:
        return spark
    ratio = jpy / spark[-1]
    if ratio > 30:   # 円/ドルは100倍以上違うので、ドル建てのままならここに入る
        return [v * ratio for v in spark]
    return spark


def has_chart(a):
    return len((a.get("coin") or {}).get("spark") or []) >= 2


def is_price_story(a):
    """価格の動きそのものが主役のニュースか(チャートを主役にするか)。"""
    return has_chart(a) and (a.get("category") == "market" or bool(PRICE_WORDS.search(a.get("title", ""))))
def _fmt_jpy(v):
    if v >= 1000:
        return f"¥{v:,.0f}"
    if v >= 1:
        return f"¥{v:,.1f}"
    return f"¥{v:.4f}"


def _line_points(spark, x0, x1, y0, y1):
    lo, hi = min(spark), max(spark)
    rng = (hi - lo) or 1
    return [(x0 + (x1 - x0) * i / (len(spark) - 1), y1 - (y1 - y0) * (v - lo) / rng) for i, v in enumerate(spark)]


def _poly(pts):
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)


LATE_HOURS = 6   # 元記事から掲載までこれ以上あいた記事は、24時間の変動率を出さない(数字が記事の時点と違うため)


def late_hours(a):
    from datetime import datetime
    try:
        pub = datetime.fromisoformat(a["published"].replace("Z", "+00:00"))
        add = datetime.fromisoformat(a["added"].replace("Z", "+00:00"))
        return max(0.0, (add - pub).total_seconds() / 3600)
    except (KeyError, ValueError, TypeError, AttributeError):
        return 0.0


def is_late(a):
    return late_hours(a) > LATE_HOURS


def posted_label(a):
    from datetime import datetime
    try:
        d = datetime.fromisoformat(a["added"].replace("Z", "+00:00"))
        return f"掲載時点 {d.month}/{d.day} {d:%H:%M}"
    except (KeyError, ValueError, TypeError, AttributeError):
        return "掲載時点"


def spark_thumb(coin, show_change=True):
    """一覧用の小さな正方形: 銘柄・24h変動率・7日間の線(掲載が遅れた記事は変動率を出さない)。"""
    spark = spark_jpy(coin)
    ch = coin.get("change_24h") or 0
    col = "#0f8a5f" if ch > 0 else "#c8363d" if ch < 0 else "#6b7280"
    arrow = "▲" if ch > 0 else "▼" if ch < 0 else "―"
    line = ""
    if len(spark) >= 2:
        trend = "#0f8a5f" if spark[-1] >= spark[0] else "#c8363d"
        pts = _line_points(spark, 14, 186, 112, 176)
        line = (f'<polygon points="{_poly(pts)} 186,186 14,186" fill="{trend}" fill-opacity=".10"/>'
                f'<polyline points="{_poly(pts)}" fill="none" stroke="{trend}" stroke-width="4" stroke-linejoin="round"/>')
    return f"""<svg class="thumb-svg" viewBox="0 0 200 200" role="img" aria-label="{escape(coin['symbol'])} 7日間の価格推移" xmlns="http://www.w3.org/2000/svg">
<rect class="sv-bg" width="200" height="200" fill="#fff"/>
<text class="sv-ink" x="14" y="40" font-size="26" font-weight="800" fill="#0b1730">{escape(coin['symbol'])}</text>
<text class="sv-sub" x="14" y="62" font-size="15" fill="#6b7280">7日間</text>
{f'<text x="186" y="96" text-anchor="end" font-size="30" font-weight="800" fill="{col}">{arrow}{abs(ch):.1f}%</text>' if show_change else ''}
{line}
</svg>"""


def figure_thumb(kf, category):
    """一覧用の小さな正方形: 記事の核心の数字。"""
    _, _, accent = CAT_STYLE.get(category, CAT_STYLE["market"])
    value, unit = escape(kf["value"]), escape(kf.get("unit", ""))
    size = 54 if len(kf["value"]) <= 4 else 44 if len(kf["value"]) <= 6 else 34
    return f"""<svg class="thumb-svg" viewBox="0 0 200 200" role="img" aria-label="{value}{unit}" xmlns="http://www.w3.org/2000/svg">
<rect class="sv-bg" width="200" height="200" fill="#fff"/>
<rect x="0" y="0" width="200" height="8" fill="{accent}"/>
<text class="sv-ink" x="100" y="112" text-anchor="middle" font-size="{size}" font-weight="800" fill="#0b1730">{value}</text>
<text class="sv-sub" x="100" y="150" text-anchor="middle" font-size="20" font-weight="700" fill="#6b7280">{unit}</text>
</svg>"""


def chart_svg(coin, when_label="記事作成時", show_change=True):
    """記事ページ・TOP STORY用: 記事作成時点の実際の7日間チャート。
    文字はHTML、線だけSVG(横に伸び縮み)なので、スマホでも文字が小さくならない。"""
    spark = spark_jpy(coin)
    if len(spark) < 2:
        return ""
    ch = coin.get("change_24h") or 0
    cls = "up" if ch > 0 else "down" if ch < 0 else "flat"
    arrow = "▲" if ch > 0 else "▼" if ch < 0 else "―"
    trend = "#0f8a5f" if spark[-1] >= spark[0] else "#c8363d"
    pts = _line_points(spark, 0, 600, 6, 194)
    price = coin.get("jpy") or spark[-1]
    end_top = pts[-1][1] / 200 * 100
    change = f'<span class="chart-ch {cls}">24h {arrow}{abs(ch):.2f}%</span>' if show_change else ""
    aria = f"、24時間で{arrow}{abs(ch):.2f}%" if show_change else f"({escape(when_label)})"
    return f"""<div class="chart" role="img" aria-label="{escape(coin['symbol'])}の7日間の価格推移。{_fmt_jpy(price)}{aria}">
  <div class="chart-head"><span class="chart-sym">{escape(coin['symbol'])} / 円 ・ 7日間</span>
    <span class="chart-row"><b class="chart-price">{_fmt_jpy(price)}</b>{change}</span></div>
  <div class="chart-plot">
    <svg viewBox="0 0 600 200" preserveAspectRatio="none" aria-hidden="true" xmlns="http://www.w3.org/2000/svg">
      <line class="sv-grid" x1="0" y1="6" x2="600" y2="6" stroke="#e6e1d6" vector-effect="non-scaling-stroke"/>
      <line class="sv-grid" x1="0" y1="100" x2="600" y2="100" stroke="#eeeae1" vector-effect="non-scaling-stroke"/>
      <line class="sv-grid" x1="0" y1="194" x2="600" y2="194" stroke="#e6e1d6" vector-effect="non-scaling-stroke"/>
      <polygon points="{_poly(pts)} 600,200 0,200" fill="{trend}" fill-opacity=".08"/>
      <polyline points="{_poly(pts)}" fill="none" stroke="{trend}" stroke-width="2.5" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>
    </svg>
    <span class="chart-dot" style="top:{end_top:.1f}%;background:{trend}"></span>
    <span class="chart-hi">高値 {_fmt_jpy(max(spark))}</span>
    <span class="chart-lo">安値 {_fmt_jpy(min(spark))}</span>
  </div>
  <div class="chart-foot"><span>7日前</span><span>{escape(when_label)}</span></div>
  <div class="chart-src">円換算・価格データ: CoinGecko</div>
</div>"""


def mini_spark(coin, w=120, h=36):
    """相場一覧の小さな7日間の線。"""
    spark = spark_jpy(coin)
    if len(spark) < 2:
        return ""
    trend = "#0f8a5f" if spark[-1] >= spark[0] else "#c8363d"
    pts = _line_points(spark, 2, w - 2, 3, h - 3)
    return (f'<svg class="mini-spark" viewBox="0 0 {w} {h}" width="{w}" height="{h}" aria-hidden="true" xmlns="http://www.w3.org/2000/svg">'
            f'<polyline points="{_poly(pts)}" fill="none" stroke="{trend}" stroke-width="2" stroke-linejoin="round"/></svg>')


FNG_JA = {"extreme fear": "極度の恐怖", "fear": "恐怖", "neutral": "中立", "greed": "強欲", "extreme greed": "極度の強欲"}


def fng_label(value):
    v = int(value)
    return ("極度の恐怖" if v <= 24 else "恐怖" if v <= 44 else "中立" if v <= 55 else "強欲" if v <= 75 else "極度の強欲")


def fng_color(value):
    v = int(value)
    return "#d9434b" if v <= 24 else "#ee8a3a" if v <= 44 else "#9aa3b2" if v <= 55 else "#5cbf87" if v <= 75 else "#16a06a"


def fng_gauge(value):
    """恐怖・強欲指数の半円メーター(0=極度の恐怖、100=極度の強欲)。"""
    import math
    v = max(0, min(100, int(value)))
    cx, cy, r = 100, 96, 78
    segs = [(0, 25, "#d9434b"), (25, 45, "#ee8a3a"), (45, 55, "#9aa3b2"), (55, 75, "#5cbf87"), (75, 100, "#16a06a")]

    def pt(p, rad):
        a = math.pi * (1 - p / 100)
        return cx + rad * math.cos(a), cy - rad * math.sin(a)
    arcs = ""
    for a0, a1, col in segs:
        (x0, y0), (x1, y1) = pt(a0 + .8, r), pt(a1 - .8, r)
        arcs += f'<path d="M{x0:.1f},{y0:.1f} A{r},{r} 0 0 1 {x1:.1f},{y1:.1f}" fill="none" stroke="{col}" stroke-width="14"/>'
    nx, ny = pt(v, r - 22)
    return (f'<svg class="fng-gauge" viewBox="0 0 200 108" role="img" aria-label="恐怖・強欲指数 {v}({fng_label(v)})" xmlns="http://www.w3.org/2000/svg">'
            f'{arcs}<line class="sv-needle" x1="{cx}" y1="{cy}" x2="{nx:.1f}" y2="{ny:.1f}" stroke="#0b1730" stroke-width="4" stroke-linecap="round"/>'
            f'<circle class="sv-needle-dot" cx="{cx}" cy="{cy}" r="7" fill="#0b1730"/></svg>')
