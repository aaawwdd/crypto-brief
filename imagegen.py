"""
記事画像の生成・合成・保存。

流れ:
  1) Cloudflare Workers AI (FLUX.1 schnell) で背景画像を作る(無料枠: 1日約170枚)
  2) その上に「カテゴリー」「実際の24時間変動率」「サイト名」を重ねる
  3) 保存先は2通り
     - R2 の設定がなければ: リポジトリの images/ に保存(古いものは自動で削除)
     - R2 の設定があれば: R2 にアップロード(リポジトリが重くならない)

AIの設定がない・失敗した場合は画像なしで続行し、サイト側は自動生成のSVGを表示する。
"""
from visuals import spark_jpy  # noqa: E402
import base64
import io
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from common import DATA_DIR, FONTS_DIR, IMAGES_DIR, now_jst, read_json, write_json

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # Pillow が無い環境では画像機能だけ止める
    Image = None

W, H = 1200, 675
NAVY = (11, 23, 48)
GOLD = (212, 175, 106)
UP, DOWN, FLAT = (52, 211, 153), (248, 113, 113), (203, 213, 225)

CAT_LABEL = {
    "bitcoin": "BITCOIN", "altcoin": "ALTCOINS", "regulation": "POLICY & TAX",
    "etf": "ETF & INSTITUTIONS", "market": "MARKETS", "tech": "TECHNOLOGY", "japan": "JAPAN",
}
# AIが画像の指示を出さなかった時の予備
CAT_PROMPT = {
    "bitcoin": "a single gold coin standing on a dark reflective glass surface, soft rim light",
    "altcoin": "several metallic coins of different colors scattered on dark slate, bokeh lights",
    "regulation": "a classical government building with columns at dusk, a wooden gavel on a dark desk in the foreground",
    "etf": "modern glass skyscrapers of a financial district at night, warm city lights",
    "market": "abstract flowing light trails in navy and gold over a dark reflective surface, long exposure",
    "tech": "abstract network of glowing nodes connected by thin light lines floating in dark space",
    "japan": "Tokyo financial district skyline at blue hour, Marunouchi style office towers",
}
# 「文字なし」と書くと逆に文字や数字を描きやすい画像AIなので、文字が写りやすい物そのものを避ける
STYLE = ("editorial news photograph, cinematic lighting, shallow depth of field, "
         "deep navy and warm gold color palette, high detail, photorealistic, "
         "minimalist clean composition with plain untextured surfaces")
# 画面・チャート・書類・看板・紙幣などは、AIがでたらめな数字や文字を描きやすいので置きかえる
TEXTY = [
    (r"(?:bank|exchange|office|corporate|company|headquarters?|government)\s+(?:buildings?|facades?|lobby|lobbies|towers?|entrances?)",
     "a modern glass building at dusk"),
    (r"(?:server rooms?|data cent(?:er|re)s?|trading floors?|control rooms?)", "abstract glowing network lines"),
    (r"(?:storefronts?|shop windows?|shops?|stores?|kiosks?|atms?|cash machines?)", "a quiet street at dusk"),
    (r"(?:computer |trading |market |stock |led |digital |red |green )?(?:screens?|monitors?|displays?|dashboards?|terminals?|computers?|laptops?|"
     r"smart ?phones?|phones?|tablets?|keyboards?|calculators?|holograms?|holographic \w+)", "warm bokeh lights"),
    (r"(?:stock |price |candlestick |market |financial |line |bar )?(?:charts?|graphs?|candlesticks?|tickers?|candles)",
     "flowing light trails"),
    (r"(?:documents?|papers?|paperwork|reports?|newspapers?|headlines?|letters?|books?|receipts?|contracts?|forms?)",
     "a dark leather folder"),
    (r"(?:signs?|signage|billboards?|posters?|banners?|placards?|scoreboards?|boards?)", "architectural details"),
    (r"(?:banknotes?|bank notes?|bills|cash|dollar notes?|yen notes?|currency notes?)", "gold coins"),
    (r"(?:numbers?|digits?|numerals?|prices?|figures?|percentages?|data|codes?|text|letters|words|logos?|symbols?)", ""),
]
TEXTY_RE = [(re.compile(r"\b" + pat + r"\b", re.I), rep) for pat, rep in TEXTY]


# 社名・ブランド名はロゴや看板の文字を描かせやすいので外す(地名だけは残す)
PLACES = {"tokyo", "japan", "japanese", "osaka", "marunouchi", "shibuya", "new", "york", "london", "moscow", "russia",
          "singapore", "hong", "kong", "seoul", "korea", "dubai", "washington", "china", "beijing", "shanghai", "paris",
          "europe", "european", "asia", "asian", "america", "american", "united", "states", "zurich", "switzerland",
          "frankfurt", "germany", "uae", "abu", "dhabi", "taiwan", "taipei", "india", "brazil", "canada", "australia"}


def strip_names(prompt):
    words = prompt.split()
    keep = [w for i, w in enumerate(words)
            if i == 0 or not (w[:1].isupper() or any(c.isupper() for c in w[1:]))
            or re.sub(r"[^a-z]", "", w.lower()) in PLACES]
    return " ".join(keep)


def strip_texty(prompt):
    prompt = strip_names(prompt)
    for rx, rep in TEXTY_RE:
        prompt = rx.sub(rep, prompt)
    for _ in range(3):   # 置きかえで余った「with」「and」などを取る
        prompt = re.sub(r"\b(?:price|stock|market|showing|displaying|with|and|of|on|in|next to|a|an|the)\s*(?=,|$)", "", prompt.strip(), flags=re.I)
    prompt = re.sub(r"\b(?:showing|displaying|with|and|of)\s+(?=(?:showing|displaying|with|and|of)\b)", "", prompt, flags=re.I)
    return re.sub(r"\s{2,}", " ", re.sub(r"\s+,", ",", prompt)).strip(" ,")


# 実在の人物を描かせないための安全装置
PERSON_WORDS = re.compile(
    r"\b(trump|musk|saylor|gensler|powell|atkins|biden|harris|vitalik|buterin|cz\b|changpeng|"
    r"armstrong|fink|dimon|kishida|ishiba|takaichi|ueda|satoshi|nakamoto|president|ceo|chairman|"
    r"senator|minister|governor|person|man|woman|people|face|portrait)\b", re.I)


# ---------------------------------------------------------------- 設定
def ai_enabled():
    return bool(_env("CF_ACCOUNT_ID") and _env("CF_API_TOKEN") and Image)


def r2_enabled():
    return all(_env(k) for k in ("R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET", "CF_ACCOUNT_ID"))


def font(size, weight="Bold"):
    for p in (FONTS_DIR / f"Inter-{weight}.otf", FONTS_DIR / "Inter-Bold.otf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(str(p), size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


JP_FONT_PATHS = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-{w}.ttc",      # GitHub Actions(fonts-noto-cjk)
    "/usr/share/fonts/noto-cjk/NotoSansCJK-{w}.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKjp-{w}.otf",
]


def jp_font(size, weight="Bold"):
    """日本語フォント(無ければ None → 英字だけの旧デザインで作る)。"""
    if not Image:
        return None
    for pat in JP_FONT_PATHS:
        p = pat.format(w=weight)
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size, index=0)   # index 0 = 日本語(JP)
            except OSError:
                continue
    return None


NO_LINE_START = set("、。,.)」』】〕!?ー〜%・:")
GOOD_BREAK_AFTER = set("、。・」』】)!?")


def _kind(ch):
    if ch in GOOD_BREAK_AFTER or ch.isspace():
        return "punct"
    o = ord(ch[0])
    if 0x3040 <= o <= 0x309F:
        return "hira"
    if 0x30A0 <= o <= 0x30FF:
        return "kata"
    if 0x4E00 <= o <= 0x9FFF or ch == "々":
        return "kanji"
    return "latin"


def _break_cost(prev, nxt):
    """前後の文字の種類から「ここで改行して自然か」を点数にする(小さいほど自然)。"""
    if nxt[0] in NO_LINE_START:
        return 100
    a, b = _kind(prev[-1]), _kind(nxt[0])
    if a == "punct":
        return 0
    if a == "hira" and b != "hira":
        return 1          # 「〜の|ビットコイン」「〜と|株式」助詞の後
    if a != b and not (a == "kanji" and b == "hira"):
        return 2          # 「ビットコイン|反発」文字の種類が変わる所
    if a == "kanji" and b == "kanji":
        return 6          # 熟語の途中かもしれない
    if a == "kanji" and b == "hira":
        return 8          # 「下|がる」送り仮名
    return 9              # カタカナ語・ひらがなの途中


def wrap_jp(draw, text, fnt, max_w, max_lines):
    """日本語の見出しを、なるべく自然な所で折り返す。(行のリスト, 不自然さ) / 入らなければ None。"""
    tokens = [t for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9.,%$¥+\-'/]*|\s+|.", text.strip())]
    n = len(tokens)

    def line_w(a, b):
        return draw.textlength("".join(tokens[a:b]).strip(), font=fnt)

    frontier, done = {0: (0.0, [])}, None        # 行の始まり → (不自然さ, 改行位置)
    for _ in range(max_lines):
        nxt = {}
        for start, (cost, cuts) in frontier.items():
            for end in range(start + 1, n + 1):
                w = line_w(start, end)
                if w > max_w:
                    break
                c = cost
                if end < n:
                    c += _break_cost(tokens[end - 1], tokens[end].lstrip() or tokens[end])
                    c += 2.5 * (1 - w / max_w)            # 行がスカスカなのは減点
                    if end not in nxt or c < nxt[end][0]:
                        nxt[end] = (c, cuts + [end])
                else:
                    if cuts and w < max_w * 0.3:
                        c += 4                            # 最終行が1〜2文字だけ
                    c += 1.5 * len(cuts)                  # 行数は少ないほど良い
                    if done is None or c < done[0]:
                        done = (c, cuts + [end])
        frontier = nxt
        if not frontier:
            break
    if done is None:
        return None
    cost, cuts = done
    lines, a = [], 0
    for b in cuts:
        lines.append("".join(tokens[a:b]).strip())
        a = b
    return lines, cost


def fit_headline(draw, text, max_w, max_lines, sizes=(66, 60, 54, 48), weight="Bold"):
    """大きさと改行位置の組み合わせで、一番自然で大きいものを選ぶ。"""
    best = None
    for size in sizes:
        f = jp_font(size, weight)
        r = wrap_jp(draw, text, f, max_w, max_lines)
        if r:
            score = r[1] + (sizes[0] - size) * 0.25
            if best is None or score < best[0]:
                best = (score, f, r[0], size)
    if best:
        return best[1], best[2], best[3]
    f = jp_font(sizes[-1], weight)                    # それでも長い時は末尾を「…」で切る
    r = wrap_jp(draw, text, f, max_w, 99)
    lines = (r[0] if r else [text])[:max_lines]
    while draw.textlength(lines[-1] + "…", font=f) > max_w and len(lines[-1]) > 1:
        lines[-1] = lines[-1][:-1]
    lines[-1] += "…"
    return f, lines, sizes[-1]


def draw_lines(d, x, y, lines, fnt, size, fill=(255, 255, 255), lh=1.3):
    for i, ln in enumerate(lines):
        d.text((x, y + i * size * lh), ln, font=fnt, fill=fill)
    return y + len(lines) * size * lh


def chip(d, x, y, text, fnt, fg, bg=None, border=None):
    """角丸のラベル。右端の x を返す。"""
    w = d.textlength(text, font=fnt)
    box = (x, y, x + w + 28, y + 44)
    d.rounded_rectangle(box, radius=6, fill=bg, outline=border, width=2 if border else 0)
    d.text((x + 14, y + 22), text, font=fnt, fill=fg, anchor="lm")
    return box[2]


def vgradient(img, start, end, top_alpha, bottom_alpha, color=NAVY):
    """下に向かって濃くなる紺色の影(文字を読みやすくする)。"""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    for y in range(img.height):
        t = 0 if y < start else 1 if y > end else (y - start) / max(1, end - start)
        a = int(255 * (top_alpha + (bottom_alpha - top_alpha) * t))
        ld.line([(0, y), (img.width, y)], fill=(*color, a))
    return Image.alpha_composite(img.convert("RGBA"), layer)


def navy_bg():
    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=(int(11 + 9 * t), int(23 + 17 * t), int(48 + 26 * t)))
    return img


def _jpeg(img, q=85):
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=q, progressive=True)
    return out.getvalue()


def _change_text(ch):
    return ("▲" if ch > 0 else "▼" if ch < 0 else "±") + f"{abs(ch):.2f}%"


CAT_JA = {"bitcoin": "ビットコイン", "altcoin": "アルトコイン", "regulation": "規制・税金",
          "etf": "ETF・機関投資家", "market": "市況", "tech": "技術・Web3", "japan": "国内ニュース"}
SLOT_JA = {"am": "朝のまとめ", "noon": "昼のまとめ", "pm": "夜のまとめ"}
_BG_CACHE = {}   # 今回作った背景(まとめ画像に使い回す)


# ---------------------------------------------------------------- X・SNS用の画像(日本語の見出し入り)
def news_card(bg, article, site_name, label="AI生成イメージ"):
    """AI背景 + 大きな日本語見出し。タイムラインで目に留まるように。"""
    img = vgradient(fit_16x9(bg).convert("RGBA"), 150, H - 40, 0.30, 0.94)
    d = ImageDraw.Draw(img)
    x = 56
    if article.get("importance", 1) >= 3:
        x = chip(d, x, 48, "重要", jp_font(24, "Bold"), (255, 255, 255), bg=(200, 54, 61)) + 10
    chip(d, x, 48, CAT_JA.get(article["category"], "ニュース"), jp_font(24, "Bold"), GOLD, border=GOLD)
    f, lines, size = fit_headline(d, article["title"], W - 112, 2)
    top = H - 112 - len(lines) * size * 1.3
    draw_lines(d, 56, top, lines, f, size)
    d.text((56, H - 64), site_name.upper(), font=font(26, "ExtraBold"), fill=(255, 255, 255))
    sx = 56 + d.textlength(site_name.upper(), font=font(26, "ExtraBold")) + 18
    d.text((sx, H - 60), label, font=jp_font(18, "Regular"), fill=(170, 180, 198))
    coin = article.get("coin") or {}
    from visuals import is_late
    if coin.get("change_24h") is not None and not is_late(article):
        ch = coin["change_24h"]
        col = UP if ch > 0 else DOWN if ch < 0 else FLAT
        t = _change_text(ch)
        tw = d.textlength(t, font=jp_font(28, "Bold"))
        d.text((W - 56, H - 66), t, font=jp_font(28, "Bold"), fill=col, anchor="ra")
        d.text((W - 56 - tw - 12, H - 62), f"{coin['symbol']} 24h", font=font(22), fill=(170, 180, 198), anchor="ra")
    return _jpeg(img, 82)


def chart_card(article, site_name):
    """価格ニュース: 大きな見出し + 実際の7日間チャート。"""
    coin = article["coin"]
    spark = spark_jpy(coin)
    img = navy_bg()
    d = ImageDraw.Draw(img)
    x = chip(d, 56, 44, CAT_JA.get(article["category"], "市況"), jp_font(24, "Bold"), GOLD, border=GOLD) + 14
    d.text((x, 66), f"{coin['symbol']} / 円 ・ 7日間", font=jp_font(24, "Regular"), fill=(170, 180, 198), anchor="lm")
    d.text((W - 56, 66), site_name.upper(), font=font(24, "ExtraBold"), fill=(255, 255, 255), anchor="rm")
    f, lines, size = fit_headline(d, article["title"], W - 112, 2, sizes=(62, 56, 50, 46))
    y = draw_lines(d, 56, 112, lines, f, size)
    ch = coin.get("change_24h") or 0
    col = UP if ch > 0 else DOWN if ch < 0 else FLAT
    price = coin.get("jpy") or (spark[-1] if spark else 0)
    py = y + 18
    d.text((56, py), fmt_jpy(price), font=font(44, "ExtraBold"), fill=(255, 255, 255))
    pw = d.textlength(fmt_jpy(price), font=font(44, "ExtraBold"))
    from visuals import is_late, posted_label
    if is_late(article):   # 掲載が元記事より大きく遅れた: 24時間の変動率は記事の時点と違うので出さない
        d.text((56 + pw + 22, py + 12), posted_label(article), font=jp_font(28, "Regular"), fill=(170, 180, 198))
    else:
        label = ("現在の24h " if article.get("price_note") else "24h ") + _change_text(ch)
        d.text((56 + pw + 22, py + 6), label, font=jp_font(32, "Bold"), fill=col)
    if len(spark) >= 2:
        x0, x1, y0, y1 = 56, W - 56, py + 92, H - 64
        lo, hi = min(spark), max(spark)
        rng = (hi - lo) or 1
        pts = [(x0 + (x1 - x0) * i / (len(spark) - 1), y1 - (y1 - y0) * (v - lo) / rng) for i, v in enumerate(spark)]
        trend = UP if spark[-1] >= spark[0] else DOWN
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(layer).polygon(pts + [(x1, y1), (x0, y1)], fill=(*trend, 40))
        img = Image.alpha_composite(img.convert("RGBA"), layer)
        d = ImageDraw.Draw(img)
        d.line([(x0, y1), (x1, y1)], fill=(52, 64, 92), width=1)
        d.line(pts, fill=trend, width=5, joint="curve")
        d.ellipse((pts[-1][0] - 8, pts[-1][1] - 8, pts[-1][0] + 8, pts[-1][1] + 8), fill=trend)
        small = jp_font(20, "Regular")
        d.text((56, H - 50), "7日前", font=small, fill=(148, 163, 184))
        d.text((W - 56, H - 50), f"高値 {fmt_jpy(hi)} ・ 安値 {fmt_jpy(lo)}", font=small, fill=(148, 163, 184), anchor="ra")
    return _jpeg(img, 85)


def brief_card(b, site_name, bg=None):
    """まとめ: 大きな見出し + 主要5銘柄の変動率。今回の記事のAI画像があれば右側に敷く。"""
    img = navy_bg().convert("RGBA")
    text_w = W - 112
    if bg is not None:
        photo = fit_16x9(bg).convert("RGBA")
        mask = Image.new("L", (W, H), 0)
        md = ImageDraw.Draw(mask)
        for xx in range(W):   # 左は紺、右に向かって写真が見える
            t = max(0.0, min(1.0, (xx - 380) / 520))
            md.line([(xx, 0), (xx, H)], fill=int(150 * t))
        img = Image.composite(photo, img, mask)
        img = vgradient(img, H - 230, H - 120, 0.0, 0.55)
        text_w = 760
    d = ImageDraw.Draw(img)
    d.rectangle((56, 48, 112, 53), fill=GOLD)
    label = SLOT_JA.get(b.get("slot"), "まとめ")
    d.text((56, 66), label, font=jp_font(30, "Bold"), fill=GOLD)
    try:
        dt = datetime.strptime(b["date"], "%Y-%m-%d")
        date_ja = f"{dt.month}/{dt.day}({'月火水木金土日'[dt.weekday()]})"
    except (KeyError, ValueError):
        date_ja = b.get("date", "")
    lw = d.textlength(label, font=jp_font(30, "Bold"))
    d.text((56 + lw + 16, 70), date_ja, font=jp_font(26, "Regular"), fill=(203, 213, 225))
    f, lines, size = fit_headline(d, b.get("headline", ""), text_w, 3, sizes=(64, 58, 52, 46))
    block = len(lines) * size * 1.3
    draw_lines(d, 56, max(128, 128 + (H - 200 - 128 - block) * 0.4), lines, f, size)   # 上下の真ん中より少し上
    coins = (b.get("prices") or [])[:5]
    if coins:
        panel = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(panel).rounded_rectangle((40, H - 170, W - 40, H - 78), radius=14, fill=(7, 16, 31, 215))
        img = Image.alpha_composite(img, panel)
        d = ImageDraw.Draw(img)
        cw = (W - 80) / len(coins)
        for i, c in enumerate(coins):
            cx = 40 + cw * i + cw / 2
            ch = c.get("change_24h") or 0
            col = UP if ch > 0 else DOWN if ch < 0 else FLAT
            d.text((cx, H - 146), c["symbol"], font=font(22, "Bold"), fill=(203, 213, 225), anchor="mt")
            d.text((cx, H - 116), _change_text(ch), font=jp_font(30, "Bold"), fill=col, anchor="mt")
    d.text((56, H - 50), "24時間の変動率(円建て)", font=jp_font(18, "Regular"), fill=(148, 163, 184))
    d.text((W - 56, H - 54), site_name.upper(), font=font(24, "ExtraBold"), fill=(255, 255, 255), anchor="ra")
    return _jpeg(img, 84)


# ---------------------------------------------------------------- 1) AIで背景
def safe_prompt(prompt, category):
    prompt = (prompt or "").strip()
    if not prompt or PERSON_WORDS.search(prompt):
        prompt = CAT_PROMPT.get(category, CAT_PROMPT["market"])
    return f"{strip_texty(prompt)}, {STYLE}"


def _env(name):
    return (os.environ.get(name) or "").strip()


def _call_workers_ai(body):
    acct, token = _env("CF_ACCOUNT_ID"), _env("CF_API_TOKEN")
    url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.headers.get("Content-Type", ""), r.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:400]
        raise RuntimeError(f"HTTP {e.code}: {detail}") from None


def generate_background(prompt):
    body = {"prompt": prompt[:2000], "steps": 4}   # このモデルは seed を受け付けない
    try:
        ctype, raw = _call_workers_ai(body)
    except RuntimeError as e:
        if "HTTP 400" not in str(e):
            raise
        print(f"[info] 1回目の画像生成エラー、設定を変えて再試行します: {e}")
        ctype, raw = _call_workers_ai({"prompt": prompt[:2000]})   # 最小限の指定で再試行
    if ctype.startswith("image/"):
        return Image.open(io.BytesIO(raw)).convert("RGB")
    data = json.loads(raw)
    if not data.get("success", True):
        raise RuntimeError(str(data.get("errors"))[:300])
    return Image.open(io.BytesIO(base64.b64decode(data["result"]["image"]))).convert("RGB")


def fit_16x9(img):
    w, h = img.size
    target = w / h
    if target > W / H:          # 横長すぎ → 左右を切る
        nw = int(h * W / H)
        img = img.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else:                       # 縦長 → 上下を切る(少し上寄り)
        nh = int(w * H / W)
        top = int((h - nh) * 0.4)
        img = img.crop((0, top, w, top + nh))
    return img.resize((W, H), Image.LANCZOS)


# ---------------------------------------------------------------- 2) 情報を重ねる
def _gradient_overlay():
    """下と左上を暗くして文字を読みやすくする。"""
    col = Image.new("L", (1, H))
    for y in range(H):
        a_bottom = 215 * max(0.0, (y - H * 0.38) / (H * 0.62)) ** 1.4
        a_top = 120 * max(0.0, 1 - y / (H * 0.35))
        col.putpixel((0, y), int(min(235, a_bottom + a_top + 28)))
    ov = Image.new("RGBA", (W, H), (*NAVY, 0))
    ov.putalpha(col.resize((W, H)))
    return ov


_GRAD = None


def compose(bg, category, coin, site_name):
    """背景にカテゴリー・変動率・サイト名を重ねて JPEG バイト列を返す。"""
    global _GRAD
    if _GRAD is None:
        _GRAD = _gradient_overlay()
    img = fit_16x9(bg).convert("RGBA")
    img.alpha_composite(_GRAD)
    d = ImageDraw.Draw(img)

    # 左上: カテゴリー
    d.rectangle((56, 56, 112, 61), fill=GOLD)
    d.text((56, 76), CAT_LABEL.get(category, "MARKETS"), font=font(30), fill=GOLD, spacing=0)

    # 左下: サイト名 + AI画像の表示
    d.text((56, H - 92), site_name.upper(), font=font(30, "ExtraBold"), fill=(255, 255, 255))
    d.text((56, H - 50), "AI-GENERATED ILLUSTRATION", font=font(17), fill=(200, 208, 222))

    # 右下: 実際の24時間変動率
    if coin and coin.get("change_24h") is not None:
        ch = coin["change_24h"]
        col = UP if ch > 0 else DOWN if ch < 0 else FLAT
        arrow = "+" if ch > 0 else "\u2212" if ch < 0 else "±"
        big = f"{arrow}{abs(ch):.2f}%"
        f_big, f_sm = font(64, "ExtraBold"), font(24)
        label = f"{coin['symbol']}  24H"
        bw = max(d.textlength(big, font=f_big), d.textlength(label, font=f_sm)) + 56
        x1, y1, x2, y2 = W - 56 - bw, H - 172, W - 56, H - 44
        panel = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(panel).rounded_rectangle((x1, y1, x2, y2), radius=14, fill=(7, 16, 31, 205))
        img.alpha_composite(panel)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((x1, y1, x1 + 6, y2), radius=3, fill=col)
        d.text((x1 + 28, y1 + 16), label, font=f_sm, fill=(170, 180, 198))
        d.text((x1 + 26, y1 + 46), big, font=f_big, fill=col)

    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=78, progressive=True)
    return out.getvalue()


def briefing_image(b, site_name):
    """まとめ用: 実際の変動率の棒グラフ(AI不使用)。SNS共有用の画像。"""
    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)
    for y in range(H):  # ゆるいグラデーション
        t = y / H
        d.line([(0, y), (W, y)], fill=(int(11 + 9 * t), int(23 + 17 * t), int(48 + 26 * t)))
    title = {"am": "MORNING BRIEF", "noon": "MIDDAY BRIEF"}.get(b["slot"], "EVENING BRIEF")
    d.rectangle((56, 56, 112, 61), fill=GOLD)
    d.text((56, 76), title, font=font(30), fill=GOLD)
    d.text((W - 56, 76), b["date"], font=font(30), fill=(203, 213, 225), anchor="ra")
    coins = b.get("prices") or []
    if coins:
        mx = max(5.0, max(abs(c["change_24h"]) for c in coins))
        zero, half, top = 740, 280, 170
        step = min(84, 400 // len(coins))
        d.line([(zero, top - 8), (zero, top + step * len(coins))], fill=(120, 132, 155), width=2)
        for i, c in enumerate(coins):
            y = top + i * step
            ch = c["change_24h"]
            w = max(3, abs(ch) / mx * half)
            col = UP if ch > 0 else DOWN if ch < 0 else FLAT
            d.text((100, y + 8), c["symbol"], font=font(42, "ExtraBold"), fill=(255, 255, 255))
            if ch >= 0:
                d.rounded_rectangle((zero, y + 10, zero + w, y + 56), radius=5, fill=col)
                d.text((zero + w + 14, y + 12), f"{ch:+.2f}%", font=font(36, "ExtraBold"), fill=col)
            else:
                d.rounded_rectangle((zero - w, y + 10, zero, y + 56), radius=5, fill=col)
                d.text((zero - w - 14, y + 12), f"{ch:+.2f}%", font=font(36, "ExtraBold"), fill=col, anchor="ra")
    d.text((56, H - 56), "24H CHANGE · JPY", font=font(24), fill=(148, 163, 184))
    d.text((W - 56, H - 56), site_name.upper(), font=font(24, "ExtraBold"), fill=(255, 255, 255), anchor="ra")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=82, progressive=True)
    return out.getvalue()


# ---------------------------------------------------------------- 3) 保存
def store(key, data):
    """key 例: 2026/12/20261215-abcd1234.jpg"""
    if r2_enabled():
        import boto3  # R2 を使う時だけ必要
        s3 = boto3.client(
            "s3", region_name="auto",
            endpoint_url=f"https://{_env('CF_ACCOUNT_ID')}.r2.cloudflarestorage.com",
            aws_access_key_id=_env("R2_ACCESS_KEY_ID"),
            aws_secret_access_key=_env("R2_SECRET_ACCESS_KEY"))
        s3.put_object(Bucket=_env("R2_BUCKET"), Key=key, Body=data, ContentType="image/jpeg",
                      CacheControl="public, max-age=31536000, immutable")
    else:
        p = IMAGES_DIR / key
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return key


# ---------------------------------------------------------------- 実際の写真(Pexels: 無料・商用可・加工可)
PEXELS_USED = DATA_DIR / "pexels_used.json"
# 写っている人物を悪い印象のニュースに使うことは Pexels の規約で禁止。人が写る写真は使わない
PEOPLE = re.compile(r"\b(person|people|man|men|woman|women|boy|girl|child|children|kid|kids|baby|face|faces|portrait|"
                    r"crowd|couple|family|businessman|businesswoman|trader|worker|student|model|smiling|selfie|guy|lady|"
                    r"he|she|his|her|player|athlete|team|friends|tourist|tourists|pedestrian|pedestrians)\b", re.I)
CAT_PHOTO = {
    "bitcoin": ["bitcoin coin", "gold bitcoin", "bitcoin closeup"],
    "altcoin": ["cryptocurrency coins", "crypto coins closeup", "ethereum coin"],
    "regulation": ["courthouse columns", "government building facade", "gavel on desk"],
    "etf": ["financial district skyscrapers", "skyscrapers night", "stock exchange building"],
    "market": ["city lights night", "abstract light trails", "night skyline"],
    "tech": ["server room", "circuit board closeup", "data center"],
    "japan": ["tokyo skyline night", "marunouchi tokyo", "tokyo tower night"],
}


def pexels_enabled():
    return bool(os.environ.get("PEXELS_API_KEY"))


def _pexels_search(query):
    url = ("https://api.pexels.com/v1/search?" +
           urllib.parse.urlencode({"query": query, "orientation": "landscape", "size": "large", "per_page": 20}))
    req = urllib.request.Request(url, headers={"Authorization": os.environ["PEXELS_API_KEY"],
                                               "User-Agent": "crypto-brief-bot"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8")).get("photos", [])


def pexels_background(article, photo_query=None):
    """記事に合う実際の写真を探す。人が写っていない(説明文で判断)・使ったことのない写真だけ。
    戻り値: (画像, クレジット) か (None, None)"""
    if not Image or not pexels_enabled():
        return None, None
    used = set(read_json(PEXELS_USED, []) or [])
    queries = []
    q = re.sub(r"[^A-Za-z0-9 ]", " ", photo_query or "").strip()
    if q and not PEOPLE.search(q) and len(q) <= 40:
        queries.append(q)
    queries += CAT_PHOTO.get(article.get("category"), CAT_PHOTO["market"])
    for query in queries[:3]:
        try:
            photos = _pexels_search(query)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            print(f"[info] 写真を検索できませんでした({query}): {e}")
            return None, None
        for ph in photos:
            alt = (ph.get("alt") or "").strip()
            if not alt or PEOPLE.search(alt) or ph.get("id") in used or (ph.get("width") or 0) < 1200:
                continue
            src = (ph.get("src") or {}).get("large2x") or (ph.get("src") or {}).get("large")
            if not src:
                continue
            try:
                req = urllib.request.Request(src, headers={"User-Agent": "crypto-brief-bot"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    img = Image.open(io.BytesIO(r.read())).convert("RGB")
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                print(f"[info] 写真を取得できませんでした: {e}")
                continue
            used = list(used)[-300:] + [ph["id"]]
            write_json(PEXELS_USED, used)
            return img, {"source": "Pexels", "name": ph.get("photographer") or "", "url": ph.get("url") or "",
                         "alt": alt[:120]}
    return None, None


def make_article_image(article, image_prompt, site_name, photo_query=None, check=None):
    """実際の写真(Pexels)→ AI画像 の順に試す。成功すれば保存キー、失敗すれば None(サイトはSVGで代用)。
    check(画像) が True(文字などが写っている)なら、AI画像を安全な場面で1回だけ作り直す。"""
    bg, label = None, "AI生成イメージ"
    try:
        bg, credit = pexels_background(article, photo_query)
        if bg is not None:
            article["image_credit"] = credit
            label = f"写真: {credit['name']} / Pexels" if credit.get("name") else "写真: Pexels"
    except Exception as e:   # 写真の不具合で記事の作成を止めない
        print(f"[info] 写真の処理でエラー: {e}")
        bg = None
    try:
        if bg is None:
            if not ai_enabled():
                return None
            bg = generate_background(safe_prompt(image_prompt, article["category"]))
            if check and check(bg):          # 文字・数字・ロゴが写った → カテゴリーの安全な場面で作り直す
                bg = generate_background(safe_prompt(None, article["category"]))
                if check(bg):
                    article["image_check"] = "text"
                    print(f"[info] 作り直しても文字が写るので画像を使いません({article['id']})")
                    return None
        _BG_CACHE[article["id"]] = bg
        if jp_font(20):
            data = news_card(bg, article, site_name, label=label[:40])
        else:
            data = compose(bg, article["category"], article.get("coin"), site_name)
        base = f"{article['id'][:4]}/{article['id'][4:6]}/{article['id']}"
        article["thumb"] = store(f"{base}-t.jpg", square_thumb(bg))   # 一覧用の小さな画像(文字なし)
        return store(f"{base}.jpg", data)
    except (urllib.error.URLError, RuntimeError, KeyError, ValueError, OSError, TimeoutError) as e:
        print(f"[warn] 画像を作れませんでした({article['id']}): {e}")
        return None


def square_thumb(bg, size=240):
    """一覧に小さく出す用。文字を重ねない正方形(切れた文字が出ないように)。"""
    w, h = bg.size
    side = min(w, h)
    img = bg.crop(((w - side) // 2, (h - side) // 2, (w - side) // 2 + side, (h - side) // 2 + side))
    out = io.BytesIO()
    img.resize((size, size), Image.LANCZOS).save(out, "JPEG", quality=80)
    return out.getvalue()


def thumb_from_saved(key, size=240):
    """以前の記事画像(文字入り 1200x675)から、文字の無い中央上寄りを切り出す。
    左の文字(〜x340)と右下の変動率パネル(x820〜, y500〜)を避ける。"""
    p = IMAGES_DIR / key
    if not p.exists():
        return None
    try:
        img = Image.open(p).convert("RGB")
        sx, sy = img.width / W, img.height / H
        img = img.crop((int(360 * sx), int(20 * sy), int(840 * sx), int(500 * sy)))
        out = io.BytesIO()
        img.resize((size, size), Image.LANCZOS).save(out, "JPEG", quality=80)
        return store(key[:-4] + "-t.jpg", out.getvalue())
    except OSError:
        return None


def make_briefing_image(b, site_name):
    if not Image:
        return None
    try:
        if jp_font(20) and b.get("headline"):
            bg = next((_BG_CACHE[i] for i in b.get("article_ids", []) if i in _BG_CACHE), None)
            data = brief_card(b, site_name, bg)
        else:
            data = briefing_image(b, site_name)
        return store(f"{b['date'][:4]}/{b['date'][5:7]}/brief-{b['id']}.jpg", data)
    except OSError as e:
        print(f"[warn] まとめ画像を作れませんでした: {e}")
        return None


def prune_local_images(keep_days):
    """リポジトリ保存の場合、古い画像を消して容量を一定に保つ(記事はSVG表示に戻る)。"""
    if r2_enabled() or not IMAGES_DIR.exists():
        return 0
    limit = (now_jst() - timedelta(days=keep_days)).strftime("%Y%m%d")
    n = 0
    for p in IMAGES_DIR.rglob("*.jpg"):
        m = re.search(r"(\d{4})-?(\d{2})-?(\d{2})", p.name)
        if m and "".join(m.groups()) < limit:
            p.unlink()
            n += 1
    return n


# ---------------------------------------------------------------- 実データのチャート画像(SNS共有用)
def fmt_jpy(v):
    if v >= 1000:
        return f"\u00a5{v:,.0f}"
    if v >= 1:
        return f"\u00a5{v:,.1f}"
    return f"\u00a5{v:.4f}"


def chart_image(coin, site_name):
    """記事作成時点の、実際の7日間の価格チャート。文字は英数字だけ(どの環境でも表示できる)。"""
    spark = spark_jpy(coin)
    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=(int(11 + 9 * t), int(23 + 17 * t), int(48 + 26 * t)))
    ch = coin.get("change_24h") or 0
    col = UP if ch > 0 else DOWN if ch < 0 else FLAT
    d.rectangle((56, 56, 112, 61), fill=GOLD)
    d.text((56, 76), f"{coin['symbol']} / JPY  \u00b7  7 DAYS", font=font(30), fill=GOLD)
    d.text((W - 56, 76), site_name.upper(), font=font(26, "ExtraBold"), fill=(255, 255, 255), anchor="ra")
    price = coin.get("jpy") or (spark[-1] if spark else 0)
    d.text((56, 130), fmt_jpy(price), font=font(76, "ExtraBold"), fill=(255, 255, 255))
    sign = "+" if ch > 0 else "\u2212" if ch < 0 else "\u00b1"
    d.text((56, 226), f"24H  {sign}{abs(ch):.2f}%", font=font(36, "ExtraBold"), fill=col)
    if len(spark) >= 2:
        x0, x1, y0, y1 = 56, W - 56, 300, H - 70
        lo, hi = min(spark), max(spark)
        rng = (hi - lo) or 1
        pts = [(x0 + (x1 - x0) * i / (len(spark) - 1), y1 - (y1 - y0) * (v - lo) / rng) for i, v in enumerate(spark)]
        trend = UP if spark[-1] >= spark[0] else DOWN
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        ld.polygon(pts + [(x1, y1), (x0, y1)], fill=(*trend, 40))
        img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
        d = ImageDraw.Draw(img)
        for gy in (y0, (y0 + y1) / 2, y1):
            d.line([(x0, gy), (x1, gy)], fill=(52, 64, 92), width=1)
        d.line(pts, fill=trend, width=5, joint="curve")
        d.ellipse((pts[-1][0] - 8, pts[-1][1] - 8, pts[-1][0] + 8, pts[-1][1] + 8), fill=trend)
        d.text((x1, y0 - 34), "HIGH " + fmt_jpy(hi), font=font(22), fill=(170, 180, 198), anchor="ra")
        d.text((x1, y1 + 14), "LOW " + fmt_jpy(lo), font=font(22), fill=(170, 180, 198), anchor="ra")
        d.text((x0, y1 + 14), "7 DAYS AGO", font=font(22), fill=(148, 163, 184))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85, progressive=True)
    return out.getvalue()


def make_chart_image(article, site_name):
    if not Image or not (article.get("coin") or {}).get("spark"):
        return None
    try:
        data = chart_card(article, site_name) if jp_font(20) else chart_image(article["coin"], site_name)
        return store(f"{article['id'][:4]}/{article['id'][4:6]}/{article['id']}.jpg", data)
    except OSError as e:
        print(f"[warn] チャート画像を作れませんでした: {e}")
        return None


def weekly_card(w, site_name, site_url=""):
    """note の見出し画像・週間まとめのSNS画像(1280x670、note の推奨サイズ)。"""
    CW, CH = 1280, 670
    img = Image.new("RGB", (CW, CH), NAVY)
    d = ImageDraw.Draw(img)
    for y in range(CH):                       # うっすら縦グラデーション
        t = y / CH
        d.line([(0, y), (CW, y)], fill=(int(11 + 10 * t), int(23 + 18 * t), int(48 + 28 * t)))
    # 背景の飾り(右上の淡い折れ線)
    pts = [(640 + i * 34, 200 - 60 * __import__("math").sin(i / 2.2) - i * 6) for i in range(20)]
    d.line(pts, fill=(36, 56, 96), width=6, joint="curve")
    try:
        s, e = w["start"], w["end"]
        span = f"{int(s[5:7])}/{int(s[8:10])}〜{int(e[5:7])}/{int(e[8:10])}"
    except (KeyError, ValueError):
        span = ""
    d.rectangle((64, 96, 124, 102), fill=GOLD)
    d.text((64, 116), "週間まとめ", font=jp_font(36, "Bold"), fill=GOLD)
    lw = d.textlength("週間まとめ", font=jp_font(36, "Bold"))
    d.text((64 + lw + 18, 122), span, font=jp_font(30, "Regular"), fill=(203, 213, 225))
    f, lines, size = fit_headline(d, w.get("title", ""), CW - 128, 2, sizes=(76, 70, 64, 58, 52))
    draw_lines(d, 64, 186, lines, f, size, lh=1.28)
    coins = (w.get("prices") or [])[:5]
    if coins:
        top = 186 + 2 * 76 * 1.28 + 34
        panel = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
        ImageDraw.Draw(panel).rounded_rectangle((48, top, CW - 48, top + 104), radius=14, fill=(7, 16, 31, 220))
        img = Image.alpha_composite(img.convert("RGBA"), panel)
        d = ImageDraw.Draw(img)
        cw = (CW - 96) / len(coins)
        for i, c in enumerate(coins):
            cx = 48 + cw * i + cw / 2
            ch = c.get("change_7d") or 0
            col = UP if ch > 0 else DOWN if ch < 0 else FLAT
            d.text((cx, top + 18), c["symbol"], font=font(24, "Bold"), fill=(203, 213, 225), anchor="mt")
            d.text((cx, top + 50), _change_text(ch), font=jp_font(34, "Bold"), fill=col, anchor="mt")
        d.text((48, top + 116), "7日間の値動き(円建て)", font=jp_font(20, "Regular"), fill=(148, 163, 184))
    d.text((CW - 64, CH - 70), site_name.upper(), font=font(30, "ExtraBold"), fill=(255, 255, 255), anchor="ra")
    d.text((CW - 64, CH - 34), "3分でわかる、暗号資産ニュース", font=jp_font(20, "Regular"), fill=(148, 163, 184), anchor="ra")
    if site_url:
        d.text((64, CH - 52), site_url, font=font(24, "Bold"), fill=GOLD)
    return _jpeg(img, 88)


def make_weekly_image(w, site_name, site_url=""):
    """週間まとめの画像を作って保存する(日本語フォントが無い環境では作らない)。"""
    if not Image or not jp_font(20):
        return None
    try:
        return store(f"{w['start'][:4]}/{w['start'][5:7]}/weekly-{w['id']}.jpg", weekly_card(w, site_name, site_url))
    except OSError as e:
        print(f"[warn] 週間まとめの画像を作れませんでした: {e}")
        return None


# ---------------------------------------------------------------- 市況レポートのカード(X 投稿用・実データのみ)
WEEK_JA = "月火水木金土日"


def _fng_color(v):
    return ((217, 67, 75) if v <= 24 else (238, 138, 58) if v <= 44 else (154, 163, 178) if v <= 55
            else (92, 191, 135) if v <= 75 else (22, 160, 106))


def market_card(snapshot, spark, when, site_name):
    """1200x675(X で切れない 16:9)。数字はすべて CoinGecko / Alternative.me の実データ。"""
    import math
    CW, CH = 1200, 675
    img = Image.new("RGB", (CW, CH), NAVY)
    d = ImageDraw.Draw(img)
    for y in range(CH):
        t = y / CH
        d.line([(0, y), (CW, y)], fill=(int(11 + 9 * t), int(23 + 17 * t), int(48 + 26 * t)))
    s = snapshot
    x = chip(d, 56, 40, "市況レポート", jp_font(26, "Bold"), GOLD, border=GOLD) + 16
    d.text((x, 62), when, font=jp_font(26, "Regular"), fill=(190, 200, 216), anchor="lm")
    d.text((CW - 56, 62), site_name.upper(), font=font(26, "ExtraBold"), fill=(255, 255, 255), anchor="rm")

    # 左: ビットコインの価格と7日間の線
    d.text((56, 128), "ビットコイン BTC / 円", font=jp_font(28, "Regular"), fill=(190, 200, 216))
    d.text((52, 166), f"¥{s['btc_jpy']:,.0f}", font=font(86, "ExtraBold"), fill=(255, 255, 255))
    y = 282
    xx = 56
    for label, ch in (("24時間", s.get("btc_24h")), ("7日間", s.get("btc_7d"))):
        if ch is None:
            continue
        col = UP if ch > 0 else DOWN if ch < 0 else FLAT
        d.text((xx, y), label, font=jp_font(28, "Regular"), fill=(170, 180, 198))
        lw = d.textlength(label, font=jp_font(28, "Regular"))
        d.text((xx + lw + 12, y - 4), _change_text(ch), font=jp_font(36, "Bold"), fill=col)
        xx += lw + 12 + d.textlength(_change_text(ch), font=jp_font(36, "Bold")) + 40
    if len(spark) >= 2:
        x0, x1, y0, y1 = 56, 700, 350, 500
        lo, hi = min(spark), max(spark)
        rng = (hi - lo) or 1
        pts = [(x0 + (x1 - x0) * i / (len(spark) - 1), y1 - (y1 - y0) * (v - lo) / rng) for i, v in enumerate(spark)]
        trend = UP if spark[-1] >= spark[0] else DOWN
        fill = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
        ImageDraw.Draw(fill).polygon(pts + [(x1, y1), (x0, y1)], fill=(*trend, 40))
        img = Image.alpha_composite(img.convert("RGBA"), fill).convert("RGB")
        d = ImageDraw.Draw(img)
        d.line(pts, fill=trend, width=5, joint="curve")
        d.text((x0, y1 + 10), "7日前", font=jp_font(20, "Regular"), fill=(148, 163, 184))
        d.text((x1, y1 + 10), "今", font=jp_font(20, "Regular"), fill=(148, 163, 184), anchor="ra")

    # 右: 恐怖・強欲指数のメーター
    if s.get("fng") is not None:
        v = max(0, min(100, int(s["fng"])))
        cx, cy, r = 950, 330, 150
        segs = [(0, 25, (217, 67, 75)), (25, 45, (238, 138, 58)), (45, 55, (154, 163, 178)),
                (55, 75, (92, 191, 135)), (75, 100, (22, 160, 106))]
        for a0, a1, col in segs:
            d.arc((cx - r, cy - r, cx + r, cy + r), 180 + a0 * 1.8 + 1, 180 + a1 * 1.8 - 1, fill=col, width=26)
        ang = math.pi * (1 - v / 100)
        nx, ny = cx + (r - 40) * math.cos(ang), cy - (r - 40) * math.sin(ang)
        d.line([(cx, cy), (nx, ny)], fill=(255, 255, 255), width=6)
        d.ellipse((cx - 10, cy - 10, cx + 10, cy + 10), fill=(255, 255, 255))
        d.text((cx, 128), "恐怖・強欲指数", font=jp_font(28, "Regular"), fill=(190, 200, 216), anchor="mt")
        d.text((cx, cy + 22), str(v), font=font(64, "ExtraBold"), fill=(255, 255, 255), anchor="mt")
        from x_post import fng_label
        d.text((cx, cy + 96), fng_label(v), font=jp_font(30, "Bold"), fill=_fng_color(v), anchor="mt")
        sub = "  ".join(t for t in (f"前日 {s['fng_prev']}" if s.get("fng_prev") is not None else "",
                                    f"1週間前 {s['fng_week']}" if s.get("fng_week") is not None else "") if t)
        d.text((cx, cy + 142), sub, font=jp_font(22, "Regular"), fill=(170, 180, 198), anchor="mt")

    # 下: ほかの銘柄と市場全体
    y = 560
    xx = 56
    for c in s.get("alts", []):
        ch = c.get("change_24h")
        if ch is None:
            continue
        col = UP if ch > 0 else DOWN if ch < 0 else FLAT
        d.text((xx, y), c["symbol"], font=font(26, "Bold"), fill=(203, 213, 225))
        sw = d.textlength(c["symbol"], font=font(26, "Bold"))
        d.text((xx + sw + 8, y - 2), _change_text(ch), font=jp_font(28, "Bold"), fill=col)
        xx += sw + 8 + d.textlength(_change_text(ch), font=jp_font(28, "Bold")) + 30
    if s.get("cap_jpy"):
        d.text((950, 520), f"時価総額 {s['cap_jpy'] / 1e12:,.0f}兆円 ・ BTC比率 {s.get('btc_dom') or 0:.1f}%",
               font=jp_font(24, "Bold"), fill=(230, 235, 242), anchor="mt")
    d.line([(56, 616), (CW - 56, 616)], fill=(40, 58, 92), width=2)
    d.text((56, 632), "24時間の変動・円建て  価格: CoinGecko  恐怖・強欲指数: Alternative.me",
           font=jp_font(20, "Regular"), fill=(148, 163, 184))
    return _jpeg(img, 88)


def make_market_image(slot_key, snapshot, spark, site_name):
    """市況カードを作って保存し、キーを返す。古いカード(7日より前)は消す。"""
    if not Image or not jp_font(20):
        return None
    y, m, dd, slot = slot_key[:4], slot_key[5:7], slot_key[8:10], slot_key[11:]
    from datetime import date
    wd = WEEK_JA[date(int(y), int(m), int(dd)).weekday()]
    when = f"{int(m)}/{int(dd)}({wd}) {({'am': '朝', 'noon': '昼', 'pm': '夜'}).get(slot, '')} ・ {now_jst():%H:%M}時点"
    key = store(f"{y}/{m}/market-{slot_key}.jpg", market_card(snapshot, spark, when, site_name))
    if not r2_enabled() and IMAGES_DIR.exists():
        limit = (now_jst() - timedelta(days=7)).strftime("%Y-%m-%d")
        for p in IMAGES_DIR.rglob("market-*.jpg"):
            if p.stem[7:17] < limit:
                p.unlink()
    return key
