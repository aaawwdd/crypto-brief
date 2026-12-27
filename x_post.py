"""
X(旧Twitter)への自動投稿の準備。
- 朝・昼・夜の更新ごとに「次に投稿する1本」を決める(まとめ → 点検で問題があれば市況レポート)
- 記事の数字・値動きの言葉を点検し、問題のある記事が入ったまとめは投稿しない
- 新しいニュースがない回は、実際の価格データとAIの短い見立てで「市況レポート」を作る
投稿そのものは、Buffer を使う予約作業(Claude)が /x-kit/next.json を読んで行う。
"""
import re
from datetime import timedelta

from common import DATA_DIR, now_jst, read_json, write_json

HOLD_PATH = DATA_DIR / "x_hold.json"        # 直すまで X に使わない記事(運営者が決める)
NOTE_DIR = DATA_DIR / "market_notes"        # 市況レポートの記録(時間帯ごと)
FNG_JA = {0: "極度の恐怖", 25: "恐怖", 45: "中立", 56: "強欲", 76: "極度の強欲"}


def fng_label(v):
    v = int(v)
    return "極度の恐怖" if v <= 24 else "恐怖" if v <= 44 else "中立" if v <= 55 else "強欲" if v <= 75 else "極度の強欲"


def x_len(text):
    """X の文字数: 日本語などは2、英数字は1、URL は23として数える。"""
    n = 0
    for part in re.split(r"(https?://\S+)", text):
        if part.startswith("http"):
            n += 23
        else:
            n += sum(1 if ord(ch) < 0x1100 else 2 for ch in part)
    return n


def hold_ids():
    data = read_json(HOLD_PATH, {}) or {}
    return set(data.get("ids", []))


# ---------------------------------------------------------------- 数字の点検
UNIT = {"兆": 1e12, "億": 1e8, "百万": 1e6, "万": 1e4, "千": 1e3}
NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(兆|億|百万|万|千)?((?<=[兆億万])\s*\d[\d,]*\s*(?:億|万)?)?")


def numbers_in(text):
    """「4万5000ドル」「1.2億」「45,000」などを数値にして集める。"""
    text = (text or "").translate(str.maketrans("０１２３４５６７８９．，", "0123456789.,"))
    out = set()
    for m in NUM.finditer(text):
        try:
            v = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if m.group(2):
            v *= UNIT[m.group(2)]
        if m.group(3):
            t, u = m.group(3).strip(), 1
            if t.endswith(("億", "万")):
                u, t = UNIT[t[-1]], t[:-1]
            try:
                v += float(t.replace(",", "")) * u
            except ValueError:
                pass
        out.add(v)
    return out


def article_text(a):
    detail = a.get("detail") or []
    detail = "".join(detail) if isinstance(detail, list) else str(detail)
    return " ".join([a.get("title", ""), " ".join(a.get("summary") or []), detail, a.get("background") or ""])


def card_matches(a):
    """数字カードの数字が、見出し・3行・本文・背景のどこかに同じ値で出ているか。"""
    kf = a.get("key_figure") or {}
    if not kf.get("value"):
        return True
    card = numbers_in(f"{kf.get('value')}{kf.get('unit', '')}")
    if not card:
        return True
    text = numbers_in(article_text(a))
    return any(abs(k - t) <= max(1e-9, abs(k) * 0.005) for k in card for t in text)


# 値動きの言葉と、実際の24時間の変動率(%)の範囲
MOVE_WORDS = [("暴騰", 10, 1e9), ("暴落", 10, 1e9), ("急騰", 5, 10), ("急落", 5, 10),
              ("上昇", 2, 5), ("下落", 2, 5), ("反発", 2, 5), ("反落", 2, 5), ("続伸", 2, 5), ("続落", 2, 5),
              ("横ばい", 0, 2), ("小動き", 0, 2), ("推移", 0, 2)]
UP_WORDS = ("上昇", "急騰", "暴騰", "反発", "続伸", "回復", "高騰")
DOWN_WORDS = ("下落", "急落", "暴落", "反落", "続落", "下げ")
LONG_PERIOD = re.compile(r"週間|1週|先週|今週|月間|今月|先月|か月|カ月|ヶ月|今年|年初|年間|昨年|前年")


def price_problems(a):
    coin = a.get("coin") or {}
    ch = coin.get("change_24h")
    title = a.get("title", "")
    if ch is None or not coin.get("symbol") or "株価" in title or LONG_PERIOD.search(title):
        return []
    if a.get("price_note"):   # 見出しの値動きは元記事の時点のもの(記事に注記あり)
        return []
    from visuals import is_late
    if is_late(a):            # 掲載が遅れた記事は24時間の変動率を出していない
        return []
    if not (coin.get("name", "") in title or re.search(rf"(?<![A-Za-z]){coin['symbol']}(?![A-Za-z])", title)):
        return []
    out = []
    for w, lo, hi in MOVE_WORDS:
        if w in title:
            if not (lo <= abs(ch) < hi):
                out.append(f"見出しの「{w}」と実際の24時間の変動({ch:+.2f}%)が合わない")
            break
    if any(w in title for w in UP_WORDS) and ch < 0:
        out.append(f"見出しは上げ、実際は {ch:+.2f}%")
    if any(w in title for w in DOWN_WORDS) and ch > 0:
        out.append(f"見出しは下げ、実際は {ch:+.2f}%")
    m = re.search(r"(\d+(?:\.\d+)?)\s*[%％]", title)
    if m and abs(float(m.group(1)) - abs(ch)) > 1.0:
        out.append(f"見出しの{m.group(0)}と実際の24時間の変動({ch:+.2f}%)が合わない")
    return out


def article_problems(a, held=None):
    held = hold_ids() if held is None else held
    out = []
    if a["id"] in held:
        out.append("運営者が投稿を止めている記事")
    if not card_matches(a):
        kf = a["key_figure"]
        out.append(f"数字カード「{kf.get('value')}{kf.get('unit', '')}」が本文にない")
    out += price_problems(a)
    return out


def briefing_problems(b, by_id, held=None):
    held = hold_ids() if held is None else held
    out = []
    for aid in b.get("article_ids", []):
        a = by_id.get(aid)
        if a:
            out += [f"{aid}: {p}" for p in article_problems(a, held)]
    return out


# ---------------------------------------------------------------- 市況レポート
BANNED = ("買い", "売り", "必ず", "確実", "絶対", "推奨", "おすすめ", "オススメ", "チャンス", "目標", "爆上",
          "儲", "損切", "仕込", "底値", "天井", "今すぐ", "急げ", "間違いな")

COMMENT_PROMPT = """あなたは暗号資産ニュースサイトの編集者です。下の実際のデータだけを見て、
日本の初心者向けに、今の相場の様子を短く伝える「ひとこと見立て」を書いてください。

データ({when}時点):
{data}

ルール:
- 日本語で1〜2文、合わせて60文字以内
- 数字は書かない(数字は別の行に正確に載せるため)
- 「買い」「売り」「必ず」「確実」「目標」など、売買を勧める言葉や断定は使わない
- 先のことは「〜が続けば」「〜に注目」のような条件や注目点の形にとどめる
- データにない出来事やニュースを作らない

JSONだけで答えてください: {{"comment": "…"}}"""


def comment_ok(text):
    text = (text or "").strip()
    if not text or len(text) > 70:
        return False
    if re.search(r"[0-9０-９]", text):
        return False
    return not any(b in text for b in BANNED)


def fallback_comment(fng, btc_change):
    """AIが使えない時の見立て(実データだけで決まる定型文)。"""
    if fng is None:
        mood = ""
    else:
        v = int(fng)
        mood = ("投資家心理は冷え込んだままです。" if v <= 24 else "やや慎重なムードです。" if v <= 44 else
                "強弱どちらにも傾かない中立ムードです。" if v <= 55 else "やや楽観的なムードです。" if v <= 75 else
                "楽観ムードが強まっています。")
    if btc_change is None:
        move = ""
    else:
        a = abs(btc_change)
        move = ("値動きは落ち着いています。" if a < 2 else
                ("上向きの一日です。" if btc_change > 0 else "下向きの一日です。") if a < 5 else
                "大きく動いており、急な反動にも注意したい局面です。")
    return (mood + move).strip() or "大きな材料は少なく、様子見の雰囲気です。"


def market_snapshot(prices, market):
    coins = {c["symbol"]: c for c in (prices or {}).get("coins", [])}
    btc = coins.get("BTC") or {}
    st = btc.get("stats") or {}
    g = (market or {}).get("global") or {}
    fng = (market or {}).get("fng") or {}
    return {
        "btc_jpy": btc.get("jpy"), "btc_24h": btc.get("change_24h"), "btc_7d": st.get("change_7d"),
        "alts": [{"symbol": s, "change_24h": coins[s].get("change_24h")} for s in ("ETH", "XRP", "SOL", "DOGE") if s in coins],
        "fng": fng.get("value"), "fng_prev": fng.get("prev"), "fng_week": fng.get("week"),
        "cap_jpy": g.get("market_cap_jpy"), "cap_24h": g.get("change_24h"), "btc_dom": g.get("btc_dominance"),
    }


def snapshot_lines(s):
    rows = []
    if s.get("btc_jpy"):
        seven = f"、7日間 {s['btc_7d']:+.1f}%" if s.get("btc_7d") is not None else ""
        rows.append(f"ビットコイン: {s['btc_jpy']:,.0f}円(24時間 {s['btc_24h']:+.2f}%{seven})")
    for c in s.get("alts", []):
        if c.get("change_24h") is not None:
            rows.append(f"{c['symbol']}: 24時間 {c['change_24h']:+.2f}%")
    if s.get("fng") is not None:
        rows.append(f"恐怖・強欲指数: {s['fng']}({fng_label(s['fng'])})、前日 {s.get('fng_prev')}、1週間前 {s.get('fng_week')}")
    if s.get("cap_jpy"):
        rows.append(f"暗号資産全体の時価総額: 24時間 {s.get('cap_24h') or 0:+.2f}%、ビットコインの比率 {s.get('btc_dom') or 0:.1f}%")
    return "\n".join(rows)


def make_note(slot_key, prices, market, ask_ai=None, make_image=None):
    """時間帯ごとの市況レポートを作って保存する。ask_ai(prompt)->dict、make_image(slot_key, snapshot)->画像キー。"""
    s = market_snapshot(prices, market)
    if not s.get("btc_jpy"):
        return None
    comment, source = None, "template"
    if ask_ai:
        try:
            res = ask_ai(COMMENT_PROMPT.format(when=f"{now_jst():%m/%d %H:%M}", data=snapshot_lines(s)))
            cand = (res or {}).get("comment", "") if isinstance(res, dict) else ""
            if comment_ok(cand):
                comment, source = cand.strip(), "ai"
            else:
                print(f"[info] 市況のひとことが規則に合わないので定型文を使います: {cand[:60]}")
        except Exception as e:   # AIの不調で投稿を止めない
            print(f"[info] 市況のひとことをAIで作れませんでした: {e}")
    if not comment:
        comment = fallback_comment(s.get("fng"), s.get("btc_24h"))
    note = {"slot": slot_key, "made": now_jst().isoformat(timespec="minutes"), "snapshot": s,
            "comment": comment, "comment_source": source, "image": None}
    if make_image:
        try:
            note["image"] = make_image(slot_key, s)
        except Exception as e:
            print(f"[warn] 市況カードを作れませんでした: {e}")
    NOTE_DIR.mkdir(parents=True, exist_ok=True)
    write_json(NOTE_DIR / f"{slot_key}.json", note)
    limit = (now_jst() - timedelta(days=14)).strftime("%Y-%m-%d")
    for p in NOTE_DIR.glob("*.json"):       # 2週間より古い記録は消す
        if p.stem[:10] < limit:
            p.unlink()
    return note


def load_note(slot_key):
    return read_json(NOTE_DIR / f"{slot_key}.json")


SLOT_WORD = {"am": "朝", "noon": "昼", "pm": "夜"}


def market_post(note, site_url):
    """市況レポートの X 投稿文(280字以内に収める)。"""
    s = note["snapshot"]
    d = note["slot"][5:10].replace("-", "/").lstrip("0").replace("/0", "/")
    head = f"📊市況レポート|{d} {SLOT_WORD.get(note['slot'][11:], '')}"
    lines = []
    seven = f" / 7日 {s['btc_7d']:+.1f}%" if s.get("btc_7d") is not None else ""
    lines.append(f"BTC {s['btc_jpy']:,.0f}円(24h {s['btc_24h']:+.1f}%{seven})")
    if s.get("fng") is not None:
        lines.append(f"恐怖・強欲指数 {s['fng']}({fng_label(s['fng'])})")
    if s.get("cap_jpy"):
        cap = s["cap_jpy"] / 1e12
        lines.append(f"時価総額 {cap:,.0f}兆円・BTC比率 {s.get('btc_dom') or 0:.1f}%")
    tail = ["※AIによる自動分析・投資助言ではありません", "$BTC #仮想通貨", f"{site_url}/market/"]

    def compose(cmt, ls):
        return "\n".join([head, ""] + ls + ([""] + [cmt] if cmt else []) + [""] + tail)
    comment = note.get("comment") or ""
    text = compose(comment, lines)
    while x_len(text) > 280 and len(lines) > 1:     # 長すぎる時は下の数字の行から減らす
        lines.pop()
        text = compose(comment, lines)
    if x_len(text) > 280:
        text = compose("", lines)
    return text


def market_alt(note):
    s = note["snapshot"]
    parts = [f"ビットコイン {s['btc_jpy']:,.0f}円、24時間 {s['btc_24h']:+.2f}%"]
    if s.get("fng") is not None:
        parts.append(f"恐怖・強欲指数 {s['fng']}({fng_label(s['fng'])})")
    return "市況レポートのカード。" + "、".join(parts)
