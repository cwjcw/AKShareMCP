from __future__ import annotations

import csv
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

try:
    import akshare as ak
except Exception as exc:  # pragma: no cover
    raise SystemExit(f"Failed to import akshare: {exc}") from exc


OUT_DIR = Path(__file__).resolve().parent
UNIVERSE_PATH = OUT_DIR / "universe.csv"
SIGNALS_PATH = OUT_DIR / "signals.csv"
TOP_PATH = OUT_DIR / "top_signals.csv"
ERRORS_PATH = OUT_DIR / "errors.csv"
LOG_PATH = OUT_DIR / "scan.log"


def log(msg: str) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(f"[{stamp}] {msg}\n")


def is_mainboard(code: str) -> bool:
    return code.startswith(("600", "601", "603", "605", "000", "001", "002", "003"))


def with_market_prefix(code: str) -> str:
    return ("sh" if code.startswith("6") else "sz") + code


def compute_rsi(series: pd.Series, window: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.rolling(window=window, min_periods=window).mean()
    avg_loss = loss.rolling(window=window, min_periods=window).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    return rsi


def compute_macd(series: pd.Series) -> tuple[pd.Series, pd.Series]:
    ema12 = series.ewm(span=12, adjust=False).mean()
    ema26 = series.ewm(span=26, adjust=False).mean()
    dif = ema12 - ema26
    dea = dif.ewm(span=9, adjust=False).mean()
    return dif, dea


def main() -> None:
    start_date = (datetime.now() - timedelta(days=420)).strftime("%Y%m%d")
    end_date = datetime.now().strftime("%Y%m%d")

    log("loading A-share code list")
    df_list = ak.stock_info_a_code_name()
    df_list["code"] = df_list["code"].astype(str).str.zfill(6)
    df_list["name"] = df_list["name"].astype(str)

    df_list = df_list[~df_list["name"].str.contains("ST", case=False, na=False)]
    df_list = df_list[df_list["code"].apply(is_mainboard)]

    df_list = df_list.sort_values("code").reset_index(drop=True)
    df_list["symbol"] = df_list["code"].apply(with_market_prefix)

    df_list.to_csv(UNIVERSE_PATH, index=False)
    log(f"universe size: {len(df_list)}")

    with SIGNALS_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "code",
                "name",
                "symbol",
                "last_date",
                "close",
                "signal_ma_cross",
                "signal_ma_bull",
                "signal_breakout",
                "signal_rsi_rebound",
                "signal_rsi_divergence",
                "signal_macd",
                "signal_volume_price",
                "signal_pullback",
                "score",
            ],
        )
        writer.writeheader()

        errors: list[dict[str, Any]] = []
        results: list[dict[str, Any]] = []

        for idx, row in df_list.iterrows():
            code = row["code"]
            name = row["name"]
            symbol = row["symbol"]
            try:
                hist = ak.stock_zh_a_hist_tx(
                    symbol=symbol,
                    start_date=start_date,
                    end_date=end_date,
                )
            except Exception as exc:
                errors.append({"code": code, "symbol": symbol, "error": str(exc)})
                if len(errors) % 50 == 0:
                    log(f"errors so far: {len(errors)}")
                continue

            if hist is None or hist.empty or len(hist) < 60:
                continue

            hist = hist.copy()
            hist["date"] = pd.to_datetime(hist["date"], errors="coerce")
            hist = hist.dropna(subset=["date"])
            hist = hist.sort_values("date").reset_index(drop=True)

            close = hist["close"].astype(float)
            high = hist["high"].astype(float)
            volume = hist["amount"].astype(float)

            if len(close) < 60:
                continue

            ma5 = close.rolling(5).mean()
            ma10 = close.rolling(10).mean()
            ma20 = close.rolling(20).mean()

            signal_ma_cross = bool(ma5.iloc[-1] > ma10.iloc[-1] and ma5.iloc[-2] <= ma10.iloc[-2])
            signal_ma_bull = bool(ma5.iloc[-1] > ma10.iloc[-1] > ma20.iloc[-1])

            recent_high = high.iloc[-60:-1].max()
            vol_ma20 = volume.rolling(20).mean()
            signal_breakout = bool(
                close.iloc[-1] > recent_high * 1.01 and volume.iloc[-1] > vol_ma20.iloc[-1] * 1.5
            )

            rsi = compute_rsi(close)
            rsi_recent = rsi.iloc[-20:]
            signal_rsi_rebound = bool(rsi_recent.min(skipna=True) < 30 and rsi.iloc[-1] > 30 and rsi.iloc[-1] > rsi.iloc[-2])

            # Simple bullish divergence: lower low in price with higher RSI low
            signal_rsi_divergence = False
            if len(close) >= 40:
                recent = close.iloc[-20:]
                prev = close.iloc[-40:-20]
                if recent.min() < prev.min():
                    idx_recent = recent.idxmin()
                    idx_prev = prev.idxmin()
                    try:
                        rsi_recent_low = rsi.loc[idx_recent]
                        rsi_prev_low = rsi.loc[idx_prev]
                        if pd.notna(rsi_recent_low) and pd.notna(rsi_prev_low):
                            signal_rsi_divergence = bool(rsi_recent_low > rsi_prev_low + 5)
                    except Exception:
                        signal_rsi_divergence = False

            dif, dea = compute_macd(close)
            signal_macd = bool(dif.iloc[-1] > dea.iloc[-1] and dif.iloc[-2] <= dea.iloc[-2] and dif.iloc[-1] > 0)

            vol_ma5 = volume.rolling(5).mean()
            signal_volume_price = bool(close.iloc[-1] > close.iloc[-2] and volume.iloc[-1] > vol_ma20.iloc[-1] * 1.2)
            signal_pullback = bool(close.iloc[-1] > ma20.iloc[-1] and close.iloc[-1] < close.iloc[-2] and volume.iloc[-1] < vol_ma5.iloc[-1] * 0.8)

            score = sum(
                [
                    signal_ma_cross,
                    signal_ma_bull,
                    signal_breakout,
                    signal_rsi_rebound,
                    signal_rsi_divergence,
                    signal_macd,
                    signal_volume_price,
                    signal_pullback,
                ]
            )

            record = {
                "code": code,
                "name": name,
                "symbol": symbol,
                "last_date": hist["date"].iloc[-1].date().isoformat(),
                "close": float(close.iloc[-1]),
                "signal_ma_cross": int(signal_ma_cross),
                "signal_ma_bull": int(signal_ma_bull),
                "signal_breakout": int(signal_breakout),
                "signal_rsi_rebound": int(signal_rsi_rebound),
                "signal_rsi_divergence": int(signal_rsi_divergence),
                "signal_macd": int(signal_macd),
                "signal_volume_price": int(signal_volume_price),
                "signal_pullback": int(signal_pullback),
                "score": int(score),
            }
            writer.writerow(record)
            results.append(record)

            if (idx + 1) % 100 == 0:
                log(f"processed {idx + 1}/{len(df_list)}")

        if errors:
            with ERRORS_PATH.open("w", newline="", encoding="utf-8") as ef:
                ewriter = csv.DictWriter(ef, fieldnames=["code", "symbol", "error"])
                ewriter.writeheader()
                ewriter.writerows(errors)

    if results:
        df_res = pd.DataFrame(results)
        df_top = df_res.sort_values(["score", "signal_breakout", "signal_macd", "signal_ma_bull"], ascending=False)
        df_top.head(50).to_csv(TOP_PATH, index=False)
        log(f"top results saved: {TOP_PATH}")

    log("scan finished")


if __name__ == "__main__":
    # Avoid proxy issues for data providers
    for key in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        os.environ.pop(key, None)
    main()
