"""Konfigurasi modul SEKTOR: 20 emiten telekomunikasi, simbol data stream global, dan bobot geopolitik.

Semua angka bobot di sini adalah ASUMSI ANALIS (bukan hasil latih) dan ditampilkan apa adanya di dashboard,
supaya bisa dijelaskan dan diubah. Model yang dilatih di Azure ML ada di aml/src/train_sector.py.
"""
from __future__ import annotations

# ------------------------------------------------------------------ emiten
# seg = segmen bisnis; fund = laporan kuartalan tersedia otomatis dari Yahoo Finance (dicek 30 Nov 2026)
UNIVERSE = {
    "TLKM": {"name": "Telkom Indonesia", "seg": "Operator", "fund": True, "hl": True, "c": "#d71f26"},
    "ISAT": {"name": "Indosat Ooredoo Hutchison", "seg": "Operator", "fund": True, "hl": True, "c": "#f2a900"},
    "EXCL": {"name": "XLSMART Telecom Sejahtera", "seg": "Operator", "fund": True, "hl": True, "c": "#1b4ea0"},
    "MTEL": {"name": "Dayamitra Telekomunikasi (Mitratel)", "seg": "Menara", "fund": True, "c": "#b83b3b"},
    "TOWR": {"name": "Sarana Menara Nusantara", "seg": "Menara", "fund": True, "c": "#0f7b6c"},
    "TBIG": {"name": "Tower Bersama Infrastructure", "seg": "Menara", "fund": True, "c": "#5b4bb7"},
    "CENT": {"name": "Centratama Telekomunikasi Indonesia", "seg": "Menara", "fund": True, "c": "#8a6d3b"},
    "BALI": {"name": "Bali Towerindo Sentra", "seg": "Menara", "fund": True, "c": "#2f8f4e"},
    "GHON": {"name": "Gihon Telekomunikasi Indonesia", "seg": "Menara", "fund": False, "c": "#6b7a8f"},
    "LINK": {"name": "Link Net", "seg": "Fiber & ISP", "fund": True, "c": "#e4572e"},
    "MORA": {"name": "Mora Telematika Indonesia", "seg": "Fiber & ISP", "fund": True, "c": "#2274a5"},
    "INET": {"name": "Sinergi Inti Andalan Prima", "seg": "Fiber & ISP", "fund": True, "c": "#7a9e2b"},
    "DATA": {"name": "Remala Abadi", "seg": "Fiber & ISP", "fund": True, "c": "#c05299"},
    "WIFI": {"name": "Solusi Sinergi Digital", "seg": "Fiber & ISP", "fund": True, "c": "#00a3a3"},
    "JAST": {"name": "Jasnita Telekomindo", "seg": "Fiber & ISP", "fund": False, "c": "#9b8f63"},
    "KETR": {"name": "Ketrosden Triasmitra", "seg": "Kabel laut", "fund": True, "c": "#14548c"},
    "DCII": {"name": "DCI Indonesia", "seg": "Data center", "fund": True, "c": "#3d3d3d"},
    "IPTV": {"name": "MNC Vision Networks", "seg": "TV & broadband", "fund": True, "c": "#d6336c"},
    "MSKY": {"name": "MNC Sky Vision", "seg": "TV & broadband", "fund": True, "c": "#a83279"},
    "KBLV": {"name": "First Media", "seg": "TV & broadband", "fund": True, "c": "#e8890c"},
}
HIGHLIGHT = [t for t, v in UNIVERSE.items() if v.get("hl")]
FUND_TICKERS = [t for t, v in UNIVERSE.items() if v["fund"]]

# Kata kunci berita per emiten (dipakai untuk menempelkan judul berita ke emiten)
NEWS_KEYS = {
    "TLKM": ["telkom", "tlkm", "telkomsel", "indihome"], "ISAT": ["indosat", "isat", "im3", "ioh"],
    "EXCL": ["xl axiata", "xlsmart", "excl", "smartfren", "axis"], "MTEL": ["mitratel", "mtel", "dayamitra"],
    "TOWR": ["towr", "protelindo", "sarana menara"], "TBIG": ["tbig", "tower bersama"],
    "CENT": ["centratama", "cent "], "BALI": ["bali towerindo", "bali "], "GHON": ["gihon", "ghon"],
    "LINK": ["link net", "linknet", "first media link"], "MORA": ["mora telematika", "moratelindo", "mora "],
    "INET": ["sinergi inti andalan", "inet "], "DATA": ["remala", "tachyon"], "WIFI": ["surge", "solusi sinergi digital", "wifi "],
    "JAST": ["jasnita", "jast"], "KETR": ["ketrosden", "triasmitra", "ketr"], "DCII": ["dci indonesia", "dcii"],
    "IPTV": ["mnc vision", "iptv", "vision+"], "MSKY": ["mnc sky", "msky", "k-vision"], "KBLV": ["first media", "kblv"],
}
# Query Google News RSS digabung (lebih sedikit permintaan -> aman dari rate limit)
NEWS_GROUP_QUERIES = [
    '"Telkom Indonesia" OR Telkomsel OR Indosat OR "XL Axiata" OR XLSmart',
    'Mitratel OR "Sarana Menara" OR "Tower Bersama" OR Centratama OR "Bali Towerindo" OR Gihon',
    '"Link Net" OR "Mora Telematika" OR Moratelindo OR "Remala Abadi" OR "Solusi Sinergi Digital" OR Jasnita',
    'Ketrosden OR "DCI Indonesia" OR "MNC Vision" OR "MNC Sky Vision" OR "First Media" OR "Sinergi Inti Andalan"',
]

# ------------------------------------------------------------------ 6 rasio
RATIOS = {
    "roe": {"label": "ROE", "unit": "%", "good": 1, "desc": "Laba bersih (disetahunkan) / ekuitas"},
    "roa": {"label": "ROA", "unit": "%", "good": 1, "desc": "Laba bersih (disetahunkan) / total aset"},
    "npm": {"label": "NPM", "unit": "%", "good": 1, "desc": "Laba bersih / pendapatan"},
    "ebitda_m": {"label": "EBITDA margin", "unit": "%", "good": 1, "desc": "EBITDA / pendapatan"},
    "opm": {"label": "OPM", "unit": "%", "good": 1, "desc": "Laba usaha / pendapatan"},
    "der": {"label": "DER", "unit": "x", "good": -1, "desc": "Total utang / ekuitas (makin rendah makin sehat)"},
}

# ------------------------------------------------------------------ data stream global
# g=grup, w=bobot keterkaitan dengan perang/geopolitik (0..1), s=arah dampak ke profitabilitas telko
# (+1 naiknya baik untuk telko, -1 naiknya menekan). seg = pengali per segmen (default 1).
STREAM = {
    "^JKSE": {"n": "IHSG", "g": "Indeks", "w": 0.4, "s": 1},
    "^GSPC": {"n": "S&P 500", "g": "Indeks", "w": 0.4, "s": 1},
    "^IXIC": {"n": "Nasdaq Composite", "g": "Indeks", "w": 0.3, "s": 1},
    "^NDX": {"n": "Nasdaq 100", "g": "Indeks", "w": 0.3, "s": 1},
    "^DJI": {"n": "Dow Jones", "g": "Indeks", "w": 0.4, "s": 1},
    "^SOX": {"n": "Semikonduktor (SOX)", "g": "Indeks", "w": 0.5, "s": 1},
    "^N225": {"n": "Nikkei 225", "g": "Indeks", "w": 0.4, "s": 1},
    "^HSI": {"n": "Hang Seng", "g": "Indeks", "w": 0.6, "s": 1},
    "000001.SS": {"n": "Shanghai Composite", "g": "Indeks", "w": 0.6, "s": 1},
    "^KS11": {"n": "KOSPI", "g": "Indeks", "w": 0.5, "s": 1},
    "^STI": {"n": "Straits Times", "g": "Indeks", "w": 0.4, "s": 1},
    "^BSESN": {"n": "Sensex", "g": "Indeks", "w": 0.3, "s": 1},
    "^FTSE": {"n": "FTSE 100", "g": "Indeks", "w": 0.4, "s": 1},
    "^GDAXI": {"n": "DAX", "g": "Indeks", "w": 0.5, "s": 1},
    "^AXJO": {"n": "ASX 200", "g": "Indeks", "w": 0.3, "s": 1},
    "^VIX": {"n": "VIX (indeks ketakutan)", "g": "Risiko", "w": 0.8, "s": -1},
    "ITA": {"n": "ETF Pertahanan AS (proxy perang)", "g": "Risiko", "w": 1.0, "s": -1},
    "^TNX": {"n": "Imbal hasil US 10Y", "g": "Risiko", "w": 0.4, "s": -1},
    "GC=F": {"n": "Emas", "g": "Komoditas", "w": 0.9, "s": -1},
    "SI=F": {"n": "Perak", "g": "Komoditas", "w": 0.4, "s": -1},
    "CL=F": {"n": "Minyak WTI", "g": "Komoditas", "w": 1.0, "s": -1, "seg": {"Menara": 1.4, "Data center": 1.5}},
    "BZ=F": {"n": "Minyak Brent", "g": "Komoditas", "w": 1.0, "s": -1, "seg": {"Menara": 1.4, "Data center": 1.5}},
    "NG=F": {"n": "Gas alam", "g": "Komoditas", "w": 0.8, "s": -1, "seg": {"Data center": 1.5}},
    "HG=F": {"n": "Tembaga (kabel)", "g": "Komoditas", "w": 0.5, "s": -1, "seg": {"Fiber & ISP": 1.4, "Kabel laut": 1.5}},
    "ZW=F": {"n": "Gandum (inflasi pangan)", "g": "Komoditas", "w": 0.6, "s": -1},
    "IDR=X": {"n": "USD/IDR", "g": "Kurs", "w": 0.7, "s": -1, "seg": {"Operator": 1.4, "Data center": 1.3}},
    "EURIDR=X": {"n": "EUR/IDR", "g": "Kurs", "w": 0.4, "s": -1},
    "SGDIDR=X": {"n": "SGD/IDR", "g": "Kurs", "w": 0.3, "s": -1},
    "CNYIDR=X": {"n": "CNY/IDR (perangkat jaringan)", "g": "Kurs", "w": 0.5, "s": -1, "seg": {"Operator": 1.3, "Menara": 1.2}},
    "JPYIDR=X": {"n": "JPY/IDR", "g": "Kurs", "w": 0.3, "s": -1},
    "DX-Y.NYB": {"n": "Indeks Dolar (DXY)", "g": "Kurs", "w": 0.7, "s": -1},
    "BTC-USD": {"n": "Bitcoin", "g": "Risiko", "w": 0.2, "s": 1},
    "XLK": {"n": "ETF Teknologi AS", "g": "Indeks", "w": 0.3, "s": 1},
}
# Simbol yang dipakai sebagai fitur kuartalan saat melatih model (riwayat tersedia & bermakna)
STREAM_FEATURES = {"^JKSE": "ihsg", "^NDX": "ndx", "^VIX": "vix", "GC=F": "gold", "CL=F": "oil",
                   "IDR=X": "usdidr", "DX-Y.NYB": "dxy", "ITA": "defense", "HG=F": "copper"}

# ------------------------------------------------------------------ berita geopolitik (bobot perang)
GEO_QUERIES = [
    {"q": "perang OR invasi OR \"serangan militer\"", "topic": "Perang & militer", "w": 1.0},
    {"q": "Israel Iran OR \"Timur Tengah\" konflik", "topic": "Timur Tengah", "w": 1.0},
    {"q": "Rusia Ukraina perang", "topic": "Rusia–Ukraina", "w": 0.9},
    {"q": "China Taiwan OR \"Laut China Selatan\" ketegangan", "topic": "Asia Timur", "w": 0.9},
    {"q": "\"kabel laut\" putus OR \"gangguan internet\" OR \"gangguan jaringan\"", "topic": "Gangguan jaringan", "w": 0.9},
    {"q": "sanksi ekonomi OR embargo OR \"perang dagang\" OR \"tarif impor\"", "topic": "Sanksi & perang dagang", "w": 0.7},
    {"q": "\"serangan siber\" OR peretasan OR ransomware", "topic": "Keamanan siber", "w": 0.6},
    {"q": "\"harga minyak\" dunia", "topic": "Energi", "w": 0.6},
    {"q": "rupiah melemah OR \"nilai tukar\"", "topic": "Rupiah", "w": 0.6},
    {"q": "\"war\" OR \"missile strike\" OR \"military escalation\"", "topic": "Global (EN)", "w": 1.0, "lang": "en"},
]
WAR_WORDS = {"perang": 1.0, "invasi": 1.0, "rudal": 1.0, "militer": 0.8, "serangan": 0.8, "konflik": 0.7,
             "nuklir": 1.0, "drone": 0.6, "sanksi": 0.6, "embargo": 0.7, "blokade": 0.8, "eskalasi": 0.9,
             "teror": 0.8, "putus": 0.7, "gangguan": 0.5, "peretasan": 0.6, "ransomware": 0.6, "war": 1.0,
             "missile": 1.0, "strike": 0.6, "attack": 0.8, "military": 0.8, "invasion": 1.0, "escalation": 0.9,
             "sanctions": 0.6, "conflict": 0.7, "ceasefire": -0.5, "gencatan": -0.5, "damai": -0.5, "perdamaian": -0.5}

# Kepekaan segmen terhadap risiko geopolitik (asumsi: menara/data center lebih defensif karena kontrak jangka panjang)
GEO_SENS = {"Operator": 1.2, "Menara": 0.7, "Fiber & ISP": 1.0, "Kabel laut": 1.4, "Data center": 0.9, "TV & broadband": 1.1}

# Bobot skor gabungan leaderboard "profit naik"
COMPOSITE_W = {"model": 0.5, "teknikal": 0.2, "sentimen": 0.15, "stream": 0.15}
