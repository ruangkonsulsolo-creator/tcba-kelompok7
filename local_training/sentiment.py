"""Skor sentimen judul berita dengan leksikon bahasa Indonesia."""
from __future__ import annotations

import re

POS = {"naik", "tumbuh", "laba", "untung", "positif", "meningkat", "melonjak", "rekor", "ekspansi",
       "menguat", "dividen", "cuan", "kinerja", "solid", "efisiensi", "akuisisi", "investasi",
       "pertumbuhan", "lonjak", "hijau", "optimis", "membaik", "tertinggi", "sukses", "inovasi"}
NEG = {"turun", "rugi", "anjlok", "merosot", "negatif", "melemah", "tekanan", "beban", "utang",
       "gangguan", "denda", "phk", "koreksi", "jatuh", "terkoreksi", "lesu", "terendah", "sengketa",
       "kasus", "gagal", "defisit", "merah", "pesimis", "lambat", "krisis", "pangkas", "boncos"}
_TOK = re.compile(r"[a-zA-Z]+")


def lexicon_score(text: str) -> dict:
    toks = [t.lower() for t in _TOK.findall(text or "")]
    p = sum(t in POS for t in toks)
    n = sum(t in NEG for t in toks)
    tot = p + n
    pos, neg = (p / tot, n / tot) if tot else (0.0, 0.0)
    neu = 1.0 - max(pos, neg) if tot else 1.0
    label = "positive" if p > n else "negative" if n > p else "neutral"
    return {"sentiment": label, "pos": pos, "neu": neu, "neg": neg, "score": pos - neg, "method": "lexicon"}
