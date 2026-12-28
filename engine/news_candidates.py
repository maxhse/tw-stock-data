"""只蒐集搜尋線索，不把 RSS 摘要當作新聞事實。"""
import json
import re
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen

TW = timezone(timedelta(hours=8))
# 媒體：(語言, 最多幾個標題)。都是 Max 指定的主要來源；標題太少會只剩最近幾小時，漏掉前一天的收盤
SOURCES = {
    "reuters.com": ("en", 40), "cnn.com": ("en", 20), "news.cnyes.com": ("zh", 40), "money.udn.com": ("zh", 40), "ctee.com.tw": ("zh", 40),
    "bloomberg.com": ("en", 30), "cnbc.com": ("en", 30), "wsj.com": ("en", 20),
    "ft.com": ("en", 20), "nikkei.com": ("en", 20), "economist.com": ("en", 10), "investing.com": ("en", 20),
}


def key(title):
    """認同一篇用：拿掉「| 市場焦點 | 證券」這種欄目名稱、標點和空白"""
    return re.sub(r"\W+", "", title.split(" | ")[0].casefold())


def parse(xml, domain, now, days):
    rows = []
    for item in ET.fromstring(xml).findall("./channel/item"):
        source = item.find("source")
        if source is None:
            continue
        host = urlsplit(source.get("url", "")).hostname or ""
        if host != domain and not host.endswith("." + domain):
            continue
        try:
            published = parsedate_to_datetime(item.findtext("pubDate", "")).astimezone(TW)
        except (TypeError, ValueError, OverflowError):
            continue
        title = item.findtext("title", "").removesuffix(" - " + (source.text or "")).strip()
        if key(title) and now - timedelta(days=days) <= published <= now:
            rows.append({"time": published.isoformat(timespec="minutes"), "title": title[:200]})
    return sorted(rows, key=lambda row: row["time"], reverse=True)


def collect(domain, now):
    en = SOURCES[domain][0] == "en"
    locale = "US" if en else "TW"
    topic = "(stocks OR markets OR earnings OR economy OR Fed OR chips OR tariffs OR oil)" if en else "(台股 OR 美股 OR 產業 OR 財報 OR 央行)"
    query = urlencode(dict(q=f"site:{domain} {topic} when:4d", hl="en-US" if en else "zh-TW",
                           gl=locale, ceid="US:en" if en else "TW:zh-Hant"))
    try:
        with urlopen("https://news.google.com/rss/search?" + query, timeout=20) as response:
            rows = parse(response.read(3000000), domain, now, 4)
        return rows, None if rows else "無符合條件的結果"
    except Exception as exc:
        return [], str(exc)[:160]


def build(now):
    seen = set()
    result = {"generated": now.isoformat(timespec="minutes"), "sources": {}}
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        for domain, (rows, error) in zip(SOURCES, pool.map(lambda d: collect(d, now), SOURCES)):
            selected = []
            for row in rows:
                normalized = key(row["title"])
                if normalized in seen:
                    continue
                seen.add(normalized)
                selected.append(row)
                if len(selected) == SOURCES[domain][1]:
                    break
            result["sources"][domain] = {"error": error, "items": selected}
            print(domain, len(selected), error or "")
    return result


if __name__ == "__main__":
    data = build(datetime.now(TW))
    Path(sys.argv[1]).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not any(s["items"] for s in data["sources"].values()):
        sys.exit(1)
