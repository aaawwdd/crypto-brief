"""共通の設定と小さな道具。"""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent   # すべてのファイルが同じ場所にある構成
CONTENT_DIR = ROOT / "content"        # ニュース1件 = JSONファイル1つ
DATA_DIR = ROOT / "data"              # 既読URL・最新価格・ブリーフィング
BRIEFING_DIR = DATA_DIR / "briefings"
PUBLIC_DIR = ROOT / "public"          # 完成したサイト(Cloudflare Pagesが配信)
IMAGES_DIR = ROOT / "images"          # AI画像(R2を使わない場合の保存先)
FONTS_DIR = ROOT
# サイトにそのままコピーするファイル
STATIC_FILES = ["style.css", "app.js", "favicon.svg", "icon-192.png", "icon-512.png",
                "apple-touch-icon.png", "og-default.jpg", "manifest.webmanifest"]

JST = timezone(timedelta(hours=9))


def load_config():
    with open(ROOT / "config.json", encoding="utf-8") as f:
        return json.load(f)


def now_jst():
    return datetime.now(JST)


def read_json(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_articles():
    """保存済みのニュースを新しい順で返す。"""
    items = []
    if not CONTENT_DIR.exists():
        return items
    for p in CONTENT_DIR.rglob("*.json"):
        try:
            items.append(read_json(p))
        except (json.JSONDecodeError, OSError):
            print(f"[warn] 読み込めないファイルをスキップ: {p}")
    items.sort(key=lambda a: a["published"], reverse=True)
    return items


def load_briefings():
    if not BRIEFING_DIR.exists():
        return []
    items = [read_json(p) for p in BRIEFING_DIR.glob("*.json")]
    items.sort(key=lambda b: b["id"], reverse=True)
    return items
