"""
週間まとめ(1週間の重要ニュース TOP5〜7)。
- 日曜の夕方の更新でその週の分を、作り忘れた時は次の更新で先週の分を作る
- AIが「今週の流れ」と各ニュースのポイントを書く(ニュースに書かれた事実だけ)
- サイトの /weekly/ と、note に貼る原稿(運営者用ページ)に使う
"""
import re
from datetime import datetime, timedelta

from common import DATA_DIR, JST, now_jst, read_json, write_json

WEEKLY_DIR = DATA_DIR / "weekly"

PROMPT = """あなたは日本の暗号資産(仮想通貨)メディア「{site}」の編集者です。
{start}〜{end} の1週間のニュースから、週間まとめを書いてください。

# ルール
- 事実は下のニュースに書かれていることだけ。数字や出来事を作らない
- 投資を勧める表現・将来の価格予想は書かない
- やさしい日本語。元の文章をそのまま写さない
- picks は読者にとって重要な順に5〜7本(同じ話題の重複は1本にまとめる)
- next_week は、下のニュースに出てくる予定・日程など確かなことだけ。無ければ空文字

# 出力(JSONのみ)
{{"title": "今週の内容が伝わる見出し(32文字以内。「週間まとめ」という言葉は入れない)",
  "lead": "今週の流れを2〜3文(150文字以内)",
  "picks": [{{"index": 0, "comment": "このニュースのポイントを1〜2文(80文字以内)"}}],
  "next_week": "来週の注目点(80文字以内)または空文字"}}

# 今週のニュース
{items}
"""


def week_id(monday):
    y, w, _ = monday.isocalendar()
    return f"{y}-w{w:02d}"


def target_monday(now):
    """作るべき週の月曜日。日曜17時以降は今週、それ以外は先週。"""
    if now.weekday() == 6 and now.hour >= 17:
        return (now - timedelta(days=6)).date()
    return (now - timedelta(days=now.weekday() + 7)).date()


def week_articles(articles, monday):
    start = datetime(monday.year, monday.month, monday.day, tzinfo=JST)
    end = start + timedelta(days=7)
    out = []
    for a in articles:
        try:
            added = datetime.fromisoformat(a["added"])
        except (KeyError, ValueError):
            continue
        if start <= added < end:
            out.append(a)
    out.sort(key=lambda a: (a.get("importance", 1), a["added"]), reverse=True)
    return out


def prompt_items(cands):
    lines = []
    for i, a in enumerate(cands):
        lines.append(f"- [{i}] (重要度{a.get('importance', 1)}, {a['added'][5:10].replace('-', '/')}) "
                     f"{a['title']} / {' '.join(a.get('summary') or [])}")
    return "\n".join(lines)


def _clip(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def save_weekly(result, cands, monday, prices):
    picks, seen = [], set()
    for p in (result or {}).get("picks", []):
        try:
            i = int(p.get("index"))
        except (TypeError, ValueError):
            continue
        if 0 <= i < len(cands) and i not in seen and p.get("comment"):
            seen.add(i)
            picks.append({"id": cands[i]["id"], "comment": _clip(p["comment"], 110)})
        if len(picks) >= 7:
            break
    if len(picks) < 3 or not result.get("title") or not result.get("lead"):
        return None
    sunday = monday + timedelta(days=6)
    coins = []
    for c in (prices or {}).get("coins", []):
        spark = c.get("spark") or []
        if len(spark) >= 2 and spark[0]:
            coins.append({"symbol": c["symbol"], "name": c["name"],
                          "change_7d": round((spark[-1] / spark[0] - 1) * 100, 2)})
    w = {"id": week_id(monday), "start": monday.isoformat(), "end": sunday.isoformat(),
         "title": _clip(result["title"], 40), "lead": _clip(result["lead"], 200), "picks": picks,
         "next_week": _clip(result.get("next_week"), 120), "prices": coins,
         "created": now_jst().isoformat(timespec="minutes")}
    write_json(WEEKLY_DIR / f"{w['id']}.json", w)
    return w


def load_weeklies():
    if not WEEKLY_DIR.exists():
        return []
    items = [read_json(p) for p in WEEKLY_DIR.glob("*.json")]
    items = [w for w in items if w and w.get("id")]
    items.sort(key=lambda w: w["start"], reverse=True)
    return items


def short_range(w):
    s, e = w["start"], w["end"]
    return f"{int(s[5:7])}/{int(s[8:10])}〜{int(e[5:7])}/{int(e[8:10])}"
