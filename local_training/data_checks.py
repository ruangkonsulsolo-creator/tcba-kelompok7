"""Validate local CSV inputs before building the quarterly training panel."""
from pathlib import Path

import numpy as np
import pandas as pd


def load_checked_data(data_dir: Path, *, use_news: bool = True):
    frames, summary, warnings = {}, [], []

    def read(name, required, *, allow_empty=False):
        path = data_dir / f"{name}.csv"
        frame = pd.read_csv(path)
        missing = set(required) - set(frame.columns)
        if missing:
            raise ValueError(f"{path.name}: kolom wajib hilang: {', '.join(sorted(missing))}.")
        if frame.empty and not allow_empty:
            raise ValueError(f"{path.name}: tidak ada data.")
        frames[name] = frame
        return frame

    def check(name, invalid, message):
        if invalid.any():
            lines = (invalid.index[invalid] + 2).tolist()[:5]
            raise ValueError(f"{name}.csv: {message}; baris CSV {lines}.")

    def numeric(name, frame, col, *, nullable=False):
        raw = frame[col]
        value = pd.to_numeric(raw, errors="coerce")
        check(name, ~np.isfinite(value) & (raw.notna() if nullable else True), f"{col} bukan angka hingga")
        frame[col] = value

    def gaps(name, periods):
        missing = pd.period_range(periods.min(), periods.max(), freq=periods.freq).difference(periods)
        if len(missing):
            warnings.append(f"{name}: {len(missing)} periode hilang ({', '.join(map(str, missing[:6]))}).")

    def record(name, frame, periods):
        summary.append({"data": name, "baris": len(frame), "awal": str(periods.min()), "akhir": str(periods.max()),
                        "sel_kosong": int(frame.isna().sum().sum())})

    name = "fundamentals"
    income = ["revenue_ytd", "net_income_ytd"]
    balance = ["total_assets", "total_equity"]
    key = ["ticker", "fiscal_year", "quarter"]
    fundamentals = read(name, [*key, "period_end", *income, *balance])
    check(name, fundamentals["ticker"].fillna("").astype(str).str.strip().eq(""), "ticker kosong")
    for col in [*key[1:], *income, *balance]:
        numeric(name, fundamentals, col, nullable=col in balance)
    check(name, ~fundamentals["quarter"].isin([1, 2, 3, 4]), "quarter di luar 1-4")
    check(name, fundamentals.duplicated(key, keep=False), "duplikat emiten-kuartal")
    date = pd.to_datetime(fundamentals["period_end"], format="%Y-%m-%d", errors="coerce")
    check(name, date.isna(), "period_end tidak valid")
    check(name, ~date.dt.is_quarter_end | date.dt.year.ne(fundamentals["fiscal_year"])
          | date.dt.quarter.ne(fundamentals["quarter"]), "period_end tidak cocok dengan tahun/kuartal")
    fundamentals["period_end"] = date
    for col in balance:
        n = int(fundamentals[col].isna().sum())
        if n:
            warnings.append(f"fundamentals: {n} nilai {col} kosong; hanya neraca sebelumnya boleh dipakai untuk mengisi.")
    for ticker, rows in fundamentals.groupby("ticker"):
        gaps(f"fundamentals/{ticker}", pd.PeriodIndex(rows["period_end"], freq="Q"))
    record(name, fundamentals, date.dt.to_period("Q"))

    for name, col in [("bi_rate", "bi_rate"), ("inflation", "inflation_yoy")]:
        frame = read(name, ["date", col])
        date = pd.to_datetime(frame["date"], format="%Y-%m-%d", errors="coerce")
        check(name, date.isna(), "tanggal tidak valid")
        month = date.dt.to_period("M")
        check(name, month.duplicated(keep=False), "duplikat bulan")
        numeric(name, frame, col)
        frame["date"] = date
        frame.sort_values("date", inplace=True)
        gaps(name, pd.PeriodIndex(month))
        record(name, frame, month)

    if use_news:
        name = "news_quarterly"
        news = read(name, ["ticker", "quarter", "published_utc", "title", "url"], allow_empty=True)
        for col in ["title", "url"]:
            check(name, news[col].fillna("").astype(str).str.strip().eq(""), f"{col} kosong")
            news[col] = news[col].astype(str).str.strip()
        check(name, ~news["ticker"].isin(fundamentals["ticker"]), "ticker tidak ada di fundamental")
        check(name, news.duplicated(["ticker", "url"], keep=False), "duplikat artikel untuk emiten yang sama")
        published = pd.to_datetime(news["published_utc"], utc=True, format="mixed", errors="coerce")
        check(name, published.isna(), "tanggal terbit tidak valid")
        quarter = published.dt.tz_convert("Asia/Jakarta").dt.tz_localize(None).dt.to_period("Q")
        check(name, quarter.astype(str).ne(news["quarter"]), "kuartal tidak cocok dengan tanggal terbit WIB")
        record(name, news, quarter)
        if news.empty:
            warnings.append("news_quarterly: CSV tidak berisi artikel; model dilatih tanpa sinyal berita.")
    return frames, pd.DataFrame(summary), warnings
