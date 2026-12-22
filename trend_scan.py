# -*- coding: utf-8 -*-
"""
INTERS 트렌드 템플릿 트래커: 매일 스캔 (GitHub Actions가 미국장 마감 뒤 실행)

마크 미너비니의 트렌드 템플릿 8개 조건을 미국 상장 종목(시총 $50M 이상)에 적용합니다.
RS 하한과 200일선 상승 기간은 웹페이지에서 바꿀 수 있도록, 기본 기준으로 7개 이상 충족한 종목의
원재료 지표를 저장합니다. (기준을 더 엄격하게 바꿔도 이 종목들 안에서 결과가 나옵니다.)

    python trend_scan.py state      # state/trend.json 저장
"""

import datetime as dt
import io
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

MIN_CAP = 50e6
TD_MONTH = 21
LOW_GAIN, HIGH_WITHIN = 0.30, 0.25
BASE_RS, BASE_MONTHS = 70, 1
CHUNK = 200
REFINE_MINUTES = 25   # 대체 목록일 때 후보 종목 시총·섹터를 받는 최대 시간(분)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
}
MCAP_TIERS = [(200e9, "초대형"), (10e9, "대형"), (2e9, "중형"), (300e6, "소형"), (0, "초소형")]
GICS_KO = {
    "Information Technology": "정보기술", "Health Care": "헬스케어", "Financials": "금융",
    "Consumer Discretionary": "경기소비재", "Consumer Staples": "필수소비재", "Industrials": "산업재",
    "Energy": "에너지", "Utilities": "유틸리티", "Real Estate": "부동산", "Materials": "소재",
    "Communication Services": "커뮤니케이션서비스", "Unclassified": "미분류",
}
YF_TO_GICS = {
    "Technology": "Information Technology", "Healthcare": "Health Care", "Financial Services": "Financials",
    "Consumer Cyclical": "Consumer Discretionary", "Consumer Defensive": "Consumer Staples",
    "Industrials": "Industrials", "Energy": "Energy", "Utilities": "Utilities", "Real Estate": "Real Estate",
    "Basic Materials": "Materials", "Communication Services": "Communication Services",
}
NASDAQ_TO_GICS = {
    "Technology": "Information Technology", "Telecommunications": "Communication Services",
    "Health Care": "Health Care", "Finance": "Financials", "Real Estate": "Real Estate",
    "Consumer Discretionary": "Consumer Discretionary", "Consumer Staples": "Consumer Staples",
    "Industrials": "Industrials", "Basic Materials": "Materials", "Energy": "Energy", "Utilities": "Utilities",
}


def log(msg):
    print(msg, flush=True)


def tier(m):
    if m is None or pd.isna(m):
        return "미확인"
    for floor, name in MCAP_TIERS:
        if m >= floor:
            return name
    return "초소형"


def clean_name(name):
    name = str(name or "").strip()
    return re.sub(r"\s+(Class [A-Z]\s+)?(Common Stock|Ordinary Shares|American Depositary Shares|"
                  r"Common Shares|Depositary Shares).*$", "", name, flags=re.I).strip().rstrip(" -")


# ──────────────────────────────────────────────────────────────
# 종목 목록
# ──────────────────────────────────────────────────────────────
def universe_nasdaq():
    headers = {**HEADERS, "Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/",
               "Accept-Language": "en-US,en;q=0.9"}
    for attempt in range(3):
        try:
            r = requests.get("https://api.nasdaq.com/api/screener/stocks",
                             params={"tableonly": "true", "limit": "25", "offset": "0", "download": "true"},
                             headers=headers, timeout=30)
            r.raise_for_status()
            rows = r.json()["data"]["rows"]
            break
        except Exception:
            if attempt == 2:
                raise
            time.sleep(10 * (attempt + 1))
    df = pd.DataFrame(rows)
    df["market_cap"] = pd.to_numeric(df["marketCap"].astype(str).str.replace(r"[,$\s]", "", regex=True),
                                     errors="coerce")
    df = df[df["symbol"].notna()].copy()   # 빈 티커가 문자열 "None"/"nan"으로 바뀌지 않게 먼저 제거
    df["symbol"] = df["symbol"].astype(str).str.strip()
    df = df[(df["symbol"] != "") & ~df["symbol"].str.contains(r"[\^\s]", regex=True, na=True)]
    df = df[df["market_cap"] >= MIN_CAP].copy()
    if df.empty:
        raise ValueError("Nasdaq 종목 목록이 비어 있습니다")
    df["yf"] = df["symbol"].str.replace("/", "-", regex=False)
    df["name"] = df["name"].map(clean_name)
    df["gics"] = df["sector"].fillna("").map(lambda s: NASDAQ_TO_GICS.get(s, "Unclassified"))
    df["industry"] = df["industry"].fillna("")
    return df[["yf", "name", "market_cap", "gics", "industry"]].drop_duplicates("yf")


def universe_fallback():
    """Nasdaq 스크리너가 막혔을 때: 시총 없는 전체 상장 목록."""
    frames = []
    for url, col in [("https://www.nasdaqtrader.com/dynamic/symdir/nasdaqlisted.txt", "Symbol"),
                     ("https://www.nasdaqtrader.com/dynamic/symdir/otherlisted.txt", "ACT Symbol")]:
        # keep_default_na=False: 티커 "NA"나 빈 이름을 결측값(NaN)으로 바꾸지 않음
        d = pd.read_csv(io.StringIO(requests.get(url, headers=HEADERS, timeout=60).text), sep="|", dtype=str,
                        keep_default_na=False)
        d = d[(d[col].str.strip() != "") & ~d[col].str.startswith("File Creation", na=True)]
        d = d[(d["ETF"] == "N") & (d["Test Issue"] == "N")]
        frames.append(pd.DataFrame({"symbol": d[col], "name": d["Security Name"]}))
    # ignore_index=True: 두 목록의 행 번호가 겹치지 않게 새로 매김 (겹치면 종목 정보 채우기에서 오류)
    u = pd.concat(frames, ignore_index=True).drop_duplicates("symbol").reset_index(drop=True)
    u = u[~u["symbol"].str.contains(r"[\$\^\s]", regex=True, na=True)]
    u = u[~u["name"].str.contains(r"Warrant|\bUnits?\b|\bRights?\b|Preferred|Notes due|Debenture",
                                  case=False, regex=True, na=False)]
    u["yf"] = u["symbol"].str.replace(".", "-", regex=False).str.replace("/", "-", regex=False)
    u["name"] = u["name"].map(clean_name)
    u["market_cap"], u["gics"], u["industry"] = np.nan, "Unclassified", ""
    return u[["yf", "name", "market_cap", "gics", "industry"]]


# ──────────────────────────────────────────────────────────────
# 종목별 지표 (설정값과 무관한 부분)
# ──────────────────────────────────────────────────────────────
def metrics(d):
    d = d.dropna(subset=["Close"])
    c = d["Close"].to_numpy(dtype=float)
    if len(c) < 253 or c[-1] <= 0:
        return None
    s = pd.Series(c)
    m50, m150, m200 = (s.rolling(w).mean().to_numpy() for w in (50, 150, 200))
    p, a, b, e = c[-1], m50[-1], m150[-1], m200[-1]
    if np.isnan([a, b, e]).any():
        return None
    with np.errstate(invalid="ignore"):
        rising = m200[TD_MONTH:] > m200[:-TD_MONTH]
    falls = np.flatnonzero(~rising)
    streak = len(rising) - (falls[-1] + 1) if len(falls) else len(rising)
    trend_days = streak + TD_MONTH if streak > 0 else 0
    hi = np.nanmax(d["High"].to_numpy(dtype=float)[-252:])
    lo = np.nanmin(d["Low"].to_numpy(dtype=float)[-252:])
    if not (hi > 0 and lo > 0):
        return None

    def ret(k):
        return c[-1] / c[-1 - k] - 1

    return {
        "price": p, "from_high": p / hi - 1, "from_low": p / lo - 1, "trend_days": int(trend_days),
        "rs_raw": 0.4 * ret(63) + 0.2 * ret(126) + 0.2 * ret(189) + 0.2 * ret(252),
        "c1": p > b and p > e, "c2": b > e, "c4": a > b and a > e, "c5": p > a,
        "c6": p >= lo * (1 + LOW_GAIN), "c7": p >= hi * (1 - HIGH_WITHIN),
    }


def download_all(symbols):
    import yfinance as yf

    out = {}
    batches = [symbols[i:i + CHUNK] for i in range(0, len(symbols), CHUNK)]
    for b, batch in enumerate(batches, start=1):
        data = None
        for attempt in range(4):
            try:
                data = yf.download(batch, period="2y", interval="1d", auto_adjust=True,
                                   group_by="ticker", threads=True, progress=False)
                if data is not None and not data.empty:
                    break
            except Exception as e:
                log(f"  묶음 {b} 오류({type(e).__name__}), 재시도")
            time.sleep(15 * (attempt + 1))
        if data is not None and not data.empty:
            frames = ({s: data[s] for s in batch if s in set(data.columns.get_level_values(0))}
                      if isinstance(data.columns, pd.MultiIndex) else {batch[0]: data})
            for sym, d in frames.items():
                try:
                    m = metrics(d[["High", "Low", "Close"]])
                except Exception:
                    m = None
                if m:
                    out[sym] = m
        log(f"[{b}/{len(batches)}] 주가 계산 (누적 {len(out):,}개)")
        time.sleep(1)
    return out


def refine_info(df):
    """대체 목록으로 스캔했을 때: 후보 종목만 Yahoo에서 시가총액·섹터·산업을 받아 채움."""
    import yfinance as yf

    df = df.reset_index(drop=True)          # 행 번호를 0,1,2…로 새로 매겨 한 행씩 정확히 채움
    started = time.time()

    def fetch(sym):
        if (time.time() - started) / 60 > REFINE_MINUTES:
            return sym, None
        for _ in range(2):
            try:
                return sym, yf.Ticker(sym).get_info()
            except Exception:
                time.sleep(2)
        return sym, None

    found = {}
    todo = df["yf"].tolist()
    # 1차: 6개씩 동시에. 2차: Yahoo가 잠깐 막아서 놓친 종목만 1분 쉬었다가 2개씩 천천히.
    for rnd, workers in enumerate((6, 2)):
        if not todo or (time.time() - started) / 60 > REFINE_MINUTES:
            break
        if rnd:
            log(f"  못 받은 {len(todo)}개는 1분 쉬고 다시 받습니다")
            time.sleep(60)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(fetch, s) for s in todo]
            for k, fut in enumerate(as_completed(futs), start=1):
                sym, info = fut.result()
                if info:
                    found[sym] = info
                if k % 50 == 0 or k == len(futs):
                    log(f"  후보 종목 정보 {k}/{len(futs)} (받음 {len(found)})")
        todo = [s for s in todo if s not in found]

    for i, sym in df["yf"].items():
        info = found.get(sym)
        if not info:
            continue
        if YF_TO_GICS.get(info.get("sector")):
            df.at[i, "gics"] = YF_TO_GICS[info["sector"]]
        if info.get("industry"):
            df.at[i, "industry"] = info["industry"]
        if pd.isna(df.at[i, "market_cap"]) and info.get("marketCap"):
            df.at[i, "market_cap"] = float(info["marketCap"])
    return df


def main():
    started = time.time()
    state = sys.argv[1] if len(sys.argv) > 1 else "state"
    reason = ""
    try:
        uni, source = universe_nasdaq(), "nasdaq"
    except Exception as e:
        reason = f"{type(e).__name__}: {str(e)[:150]}"
        log(f"Nasdaq 종목 목록 실패({reason}), 대체 목록 사용")
        uni, source = universe_fallback(), "fallback"
    log(f"종목 {len(uni):,}개 (출처: {source})")

    res = download_all(uni["yf"].tolist())
    if not res:
        raise RuntimeError("주가 데이터를 하나도 받지 못했습니다.")
    df = uni.merge(pd.DataFrame.from_dict(res, orient="index"), left_on="yf", right_index=True)
    df = df.reset_index(drop=True)
    pct = df["rs_raw"].rank(pct=True)
    df["rs"] = np.clip(np.ceil(pct * 99), 1, 99).astype(int)
    df["score"] = (df[["c1", "c2", "c4", "c5", "c6", "c7"]].sum(axis=1)
                   + (df["trend_days"] >= BASE_MONTHS * TD_MONTH) + (df["rs"] >= BASE_RS))
    keep = df[df["score"] >= 7].copy()
    if source == "fallback" and len(keep):
        log(f"대체 목록이라 후보 {len(keep):,}개의 시가총액·섹터를 Yahoo에서 받습니다")
        try:
            keep = refine_info(keep)
        except Exception as e:                                 # 보조 정보라서 실패해도 스캔 결과는 저장
            log(f"  후보 종목 정보 받기 실패({type(e).__name__}: {e}), 시총·섹터 미확인으로 저장")
        keep = keep[~(keep["market_cap"] < MIN_CAP)]          # 시총을 확인한 종목 중 $50M 미만 제외
    keep = keep.sort_values(["score", "rs"], ascending=False)

    def r(x, n=5):
        return None if (x is None or pd.isna(x)) else float(f"{float(x):.{n}g}")

    cols = ["t", "name", "mcap", "tier", "sector", "industry", "price", "rs", "from_high", "from_low",
            "trend_days", "c1", "c2", "c4", "c5", "c6", "c7"]
    rows = [[x.yf, x.name, r(x.market_cap), tier(x.market_cap), GICS_KO.get(x.gics, "미분류"), x.industry,
             r(x.price), int(x.rs), r(x.from_high), r(x.from_low), int(x.trend_days),
             int(x.c1), int(x.c2), int(x.c4), int(x.c5), int(x.c6), int(x.c7)] for x in keep.itertuples()]
    now = dt.datetime.now(ZoneInfo("Asia/Seoul"))
    meta = {"time_kst": now.strftime("%Y-%m-%d %H:%M"), "timestamp": now.timestamp(), "source": source,
            "fallback_reason": reason, "universe": int(len(uni)), "evaluated": int(len(df)),
            "passed": int((keep["score"] == 8).sum()), "near": int((keep["score"] == 7).sum()),
            "unknown_cap": int(keep["market_cap"].isna().sum()), "min_cap": MIN_CAP}
    os.makedirs(state, exist_ok=True)
    path = os.path.join(state, "trend.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "cols": cols, "rows": rows}, f, ensure_ascii=False,
                  separators=(",", ":"), allow_nan=False)
    os.replace(path + ".tmp", path)
    log(f"완료: 계산 {len(df):,}개, 8개 충족 {meta['passed']}개, 7개 충족 {meta['near']}개, "
        f"{(time.time() - started) / 60:.1f}분")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"스캔 실패: {type(e).__name__}: {e}")
        sys.exit(1)
