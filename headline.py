"""
見出しの「強さ」を実際の価格変動に合わせる安全装置。
AIが大げさな言葉を使っても、ここで実際の数字に合わせて弱める。
"""
import re

# 強さ: 1=上昇/下落, 2=急騰/急落, 3=暴騰/暴落
DOWN = {1: "下落", 2: "急落", 3: "暴落"}
UP = {1: "上昇", 2: "急騰", 3: "暴騰"}
WORD_LEVEL = [  # 長い言葉から順に照合
    ("大暴落", 3, "down"), ("大暴騰", 3, "up"), ("極暴落", 3, "down"),
    ("暴落", 3, "down"), ("暴騰", 3, "up"), ("爆上げ", 3, "up"),
    ("急落", 2, "down"), ("急騰", 2, "up"), ("急反発", 2, "up"),
    ("下落", 1, "down"), ("上昇", 1, "up"),
]
BANNED = ["今すぐ買", "買い時", "売り時", "確実", "必ず", "間違いなく", "爆益", "絶対"]


def level_of(change):
    a = abs(change)
    if a >= 10:
        return 3
    if a >= 5:
        return 2
    if a >= 2:
        return 1
    return 0


def coin_change_for(title, prices, cfg):
    """見出しが指すコインの変動率。特定できなければ BTC を市場全体の目安にする。"""
    if not prices or not prices.get("coins"):
        return None
    coins = prices["coins"]
    for c in coins:
        if c["name"] in title or re.search(rf"\b{c['symbol']}\b", title):
            return c["change_24h"]
    btc = next((c for c in coins if c["symbol"] == "BTC"), None)
    return btc["change_24h"] if btc else None


def enforce_headline_rules(title, fallback, prices, cfg):
    title = (title or "").strip()
    if not title or any(b in title for b in BANNED):
        title = (fallback or "").strip()
    if not title:
        return "暗号資産ニュース"

    change = coin_change_for(title, prices, cfg)
    if change is None:
        # 価格がわからない時は強い言葉を一段階ずつ弱める
        for word, lv, d in WORD_LEVEL:
            if lv >= 2 and word in title:
                title = title.replace(word, (DOWN if d == "down" else UP)[1])
        return title

    actual = max(level_of(change), 1)
    for word, lv, d in WORD_LEVEL:
        if word in title and lv > actual:
            title = title.replace(word, (DOWN if d == "down" else UP)[actual])
    return title


if __name__ == "__main__":
    p = {"coins": [{"name": "ビットコイン", "symbol": "BTC", "change_24h": -3.1},
                   {"name": "イーサリアム", "symbol": "ETH", "change_24h": 11.2}]}
    tests = [
        "ビットコイン大暴落、どこまで下がる?",
        "イーサリアム暴騰 背景に何が?",
        "ビットコイン今すぐ買え!",
        "SEC、新たなETFを承認",
    ]
    for t in tests:
        print(f"{t}  →  {enforce_headline_rules(t, '事実だけの見出し', p, {})}")
