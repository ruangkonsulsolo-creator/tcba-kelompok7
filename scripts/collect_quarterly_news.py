"""Collect dated headline metadata from the public Selular.ID archive."""
from __future__ import annotations

import argparse
import html
import re
import time
from pathlib import Path
from datetime import timedelta
from urllib.parse import urlsplit

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = "https://selular.id/wp-json/wp/v2/posts"
SOURCE = "Selular.ID"
QUERIES = {
    "TLKM": (("Telkom", "Telkomsel", "IndiHome"), r"\b(?:telkom(?:sel|group)?|tlkm|indihome)\b"),
    "ISAT": (("Indosat", "IM3", "IOH"), r"\b(?:indosat|isat|ioh|im3)\b"),
    "EXCL": (("XL Axiata", "XLSmart", "AXIS", "XL"),
             r"\b(?:xl\s+(?:axiata|prioritas|satu|home)|excl|xlsmart|xl\s*smart|axisnet|myxl)\b"
             r"|^(?:pt\s+)?xl\b.*\b(?:jaringan|layanan|pelanggan|paket|kuota|tarif|bts|laba|pendapatan|merger|investasi|ekspansi)\b"),
}
COLUMNS = ["ticker", "quarter", "published_utc", "title", "source", "url"]


def collect(session, ticker, quarter, target, seen_urls, seen_titles):
    terms, pattern = QUERIES[ticker]
    # WordPress 'after'/'before' are publisher-local; check the UTC timestamp again below.
    params = {"after": (quarter.start_time - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S"),
              "before": (quarter.end_time + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S"),
              "_fields": "date_gmt,link,title", "per_page": 100}
    rows, urls, titles, errors = [], set(), set(), []
    for term in terms:
        for page in range(1, 4):
            try:
                time.sleep(0.3)
                response = session.get(ARCHIVE, params={**params, "search": term, "page": page}, timeout=15)
                response.raise_for_status()
                posts = response.json()
                if not isinstance(posts, list):
                    raise ValueError("unexpected archive response")
            except (requests.RequestException, ValueError) as exc:
                errors.append(f"{term}/{page}: {type(exc).__name__}")
                if getattr(getattr(exc, "response", None), "status_code", None) == 429:
                    time.sleep(5)
                break

            for post in posts:
                rendered = post.get("title", {}).get("rendered", "")
                title = " ".join(html.unescape(re.sub(r"<[^>]*>", "", rendered)).split())
                title = title.strip("\u200b\ufeff ")
                url = post.get("link") or ""
                link = urlsplit(url)
                if link.scheme != "https" or link.hostname not in {"selular.id", "www.selular.id"}:
                    continue
                url = link._replace(netloc="selular.id", query="", fragment="").geturl().rstrip("/") + "/"
                if len(title) <= 15 or not re.search(pattern, title, re.I) or url in urls or title.casefold() in titles:
                    continue
                if url in seen_urls or title.casefold() in seen_titles:
                    continue
                published = pd.to_datetime(post.get("date_gmt"), utc=True, errors="coerce")
                if pd.isna(published) or published.tz_convert("Asia/Jakarta").tz_localize(None).to_period("Q") != quarter:
                    continue
                urls.add(url)
                titles.add(title.casefold())
                rows.append((ticker, str(quarter), published, title, SOURCE, url))

            if len(rows) >= target or page >= int(response.headers.get("X-WP-TotalPages", "1")):
                break
        if len(rows) >= target:
            break

    # If the fetched pages exceed the target, keep articles spread across the collected dates.
    rows.sort(key=lambda row: row[2])
    if len(rows) > target:
        rows = [rows[round(i * (len(rows) - 1) / max(1, target - 1))] for i in range(target)]
    seen_urls.update(row[5] for row in rows)
    seen_titles.update(row[3].casefold() for row in rows)
    status = "target_met" if len(rows) == target else "query_error" if errors else "below_target"
    return rows, (ticker, str(quarter), len(rows), target, status, "; ".join(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2017Q1")
    parser.add_argument("--end", default="2026Q3")
    parser.add_argument("--target", type=int, default=25)
    parser.add_argument("--out", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    quarters = pd.period_range(args.start, args.end, freq="Q")
    if args.target < 1 or quarters.empty:
        parser.error("Gunakan target positif dan rentang kuartal yang tidak kosong.")
    rows, coverage = [], []
    seen_urls = {ticker: set() for ticker in QUERIES}
    seen_titles = {ticker: set() for ticker in QUERIES}
    with requests.Session() as session:
        for quarter in quarters:
            for ticker in QUERIES:
                items, report = collect(session, ticker, quarter, args.target, seen_urls[ticker], seen_titles[ticker])
                rows.extend(items)
                coverage.append(report)
            print(f"{quarter}: " + ", ".join(f"{row[0]}={row[2]} ({row[4]})" for row in coverage[-3:]), flush=True)
    if not rows:
        raise SystemExit("Tidak ada artikel yang diperoleh; file lama tidak diubah.")
    args.out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows, columns=COLUMNS).to_csv(args.out / "news_quarterly.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(coverage, columns=["ticker", "quarter", "articles", "target", "status", "query_errors"]).to_csv(
        args.out / "news_quarterly_coverage.csv", index=False)
    print(f"{len(rows)} artikel disimpan di {args.out}")


if __name__ == "__main__":
    main()
