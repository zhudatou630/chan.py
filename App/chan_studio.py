#!/usr/bin/env python3
"""
Chan.py Studio - Omatick 风格的本地缠论看盘与买点扫描桌面应用

架构（参考 Omatick）：
  - 本地轻量 HTTP 服务（仅 Python 标准库，无额外 Web 框架）
  - 离线 Lightweight Charts v5 + 自定义 ISeriesPrimitive 矢量缠论叠加层
  - 自动跟随 Omarchy 系统主题，支持浅色/深色手动切换
  - 启动独立 Chromium --app 桌面窗口，关闭窗口后自动退出服务
"""

import argparse
import hashlib
import json
import mimetypes
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import tomllib
import urllib.parse
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from Chan import CChan
from ChanConfig import CChanConfig
from Common.CEnum import AUTYPE, BI_DIR, DATA_FIELD, DATA_SRC, KL_TYPE
from DataAPI.TushareAPI import get_tradable_stocks_tushare
from Plot.PlotMeta import CChanPlotMeta

WEB_DIR = Path(__file__).resolve().parent / "web"
APP_NAME = "chan-gui"
DATA_DIR = Path.home() / ".local" / "share" / APP_NAME
CHROME_PROFILE_DIR = DATA_DIR / "chrome-profile"
OMARCHY_THEME_DIR = Path.home() / ".config" / "omarchy" / "current" / "theme"

PERIOD_SPECS: Dict[str, Tuple[KL_TYPE, int, int, int, str]] = {
    # key: (KL_TYPE, lookback_days, bsp_recent_days, max_stale_days, label)
    "5m": (KL_TYPE.K_5M, 60, 2, 15, "5分钟"),
    "15m": (KL_TYPE.K_15M, 180, 3, 15, "15分钟"),
    "30m": (KL_TYPE.K_30M, 365, 5, 15, "30分钟"),
    "60m": (KL_TYPE.K_60M, 730, 7, 15, "60分钟"),
    "day": (KL_TYPE.K_DAY, 540, 3, 15, "日线"),
    "week": (KL_TYPE.K_WEEK, 1825, 14, 30, "周线"),
    "month": (KL_TYPE.K_MON, 5475, 45, 75, "月线"),
}

INTRADAY_PERIODS = {"5m", "15m", "30m", "60m"}


def _to_baostock_code(code: str) -> str:
    raw = code.strip().lower()
    if "." in raw:
        left, right = raw.split(".", 1)
        if left in ("sh", "sz", "bj"):
            return f"{left}.{right}"
        if right in ("sh", "sz", "bj"):
            return f"{right}.{left}"
    if len(raw) >= 8 and raw[:2] in ("sh", "sz", "bj") and raw[2:].isdigit():
        return f"{raw[:2]}.{raw[2:]}"
    if raw.isdigit() and len(raw) == 6:
        ex = "sh" if raw.startswith(("6", "9")) else ("bj" if raw.startswith(("4", "8")) else "sz")
        return f"{ex}.{raw}"
    return raw

INDEX_ENTRIES = [
    {"code": "sh000001", "name": "上证指数", "price": None, "change": None, "kind": "index"},
    {"code": "sz399001", "name": "深证成指", "price": None, "change": None, "kind": "index"},
    {"code": "sz399006", "name": "创业板指", "price": None, "change": None, "kind": "index"},
    {"code": "000300.SH", "name": "沪深300", "price": None, "change": None, "kind": "index"},
    {"code": "000905.SH", "name": "中证500", "price": None, "change": None, "kind": "index"},
]

DEFAULT_WATCHLIST = [
    {"code": "000001", "name": "平安银行"},
    {"code": "600519", "name": "贵州茅台"},
    {"code": "300750", "name": "宁德时代"},
    {"code": "600036", "name": "招商银行"},
    {"code": "300059", "name": "东方财富"},
    {"code": "603899", "name": "晨光股份"},
    {"code": "sh000001", "name": "上证指数"},
]


def _is_light_hex(hex_str: str) -> bool:
    s = (hex_str or "").strip().lstrip("#")
    if len(s) != 6:
        return False
    try:
        r = int(s[0:2], 16)
        g = int(s[2:4], 16)
        b = int(s[4:6], 16)
    except ValueError:
        return False
    return (0.299 * r + 0.587 * g + 0.114 * b) > 140


def load_omarchy_theme() -> Dict[str, Any]:
    """读取 Omarchy 当前主题颜色，结构与 Omatick 保持一致。"""
    c: Dict[str, Any] = {
        "mode": "dark",
        "isLight": False,
        "background": "#1E1E1E",
        "darkBackground": "#191919",
        "darkerBackground": "#141414",
        "lighterBackground": "#2C2C2E",
        "foreground": "#E5E5E7",
        "darkForeground": "#636366",
        "lightForeground": "#C7C7CC",
        "brightForeground": "#FFFFFF",
        "accent": "#0A84FF",
        "selection": "#3F3F42",
        "muted": "#7C7C82",
        "border": "#323236",
        "red": "#FF453A",
        "green": "#32D74B",
        "yellow": "#FFD60A",
        "orange": "#FF9F0A",
        "blue": "#0A84FF",
        "cyan": "#64D2FF",
        "magenta": "#BF5AF2",
        "hash": "default",
    }
    colors_path = OMARCHY_THEME_DIR / "colors.toml"
    if not colors_path.is_file():
        return c

    try:
        raw_bytes = colors_path.read_bytes()
        raw = tomllib.loads(raw_bytes.decode("utf-8"))
    except Exception:
        return c

    def pick(*keys: str) -> str:
        for k in keys:
            v = raw.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
        return ""

    if v := pick("background", "color0"):
        c["background"] = v
    if v := pick("foreground", "color7"):
        c["foreground"] = v
    c["darkBackground"] = pick("dark_background") or c["background"]
    c["darkerBackground"] = pick("darker_background") or c["darkBackground"]
    c["lighterBackground"] = pick("lighter_background") or c["background"]
    if v := pick("dark_foreground", "muted", "color8"):
        c["darkForeground"] = v
    if v := pick("light_foreground", "foreground"):
        c["lightForeground"] = v
    if v := pick("bright_foreground", "foreground"):
        c["brightForeground"] = v
    if v := pick("accent", "blue", "color4"):
        c["accent"] = v
    if v := pick("selection", "lighter_background"):
        c["selection"] = v
    if v := pick("muted", "color8", "dark_foreground"):
        c["muted"] = v
    for dst, keys in (
        ("red", ("red", "color1")),
        ("green", ("green", "color2")),
        ("yellow", ("yellow", "color3")),
        ("orange", ("orange", "yellow", "color3")),
        ("blue", ("blue", "color4")),
        ("magenta", ("magenta", "color5")),
        ("cyan", ("cyan", "color6")),
    ):
        if v := pick(*keys):
            c[dst] = v

    mode_str = str(raw.get("mode", "")).strip().lower()
    is_light = (OMARCHY_THEME_DIR / "light.mode").exists() or mode_str == "light"
    if not is_light and not mode_str:
        is_light = _is_light_hex(c["background"])
    c["isLight"] = is_light
    c["mode"] = "light" if is_light else "dark"
    c["border"] = (
        pick("selection", "muted") or "#D4D2C8"
        if is_light
        else pick("selection", "lighter_background") or "#323236"
    )
    h = hashlib.sha256(raw_bytes + (b"light" if is_light else b"dark")).hexdigest()[:12]
    c["hash"] = h
    return c


class StockDirectory:
    """缓存全市场 A 股代码/名称/最新价，供快速搜索和标题显示。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._items: List[Dict[str, Any]] = []
        self._by_code: Dict[str, Dict[str, Any]] = {}
        self._loaded_at: float = 0.0
        self._source: Optional[str] = None
        for item in DEFAULT_WATCHLIST:
            self._by_code[item["code"].lower()] = {
                "code": item["code"],
                "name": item["name"],
                "price": None,
                "change": None,
                "kind": "stock",
            }
        for idx in INDEX_ENTRIES:
            self._by_code[idx["code"].lower()] = idx

    def _fetch_akshare(self):
        import akshare as ak
        df = ak.stock_zh_a_spot_em()
        df = df[~df["名称"].str.contains("ST", case=False, na=False)]
        df = df[~df["代码"].str.startswith(("688", "8", "43", "200", "900", "920"))]
        df = df[(df["成交量"] > 0) & (df["最新价"] > 0)]
        return df[["代码", "名称", "最新价", "涨跌幅"]].reset_index(drop=True)

    def ensure_loaded(self, src: str = "tushare", force: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            if not force and self._items and self._source == src and (now - self._loaded_at) < 1800:
                return list(self._items)

        df = None
        if src == "tushare" and os.environ.get("TUSHARE_TOKEN", "").strip():
            df = get_tradable_stocks_tushare()
        elif src == "akshare":
            df = self._fetch_akshare()

        items: List[Dict[str, Any]] = []
        by_code: Dict[str, Dict[str, Any]] = {idx["code"].lower(): idx for idx in INDEX_ENTRIES}

        if df is not None and not df.empty:
            for _, row in df.iterrows():
                code = str(row["代码"]).strip()
                item = {
                    "code": code,
                    "name": str(row["名称"]).strip(),
                    "price": round(float(row["最新价"]), 2),
                    "change": round(float(row["涨跌幅"]), 2),
                    "kind": "stock",
                }
                items.append(item)
                by_code[code.lower()] = item

        with self._lock:
            if items:
                self._items = items
                self._by_code = by_code
                self._loaded_at = time.time()
                self._source = src
            return list(self._items)

    def lookup(self, code: str) -> Optional[Dict[str, Any]]:
        key = (code or "").strip().lower()
        with self._lock:
            if key in self._by_code:
                return self._by_code[key]
            # 去掉前缀或后缀匹配纯 6 位代码
            digits = "".join(ch for ch in key if ch.isdigit())
            if len(digits) == 6 and digits in self._by_code:
                return self._by_code[digits]
        return None

    def search(self, query: str, src: str = "tushare", limit: int = 30) -> List[Dict[str, Any]]:
        try:
            items = self.ensure_loaded(src=src)
        except Exception:
            items = []

        q = (query or "").strip().lower()
        pool = list(INDEX_ENTRIES) + items
        if not q:
            defaults = []
            for d in DEFAULT_WATCHLIST:
                hit = self.lookup(d["code"])
                defaults.append(hit or {"code": d["code"], "name": d["name"], "price": None, "change": None, "kind": "stock"})
            return defaults

        exact: List[Dict[str, Any]] = []
        prefix: List[Dict[str, Any]] = []
        contains: List[Dict[str, Any]] = []
        for it in pool:
            c = it["code"].lower()
            n = it["name"].lower()
            if c == q or n == q:
                exact.append(it)
            elif c.startswith(q) or n.startswith(q):
                prefix.append(it)
            elif q in c or q in n:
                contains.append(it)
        return (exact + prefix + contains)[:limit]


def _fmt_time(ct, intraday: bool = False) -> str:
    if intraday:
        return f"{ct.year:04d}-{ct.month:02d}-{ct.day:02d} {ct.hour:02d}:{ct.minute:02d}"
    return f"{ct.year:04d}-{ct.month:02d}-{ct.day:02d}"


def _lwc_time(ct, intraday: bool = False):
    """Lightweight Charts v5 时间值：日以上用 YYYY-MM-DD 字符串，分钟用本地时间映射的 UTC 秒戳。"""
    if intraday:
        return int(datetime(ct.year, ct.month, ct.day, ct.hour, ct.minute, tzinfo=timezone.utc).timestamp())
    return f"{ct.year:04d}-{ct.month:02d}-{ct.day:02d}"


def _calc_ma(values: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    acc = 0.0
    for i, v in enumerate(values):
        acc += v
        if i >= period:
            acc -= values[i - period]
        if i >= period - 1:
            out.append(round(acc / period, 4))
        else:
            out.append(None)
    return out


def _parse_data_src(src: str) -> DATA_SRC:
    s = (src or "").strip().lower()
    if s == "akshare":
        return DATA_SRC.AKSHARE
    if s == "baostock":
        return DATA_SRC.BAO_STOCK
    if os.environ.get("TUSHARE_TOKEN", "").strip():
        return DATA_SRC.TUSHARE
    return DATA_SRC.AKSHARE


def _parse_autype(adjust: str) -> AUTYPE:
    a = (adjust or "qfq").strip().lower()
    if a == "hfq":
        return AUTYPE.HFQ
    if a == "none":
        return AUTYPE.NONE
    return AUTYPE.QFQ


def _build_chan_config(params: Dict[str, Any]) -> CChanConfig:
    bi_strict = str(params.get("bi_strict", "1")).lower() not in ("0", "false", "no")
    zs_algo = str(params.get("zs_algo", "normal")).strip().lower()
    if zs_algo not in ("normal", "over_seg", "auto"):
        zs_algo = "normal"

    div_raw = str(params.get("divergence_rate", "inf")).strip().lower()
    if div_raw in ("inf", "infinity", "", "none"):
        divergence_rate = float("inf")
    else:
        try:
            divergence_rate = float(div_raw)
        except ValueError:
            divergence_rate = float("inf")

    try:
        min_zs_cnt = max(0, int(params.get("min_zs_cnt", 0)))
    except ValueError:
        min_zs_cnt = 0

    bs_type = str(params.get("bs_type", "1,1p,2,2s,3a,3b")).strip() or "1,1p,2,2s,3a,3b"

    return CChanConfig({
        "bi_strict": bi_strict,
        "trigger_step": False,
        "skip_step": 0,
        "divergence_rate": divergence_rate,
        "bsp2_follow_1": False,
        "bsp3_follow_1": False,
        "min_zs_cnt": min_zs_cnt,
        "bs1_peak": False,
        "macd_algo": "peak",
        "bs_type": bs_type,
        "print_warning": False,
        "zs_algo": zs_algo,
    })


def serialize_chan(
    chan: CChan,
    code: str,
    name: str,
    period: str,
    src_name: str,
    adjust: str,
    src_label: str = "",
) -> Dict[str, Any]:
    """将 CChan + CChanPlotMeta 序列化为前端 Lightweight Charts 可直接渲染的 JSON。"""
    kl_list = chan[0]
    meta = CChanPlotMeta(kl_list)
    intraday = period in INTRADAY_PERIODS

    klu_list = list(meta.klu_iter())
    idx_to_time = [_lwc_time(klu.time, intraday=intraday) for klu in klu_list]
    idx_to_str = [_fmt_time(klu.time, intraday=intraday) for klu in klu_list]
    closes = [float(klu.close) for klu in klu_list]
    ma5 = _calc_ma(closes, 5)
    ma10 = _calc_ma(closes, 10)
    ma20 = _calc_ma(closes, 20)
    ma60 = _calc_ma(closes, 60)

    bars: List[Dict[str, Any]] = []
    for i, klu in enumerate(klu_list):
        prev_close = closes[i - 1] if i > 0 else float(klu.open)
        chg_pct = ((klu.close - prev_close) / prev_close * 100.0) if prev_close else 0.0
        vol = klu.trade_info.metric.get(DATA_FIELD.FIELD_VOLUME)
        amt = klu.trade_info.metric.get(DATA_FIELD.FIELD_TURNOVER)
        dif = round(float(klu.macd.DIF), 4) if getattr(klu, "macd", None) else 0.0
        dea = round(float(klu.macd.DEA), 4) if getattr(klu, "macd", None) else 0.0
        macd = round(float(klu.macd.macd), 4) if getattr(klu, "macd", None) else 0.0
        bars.append({
            "idx": i,
            "time": idx_to_time[i],
            "timeStr": idx_to_str[i],
            "open": round(float(klu.open), 4),
            "high": round(float(klu.high), 4),
            "low": round(float(klu.low), 4),
            "close": round(float(klu.close), 4),
            "changePct": round(chg_pct, 2),
            "volume": round(float(vol), 2) if vol is not None else 0.0,
            "amount": round(float(amt), 2) if amt is not None else 0.0,
            "dif": dif,
            "dea": dea,
            "macd": macd,
            "ma5": ma5[i],
            "ma10": ma10[i],
            "ma20": ma20[i],
            "ma60": ma60[i],
        })

    def safe_time(idx: int):
        if 0 <= idx < len(idx_to_time):
            return idx_to_time[idx]
        return None

    def safe_time_str(idx: int) -> Optional[str]:
        if 0 <= idx < len(idx_to_str):
            return idx_to_str[idx]
        return None

    klc_items = []
    for klc in meta.klc_list:
        bt, et = safe_time(klc.begin_idx), safe_time(klc.end_idx)
        if bt is not None and et is not None:
            klc_items.append({
                "beginTime": bt,
                "endTime": et,
                "high": round(float(klc.high), 4),
                "low": round(float(klc.low), 4),
                "type": str(klc.type.name if hasattr(klc.type, "name") else klc.type),
            })

    bi_items = []
    for bi in meta.bi_list:
        bt, et = safe_time(bi.begin_x), safe_time(bi.end_x)
        if bt is not None and et is not None:
            bi_items.append({
                "idx": bi.idx,
                "beginTime": bt,
                "endTime": et,
                "beginVal": round(float(bi.begin_y), 4),
                "endVal": round(float(bi.end_y), 4),
                "dir": "up" if bi.dir == BI_DIR.UP else "down",
                "isSure": bool(bi.is_sure),
            })

    seg_items = []
    for seg in meta.seg_list:
        bt, et = safe_time(seg.begin_x), safe_time(seg.end_x)
        if bt is not None and et is not None:
            seg_items.append({
                "idx": seg.idx,
                "beginTime": bt,
                "endTime": et,
                "beginVal": round(float(seg.begin_y), 4),
                "endVal": round(float(seg.end_y), 4),
                "dir": "up" if seg.dir == BI_DIR.UP else "down",
                "isSure": bool(seg.is_sure),
            })

    zs_items = []
    for zs in meta.zs_lst:
        bt, et = safe_time(zs.begin), safe_time(zs.end)
        if bt is not None and et is not None:
            zs_items.append({
                "beginTime": bt,
                "endTime": et,
                "low": round(float(zs.low), 4),
                "high": round(float(zs.high), 4),
                "isSure": bool(zs.is_sure),
                "isOneBi": bool(zs.is_onebi_zs),
            })

    bsp_items = []
    for bsp in sorted(meta.bs_point_lst, key=lambda item: item.x):
        t = safe_time(bsp.x)
        ts = safe_time_str(bsp.x)
        if t is not None and ts:
            bsp_items.append({
                "time": t,
                "timeStr": ts,
                "price": round(float(bsp.y), 4),
                "isBuy": bool(bsp.is_buy),
                "type": bsp.type,
                "desc": bsp.desc(),
                "isSeg": False,
            })

    seg_bsp_items = []
    for bsp in sorted(meta.seg_bsp_lst, key=lambda item: item.x):
        t = safe_time(bsp.x)
        ts = safe_time_str(bsp.x)
        if t is not None and ts:
            seg_bsp_items.append({
                "time": t,
                "timeStr": ts,
                "price": round(float(bsp.y), 4),
                "isBuy": bool(bsp.is_buy),
                "type": bsp.type,
                "desc": bsp.desc(),
                "isSeg": True,
            })

    latest_bsp = bsp_items[-1] if bsp_items else None
    latest_bar = bars[-1] if bars else None

    return {
        "meta": {
            "code": code,
            "name": name or code,
            "period": period,
            "periodLabel": PERIOD_SPECS.get(period, PERIOD_SPECS["day"])[4],
            "isIntraday": intraday,
            "src": src_name,
            "srcLabel": src_label or ("Tushare 直连" if src_name == "tushare" else "AkShare"),
            "adjust": adjust,
            "barCount": len(bars),
            "biCount": len(bi_items),
            "segCount": len(seg_items),
            "zsCount": len(zs_items),
            "bspCount": len(bsp_items),
            "latest": latest_bar,
            "latestBsp": latest_bsp,
        },
        "bars": bars,
        "klc": klc_items,
        "bi": bi_items,
        "seg": seg_items,
        "zs": zs_items,
        "bsp": bsp_items,
        "segBsp": seg_bsp_items,
    }


class ScanManager:
    """后台全市场 A 股缠论买点扫描管理器。"""

    def __init__(self, directory: StockDirectory):
        self._dir = directory
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._state: Dict[str, Any] = {
            "running": False,
            "current": 0,
            "total": 0,
            "currentStock": "",
            "success": 0,
            "failed": 0,
            "error": None,
            "period": "day",
            "src": "tushare",
            "results": [],
            "logs": [],
        }

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "running": self._state["running"],
                "current": self._state["current"],
                "total": self._state["total"],
                "currentStock": self._state["currentStock"],
                "success": self._state["success"],
                "failed": self._state["failed"],
                "error": self._state["error"],
                "period": self._state["period"],
                "src": self._state["src"],
                "results": list(self._state["results"]),
                "logs": list(self._state["logs"][-120:]),
            }

    def _log(self, msg: str) -> None:
        ts_str = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            self._state["logs"].append(f"[{ts_str}] {msg}")
            if len(self._state["logs"]) > 500:
                self._state["logs"] = self._state["logs"][-400:]

    def stop(self) -> Dict[str, Any]:
        self._stop_event.set()
        self._log("已请求停止扫描，等待当前请求结束…")
        return self.status()

    def start(self, params: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            if self._state["running"]:
                return self.status()
            period = str(params.get("period", "day"))
            if period not in PERIOD_SPECS:
                period = "day"
            src = str(params.get("src", "tushare")).lower()
            self._stop_event.clear()
            self._state = {
                "running": True,
                "current": 0,
                "total": 0,
                "currentStock": "正在获取股票列表…",
                "success": 0,
                "failed": 0,
                "error": None,
                "period": period,
                "src": src,
                "results": [],
                "logs": [],
            }

        self._thread = threading.Thread(target=self._run, args=(params,), daemon=True)
        self._thread.start()
        return self.status()

    def _run(self, params: Dict[str, Any]) -> None:
        period = str(params.get("period", "day"))
        k_type, lookback_days, recent_days, max_stale_days, period_label = PERIOD_SPECS.get(
            period, PERIOD_SPECS["day"]
        )
        src_name = str(params.get("src", "tushare")).lower()
        intraday = period in INTRADAY_PERIODS
        data_src = DATA_SRC.AKSHARE if intraday else _parse_data_src(src_name)
        autype = _parse_autype(str(params.get("adjust", "qfq")))
        config = _build_chan_config(params)

        try:
            list_src_label = f"{src_name.upper()} 股票池 + 新浪分钟线" if intraday else src_name.upper()
            self._log(f"开始通过 {list_src_label} 拉取可交易 A 股列表（{period_label}）…")
            stocks = self._dir.ensure_loaded(src=src_name, force=True)
            if self._stop_event.is_set():
                self._log("扫描已取消。")
                return
            if not stocks:
                raise RuntimeError("未获取到符合条件的股票列表")

            total = len(stocks)
            with self._lock:
                self._state["total"] = total
            self._log(f"共获取 {total} 只可交易股票，开始扫描近 {recent_days} 天买点…")

            begin_time = (datetime.now() - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
            end_time = datetime.now().strftime("%Y-%m-%d")
            cutoff_date = (datetime.now() - timedelta(days=recent_days)).date()

            for idx, item in enumerate(stocks, start=1):
                if self._stop_event.is_set():
                    self._log("扫描已停止。")
                    break
                code = item["code"]
                name = item["name"]
                with self._lock:
                    self._state["current"] = idx
                    self._state["currentStock"] = f"{code} {name}"
                try:
                    chan = CChan(
                        code=code,
                        begin_time=begin_time,
                        end_time=end_time,
                        data_src=data_src,
                        lv_list=[k_type],
                        config=config,
                        autype=autype,
                    )
                    if len(chan[0]) == 0:
                        with self._lock:
                            self._state["failed"] += 1
                        continue
                    last_klu = chan[0][-1][-1]
                    last_date = datetime(last_klu.time.year, last_klu.time.month, last_klu.time.day)
                    if (datetime.now() - last_date).days > max_stale_days:
                        with self._lock:
                            self._state["failed"] += 1
                        continue

                    bsp_list = chan.get_latest_bsp(number=0)
                    buy_points = [
                        bsp
                        for bsp in bsp_list
                        if bsp.is_buy
                        and datetime(bsp.klu.time.year, bsp.klu.time.month, bsp.klu.time.day).date() >= cutoff_date
                    ]
                    if buy_points:
                        latest_buy = buy_points[0]
                        row = {
                            "code": code,
                            "name": name,
                            "price": item["price"],
                            "change": item["change"],
                            "bspType": latest_buy.type2str(),
                            "bspTime": _fmt_time(latest_buy.klu.time, intraday=intraday),
                            "period": period,
                            "src": src_name,
                        }
                        with self._lock:
                            self._state["results"].append(row)
                        self._log(f"命中买点：{code} {name}  b{row['bspType']} ({row['bspTime']})")
                    with self._lock:
                        self._state["success"] += 1
                except Exception as e:
                    with self._lock:
                        self._state["failed"] += 1
                    self._log(f"跳过 {code} {name}: {str(e)[:60]}")
        except Exception as e:
            with self._lock:
                self._state["error"] = str(e)
            self._log(f"扫描出错：{e}")
        finally:
            with self._lock:
                self._state["running"] = False
                found = len(self._state["results"])
                succ = self._state["success"]
                fail = self._state["failed"]
            self._log(f"扫描结束：成功 {succ} 只，跳过/失败 {fail} 只，命中买点 {found} 只。")


class ChanStudioApp:
    def __init__(self):
        self.directory = StockDirectory()
        self.scanner = ScanManager(self.directory)

    def analyze(self, query: Dict[str, str]) -> Dict[str, Any]:
        code = (query.get("code") or "000001").strip()
        period = (query.get("period") or "day").strip().lower()
        if period not in PERIOD_SPECS:
            period = "day"
        src_name = (query.get("src") or ("tushare" if os.environ.get("TUSHARE_TOKEN", "").strip() else "akshare")).strip().lower()
        adjust = (query.get("adjust") or "qfq").strip().lower()

        k_type, lookback_days, _, _, _ = PERIOD_SPECS[period]
        intraday = period in INTRADAY_PERIODS
        days = int(query.get("days", lookback_days)) if str(query.get("days", "")).isdigit() else lookback_days
        begin_time = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        end_time = datetime.now().strftime("%Y-%m-%d")

        autype = _parse_autype(adjust)
        config = _build_chan_config(query)

        if intraday:
            # 分钟线优先走 AkShare 新浪实时分钟线；异常时自动回退 BaoStock
            try:
                chan = CChan(
                    code=code,
                    begin_time=begin_time,
                    end_time=end_time,
                    data_src=DATA_SRC.AKSHARE,
                    lv_list=[k_type],
                    config=config,
                    autype=autype,
                )
                actual_src = "akshare"
                src_label = "新浪分钟 · 实时"
            except Exception:
                chan = CChan(
                    code=_to_baostock_code(code),
                    begin_time=begin_time,
                    end_time=end_time,
                    data_src=DATA_SRC.BAO_STOCK,
                    lv_list=[k_type],
                    config=config,
                    autype=autype,
                )
                actual_src = "baostock"
                src_label = "BaoStock 分钟"
        else:
            data_src = _parse_data_src(src_name)
            chan = CChan(
                code=code,
                begin_time=begin_time,
                end_time=end_time,
                data_src=data_src,
                lv_list=[k_type],
                config=config,
                autype=autype,
            )
            actual_src = "tushare" if data_src == DATA_SRC.TUSHARE else src_name
            src_label = "Tushare 直连" if data_src == DATA_SRC.TUSHARE else "AkShare"

        info = self.directory.lookup(code)
        name = info["name"] if info else code
        return serialize_chan(chan, code, name, period, actual_src, adjust, src_label=src_label)


def make_handler(studio: ChanStudioApp):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def _send_json(self, payload: Any, status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_file(self, path: Path) -> None:
            if not path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(path))
            data = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return {}

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query).items()}

            if path == "/" or path == "/index.html":
                self._send_file(WEB_DIR / "index.html")
                return

            if path.startswith("/static/"):
                rel = path[len("/static/"):]
                target = (WEB_DIR / "static" / rel).resolve()
                if not str(target).startswith(str((WEB_DIR / "static").resolve())):
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                self._send_file(target)
                return

            try:
                if path == "/api/health":
                    self._send_json({
                        "ok": True,
                        "hasTushareToken": bool(os.environ.get("TUSHARE_TOKEN", "").strip()),
                    })
                elif path == "/api/theme":
                    self._send_json(load_omarchy_theme())
                elif path == "/api/stocks":
                    q = qs.get("q", "")
                    src = qs.get("src", "tushare")
                    self._send_json({"items": studio.directory.search(q, src=src)})
                elif path == "/api/chan":
                    data = studio.analyze(qs)
                    self._send_json(data)
                elif path == "/api/scan/status":
                    self._send_json(studio.scanner.status())
                else:
                    self._send_json({"error": f"unknown endpoint: {path}"}, status=404)
            except Exception as e:
                self._send_json({"error": str(e)}, status=500)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            body = self._read_json_body()
            try:
                if path == "/api/scan/start":
                    self._send_json(studio.scanner.start(body))
                elif path == "/api/scan/stop":
                    self._send_json(studio.scanner.stop())
                else:
                    self._send_json({"error": f"unknown endpoint: {path}"}, status=404)
            except Exception as e:
                self._send_json({"error": str(e)}, status=500)

    return Handler


def find_chromium_browser() -> Optional[str]:
    for name in (
        "google-chrome-stable",
        "chromium",
        "brave",
        "google-chrome",
        "microsoft-edge-stable",
        "vivaldi-stable",
    ):
        found = shutil.which(name)
        if found:
            return found
    return None


def launch_app_window(url: str) -> Optional[subprocess.Popen]:
    browser = find_chromium_browser()
    if not browser:
        return None
    CHROME_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    args = [
        browser,
        f"--app={url}",
        f"--class={APP_NAME}",
        f"--user-data-dir={CHROME_PROFILE_DIR}",
        "--window-size=1520,940",
        "--no-first-run",
        "--no-default-browser-check",
        "--no-proxy-server",
    ]
    env = {
        k: v
        for k, v in os.environ.items()
        if k.lower() not in ("http_proxy", "https_proxy", "all_proxy", "fontconfig_file")
    }
    fc_path = Path.home() / ".config" / "fontconfig" / "omatick-fonts.conf"
    if fc_path.is_file():
        env["FONTCONFIG_FILE"] = str(fc_path)
    return subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def start_server(preferred_port: int, studio: ChanStudioApp) -> Tuple[ThreadingHTTPServer, str]:
    handler_cls = make_handler(studio)

    class ReusableThreadingHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    if preferred_port > 0:
        try:
            srv = ReusableThreadingHTTPServer(("127.0.0.1", preferred_port), handler_cls)
            host, port = srv.server_address
            return srv, f"http://{host}:{port}"
        except OSError:
            pass

    srv = ReusableThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    host, port = srv.server_address
    return srv, f"http://{host}:{port}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Chan.py Studio - Omatick 风格缠论看盘端")
    parser.add_argument("--port", type=int, default=17719, help="本地 HTTP 端口（冲突时自动选空闲端口）")
    parser.add_argument("--serve", action="store_true", help="仅启动本地 HTTP 服务，不拉起桌面窗口")
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    studio = ChanStudioApp()
    server, url = start_server(args.port, studio)
    print(f"Chan.py Studio listening on {url}", flush=True)

    # 后台预热股票列表，让第一次搜索秒开
    if os.environ.get("TUSHARE_TOKEN", "").strip():
        threading.Thread(target=lambda: studio.directory.ensure_loaded("tushare"), daemon=True).start()

    serve_thread = threading.Thread(target=server.serve_forever, daemon=True)
    serve_thread.start()

    stop_flag = threading.Event()

    def _handle_sig(_signum, _frame):
        stop_flag.set()

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    proc: Optional[subprocess.Popen] = None
    if not args.serve:
        proc = launch_app_window(url)
        if proc is None:
            print(f"未找到 Chromium 浏览器，请在浏览器打开：{url}", flush=True)

    try:
        while not stop_flag.is_set():
            if proc is not None and proc.poll() is not None:
                break
            time.sleep(0.25)
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
