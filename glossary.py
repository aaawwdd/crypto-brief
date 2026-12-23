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
REDIRECTS_PATH = DATA_DIR / "glossary_redirects.json"   # 統合して消した用語の古いURL → 新しいURL

# 表記は違うが同じ意味の言葉(左を右にまとめる)
SYNONYMS = {
    "耐量子性": "量子耐性", "耐量子暗号": "量子耐性暗号", "仮想通貨": "暗号資産",
    "マネロン": "マネーロンダリング", "分散型取引所": "DEX", "分散型金融": "DeFi",
}

# 編集部による修正(AIの解説で誤解を招く所を直す)。slug: {項目: 正しい文}
PATCHES = {
    "spot-etf": {"short": "運用会社が実際の暗号資産を保有し、投資家は証券口座から株と同じように売買できる投資信託。"},
}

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
  {{"word": "用語(かっこ書きを付けない。例: ステーキング / DeFi)", "skip": false,
    "yomi": "ひらがなの読み(例: すてーきんぐ / DeFi → でぃーふぁい)",
    "slug": "英小文字とハイフンだけのURL用の名前(例: staking, layer-2)",
    "aliases": ["別の書き方があれば(例: ステーク)"],
    "short": "ひとことで言うと(60文字以内の1文。誰が・何を、の主語をはっきり書く。「〜せずに」など読み違えやすい書き方をしない)",
    "meaning": "意味(2〜3文、150文字程度)",
    "how": "仕組み・具体例(2〜4文、250文字以内)",
    "caution": "注意点・リスク(1〜3文、150文字以内。特になければ空文字)",
    "japan": "日本での扱い・日本の読者に関係すること(確かな場合だけ。150文字以内、なければ空文字)",
    "related": ["関連する用語(最大5つ)"]}}
]}}
"""

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def norm(word):
    """表記ゆれをそろえて比べる(全角半角・大文字小文字・中黒・空白・かっこ書き・長音)。
    例: 「量子コンピューター」と「量子コンピュータ」、「ETF(上場投資信託)」と「ETF」は同じ言葉として扱う。"""
    w = unicodedata.normalize("NFKC", str(word or "")).lower()
    w = re.sub(r"\(.*?\)", "", w)
    return re.sub(r"[\s・･\-_「」ー]", "", w)


def split_paren(word):
    """「ETF(上場投資信託)」→ ("ETF", "上場投資信託")。"""
    w = unicodedata.normalize("NFKC", str(word or "")).strip()
    m = re.match(r"^(.+?)\s*\((.+?)\)\s*$", w)
    if not m:
        return str(word or "").strip(), ""
    return m.group(1).strip(), m.group(2).strip()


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
        word, inner = split_paren(_clip(t.get("word"), 40))
        word = _clip(word, 25)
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
            "aliases": [_clip(a, 25) for a in ([inner] if inner else []) + list(t.get("aliases") or [])[:4]
                        if a and norm(a) != n],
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


# ---------------------------------------------------------------- 整理(重複の統合・修正の反映)
def maintain():
    """重複した用語を1つにまとめ、かっこ書きの見出しを直し、編集部の修正を反映する。
    消した用語の古いURLは、まとめ先へ転送するよう記録する。戻り値: 変更した数"""
    terms = sorted(load_glossary(), key=lambda t: t.get("created", ""))
    redirects = read_json(REDIRECTS_PATH, {}) or {}
    kept, owner, changed = [], {}, 0
    for t in terms:
        base, inner = split_paren(t["word"])
        if inner:                                    # 「ETF(上場投資信託)」→「ETF」+ 別の言い方
            t["word"] = base
            if norm(inner) != norm(base) and inner not in t.get("aliases", []):
                t.setdefault("aliases", []).insert(0, inner)
            t["_dirty"] = True
        key = norm(SYNONYMS.get(t["word"], t["word"]))
        if key not in owner and t["word"] in SYNONYMS:   # 同じ意味の言葉が別の表記で先にある時
            key = next((k for k in owner if k == norm(SYNONYMS[t["word"]])), key)
        if key in owner:                             # 先に作られた方へまとめる
            main = owner[key]
            for a in [t["word"]] + list(t.get("aliases") or []):
                if a != main["word"] and a not in main.get("aliases", []):   # 表記違いも本文リンク用に残す
                    main.setdefault("aliases", []).append(a)
            for r in t.get("related") or []:
                if r not in main.get("related", []):
                    main.setdefault("related", []).append(r)
            main["_dirty"] = True
            redirects[t["slug"]] = main["slug"]
            (GLOSSARY_DIR / f"{t['slug']}.json").unlink(missing_ok=True)
            changed += 1
            continue
        kept.append(t)
        owner[key] = t
        owner.setdefault(norm(t["word"]), t)
        for a in t.get("aliases") or []:
            owner.setdefault(norm(a), t)
    for t in kept:
        for field, value in PATCHES.get(t["slug"], {}).items():
            if t.get(field) != value:
                t[field] = value
                t["_dirty"] = True
        if t.pop("_dirty", False):
            t["aliases"] = t.get("aliases", [])[:6]
            t["related"] = t.get("related", [])[:6]
            t["updated"] = now_jst().isoformat(timespec="seconds")
            write_json(GLOSSARY_DIR / f"{t['slug']}.json", t)
            changed += 1
    alive = {t["slug"] for t in kept}
    for old in list(redirects):                      # 転送先がさらに統合されていても最終的な行き先へ
        dest, hops = redirects[old], 0
        while dest in redirects and hops < 10:
            dest, hops = redirects[dest], hops + 1
        if old in alive or dest not in alive:
            redirects.pop(old)
        else:
            redirects[old] = dest
    write_json(REDIRECTS_PATH, redirects)
    return changed


# ---------------------------------------------------------------- AIによる見直し
REVIEW_PROMPT = """あなたは暗号資産メディアの校閲担当です。次の用語解説(JSON)を厳しくチェックしてください。

# チェックすること
- 事実の誤り(例: 現物ETFは実際の暗号資産を保有する。逆のことを書いていないか)
- 主語があいまいで、読み違えやすい文
- 確かでない数字・日付・制度の説明(日本の制度は特に慎重に。断定できないなら一般的な表現に直す)
- 投資を勧める表現、将来の価格予想
問題がなければ "ok": true。直す場合は "ok": false にして、直した後の文だけを "fix" に入れる(直さない項目は入れない)。

# 用語解説
{items}

# 出力(JSONのみ)
{{"reviews": [{{"slug": "…", "ok": true, "fix": {{}}, "note": "直した理由(短く)"}}]}}
"""
REVIEW_FIELDS = {"short": 70, "meaning": 260, "how": 330, "caution": 200, "japan": 200}


def to_review(terms, n):
    """まだ見直していない用語(古い順)。"""
    return [t for t in sorted(terms, key=lambda t: t.get("created", "")) if not t.get("reviewed")][:n]


def review_items_json(items):
    import json
    return json.dumps([{k: t.get(k, "") for k in ("slug", "word", *REVIEW_FIELDS)} for t in items],
                      ensure_ascii=False, indent=1)


def apply_reviews(result, items):
    """見直しの結果を反映。戻り値: (見直した数, 直した数)"""
    by_slug = {t["slug"]: t for t in items}
    now = now_jst().isoformat(timespec="seconds")
    done = fixed = 0
    for r in (result or {}).get("reviews", []):
        t = by_slug.get(str(r.get("slug", "")))
        if not t:
            continue
        fix = r.get("fix") or {}
        changes = {k: _clip(v, REVIEW_FIELDS[k]) for k, v in fix.items()
                   if k in REVIEW_FIELDS and isinstance(v, str) and (v.strip() or k in ("caution", "japan"))
                   and k not in PATCHES.get(t["slug"], {})}
        changes = {k: v for k, v in changes.items() if v != t.get(k)}
        if changes and not r.get("ok", False):
            t.update(changes)
            t["review_note"] = _clip(r.get("note"), 80)
            t["updated"] = now
            fixed += 1
        t["reviewed"] = now
        write_json(GLOSSARY_DIR / f"{t['slug']}.json", t)
        done += 1
    return done, fixed
