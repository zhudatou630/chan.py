import os

import akshare as ak
import pandas as pd

from Common.CEnum import AUTYPE, DATA_FIELD, KL_TYPE
from Common.CTime import CTime
from Common.func_util import kltype_lt_day, str2float
from KLine.KLine_Unit import CKLine_Unit

from .CommonStockAPI import CCommonStockApi

_SINA_DIRECT_HOSTS = (".sina.com.cn", ".sinajs.cn")


def _ensure_sina_direct() -> None:
    """确保访问新浪分钟线时绕过系统代理走直连。"""
    for env_key in ("NO_PROXY", "no_proxy"):
        existing = os.environ.get(env_key, "")
        items = [x.strip() for x in existing.split(",") if x.strip()]
        changed = False
        for host in _SINA_DIRECT_HOSTS:
            if host not in items:
                items.append(host)
                changed = True
        if changed:
            os.environ[env_key] = ",".join(items)


def _to_sina_symbol(code: str) -> str:
    """将常见代码格式转为新浪分钟线格式（sh603899 / sz000001 / bj830799）。"""
    raw = code.strip()
    lower = raw.lower()
    if "." in lower:
        left, right = lower.split(".", 1)
        if right in ("sh", "sz", "bj"):
            return f"{right}{left}"
        if left in ("sh", "sz", "bj"):
            return f"{left}{right}"
    if len(lower) >= 8 and lower[:2] in ("sh", "sz", "bj") and lower[2:].isdigit():
        return lower
    if lower.isdigit() and len(lower) == 6:
        if lower.startswith(("6", "9")):
            return f"sh{lower}"
        if lower.startswith(("4", "8")):
            return f"bj{lower}"
        return f"sz{lower}"
    return lower


def create_min_item_dict(row) -> dict:
    """将新浪分钟线 DataFrame 行转换为 CKLine_Unit 字典。"""
    ts = pd.Timestamp(row["day"])
    item = {
        DATA_FIELD.FIELD_TIME: CTime(ts.year, ts.month, ts.day, ts.hour, ts.minute, auto=False),
        DATA_FIELD.FIELD_OPEN: str2float(row["open"]),
        DATA_FIELD.FIELD_HIGH: str2float(row["high"]),
        DATA_FIELD.FIELD_LOW: str2float(row["low"]),
        DATA_FIELD.FIELD_CLOSE: str2float(row["close"]),
        DATA_FIELD.FIELD_VOLUME: str2float(row["volume"]),
    }
    if "amount" in row and pd.notna(row["amount"]):
        item[DATA_FIELD.FIELD_TURNOVER] = str2float(row["amount"])
    return item


def create_item_dict(row, autype):
    """将DataFrame行转换为K线单元所需的字典格式"""
    item = {}
    # 解析日期 - 处理多种格式
    date_val = row['日期']
    if isinstance(date_val, pd.Timestamp):
        year, month, day = date_val.year, date_val.month, date_val.day
    elif isinstance(date_val, str):
        date_str = date_val
        if len(date_str) == 10:  # 格式: 2021-09-13
            year = int(date_str[:4])
            month = int(date_str[5:7])
            day = int(date_str[8:10])
        else:  # 格式: 20210913
            year = int(date_str[:4])
            month = int(date_str[4:6])
            day = int(date_str[6:8])
    else:
        # 尝试转换
        date_str = str(date_val)[:10]
        year = int(date_str[:4])
        month = int(date_str[5:7])
        day = int(date_str[8:10])

    item[DATA_FIELD.FIELD_TIME] = CTime(year, month, day, 0, 0)
    item[DATA_FIELD.FIELD_OPEN] = str2float(row['开盘'])
    item[DATA_FIELD.FIELD_HIGH] = str2float(row['最高'])
    item[DATA_FIELD.FIELD_LOW] = str2float(row['最低'])
    item[DATA_FIELD.FIELD_CLOSE] = str2float(row['收盘'])
    item[DATA_FIELD.FIELD_VOLUME] = str2float(row['成交量'])
    item[DATA_FIELD.FIELD_TURNOVER] = str2float(row.get('成交额', 0))

    # 换手率可能不存在
    if '换手率' in row:
        item[DATA_FIELD.FIELD_TURNRATE] = str2float(row['换手率'])

    return item


class CAkshare(CCommonStockApi):
    """使用 akshare 获取A股数据"""

    def __init__(self, code, k_type=KL_TYPE.K_DAY, begin_date=None, end_date=None, autype=AUTYPE.QFQ):
        super(CAkshare, self).__init__(code, k_type, begin_date, end_date, autype)

    def get_kl_data(self):
        """获取K线数据"""
        # 转换复权类型
        adjust_dict = {
            AUTYPE.QFQ: "qfq",
            AUTYPE.HFQ: "hfq",
            AUTYPE.NONE: ""
        }
        adjust = adjust_dict.get(self.autype, "qfq")

        # 转换周期类型
        period = self.__convert_type()

        # 分钟级别走新浪分钟线（含盘中实时，且支持指数）
        if kltype_lt_day(self.k_type):
            _ensure_sina_direct()
            sina_symbol = _to_sina_symbol(self.code)
            min_adjust = adjust if self.is_stock else ""
            df = ak.stock_zh_a_hist_min_sina(
                symbol=sina_symbol,
                period=period,
                adjust=min_adjust,
            )
            if df is None or df.empty:
                return
            df = df.copy()
            # 盘中新行情尚无当日复权因子时，qfq 会把当天 OHLC 置为 NaN；
            # 前复权当日因子为 1.0，直接用不复权实时 OHLC 补齐尾部缺失即可。
            if min_adjust == "qfq" and df[["open", "high", "low", "close"]].isna().any().any():
                raw_df = ak.stock_zh_a_hist_min_sina(
                    symbol=sina_symbol,
                    period=period,
                    adjust="",
                )
                if raw_df is not None and not raw_df.empty:
                    raw_idx = raw_df.set_index("day")
                    df_idx = df.set_index("day")
                    for col in ("open", "high", "low", "close"):
                        if col in raw_idx.columns:
                            df_idx[col] = df_idx[col].fillna(raw_idx[col])
                    df = df_idx.reset_index()
            df = df.dropna(subset=["open", "high", "low", "close"]).copy()
            df["_ts"] = pd.to_datetime(df["day"])
            if self.begin_date:
                df = df[df["_ts"] >= pd.to_datetime(self.begin_date)]
            if self.end_date:
                end_dt = pd.to_datetime(self.end_date)
                if len(str(self.end_date).strip()) <= 10:
                    end_dt = end_dt + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
                df = df[df["_ts"] <= end_dt]
            df = df.sort_values("_ts", ascending=True).drop_duplicates(subset=["_ts"], keep="last")
            for _, row in df.iterrows():
                yield CKLine_Unit(create_min_item_dict(row))
            return

        # 格式化日期
        start_date = self.begin_date.replace("-", "") if self.begin_date else "19900101"
        end_date = self.end_date.replace("-", "") if self.end_date else "20991231"

        # 获取数据
        if self.is_stock:
            # 个股数据
            df = ak.stock_zh_a_hist(
                symbol=self.code,
                period=period,
                start_date=start_date,
                end_date=end_date,
                adjust=adjust,
                timeout=15,
            )
        else:
            # 指数数据
            df = ak.stock_zh_index_daily(symbol=self.code)
            # 筛选日期范围
            df['日期'] = df['date'].astype(str)
            df = df.rename(columns={
                'date': '日期',
                'open': '开盘',
                'high': '最高',
                'low': '最低',
                'close': '收盘',
                'volume': '成交量'
            })
            if 'amount' in df.columns:
                df['成交额'] = df['amount']
            else:
                df['成交额'] = 0
            df = df[(df['日期'] >= start_date) & (df['日期'] <= end_date)]

        # 遍历每一行生成K线单元
        for _, row in df.iterrows():
            yield CKLine_Unit(create_item_dict(row, self.autype))

    def SetBasciInfo(self):
        """设置基本信息"""
        self.name = self.code
        sina = _to_sina_symbol(self.code)
        if sina.startswith(("sh", "sz", "bj")):
            ex = sina[:2]
            num = sina[2:]
            is_index = (
                (ex == "sh" and num.startswith("000"))
                or (ex == "sz" and num.startswith("399"))
                or (ex == "bj" and num.startswith("899"))
            )
            self.is_stock = not is_index
        else:
            self.is_stock = True

    @classmethod
    def do_init(cls):
        """初始化 (akshare不需要登录)"""
        pass

    @classmethod
    def do_close(cls):
        """关闭 (akshare不需要登出)"""
        pass

    def __convert_type(self):
        """转换K线周期类型"""
        _dict = {
            KL_TYPE.K_5M: '5',
            KL_TYPE.K_15M: '15',
            KL_TYPE.K_30M: '30',
            KL_TYPE.K_60M: '60',
            KL_TYPE.K_DAY: 'daily',
            KL_TYPE.K_WEEK: 'weekly',
            KL_TYPE.K_MON: 'monthly',
        }
        if self.k_type not in _dict:
            raise Exception(f"akshare不支持{self.k_type}级别的K线数据")
        return _dict[self.k_type]
