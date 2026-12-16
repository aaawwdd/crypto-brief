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
