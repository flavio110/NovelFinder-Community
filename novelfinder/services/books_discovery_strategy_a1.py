"""Generic, deterministic scoring for likely chapter index links."""
from __future__ import annotations
from urllib.parse import urlparse

TERMS = ("dir", "directory", "catalog", "catalogue", "chapter", "chapters", "list", "toc", "table-of-contents", "目錄", "目录", "章节")

def score_index_link(*, base_url: str, link_url: str, anchor_text: str = "", work_id: str = "") -> int:
    base, link = urlparse(base_url), urlparse(link_url)
    path = (link.path + " " + link.query + " " + anchor_text).casefold()
    score = 0
    if link.netloc.casefold() == base.netloc.casefold(): score += 50
    else: score -= 50
    if work_id and work_id.casefold() in link_url.casefold(): score += 25
    if any(term.casefold() in path for term in TERMS): score += 20
    if "dir" in path: score += 10
    return score

def rank_index_links(*, base_url: str, links: list[dict], work_id: str = "") -> list[dict]:
    ranked = []
    for item in links:
        url = str(item.get("url") or "")
        if not url: continue
        row = dict(item); row["score"] = score_index_link(base_url=base_url, link_url=url, anchor_text=str(item.get("text") or ""), work_id=work_id)
        ranked.append(row)
    return sorted(ranked, key=lambda x: (-int(x["score"]), x["url"]))
