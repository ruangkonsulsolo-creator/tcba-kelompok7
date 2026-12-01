"""Data CONTOH untuk tes lokal modul sektor (TCBA_SECTOR_OFFLINE=1). Bukan data asli — jangan dipakai di laporan.

Bentuk respons meniru Yahoo spark / fundamentals-timeseries dan Google News RSS supaya parser ikut teruji.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json

import numpy as np

from . import sector_config as C


def _rng(key: str) -> np.random.Generator:
    return np.random.default_rng(int(hashlib.md5(key.encode()).hexdigest()[:8], 16))


def spark(symbols: list[str], rng: str, interval: str) -> bytes:
    now = int(dt.datetime(2026, 11, 30, 8, 0).timestamp())
    if rng in ("5d",):
        step, n = 1800, 5 * 13
    else:
        step, n = 86400, 500
    out = {"spark": {"result": [], "error": None}}
    for s in symbols:
        r = _rng(s + rng)
        base = 100 + r.random() * 2000
        path = base * np.exp(np.cumsum(r.normal(0.0002, 0.012, n)))
        ts = [now - step * (n - i) for i in range(n)]
        out["spark"]["result"].append({"symbol": s, "response": [{
            "meta": {"symbol": s, "chartPreviousClose": float(path[0])}, "timestamp": ts,
            "indicators": {"quote": [{"close": [round(float(x), 4) for x in path]}]}}]})
    return json.dumps(out).encode()


def fundamentals(sym: str) -> bytes:
    r = _rng(sym)
    scale = 1e12 if sym.startswith("TLKM") else 1e11 * (0.3 + r.random() * 3)
    qs = ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
    rev = scale * (1 + np.cumsum(r.normal(0.01, 0.03, 5)))
    margin = 0.05 + r.random() * 0.2 + r.normal(0, 0.02, 5)
    ni = rev * margin
    ebitda = rev * (margin + 0.3 + r.random() * 0.2)
    oi = rev * (margin + 0.08)
    eq = scale * (2 + r.random() * 4) * (1 + np.cumsum(r.normal(0.01, 0.01, 5)))
    assets = eq * (1.8 + r.random() * 1.5)
    debt = eq * (0.3 + r.random() * 1.6)
    series = {"quarterlyTotalRevenue": rev, "quarterlyNetIncome": ni, "quarterlyOperatingIncome": oi,
              "quarterlyEBITDA": ebitda, "quarterlyStockholdersEquity": eq, "quarterlyTotalAssets": assets,
              "quarterlyTotalDebt": debt}
    res = [{"meta": {"symbol": [sym], "type": [k]},
            k: [{"asOfDate": q, "periodType": "3M", "currencyCode": "IDR", "reportedValue": {"raw": float(v)}}
                for q, v in zip(qs, vals)]} for k, vals in series.items()]
    return json.dumps({"timeseries": {"result": res, "error": None}}).encode()


HEAD = ["{t} catat laba naik, kinerja solid", "Saham {t} anjlok tertekan beban utang",
        "{t} ekspansi jaringan fiber dan menara", "Analis: prospek {t} positif di 2027",
        "Gangguan jaringan {t} di beberapa wilayah", "Perang dan serangan rudal di Timur Tengah tekan pasar",
        "Rupiah melemah, harga minyak melonjak akibat konflik", "Gencatan senjata disepakati, pasar menguat",
        "Kabel laut putus, internet di Indonesia timur terganggu", "Sanksi dan embargo baru picu ketegangan dagang"]


def rss(q: str) -> bytes:
    r = _rng(q)
    names = [v["name"] for v in C.UNIVERSE.values()]
    items = []
    now = dt.datetime(2026, 11, 30, 6, 0, tzinfo=dt.timezone.utc)
    for i in range(12):
        t = names[int(r.integers(len(names)))]
        title = HEAD[int(r.integers(len(HEAD)))].format(t=t)
        pub = (now - dt.timedelta(hours=int(r.integers(1, 160)))).strftime("%a, %d %b %Y %H:%M:%S GMT")
        items.append(f"<item><title>{title} - Contoh</title><link>https://contoh.test/{abs(hash(q)) % 9999}/{i}</link>"
                     f"<pubDate>{pub}</pubDate><source url='https://contoh.test'>Contoh</source></item>")
    return f"<?xml version='1.0'?><rss><channel>{''.join(items)}</channel></rss>".encode()
