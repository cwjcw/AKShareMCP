from __future__ import annotations

import csv
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

try:
    import akshare as ak
except Exception as exc:  # pragma: no cover
    raise SystemExit(f"Failed to import akshare: {exc}") from exc

OUT_DIR = Path(__file__).resolve().parent
LOG_PATH = OUT_DIR / "boards_scan.log"


def log(msg: str) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(f"[{stamp}] {msg}\n")


def latest_valid_change(df: pd.DataFrame) -> tuple[str | None, float | None]:
    if df is None or df.empty:
        return None, None
    df = df.copy()
    df["收盘价"] = pd.to_numeric(df["收盘价"], errors="coerce")
    df = df.dropna(subset=["收盘价"])
    if len(df) < 2:
        return None, None
    last = df.iloc[-1]
    prev = df.iloc[-2]
    try:
        last_close = float(last["收盘价"])
        prev_close = float(prev["收盘价"])
    except Exception:
        return None, None
    if prev_close == 0:
        return None, None
    pct = (last_close - prev_close) / prev_close * 100
    date = str(last["日期"])[:10]
    return date, pct


def scan_board_index(
    *,
    names: list[str],
    out_path: Path,
    top_path: Path,
    err_path: Path,
    fetch_fn,
    start: str,
    end: str,
    label: str,
) -> None:
    done = set()
    if out_path.exists():
        try:
            existing = pd.read_csv(out_path)
            done = set(existing["板块名称"].astype(str).tolist())
            log(f"resume {label}: {len(done)} done")
        except Exception:
            done = set()

    fieldnames = ["板块名称", "最新日期", "涨跌幅"]
    if not out_path.exists():
        with out_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()

    errors: list[dict[str, Any]] = []

    for i, name in enumerate(names, 1):
        if name in done:
            continue
        try:
            df = fetch_fn(symbol=name, start_date=start, end_date=end)
            date, pct = latest_valid_change(df)
            if date is None or pct is None:
                continue
            row = {"板块名称": name, "最新日期": date, "涨跌幅": round(float(pct), 4)}
            with out_path.open("a", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writerow(row)
        except Exception as exc:
            errors.append({"板块名称": name, "error": str(exc)})

        if i % 50 == 0:
            log(f"{label} processed {i}/{len(names)}")
        time.sleep(0.2)

    if errors:
        with err_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=["板块名称", "error"])
            writer.writeheader()
            writer.writerows(errors)

    if out_path.exists():
        df = pd.read_csv(out_path)
        if not df.empty:
            df_sorted = df.sort_values("涨跌幅", ascending=False)
            df_sorted.head(50).to_csv(top_path, index=False)
            log(f"{label} top saved: {top_path}")


def main() -> None:
    today = datetime.now().strftime("%Y-%m-%d")

    start = (datetime.now() - timedelta(days=60)).strftime("%Y%m%d")
    end = datetime.now().strftime("%Y%m%d")

    # Industry boards (THS index)
    log("fetch industry name ths")
    ind_list = ak.stock_board_industry_name_ths()
    ind_names = ind_list.dropna(subset=["name"])["name"].astype(str).tolist()
    log(f"industry names: {len(ind_names)}")

    scan_board_index(
        names=ind_names,
        out_path=OUT_DIR / f"industry_today_{today}.csv",
        top_path=OUT_DIR / f"industry_top_{today}.csv",
        err_path=OUT_DIR / f"industry_errors_{today}.csv",
        fetch_fn=ak.stock_board_industry_index_ths,
        start=start,
        end=end,
        label="industry",
    )

    # Concept boards (THS index)
    log("fetch concept name ths")
    con_list = ak.stock_board_concept_name_ths()
    con_names = con_list.dropna(subset=["name"])["name"].astype(str).tolist()
    log(f"concept names: {len(con_names)}")

    scan_board_index(
        names=con_names,
        out_path=OUT_DIR / f"concept_today_{today}.csv",
        top_path=OUT_DIR / f"concept_top_{today}.csv",
        err_path=OUT_DIR / f"concept_errors_{today}.csv",
        fetch_fn=ak.stock_board_concept_index_ths,
        start=start,
        end=end,
        label="concept",
    )

    log("boards scan finished")


if __name__ == "__main__":
    for key in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        os.environ.pop(key, None)
    main()
