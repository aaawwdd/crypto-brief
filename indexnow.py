"""
新しいページ・更新したページを、IndexNow で検索エンジン(Bing など)にすぐ知らせる。
- サイトの公開が終わった後に実行する(GitHub Actions の最後のステップ)
- sitemap.xml の更新日時が最近のページだけを送る。初回だけは全ページを送る
- 失敗してもサイトの更新には影響しない
"""
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from common import DATA_DIR, PUBLIC_DIR, load_config, now_jst, read_json, write_json

ENDPOINT = "https://api.indexnow.org/indexnow"
STATE_PATH = DATA_DIR / "indexnow.json"   # 初回の全ページ送信を済ませたかの記録
WINDOW_HOURS = 12                         # この時間内に更新されたページを送る(1日3回更新なので重なりあり)


def sitemap_entries():
    xml = (PUBLIC_DIR / "sitemap.xml").read_text(encoding="utf-8")
    for m in re.finditer(r"<url><loc>([^<]+)</loc>(?:<lastmod>([^<]+)</lastmod>)?</url>", xml):
        yield m.group(1), m.group(2)


def recent(lastmod, since):
    if not lastmod:
        return False
    try:
        d = datetime.fromisoformat(lastmod)
    except ValueError:
        return False
    if d.tzinfo is None:              # 日付だけの物は日本時間として扱う
        d = d.replace(tzinfo=since.tzinfo)
    return d >= since


def main():
    cfg = load_config()
    key = (cfg.get("indexnow_key") or "").strip()
    site = cfg["site_url"].rstrip("/")
    if not key:
        print("indexnow_key が config.json に無いため省略します")
        return 0
    state = read_json(STATE_PATH, {}) or {}
    full = not state.get("full_done")
    since = now_jst() - timedelta(hours=WINDOW_HOURS)
    urls = [u for u, lm in sitemap_entries() if full or recent(lm, since)]
    if not urls:
        print("知らせる新しいページはありません")
        return 0
    payload = {"host": site.split("//", 1)[-1], "key": key, "keyLocation": f"{site}/{key}.txt",
               "urlList": urls[:10000]}
    req = urllib.request.Request(ENDPOINT, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        print(f"[info] IndexNow の送信に失敗しました: HTTP {e.code} {e.read().decode('utf-8', 'ignore')[:200]}")
        return 0
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(f"[info] IndexNow に接続できませんでした: {e}")
        return 0
    print(f"IndexNow: {len(urls)} ページを知らせました({'初回・全ページ' if full else '最近の更新分'}、HTTP {code})")
    if full and code in (200, 202):
        write_json(STATE_PATH, {"full_done": True, "at": now_jst().isoformat(timespec="minutes"),
                                "count": len(urls)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
