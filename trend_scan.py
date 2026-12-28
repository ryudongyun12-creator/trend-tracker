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
from concurrent.futures import ThreadPoolExecutor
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
YAHOO_INFO_DAYS = 90  # Yahoo에서 받은 주식 수·섹터를 다시 받지 않고 쓰는 기간(일)
SEED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "universe_seed.json")   # 2026-12-12 Nasdaq 목록
SECTORS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sectors.json")    # 종목별 상세 섹터와 상관계수
PEERS = 15            # 섹터마다 보여 줄 비선정 비교 종목 수

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
}
MCAP_TIERS = [(200e9, "초대형"), (10e9, "대형"), (2e9, "중형"), (300e6, "소형"), (0, "초소형")]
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
def today_kst():
    return dt.datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d")


def write_json(obj, path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    os.replace(path + ".tmp", path)


def save_universe(df, path):
    """Nasdaq 목록을 받은 날의 주식 수·섹터·산업을 보관. 다음에 Nasdaq이 막히면 이어 씀."""
    df = df[(df["market_cap"] > 0) & (df["last"] > 0)]
    rows = [[x.yf, x.name, float(f"{x.market_cap / x.last:.7g}"), x.gics, x.industry]
            for x in df.itertuples(index=False)]
    write_json({"date": today_kst(), "cols": ["ticker", "name", "shares", "gics", "industry"], "rows": rows}, path)


def load_saved(path):
    """(보관한 Nasdaq 목록, 목록 날짜). 아직 보관한 목록이 없으면 저장소의 universe_seed.json을 씀."""
    with open(path if os.path.exists(path) else SEED, encoding="utf-8") as f:
        js = json.load(f)
    d = pd.DataFrame(js["rows"], columns=js["cols"]).rename(columns={"ticker": "yf"})
    d["info_date"] = js["date"]
    return d[["yf", "name", "shares", "gics", "industry", "info_date"]].drop_duplicates("yf"), js["date"]


def load_yahoo_info(path):
    """전에 Yahoo에서 받아 둔 종목 정보 {티커: [받은 날짜, 주식 수, 섹터, 산업]}. 오래된 것은 버림."""
    if not os.path.exists(path):
        return {}
    oldest = (dt.date.fromisoformat(today_kst()) - dt.timedelta(days=YAHOO_INFO_DAYS)).isoformat()
    with open(path, encoding="utf-8") as f:
        return {t: v for t, v in json.load(f).items() if v[0] >= oldest}


def attach_saved(uni, saved, yahoo):
    """시총 없는 상장 목록에 보관한 주식 수·섹터·산업을 붙임. 시총은 주가를 받은 뒤 계산."""
    info = saved.set_index("yf")[["info_date", "shares", "gics", "industry"]]
    extra = pd.DataFrame.from_dict({t: v for t, v in yahoo.items() if t not in info.index},
                                   orient="index", columns=info.columns)
    info = pd.concat([info, extra]) if len(extra) else info
    uni = uni.drop(columns=["gics", "industry"]).merge(info, left_on="yf", right_index=True, how="left")
    uni["gics"] = uni["gics"].fillna("Unclassified")
    uni["industry"] = uni["industry"].fillna("")
    return uni


def fill_caps(df):
    """시총 = 보관한 주식 수 × 새 주가. 보관한 날 뒤에 주식 분할이 있었으면 주식 수를 고침."""
    def factor(x):
        if pd.isna(x.shares):
            return np.nan
        return float(np.prod([ratio for day, ratio in x.splits if day > x.info_date]))

    df = df.copy()
    shares = pd.to_numeric(df["shares"]) * [factor(x) for x in df.itertuples()]
    df["market_cap"] = df["market_cap"].fillna(shares * df["price"])
    return df


def universe_nasdaq(save_path):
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
    if not (df["market_cap"] >= MIN_CAP).any():
        raise ValueError("Nasdaq 종목 목록이 비어 있습니다")
    df["yf"] = df["symbol"].str.replace("/", "-", regex=False)
    df["name"] = df["name"].map(clean_name)
    df["gics"] = df["sector"].fillna("").map(lambda s: NASDAQ_TO_GICS.get(s, "Unclassified"))
    df["industry"] = df["industry"].fillna("")
    df = df.drop_duplicates("yf")
    df["last"] = pd.to_numeric(df["lastsale"].astype(str).str.replace(r"[,$\s]", "", regex=True), errors="coerce")
    save_universe(df, save_path)
    return df.loc[df["market_cap"] >= MIN_CAP, ["yf", "name", "market_cap", "gics", "industry"]].copy()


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


def split_events(d):
    """[(날짜, 비율)]. 2대 1 분할은 2.0, 10대 1 병합은 0.1."""
    if "Stock Splits" not in d:
        return []
    s = d["Stock Splits"].dropna()
    return [(day.strftime("%Y-%m-%d"), float(ratio)) for day, ratio in s[s > 0].items()]


def download_all(symbols):
    import yfinance as yf

    out = {}
    batches = [symbols[i:i + CHUNK] for i in range(0, len(symbols), CHUNK)]
    for b, batch in enumerate(batches, start=1):
        data = None
        for attempt in range(4):
            try:
                data = yf.download(batch, period="2y", interval="1d", auto_adjust=True, actions=True,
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
                    out[sym] = {**m, "splits": split_events(d)}
        log(f"[{b}/{len(batches)}] 주가 계산 (누적 {len(out):,}개)")
        time.sleep(1)
    return out


def refine_info(df, yahoo):
    """시총이나 섹터가 아직 빈 후보 종목만 Yahoo에서 받아 채우고, 받은 정보는 yahoo에 보관."""
    import yfinance as yf
    from yfinance.data import YfData

    df = df.reset_index(drop=True)          # 행 번호를 0,1,2…로 새로 매겨 한 행씩 정확히 채움
    started = time.time()

    def late():
        return (time.time() - started) / 60 > REFINE_MINUTES

    def fetch(sym):
        if late():
            return sym, None
        try:
            info = yf.Ticker(sym).get_info()
        except Exception:
            return sym, None
        # 인증이 막히면 yfinance는 오류 없이 거의 빈 정보를 돌려주므로, 종목 종류가 들어 있을 때만 받은 것으로 침
        return sym, info if info and info.get("quoteType") else None

    found = {}
    todo = df.loc[df["market_cap"].isna() | (df["gics"] == "Unclassified"), "yf"].tolist()
    log(f"  보관한 목록으로 못 채운 {len(todo):,}개를 Yahoo에서 받습니다")
    for wait, workers in ((0, 4), (60, 2), (120, 2), (240, 2)):
        if not todo or late():
            break
        if wait:
            log(f"  못 받은 {len(todo)}개는 {wait}초 쉬고 다시 받습니다")
            time.sleep(wait)
        # yfinance는 인증값(crumb) 요청이 거절되면 거절 문구를 인증값으로 계속 써서 이후 요청이 모두 401이 됨. 새로 받게 지움
        YfData()._crumb = None
        with ThreadPoolExecutor(max_workers=workers) as ex:
            found.update({sym: info for sym, info in ex.map(fetch, todo) if info})
        todo = [s for s in todo if s not in found]
    log(f"  Yahoo에서 {len(found):,}개 받음, {len(todo):,}개 못 받음")

    for i, sym in df["yf"].items():
        info = found.get(sym)
        if not info:
            continue
        if df.at[i, "gics"] == "Unclassified" and YF_TO_GICS.get(info.get("sector")):
            df.at[i, "gics"] = YF_TO_GICS[info["sector"]]
            df.at[i, "industry"] = info.get("industry") or df.at[i, "industry"]
        shares = None
        if pd.isna(df.at[i, "market_cap"]) and info.get("marketCap"):
            df.at[i, "market_cap"] = float(info["marketCap"])
            shares = float(f"{info['marketCap'] / df.at[i, 'price']:.7g}")
        yahoo[sym] = [today_kst(), shares, df.at[i, "gics"], df.at[i, "industry"]]
    return df


def load_sectors():
    with open(SECTORS, encoding="utf-8") as f:
        js = json.load(f)
    js["group_of"] = {sec: g for g, secs in js["groups"].items() for sec in secs}
    return js


def sector_of(sec, ticker, industry):
    """(산업, 상세 섹터, 같은 섹터 종목들과의 평균 상관계수). 분류표에 없는 새 종목은 업종 이름으로 찾음."""
    name, corr = sec["tickers"].get(ticker) or (sec["industry"].get(industry), None)
    return (sec["group_of"][name], name, corr) if name else ("미분류", "미분류", None)


def template_peers(sec, shown, scanned):
    """화면에 나오는 섹터마다, 이번에 스캔했지만 7개 조건을 못 채운 종목 [티커, 상관계수]를 상관계수 순으로."""
    need, peers = {sector_of(sec, t, i)[1] for t, i in shown.items()}, {}
    for t, (name, corr) in sec["tickers"].items():
        if name in need and corr is not None and t in scanned and t not in shown:
            peers.setdefault(name, []).append([t, corr])
    return {name: sorted(v, key=lambda x: -x[1])[:PEERS] for name, v in peers.items()}


def main():
    started = time.time()
    state = sys.argv[1] if len(sys.argv) > 1 else "state"
    saved_path, yahoo_path = os.path.join(state, "universe.json"), os.path.join(state, "yahoo_info.json")
    reason, list_date, yahoo = "", None, {}
    try:
        uni, source = universe_nasdaq(saved_path), "nasdaq"
    except Exception as e:
        reason = f"{type(e).__name__}: {str(e)[:150]}"
        log(f"Nasdaq 종목 목록 실패({reason}), 보관한 목록 사용")
        source = "fallback"
        saved, list_date = load_saved(saved_path)
        yahoo = load_yahoo_info(yahoo_path)
        try:
            uni = universe_fallback()                          # 새로 상장한 종목까지 들어 있는 전체 상장 목록
        except Exception as e2:
            log(f"전체 상장 목록도 실패({type(e2).__name__}), {list_date} Nasdaq 목록의 종목만 스캔")
            uni = saved[["yf", "name", "gics", "industry"]].assign(market_cap=np.nan)
        uni = attach_saved(uni, saved, yahoo)
    log(f"종목 {len(uni):,}개 (출처: {source})")

    res = download_all(uni["yf"].tolist())
    if not res:
        raise RuntimeError("주가 데이터를 하나도 받지 못했습니다.")
    df = uni.merge(pd.DataFrame.from_dict(res, orient="index"), left_on="yf", right_index=True)
    df = df.reset_index(drop=True)
    if source == "fallback":
        df = fill_caps(df)
    pct = df["rs_raw"].rank(pct=True)
    df["rs"] = np.clip(np.ceil(pct * 99), 1, 99).astype(int)
    df["score"] = (df[["c1", "c2", "c4", "c5", "c6", "c7"]].sum(axis=1)
                   + (df["trend_days"] >= BASE_MONTHS * TD_MONTH) + (df["rs"] >= BASE_RS))
    keep = df[df["score"] >= 7].copy()
    if source == "fallback" and len(keep):
        keep = keep[~(keep["market_cap"] < MIN_CAP)]
        log(f"후보 {len(keep):,}개의 시가총액·섹터를 {list_date} Nasdaq 목록으로 채웠습니다")
        try:
            keep = refine_info(keep, yahoo)
            write_json(yahoo, yahoo_path)
        except Exception as e:                                 # 보조 정보라서 실패해도 스캔 결과는 저장
            log(f"  후보 종목 정보 받기 실패({type(e).__name__}: {e}), 시총·섹터 미확인으로 저장")
        keep = keep[~(keep["market_cap"] < MIN_CAP)]          # 시총을 확인한 종목 중 $50M 미만 제외
    keep = keep.sort_values(["score", "rs"], ascending=False)

    def r(x, n=5):
        return None if (x is None or pd.isna(x)) else float(f"{float(x):.{n}g}")

    sec = load_sectors()
    where = {x.yf: sector_of(sec, x.yf, x.industry) for x in keep.itertuples()}
    unknown = [t for t, w in where.items() if w[1] == "미분류"]
    log(f"상세 섹터를 못 찾은 종목 {len(unknown)}개: {' '.join(unknown[:50])}")
    peers = template_peers(sec, dict(zip(keep["yf"], keep["industry"])), set(df["yf"]))
    cols = ["t", "name", "mcap", "tier", "group", "sector", "corr", "price", "rs", "from_high", "from_low",
            "trend_days", "c1", "c2", "c4", "c5", "c6", "c7"]
    rows = [[x.yf, x.name, r(x.market_cap), tier(x.market_cap), *where[x.yf],
             r(x.price), int(x.rs), r(x.from_high), r(x.from_low), int(x.trend_days),
             int(x.c1), int(x.c2), int(x.c4), int(x.c5), int(x.c6), int(x.c7)] for x in keep.itertuples()]
    now = dt.datetime.now(ZoneInfo("Asia/Seoul"))
    meta = {"time_kst": now.strftime("%Y-%m-%d %H:%M"), "timestamp": now.timestamp(), "source": source,
            "fallback_reason": reason, "list_date": list_date, "universe": int(len(uni)), "evaluated": int(len(df)),
            "passed": int((keep["score"] == 8).sum()), "near": int((keep["score"] == 7).sum()),
            "unknown_cap": int(keep["market_cap"].isna().sum()), "min_cap": MIN_CAP,
            "corr_period": sec["corr_period"]}
    write_json({"meta": meta, "cols": cols, "rows": rows, "peers": peers}, os.path.join(state, "trend.json"))
    log(f"완료: 계산 {len(df):,}개, 8개 충족 {meta['passed']}개, 7개 충족 {meta['near']}개, 시총 미확인 {meta['unknown_cap']}개, "
        f"{(time.time() - started) / 60:.1f}분")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"스캔 실패: {type(e).__name__}: {e}")
        sys.exit(1)
