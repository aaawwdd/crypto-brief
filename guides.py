"""
ガイド記事(guide-○○.md)を読み込んで HTML にする。

ガイドの書き方(Markdown の一部だけ対応):
  先頭に --- で囲んだ設定(title / description / updated / order / slug)
  ## 見出し、### 小見出し
  - 箇条書き / 1. 番号付き
  | 表 | の | 行 |(2行目は |---|---| の区切り)
  > 注意書き(枠で囲んで表示)
  **太字**、[リンク](https://…)
"""
import re
from html import escape

FRONT = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)


def inline(text):
    s = escape(text, quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)

    def link(m):
        label, url = m.group(1), m.group(2)
        ext = url.startswith("http")
        attrs = ' target="_blank" rel="noopener"' if ext else ""
        return f'<a href="{escape(url)}"{attrs}>{label}</a>'
    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, s)


def md_to_html(md):
    """戻り値: (本文HTML, 目次[(id, 見出し)])"""
    out, toc = [], []
    blocks = re.split(r"\n\s*\n", md.strip())
    h2n = 0
    for block in blocks:
        lines = [l.rstrip() for l in block.strip("\n").split("\n") if l.strip()]
        if not lines:
            continue
        first = lines[0]
        if first.startswith("### "):
            out.append(f"<h3>{inline(first[4:])}</h3>")
            rest = lines[1:]
        elif first.startswith("## "):
            h2n += 1
            hid = f"s{h2n}"
            toc.append((hid, first[3:].strip()))
            out.append(f'<h2 id="{hid}">{inline(first[3:])}</h2>')
            rest = lines[1:]
        else:
            rest = lines
        if not rest:
            continue
        if all(l.lstrip().startswith("- ") for l in rest):
            out.append("<ul>" + "".join(f"<li>{inline(l.lstrip()[2:])}</li>" for l in rest) + "</ul>")
        elif all(re.match(r"\s*\d+\.\s", l) for l in rest):
            items = [re.sub(r"^\s*\d+\.\s", "", l) for l in rest]
            out.append("<ol>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ol>")
        elif rest[0].startswith("|"):
            rows = [[c.strip() for c in l.strip().strip("|").split("|")] for l in rest
                    if not re.match(r"^\|?\s*:?-{2,}", l.strip())]
            head, body = rows[0], rows[1:]
            out.append('<div class="table-wrap"><table><thead><tr>' +
                       "".join(f"<th>{inline(c)}</th>" for c in head) + "</tr></thead><tbody>" +
                       "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in body) +
                       "</tbody></table></div>")
        elif all(l.startswith(">") for l in rest):
            text = "".join(l.lstrip("> ").strip() for l in rest)
            out.append(f'<div class="callout">{inline(text)}</div>')
        else:
            out.append("<p>" + "".join(inline(l.strip()) for l in rest) + "</p>")
    return "\n".join(out), toc


def _ja_date(iso):
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", iso or "")
    return f"{m.group(1)}年{int(m.group(2))}月{int(m.group(3))}日" if m else iso


def load_guides(root):
    guides = []
    for p in sorted(root.glob("guide-*.md")):
        text = p.read_text(encoding="utf-8")
        meta = {}
        m = FRONT.match(text)
        if m:
            for line in m.group(1).splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip().strip('"')
            text = text[m.end():]
        body, toc = md_to_html(text)
        guides.append({
            "slug": meta.get("slug") or p.stem[len("guide-"):],
            "title": meta.get("title", p.stem),
            "description": meta.get("description", ""),
            "updated": meta.get("updated", ""),
            "updated_ja": _ja_date(meta.get("updated", "")),
            "order": int(meta.get("order", 99)),
            "html": body,
            "toc": toc,
        })
    guides.sort(key=lambda g: g["order"])
    return guides
