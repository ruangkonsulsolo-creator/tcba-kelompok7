"""Silver -> Gold: tabel fitur kuartalan per emiten + label arah rasio profitabilitas.

Kenapa TTM? Laporan keuangan emiten IDX bersifat KUMULATIF (Q1, 6 bulan, 9 bulan, 12 bulan).
Laba kuartal berdiri sendiri = YTD_q - YTD_(q-1) pada tahun yang sama, lalu dijumlah 4 kuartal
terakhir (trailing twelve months) agar rasio antar-kuartal sebanding dan bebas efek musiman.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

LABELS = ("turun", "stabil", "naik")


# --------------------------------------------------------------------------- fundamentals
def ttm_ratios(f: pd.DataFrame) -> pd.DataFrame:
    f = f.copy()
    f["period"] = [pd.Period(year=int(y), quarter=int(q), freq="Q") for y, q in zip(f["fiscal_year"], f["quarter"])]
    out = []
    for tic, g in f.groupby("ticker"):
        g = g.set_index("period").sort_index()
        full = pd.period_range(g.index.min(), g.index.max(), freq="Q")
        g = g.reindex(full)
        g["ticker"] = tic
        # Jangan pakai neraca masa depan untuk mengisi neraca kuartalan yang belum ada.
        g["total_equity_pit"] = g["total_equity"].ffill()
        for c in ("total_assets", "total_equity"):
            g[f"{c}_missing"] = g[c].isna().astype(int)
            g[c] = g[c].ffill()
        prev_ytd_ni = g["net_income_ytd"].shift(1)
        prev_ytd_rev = g["revenue_ytd"].shift(1)
        q1 = np.array([p.quarter == 1 for p in g.index])
        g["ni_q"] = np.where(q1, g["net_income_ytd"], g["net_income_ytd"] - prev_ytd_ni)
        g["rev_q"] = np.where(q1, g["revenue_ytd"], g["revenue_ytd"] - prev_ytd_rev)
        g["ni_ttm"] = g["ni_q"].rolling(4, min_periods=4).sum()
        g["rev_ttm"] = g["rev_q"].rolling(4, min_periods=4).sum()
        avg_assets = ((g["total_assets"] + g["total_assets"].shift(4)) / 2).fillna(g["total_assets"])
        avg_equity = ((g["total_equity"] + g["total_equity"].shift(4)) / 2).fillna(g["total_equity"])
        g["roa_ttm"] = g["ni_ttm"] / avg_assets * 100
        g["roe_ttm"] = g["ni_ttm"] / avg_equity * 100
        g["npm_ttm"] = g["ni_ttm"] / g["rev_ttm"] * 100
        g["rev_growth_yoy"] = (g["rev_ttm"] / g["rev_ttm"].shift(4) - 1) * 100
        # Efek basis: TTM kuartal depan = TTM sekarang + laba kuartal baru - laba kuartal (t-3) yang keluar jendela.
        # Kuartal (t-3) adalah kuartal yang sama tahun lalu dengan kuartal yang akan datang (pola musiman).
        g["roe_q"] = g["ni_q"] / avg_equity * 100                      # kontribusi ROE kuartal ini
        g["roe_q_drop"] = g["roe_q"].shift(3)                          # kontribusi yang akan keluar dari TTM
        g["base_gap"] = g["roe_q"] - g["roe_q_drop"]                   # >0: laju laba sekarang > kuartal yang keluar
        g["ni_base_gap"] = (g["ni_q"] - g["ni_q"].shift(3)) / g["ni_ttm"].abs() * 100
        # Proyeksi mekanis ROE TTM kuartal depan (lihat ProjectionRule), point-in-time:
        #   laba kuartal baru  ~ run-rate 2 kuartal terakhir
        #   ekuitas t+1        ~ ekuitas t + perubahan ekuitas kuartal yang sama tahun lalu (dividen musiman)
        eq = g["total_equity_pit"]
        e3, e4 = eq.shift(3), eq.shift(4)
        ni_next = (g["ni_q"] + g["ni_q"].shift(1)) / 2
        ttm_next = g["ni_ttm"] - g["ni_q"].shift(3) + ni_next
        roe_now_pit = g["ni_ttm"] / ((eq + e4.fillna(eq)) / 2) * 100
        g["roe_proj"] = ttm_next / ((eq + (e3 - e4) + e3) / 2) * 100
        g["roe_proj_delta"] = g["roe_proj"] - roe_now_pit
        out.append(g.reset_index(names="period"))
    r = pd.concat(out, ignore_index=True)
    return r.replace([np.inf, -np.inf], np.nan).dropna(subset=["roe_ttm", "roa_ttm", "npm_ttm"])


# --------------------------------------------------------------------------- exogenous features
def market_quarterly(prices: pd.DataFrame) -> pd.DataFrame:
    if prices.empty:
        return pd.DataFrame(columns=["ticker", "period"])
    p = prices.copy()
    p["date"] = pd.to_datetime(p["date"])
    p["period"] = p["date"].dt.to_period("Q")
    p = p.sort_values(["ticker", "date"])
    p["logret"] = p.groupby("ticker")["adj_close"].transform(lambda s: np.log(s).diff())
    agg = p.groupby(["ticker", "period"]).agg(
        px_end=("adj_close", "last"), vol_q=("logret", "std"), volume_mean=("volume", "mean"),
        trading_days=("date", "count")).reset_index()
    agg["vol_q"] = agg["vol_q"] * np.sqrt(252) * 100
    agg = agg.sort_values(["ticker", "period"])
    agg["ret_q"] = agg.groupby("ticker")["px_end"].pct_change() * 100
    agg["volume_chg"] = agg.groupby("ticker")["volume_mean"].pct_change() * 100
    is_index = agg["ticker"].eq("JKSE")
    idx = agg[is_index][["period", "ret_q"]].rename(columns={"ret_q": "ret_jkse"})
    agg = agg[~is_index].merge(idx, on="period", how="left")
    agg["excess_ret_q"] = agg["ret_q"] - agg["ret_jkse"]
    return agg[["ticker", "period", "ret_q", "vol_q", "volume_chg", "excess_ret_q", "ret_jkse"]]


def macro_quarterly(fx: pd.DataFrame, bi: pd.DataFrame, infl: pd.DataFrame) -> pd.DataFrame:
    parts = []
    if len(fx):
        x = fx.assign(period=pd.to_datetime(fx["date"]).dt.to_period("Q")).groupby("period")["usd_idr"].mean()
        parts.append(pd.DataFrame({"usd_idr_avg": x, "usd_idr_chg": x.pct_change() * 100}))
    if len(bi):
        b = bi.assign(period=pd.to_datetime(bi["date"]).dt.to_period("Q")).groupby("period")["bi_rate"].last()
        parts.append(pd.DataFrame({"bi_rate": b, "bi_rate_chg": b.diff()}))
    if len(infl):
        i = infl.assign(period=pd.to_datetime(infl["date"]).dt.to_period("Q")).groupby("period")["inflation_yoy"].mean()
        parts.append(pd.DataFrame({"inflation_yoy": i}))
    if not parts:
        return pd.DataFrame(columns=["period"])
    return pd.concat(parts, axis=1).reset_index(names="period")


def sentiment_quarterly(news: pd.DataFrame) -> pd.DataFrame:
    if news.empty or "method" not in news:
        return pd.DataFrame(columns=["ticker", "period"])
    n = news[news["method"].notna()].copy()
    n["period"] = pd.PeriodIndex(n["quarter"], freq="Q")
    n["is_neg"] = (n["sentiment"] == "negative").astype(float)
    return n.groupby(["ticker", "period"]).agg(
        sent_mean=("score", "mean"), sent_n=("news_id", "count"), sent_neg_share=("is_neg", "mean")).reset_index()


# --------------------------------------------------------------------------- label
def direction(delta: float, thr: float) -> str | None:
    if pd.isna(delta):
        return None
    return "naik" if delta > thr else "turun" if delta < -thr else "stabil"


def assemble(base: pd.DataFrame, mkt: pd.DataFrame, mac: pd.DataFrame, sen: pd.DataFrame, *,
             target: str = "roe_ttm") -> tuple[pd.DataFrame, dict]:
    """Gabungkan fitur kuartalan dan cari target pada kuartal yang tepat."""
    df = base.merge(mkt, on=["ticker", "period"], how="left").merge(mac, on="period", how="left")
    df = df.merge(sen, on=["ticker", "period"], how="left")
    for c in ("ret_q", "vol_q", "volume_chg", "excess_ret_q", "ret_jkse", "usd_idr_avg", "usd_idr_chg",
              "bi_rate", "bi_rate_chg", "inflation_yoy", "sent_mean", "sent_n", "sent_neg_share"):
        if c not in df:
            df[c] = np.nan
    df["has_news"] = df["sent_n"].notna().astype(int)
    # Penanda kejadian khusus (struktural) yang tidak tercermin di data pasar/makro/berita:
    #  - merger: Indosat-Tri efektif 4 Jan 2022 (tahun integrasi 2022); XL-Smartfren (XLSmart) efektif 16 Apr 2025.
    #  - akuntansi: Telkom mempercepat depresiasi (penyesuaian umur aset) mulai laporan 2025.
    per = df["period"]
    df["evt_merger"] = (((df["ticker"] == "EXCL") & (per >= pd.Period("2025Q2", freq="Q"))) |
                        ((df["ticker"] == "ISAT") & (per >= pd.Period("2022Q1", freq="Q")) &
                         (per <= pd.Period("2022Q4", freq="Q")))).astype(int)
    df["evt_akuntansi"] = ((df["ticker"] == "TLKM") & (per >= pd.Period("2025Q1", freq="Q"))).astype(int)
    df["q_of_year"] = per.dt.quarter
    df[["sent_mean", "sent_neg_share"]] = df[["sent_mean", "sent_neg_share"]].fillna(0.0)
    df["sent_n"] = df["sent_n"].fillna(0)

    tgt = target
    df = df.sort_values(["ticker", "period"]).reset_index(drop=True)
    by_period = df.set_index(["ticker", "period"])

    def offset(column, quarters):
        key = pd.MultiIndex.from_arrays([df["ticker"], df["period"] + quarters])
        return by_period[column].reindex(key).to_numpy()

    for r in ("roe_ttm", "roa_ttm", "npm_ttm"):
        df[f"{r}_chg1"] = df[r] - offset(r, -1)
        df[f"{r}_chg4"] = df[r] - offset(r, -4)
    df["target_ratio"] = tgt
    df["target_value"] = df[tgt]
    df["target_next"] = offset(tgt, 1)
    df["target_delta"] = df["target_next"] - df[tgt]
    df["predicted_quarter"] = (df["period"] + 1).astype(str)
    # Horizon 4 kuartal (tahun depan): arah rasio TTM 4 kuartal ke depan vs sekarang (setara perubahan YoY).
    df["target_next4"] = offset(tgt, 4)
    df["target_delta4"] = df["target_next4"] - df[tgt]
    df["predicted_quarter_4q"] = (df["period"] + 4).astype(str)
    df["quarter"] = df["period"].astype(str)
    df["period_end"] = df["period"].dt.end_time.dt.normalize()
    df = df.drop(columns=["period"])

    feature_cols = [
        "roe_ttm", "roa_ttm", "npm_ttm", "roe_ttm_chg1", "roa_ttm_chg1", "npm_ttm_chg1",
        "roe_ttm_chg4", "roa_ttm_chg4", "npm_ttm_chg4", "rev_growth_yoy",
        "ret_q", "vol_q", "volume_chg", "excess_ret_q", "ret_jkse",
        "usd_idr_avg", "usd_idr_chg", "bi_rate", "bi_rate_chg", "inflation_yoy",
        "sent_mean", "sent_n", "sent_neg_share", "has_news",
        "roe_q", "roe_q_drop", "base_gap", "ni_base_gap", "evt_merger", "evt_akuntansi", "q_of_year",
        "roe_proj_delta",
    ]
    for c in feature_cols:
        if c not in df:
            df[c] = np.nan
    cols = ["ticker", "quarter", "period_end", "predicted_quarter"] + feature_cols + \
           ["target_ratio", "target_value", "target_next", "target_delta",
            "target_next4", "target_delta4", "predicted_quarter_4q"]
    df = df[cols]
    return df, {"features": feature_cols, "categorical": ["ticker"], "target_ratio": tgt}
