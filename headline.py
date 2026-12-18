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
    ("急上昇", 2, "up"), ("急伸", 2, "up"), ("高騰", 2, "up"), ("急反発", 2, "up"),
    ("急反落", 2, "down"), ("急低下", 2, "down"), ("急降下", 2, "down"),
    ("急落", 2, "down"), ("急騰", 2, "up"),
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


# ---------------------------------------------------------------- 見出しと「今の価格」の食い違いチェック
UP_WORDS = ("上昇", "急騰", "暴騰", "急伸", "高騰", "反発", "続伸", "爆上げ", "大幅高", "値上がり")
DOWN_WORDS = ("下落", "急落", "暴落", "急低下", "急降下", "反落", "続落", "大幅安", "値下がり")
# 期間が書いてあれば「今の24時間」と違ってもよい(例: 前日に8%上昇、1週間で10%高)
PERIOD_WORDS = re.compile(r"前日|昨日|一時|週間|一週|1週|先週|今週|月間|今月|先月|か月|カ月|ヶ月|今年|年初|年間|日間|過去|週末|昨年")


def named_coin(title, prices):
    for c in (prices or {}).get("coins", []):
        if c["name"] in title or re.search(rf"(?<![A-Za-z]){c['symbol']}(?![A-Za-z])", title):
            return c
    return None


def conflicts_with_price(title, prices):
    """見出しがコインの値動きを言っているのに、今の24時間変動と向きや大きさが合わない時 True。"""
    coin = named_coin(title, prices)
    if not coin or PERIOD_WORDS.search(title):
        return False
    ch = coin["change_24h"]
    up = any(w in title for w in UP_WORDS)
    down = any(w in title for w in DOWN_WORDS)
    if (up and not down and ch <= -1) or (down and not up and ch >= 1):
        return True
    if up or down:
        for x in re.findall(r"(\d+(?:\.\d+)?)\s*[%％]", title):
            if float(x) >= 3 and abs(float(x) - abs(ch)) > 3:
                return True
    return False


def check_against_price(title, plain, prices):
    """食い違う見出しは、事実だけの予備見出しに差し替える。予備も食い違えば、元のまま注記を付ける。
    戻り値: (見出し, 注記が必要か)"""
    if not conflicts_with_price(title, prices):
        return title, False
    if plain and not conflicts_with_price(plain, prices):
        return plain, False
    return title, True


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
    print(check_against_price("ビットコインが8%急上昇 強気派の攻防続く", "ビットコイン反発、恐怖指数は低水準", p))
