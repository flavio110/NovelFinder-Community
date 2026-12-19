"""Extract chapter numbers from explicit fields in embedded page state."""
from __future__ import annotations
import re

def extract_embedded_numbers(html: str) -> list[int]:
    values = set(int(x) for x in re.findall(r'(?i)(?:chapter|cap[ií]tulo|章节|章)[^0-9]{0,12}(\d+)(?!\d)', html))
    for blob in re.findall(r'<script[^>]*>(.*?)</script>', html, re.I | re.S):
        if '__NEXT_DATA__' not in blob and 'chapter' not in blob.lower() and '章节' not in blob:
            continue
        patterns = (
            r'(?i)["\'](?:chapter_number|chapterNumber|chapter_no|chapterNo|chapter_index|chapterIndex)["\']\s*:\s*["\']?(\d+)(?!\d)',
            r'(?i)["\'](?:chapter|章节)["\']\s*:\s*\{[^{}]{0,300}?["\'](?:number|no|index)["\']\s*:\s*["\']?(\d+)(?!\d)',
            r'(?i)["\'](?:title|name)["\']\s*:\s*["\'][^"\']{0,80}?(?:chapter|cap[ií]tulo|第)\s*(\d+)(?!\d)',
        )
        for pattern in patterns:
            values.update(int(x) for x in re.findall(pattern, blob))
    return sorted(x for x in values if 0 < x <= 99999)
