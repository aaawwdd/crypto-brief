"""通信なしで見た目を確認するためのサンプルデータ。本番では使われない。
AI画像の代わりに、ぼかした光の背景を使って合成の仕上がりを確認する。"""
import hashlib
import random
from datetime import timedelta

import imagegen
from common import BRIEFING_DIR, CONTENT_DIR, DATA_DIR, now_jst, write_json
from headline import enforce_headline_rules
from visuals import detect_coin, is_price_story

PRICES = {"coins": [
    {"id": "bitcoin", "symbol": "BTC", "name": "ビットコイン", "jpy": 13_420_000, "change_24h": -6.4},
    {"id": "ethereum", "symbol": "ETH", "name": "イーサリアム", "jpy": 468_500, "change_24h": -4.1},
    {"id": "ripple", "symbol": "XRP", "name": "エックスアールピー", "jpy": 312.4, "change_24h": 1.2},
    {"id": "solana", "symbol": "SOL", "name": "ソラナ", "jpy": 21_870, "change_24h": 3.3},
    {"id": "dogecoin", "symbol": "DOGE", "name": "ドージコイン", "jpy": 52.8, "change_24h": -11.5},
]}

SAMPLES = [
    ("ビットコイン、1日で6%急落 どこまで下がる?", "market", 3,
     ["ビットコインが24時間で約6%下落し、1340万円台まで値を下げた", "米金利の先高観と大口投資家の売りが重なったとの見方", "短期的には1300万円付近が下値の目安として意識されている"],
     "円建て価格も大きく下がり、国内の個人投資家の損益に直結する", {"word": "下値の目安", "meaning": "価格が下がった時に止まりやすいと考えられる水準"}),
    ("【速報】仮想通貨の税金20%へ 結局いつから?", "regulation", 3,
     ["改正金商法の成立で、暗号資産の申告分離課税20%への道が開けた", "ただし適用開始は施行後で、2028年からとの見方が多い", "対象は「特定暗号資産」に限られる点に注意"],
     "最大55%だった税負担が大きく下がる可能性があり、国内投資家への影響は大きい", {"word": "申告分離課税", "meaning": "他の所得と分けて一定の税率で課税する仕組み"}),
    ("ビットコインETF、日本でいつ買える?最新状況まとめ", "etf", 2,
     ["国内での暗号資産ETF解禁に向けた制度整備が進んでいる", "大手運用会社が商品設計の検討を始めたと報じられた", "実際の上場時期はまだ公表されていない"],
     "証券口座から手軽に投資できるようになれば、新しい資金の流入が期待される", {"word": "ETF", "meaning": "証券取引所に上場している投資信託"}),
    ("ドージコイン暴落 ミームコイン熱は終わった?", "altcoin", 2,
     ["ドージコインが24時間で10%超の下落となった", "ミームコイン全体から資金が流出している", "SNSでの話題量も先週からほぼ半減した"],
     "投機的な資金の動きは、市場全体の過熱感を測る目安になる", None),
    ("イーサリアム大型アップデート、何が変わる?", "tech", 2,
     ["イーサリアムの次期アップグレードの日程候補が示された", "手数料の引き下げと処理能力の向上が主な目的", "開発者会議でテスト結果を確認したうえで最終決定する"],
     "手数料が下がれば、イーサリアム上のサービスが使いやすくなる", {"word": "アップグレード", "meaning": "ブロックチェーンの仕組みを改良する変更"}),
    ("国内取引所、出金ルールを強化へ 詐欺対策で", "japan", 3,
     ["金融庁の要請を受け、国内交換業者が出庫制限を強化する", "SNS型投資詐欺やロマンス詐欺の被害拡大が背景", "初めての送金先には待機時間を設ける方向"],
     "国内取引所の利用者は、送金に時間がかかる場面が増える可能性がある", None),
    ("ソラナ上昇、DeFi預かり資産が過去最高に", "altcoin", 1,
     ["ソラナ上のDeFiに預けられた資産額が過去最高を更新した", "新しいレンディングサービスの利用者が急増", "価格も24時間で3%ほど上昇している"],
     "利用の増加は、ネットワークの実需を示す材料として注目される", {"word": "DeFi", "meaning": "銀行を通さずに使える分散型の金融サービス"}),
    ("米大手銀行、ビットコイン保有を拡大", "etf", 2,
     ["米金融大手が現物ビットコインETFの保有を増やしたことが開示書類で判明", "顧客向けの保有分が前期から倍増した例もある", "機関投資家の参入が続いていることを示す動き"],
     "大手金融機関の動きは、長期的な資金流入の目安として見られている", None),
]
def _spark(base, drift, seed):
    rnd = random.Random(seed)
    v, out = base * (1 - drift), []
    for i in range(42):
        v *= 1 + drift / 42 + rnd.uniform(-0.012, 0.012)
        out.append(round(v, 4))
    return out


for _i, _c in enumerate(PRICES["coins"]):
    _c["spark"] = _spark(_c["jpy"], _c["change_24h"] / 100 * 1.5, _i)

DETAIL = {
    0: (["ビットコインは過去24時間で約6%下落し、円建てでは1,340万円台まで値を下げた。米国の長期金利が上昇したことで、リスク資産全体から資金が流出した。",
         "オンチェーンデータでは、大口保有者による取引所への送金が週初から増えており、利益確定の売りが重なったとみられる。デリバティブ市場では買い持ちの強制決済も膨らんだ。",
         "一方で、現物ETFへの資金流入は週全体ではプラスを保っており、長期の投資家は買い増しを続けている。市場参加者の間では、1,300万円付近が当面の下値の目安として意識されている。"],
        "米国の金利動向は円建て価格にも直結する。日本の投資家にとっては為替(円安・円高)の影響も重なるため、値動きが大きくなりやすい局面だ。",
        None),
    5: (["国内の暗号資産交換業者各社は、金融庁の要請を受けて暗号資産の出庫(送金)ルールを強化する。初めて送金する宛先に対しては、一定の待機時間を設ける方向で調整している。",
         "背景には、SNSで知り合った相手から投資を持ちかけられるロマンス詐欺や、投資詐欺の被害拡大がある。被害者が自ら送金してしまうケースが多く、送金前に考え直す時間を作る狙いがある。"],
        "国内取引所の利用者は、急ぎの送金ができない場面が出てくる可能性がある。送金先は事前に登録しておくと安心だ。",
        {"value": "24", "unit": "時間", "label": "初回送金先への待機時間(案)"}),
    7: ([], "大手金融機関の参入は、長期的な資金流入の目安として注目されている。", {"value": "2倍", "unit": "", "label": "顧客向けETF保有額(前期比)"}),
}
PALETTES = [[(247, 147, 26), (120, 60, 10)], [(212, 175, 106), (60, 90, 160)], [(52, 211, 153), (20, 60, 90)],
            [(167, 139, 250), (40, 40, 110)], [(96, 165, 250), (30, 50, 100)], [(251, 113, 133), (90, 30, 60)]]


def fake_background(seed):
    """AI画像の代用(デモ専用): ぼけた光。"""
    from PIL import Image, ImageDraw, ImageFilter
    rnd = random.Random(seed)
    bg = Image.new("RGB", (1024, 1024), (10, 18, 38))
    d = ImageDraw.Draw(bg)
    pal = PALETTES[seed % len(PALETTES)]
    for _ in range(26):
        x, y, r = rnd.randint(0, 1024), rnd.randint(0, 1024), rnd.randint(30, 160)
        c = pal[rnd.randint(0, 1)]
        k = rnd.uniform(.35, 1)
        d.ellipse((x - r, y - r, x + r, y + r), fill=tuple(int(v * k) for v in c))
    return bg.filter(ImageFilter.GaussianBlur(28))


def make_demo(cfg):
    now = now_jst()
    write_json(DATA_DIR / "prices.json", {"updated": now.isoformat(timespec="minutes"), **PRICES})
    batches = {}
    for i, (title, cat, imp, summary, why, term) in enumerate(SAMPLES * 3):
        t = now - timedelta(hours=i * 5)
        slot = "am" if t.hour < 11 else "noon" if t.hour < 16 else "pm"
        bid = f"{t:%Y-%m-%d}-{slot}"
        link = f"https://example.com/news/{i}"
        aid = f"{t:%Y%m%d}-{hashlib.sha1(link.encode()).hexdigest()[:8]}"
        title = enforce_headline_rules(title, title, PRICES, cfg)
        c = detect_coin(title, PRICES["coins"])
        det, bg, kf = DETAIL.get(i % len(SAMPLES), ([], why, None))
        a = {
            "id": aid, "published": t.isoformat(timespec="minutes"), "added": t.isoformat(timespec="minutes"),
            "title": title, "summary": summary, "why": why, "term": term, "importance": imp,
            "detail": det, "background": bg, "key_figure": kf,
            "category": cat, "tags": [cfg["categories"][cat]],
            "source_name": ["CoinDesk", "Cointelegraph", "Decrypt"][i % 3], "source_url": link,
            "original_title": "Sample English headline", "batch": bid,
            "coin": {"symbol": c["symbol"], "name": c["name"], "change_24h": c["change_24h"],
                     "jpy": c["jpy"], "spark": c["spark"]} if c else None,
            "image": None,
        }
        if imagegen.Image and is_price_story(a):
            a["image"] = imagegen.make_chart_image(a, cfg["site_name"])
        elif imagegen.Image and i < 12:   # 半分は画像あり、残りはSVG表示の確認用
            bg = fake_background(i)
            jpg = imagegen.compose(bg, cat, a["coin"], cfg["site_name"])
            a["image"] = imagegen.store(f"{aid[:4]}/{aid[4:6]}/{aid}.jpg", jpg)
            a["thumb"] = imagegen.store(f"{aid[:4]}/{aid[4:6]}/{aid}-t.jpg", imagegen.square_thumb(bg))
        write_json(CONTENT_DIR / f"{t:%Y}" / f"{t:%m}" / f"{aid}.json", a)
        batches.setdefault(bid, []).append(aid)
    for bid, ids in batches.items():
        b = {"id": bid, "date": bid[:10], "slot": bid[11:], "created": now.isoformat(timespec="minutes"),
             "headline": "ビットコイン急落、市場全体に売り広がる",
             "lines": ["ビットコインが6%超下げ、主要アルトも軒並み下落", "国内では税制改正の行方に関心が集まる",
                       "ETFや機関投資家の動きは引き続き前向き"],
             "article_ids": ids, "prices": [{k: v for k, v in c.items() if k != "spark"} for c in PRICES["coins"]]}
        b["image"] = imagegen.make_briefing_image(b, cfg["site_name"])
        write_json(BRIEFING_DIR / f"{bid}.json", b)
    print(f"サンプル記事 {len(SAMPLES) * 3} 件を作成しました(デモ用)")
    import glossary
    sample_terms = {"terms": [
        {"word": "ETF", "yomi": "いーてぃーえふ", "slug": "etf", "aliases": ["上場投資信託"],
         "short": "証券取引所で株と同じように売り買いできる投資信託のこと。",
         "meaning": "ETFは、特定の指数や資産の値動きに連動するように作られた投資信託です。証券口座から株と同じ感覚で売買できます。",
         "how": "ビットコインETFの場合、運用会社がビットコインを保有し、投資家はその持ち分を証券取引所で売買します。自分でウォレットを管理する必要がありません。",
         "caution": "運用会社に支払う手数料(信託報酬)がかかります。値動きは元の資産と同じく大きくなることがあります。",
         "japan": "日本では暗号資産を対象にしたETFはまだ認められておらず、制度の見直しが議論されています。",
         "related": ["ビットコイン", "申告分離課税"]},
        {"word": "ビットコイン", "yomi": "びっとこいん", "slug": "bitcoin", "aliases": ["BTC"],
         "short": "2009年に生まれた、世界で最初で最大の暗号資産。",
         "meaning": "ビットコインは、銀行などの管理者がいなくても、インターネット上で価値を送り合える仕組みと、その通貨のことです。",
         "how": "取引の記録はブロックチェーンと呼ばれる台帳に書き込まれ、世界中のコンピューターが同じ記録を持つことで改ざんを防いでいます。",
         "caution": "価格の変動が大きく、短期間で大きく値下がりすることがあります。", "japan": "",
         "related": ["ETF", "DeFi"]},
        {"word": "DeFi", "yomi": "でぃーふぁい", "slug": "defi", "aliases": ["分散型金融"],
         "short": "銀行などを通さずに使える、ブロックチェーン上の金融サービス。",
         "meaning": "DeFiは「分散型金融」の略で、お金の貸し借りや交換などを、プログラムが自動で行う金融サービスの総称です。",
         "how": "スマートコントラクトと呼ばれるプログラムが条件どおりに取引を実行します。利用者はウォレットをつなぐだけで使えます。",
         "caution": "プログラムの欠陥を突いたハッキング被害が起きることがあり、失った資産が戻らない場合があります。", "japan": "",
         "related": ["ビットコイン"]},
        {"word": "申告分離課税", "yomi": "しんこくぶんりかぜい", "slug": "separate-taxation", "aliases": ["分離課税"],
         "short": "ほかの所得と分けて、決まった税率で税金を計算する仕組み。",
         "meaning": "申告分離課税は、給与などほかの所得と合計せずに、その所得だけに一定の税率をかけて税金を計算する方法です。",
         "how": "株式の利益などは約20%の税率で計算されます。所得が多い人ほど税率が上がる総合課税と比べ、税負担が軽くなる場合があります。",
         "caution": "", "japan": "暗号資産の利益は現在、総合課税(雑所得)ですが、分離課税への見直しが決まり、今後の開始時期に関心が集まっています。",
         "related": ["ETF"]},
        {"word": "鈴木一郎", "skip": True},
    ]}
    n = glossary.save_terms(sample_terms, ["ETF", "ビットコイン", "DeFi", "申告分離課税", "鈴木一郎"], glossary.load_glossary())
    print(f"サンプル用語 {n} 語を作成しました(デモ用)")
