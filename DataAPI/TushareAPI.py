import os
import threading
import time
from datetime import datetime, timedelta
from typing import Iterable, Optional, Tuple

import pandas as pd
import tushare as ts

from Common.CEnum import AUTYPE, DATA_FIELD, KL_TYPE
from Common.CTime import CTime
from Common.func_util import str2float
from KLine.KLine_Unit import CKLine_Unit

from .CommonStockAPI import CCommonStockApi

_TUSHARE_DIRECT_HOSTS = ("api.tushare.pro", ".tushare.pro", ".waditu.com")
_PRO_LOCK = threading.Lock()
_RATE_LOCK = threading.Lock()
_LAST_CALL_TS = 0.0
_PRO_CLIENT = None


def ensure_direct_connection() -> None:
    """确保当前进程访问 Tushare 接口时绕过系统代理，走直连。"""
    for env_key in ("NO_PROXY", "no_proxy"):
        existing = os.environ.get(env_key, "")
        items = [x.strip() for x in existing.split(",") if x.strip()]
        changed = False
        for host in _TUSHARE_DIRECT_HOSTS:
            if host not in items:
                items.append(host)
                changed = True
        if changed:
            os.environ[env_key] = ",".join(items)


def get_tushare_token() -> str:
    """仅从环境变量读取 Tushare Token，避免密钥落盘到项目目录。"""
    token = os.environ.get("TUSHARE_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "未检测到环境变量 TUSHARE_TOKEN。请先在系统/Shell 环境中配置后再使用 Tushare 数据源。"
        )
    return token


def get_pro_api():
    """获取复用的 Tushare Pro 客户端（自动直连）。"""
    global _PRO_CLIENT
    ensure_direct_connection()
    with _PRO_LOCK:
        if _PRO_CLIENT is None:
            token = get_tushare_token()
            _PRO_CLIENT = ts.pro_api(token)
        return _PRO_CLIENT


def _rate_limit_wait() -> None:
    """轻量线程安全节流，默认间隔 0.15s，可通过 TUSHARE_MIN_INTERVAL 覆盖。"""
    global _LAST_CALL_TS
    min_interval = float(os.environ.get("TUSHARE_MIN_INTERVAL", "0.15"))
    if min_interval <= 0:
        return
    with _RATE_LOCK:
        now = time.monotonic()
        wait = min_interval - (now - _LAST_CALL_TS)
        if wait > 0:
            time.sleep(wait)
        _LAST_CALL_TS = time.monotonic()


def _call_with_retry(fn, max_retries: int = 3):
    """带限流退避的 Tushare 调用包装。"""
    last_err = None
    for attempt in range(max_retries):
        _rate_limit_wait()
        try:
            return fn()
        except Exception as e:
            last_err = e
            msg = str(e)
            # 触发每分钟频次限制时适当退避重试
            if "每分钟" in msg or "频次" in msg or "timeout" in msg.lower() or "timed out" in msg.lower():
                time.sleep(3.0 * (attempt + 1))
                continue
            raise
    raise last_err


def normalize_ts_code(code: str) -> Tuple[str, str]:
    """
    将常见 A 股/指数代码统一为 Tushare 的 (ts_code, asset)。
    支持格式:
      - '000001' / '600519' / '300750' / '830799'
      - 'sz.000001' / 'sh.600519' / 'bj.830799'
      - 'sh000001' / 'sz399001'
      - '000001.SZ' / '000001.SH' / '399001.SZ'
    返回:
      (ts_code, asset) 其中 asset 为 'E'（股票）或 'I'（指数）
    """
    raw = code.strip()
    upper = raw.upper()

    # 1) 已带后缀：000001.SZ / 000001.SH / 830799.BJ
    if "." in upper and upper.split(".")[-1] in ("SH", "SZ", "BJ"):
        num, ex = upper.split(".", 1)
        ts_code = f"{num}.{ex}"
    # 2) BaoStock 格式：sz.000001 / sh.600519
    elif "." in upper and upper.split(".")[0] in ("SH", "SZ", "BJ"):
        ex, num = upper.split(".", 1)
        ts_code = f"{num}.{ex}"
    # 3) AkShare 指数/前缀格式：sh000001 / sz399001
    elif len(upper) >= 8 and upper[:2] in ("SH", "SZ", "BJ") and upper[2:].isdigit():
        ex, num = upper[:2], upper[2:]
        ts_code = f"{num}.{ex}"
    # 4) 纯 6 位数字代码
    elif upper.isdigit() and len(upper) == 6:
        num = upper
        if num.startswith(("6", "9")):
            ex = "SH"
        elif num.startswith(("0", "2", "3")):
            ex = "SZ"
        elif num.startswith(("4", "8")):
            ex = "BJ"
        else:
            ex = "SZ"
        ts_code = f"{num}.{ex}"
    else:
        return upper, "E"

    num, ex = ts_code.split(".", 1)
    is_index = (
        (ex == "SH" and num.startswith("000"))
        or (ex == "SZ" and num.startswith("399"))
        or (ex == "BJ" and num.startswith("899"))
    )
    return ts_code, ("I" if is_index else "E")


def _format_date(date_str: Optional[str], default: str) -> str:
    if not date_str:
        return default
    return str(date_str).replace("-", "").replace("/", "")[:8]


def _create_item_dict(row) -> dict:
    trade_date = str(row["trade_date"]).replace("-", "")
    year = int(trade_date[:4])
    month = int(trade_date[4:6])
    day = int(trade_date[6:8])

    item = {
        DATA_FIELD.FIELD_TIME: CTime(year, month, day, 0, 0),
        DATA_FIELD.FIELD_OPEN: str2float(row["open"]),
        DATA_FIELD.FIELD_HIGH: str2float(row["high"]),
        DATA_FIELD.FIELD_LOW: str2float(row["low"]),
        DATA_FIELD.FIELD_CLOSE: str2float(row["close"]),
    }
    if "vol" in row and pd.notna(row["vol"]):
        item[DATA_FIELD.FIELD_VOLUME] = str2float(row["vol"])
    if "amount" in row and pd.notna(row["amount"]):
        item[DATA_FIELD.FIELD_TURNOVER] = str2float(row["amount"])
    return item


def get_tradable_stocks_tushare() -> pd.DataFrame:
    """
    通过 Tushare Pro 获取所有可交易 A 股列表（两次请求即可完成全市场拉取）。

    过滤规则与原扫描器保持一致：
      - 剔除 ST 股票
      - 剔除科创板（688）、北交所（8/43/920）、B 股（200/900）
      - 剔除最近交易日无成交（停牌）或价格异常的股票

    Returns:
        pd.DataFrame: 包含 ['代码', '名称', '最新价', '涨跌幅'] 列
    """
    pro = get_pro_api()

    basic_df = _call_with_retry(
        lambda: pro.stock_basic(
            exchange="",
            list_status="L",
            fields="ts_code,symbol,name,market,list_date",
        )
    )
    if basic_df is None or basic_df.empty:
        return pd.DataFrame()

    # 查找最近有日线数据的交易日（盘中或收盘前自动回退到上一交易日）
    today = datetime.now()
    start_cal = (today - timedelta(days=20)).strftime("%Y%m%d")
    end_cal = today.strftime("%Y%m%d")
    cal_df = _call_with_retry(
        lambda: pro.trade_cal(
            exchange="SSE",
            start_date=start_cal,
            end_date=end_cal,
            is_open="1",
        )
    )
    if cal_df is None or cal_df.empty:
        return pd.DataFrame()

    open_dates = cal_df["cal_date"].sort_values(ascending=False).tolist()
    daily_df = None
    for trade_date in open_dates[:5]:
        df = _call_with_retry(
            lambda d=trade_date: pro.daily(
                trade_date=d,
                fields="ts_code,close,pct_chg,vol",
            )
        )
        if df is not None and not df.empty:
            daily_df = df
            break

    if daily_df is None or daily_df.empty:
        return pd.DataFrame()

    merged = pd.merge(basic_df, daily_df, on="ts_code", how="inner")

    # 过滤规则与 GUI 原逻辑一致
    merged = merged[~merged["name"].str.contains("ST", case=False, na=False)]
    merged = merged[~merged["symbol"].str.startswith("688")]
    merged = merged[~merged["symbol"].str.startswith("8")]
    merged = merged[~merged["symbol"].str.startswith("43")]
    merged = merged[~merged["symbol"].str.startswith("200")]
    merged = merged[~merged["symbol"].str.startswith("900")]
    merged = merged[~merged["symbol"].str.startswith("920")]
    merged = merged[merged["vol"] > 0]
    merged = merged[merged["close"] > 0]

    result = merged.rename(
        columns={
            "symbol": "代码",
            "name": "名称",
            "close": "最新价",
            "pct_chg": "涨跌幅",
        }
    )[["代码", "名称", "最新价", "涨跌幅"]].sort_values("代码").reset_index(drop=True)
    return result


class CTushare(CCommonStockApi):
    """使用 Tushare Pro 直连获取 A 股/指数日线、周线、月线数据。"""

    def __init__(self, code, k_type=KL_TYPE.K_DAY, begin_date=None, end_date=None, autype=AUTYPE.QFQ):
        super(CTushare, self).__init__(code, k_type, begin_date, end_date, autype)

    def SetBasciInfo(self):
        self.ts_code, self.asset = normalize_ts_code(self.code)
        self.name = self.ts_code
        self.is_stock = self.asset == "E"

    def get_kl_data(self) -> Iterable[CKLine_Unit]:
        pro = get_pro_api()
        freq = self.__convert_type()
        start_date = _format_date(self.begin_date, "19900101")
        end_date = _format_date(self.end_date, datetime.now().strftime("%Y%m%d"))

        adj_map = {
            AUTYPE.QFQ: "qfq",
            AUTYPE.HFQ: "hfq",
            AUTYPE.NONE: None,
        }
        adj = adj_map.get(self.autype, "qfq") if self.asset == "E" else None

        df = _call_with_retry(
            lambda: ts.pro_bar(
                ts_code=self.ts_code,
                api=pro,
                start_date=start_date,
                end_date=end_date,
                asset=self.asset,
                adj=adj,
                freq=freq,
            )
        )
        if df is None or df.empty:
            return

        # Tushare 返回默认按日期倒序，需改为时间正序
        df = df.dropna(subset=["open", "high", "low", "close"]).sort_values("trade_date", ascending=True)
        for _, row in df.iterrows():
            yield CKLine_Unit(_create_item_dict(row))

    @classmethod
    def do_init(cls):
        get_pro_api()

    @classmethod
    def do_close(cls):
        pass

    def __convert_type(self) -> str:
        _dict = {
            KL_TYPE.K_DAY: "D",
            KL_TYPE.K_WEEK: "W",
            KL_TYPE.K_MON: "M",
        }
        if self.k_type not in _dict:
            raise Exception(f"TushareAPI 当前仅支持日/周/月线，不支持 {self.k_type}")
        return _dict[self.k_type]
