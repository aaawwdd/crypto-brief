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
import base64
import io
import json
import os
import re
import urllib.error
import urllib.request
from datetime import timedelta

from common import FONTS_DIR, IMAGES_DIR, now_jst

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
    "regulation": "a classical government building with columns at dusk, documents and a gavel in foreground",
    "etf": "modern glass skyscrapers of a financial district at night, trading screens glowing",
    "market": "abstract financial chart lines glowing on a dark trading screen, close-up",
    "tech": "abstract network of glowing nodes and lines, futuristic data center corridor",
    "japan": "Tokyo financial district skyline at blue hour, Marunouchi style office towers",
}
STYLE = ("editorial news photograph, cinematic lighting, shallow depth of field, "
         "deep navy and warm gold color palette, high detail, photorealistic, "
         "no text, no letters, no numbers, no logos, no watermark, no human faces")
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


# ---------------------------------------------------------------- 1) AIで背景
def safe_prompt(prompt, category):
    prompt = (prompt or "").strip()
    if not prompt or PERSON_WORDS.search(prompt):
        prompt = CAT_PROMPT.get(category, CAT_PROMPT["market"])
    return f"{prompt}, {STYLE}"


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


def make_article_image(article, image_prompt, site_name):
    """成功すれば保存キーを、失敗すれば None を返す(サイトはSVGで代用)。"""
    if not ai_enabled():
        return None
    try:
        bg = generate_background(safe_prompt(image_prompt, article["category"]))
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
        return store(f"{b['date'][:4]}/{b['date'][5:7]}/brief-{b['id']}.jpg", briefing_image(b, site_name))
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
    spark = coin.get("spark") or []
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
        return store(f"{article['id'][:4]}/{article['id'][4:6]}/{article['id']}.jpg",
                     chart_image(article["coin"], site_name))
    except OSError as e:
        print(f"[warn] チャート画像を作れませんでした: {e}")
        return None
