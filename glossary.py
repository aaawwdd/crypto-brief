"""
用語集(暗号資産の「〇〇とは?」ページ)のデータと、AIへの指示。
- 用語はニュースの「用語メモ」と、下の基本用語リストから自動で増える
- 1回の更新で数個ずつ、AIが解説を書いて data/glossary/ に保存する
"""
import hashlib
import re
import unicodedata

from common import DATA_DIR, now_jst, read_json, write_json

GLOSSARY_DIR = DATA_DIR / "glossary"
SKIP_PATH = DATA_DIR / "glossary_skip.json"

# 初心者がまず検索する基本用語(ニュースに出てこなくても順番に作る)
SEED_TERMS = [
    "ビットコイン", "イーサリアム", "XRP", "ソラナ", "ドージコイン", "暗号資産", "ブロックチェーン",
    "ウォレット", "秘密鍵", "シードフレーズ", "取引所", "販売所", "DEX", "ステーブルコイン", "DeFi",
    "NFT", "ステーキング", "マイニング", "半減期", "ガス代", "レイヤー2", "スマートコントラクト",
    "トークン", "アルトコイン", "時価総額", "ビットコインETF", "コールドウォレット", "ホットウォレット",
    "二段階認証", "分離課税", "総合課税", "雑所得", "ホワイトペーパー", "エアドロップ", "ICO", "IEO",
    "ミームコイン", "RWA", "CBDC", "流動性", "レバレッジ取引", "ロスカット", "指値注文", "成行注文",
    "スプレッド", "ドルコスト平均法", "ハードフォーク", "プルーフ・オブ・ワーク", "プルーフ・オブ・ステーク",
    "ノード", "ハッシュレート", "オンチェーン", "ブリッジ", "ラグプル", "フィッシング詐欺", "量子耐性",
    "リステーキング", "オラクル", "DAO", "マネーロンダリング対策", "トラベルルール", "ステーブルコイン規制",
]

GROUPS = [("あ", "あいうえおぁぃぅぇぉゔ"), ("か", "かきくけこがぎぐげご"), ("さ", "さしすせそざじずぜぞ"),
          ("た", "たちつてとだぢづでどっ"), ("な", "なにぬねの"), ("は", "はひふへほばびぶべぼぱぴぷぺぽ"),
          ("ま", "まみむめも"), ("や", "やゆよゃゅょ"), ("ら", "らりるれろ"), ("わ", "わをん")]

PROMPT = """あなたは日本の暗号資産(仮想通貨)メディア「{site}」の用語集の編集者です。
次の用語について、初心者向けの用語解説を書いてください。

# 用語
{words}

# ルール
- 正確さが最優先。確かでないこと・最新の数字(価格、件数、日付など変わりやすいもの)は書かない
- 投資を勧める表現・将来の価格予想は書かない
- 人物名、特定の会社・取引所・商品の名前、一度きりの出来事は用語集に向かないので "skip": true にする
  (ただしビットコインなどの主要な暗号資産と、その仕組みに関する言葉は作る)
- 暗号資産と関係のない一般的な言葉も "skip": true
- やさしい日本語で。専門用語を使う時は短く言い換える。元の文章をそのまま写さない

# 出力(JSONのみ)
{{"terms": [
  {{"word": "用語(表記をそろえる。例: ステーキング)", "skip": false,
    "yomi": "ひらがなの読み(例: すてーきんぐ / DeFi → でぃーふぁい)",
    "slug": "英小文字とハイフンだけのURL用の名前(例: staking, layer-2)",
    "aliases": ["別の書き方があれば(例: ステーク)"],
    "short": "ひとことで言うと(60文字以内の1文)",
    "meaning": "意味(2〜3文、150文字程度)",
    "how": "仕組み・具体例(2〜4文、250文字以内)",
    "caution": "注意点・リスク(1〜3文、150文字以内。特になければ空文字)",
    "japan": "日本での扱い・日本の読者に関係すること(確かな場合だけ。150文字以内、なければ空文字)",
    "related": ["関連する用語(最大5つ)"]}}
]}}
"""

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def norm(word):
    """表記ゆれをそろえて比べる(全角半角・大文字小文字・中黒・空白)。"""
    w = unicodedata.normalize("NFKC", str(word or "")).lower()
    return re.sub(r"[\s・･\-_()()「」]", "", w)


def load_glossary():
    """保存済みの用語(読みの順)。"""
    terms = []
    if GLOSSARY_DIR.exists():
        for p in GLOSSARY_DIR.glob("*.json"):
            t = read_json(p)
            if t and t.get("slug") and t.get("word"):
                terms.append(t)
    terms.sort(key=lambda t: (group_of(t)[0] == "英数", t.get("yomi") or t["word"]))
    return terms


def group_of(t):
    """50音の行(あ・か・さ…)。読みが無い・英字なら「英数」。"""
    y = unicodedata.normalize("NFKC", t.get("yomi") or "")
    first = y[:1]
    for g, chars in GROUPS:
        if first and first in chars:
            return g, GROUPS.index((g, chars))
    return "英数", 99


def known_words(terms):
    """作成済みの言葉(別表記も含む)。"""
    known = set()
    for t in terms:
        known.add(norm(t["word"]))
        for a in t.get("aliases") or []:
            known.add(norm(a))
    return known


def pending_words(terms, articles, limit):
    """まだ作っていない用語: 最近のニュースに出た言葉を先に、次に基本用語。"""
    known = known_words(terms)
    skipped = {norm(w) for w in (read_json(SKIP_PATH, []) or [])}
    out, seen = [], set()
    news_terms = [((a.get("term") or {}).get("word") or "") for a in articles[:120]]
    for w in news_terms + SEED_TERMS:
        w = w.strip()
        n = norm(w)
        if not w or len(w) > 25 or n in known or n in skipped or n in seen:
            continue
        seen.add(n)
        out.append(w)
        if len(out) >= limit:
            break
    return out


def _clip(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def save_terms(result, asked, terms):
    """AIの答えを確かめて保存する。保存した数を返す。"""
    known = known_words(terms)
    slugs = {t["slug"] for t in terms}
    skips = read_json(SKIP_PATH, []) or []
    asked_n = {norm(w): w for w in asked}
    saved = 0
    now = now_jst().isoformat(timespec="seconds")
    for t in (result or {}).get("terms", []):
        word = _clip(t.get("word"), 25)
        n = norm(word)
        if not word:
            continue
        if t.get("skip") or not t.get("meaning") or not t.get("short"):
            skips.append(asked_n.get(n, word))
            continue
        if n in known:
            continue
        slug = unicodedata.normalize("NFKC", str(t.get("slug") or "")).strip().lower()
        slug = re.sub(r"-+", "-", re.sub(r"[^a-z0-9-]", "", re.sub(r"[\s_]+", "-", slug))).strip("-")
        if not _SLUG_RE.match(slug) or len(slug) > 40:
            slug = "term-" + hashlib.md5(n.encode()).hexdigest()[:8]
        base, k = slug, 2
        while slug in slugs:
            slug, k = f"{base}-{k}", k + 1
        yomi = re.sub(r"[^ぁ-ゖー]", "", unicodedata.normalize("NFKC", str(t.get("yomi") or "")))
        entry = {
            "word": word, "slug": slug, "yomi": yomi[:40],
            "aliases": [_clip(a, 25) for a in (t.get("aliases") or [])[:4] if a and norm(a) != n],
            "short": _clip(t["short"], 70), "meaning": _clip(t["meaning"], 260),
            "how": _clip(t.get("how"), 330), "caution": _clip(t.get("caution"), 200),
            "japan": _clip(t.get("japan"), 200),
            "related": [_clip(r, 25) for r in (t.get("related") or [])[:5] if r],
            "created": now, "updated": now,
        }
        write_json(GLOSSARY_DIR / f"{slug}.json", entry)
        known.add(n)
        for a in entry["aliases"]:
            known.add(norm(a))
        slugs.add(slug)
        saved += 1
    # 尋ねたのに答えが無かった言葉は、次回もう一度試す(記録しない)
    write_json(SKIP_PATH, sorted(set(skips))[-500:])
    return saved
