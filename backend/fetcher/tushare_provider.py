"""Tushare 数据提供者

基于 tushare pro 接口实现 DataProvider。
"""
from datetime import date, datetime, timedelta
from typing import Optional
import logging
import time

import pandas as pd

from .base import DataProvider
from .tushare_client import get_client

logger = logging.getLogger(__name__)

_API_INTERVAL = 0.3


def _to_date(d) -> date:
    if isinstance(d, date) and not isinstance(d, datetime):
        return d
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, str):
        if len(d) == 8:
            return datetime.strptime(d, "%Y%m%d").date()
        if len(d) == 10:
            return datetime.strptime(d, "%Y-%m-%d").date()
        if "T" in d or " " in d:
            d = d.split("T")[0].split(" ")[0]
            return datetime.strptime(d, "%Y-%m-%d").date()
    raise ValueError(f"无法识别的日期格式: {d}")


def _fmt_date(d: date) -> str:
    return d.strftime("%Y%m%d")


class TushareProvider(DataProvider):
    """Tushare Pro 数据提供者"""

    def __init__(self, token: str = None, adj: str = "qfq"):
        self.adj = adj
        self._client = None
        self._token = token

    @property
    def client(self):
        if self._client is None:
            self._client = get_client()
        return self._client

    # ===== 股票基本信息 =====
    def get_stock_basic(self) -> list[dict]:
        df: pd.DataFrame = self.client.stock_basic(
            exchange="", list_status="L",
            fields="ts_code,symbol,name,area,industry,list_date",
        )
        records = []
        for _, row in df.iterrows():
            name = str(row.get("name", ""))
            records.append({
                "ts_code": row["ts_code"],
                "name": name,
                "industry": row.get("industry") or "",
                "list_date": _to_date(row["list_date"]) if pd.notna(row.get("list_date")) else None,
                "is_st": 1 if "ST" in name.upper() else 0,
            })
        return records

    # ===== 日线行情 =====
    def get_daily_quotes(self, trade_date: date, adj: str = "qfq") -> list[dict]:
        date_str = _fmt_date(trade_date)
        df: pd.DataFrame = self.client.daily(trade_date=date_str)
        if df is None or df.empty:
            return []

        if adj:
            time.sleep(_API_INTERVAL)
            try:
                adj_df: pd.DataFrame = self.client.adj_factor(trade_date=date_str)
                if adj_df is not None and not adj_df.empty:
                    df = df.merge(adj_df[["ts_code", "adj_factor"]], on="ts_code", how="left")
                    factor = df["adj_factor"].fillna(1.0)
                    for col in ["open", "high", "low", "close", "pre_close"]:
                        df[col] = df[col] * factor
            except Exception as e:
                logger.warning("获取复权因子失败，使用未复权数据: %s", e)

        return self._df_to_quotes(df)

    def get_stock_history(
        self,
        ts_code: str,
        start_date: date,
        end_date: date,
        adj: str = "qfq",
    ) -> list[dict]:
        df: pd.DataFrame = self.client.daily(
            ts_code=ts_code,
            start_date=_fmt_date(start_date),
            end_date=_fmt_date(end_date),
        )
        if df is None or df.empty:
            return []

        if adj:
            time.sleep(_API_INTERVAL)
            try:
                adj_df: pd.DataFrame = self.client.adj_factor(
                    ts_code=ts_code,
                    start_date=_fmt_date(start_date),
                    end_date=_fmt_date(end_date),
                )
                if adj_df is not None and not adj_df.empty:
                    df = df.merge(adj_df[["trade_date", "adj_factor"]], on="trade_date", how="left")
                    factor = df["adj_factor"].fillna(1.0)
                    for col in ["open", "high", "low", "close", "pre_close"]:
                        df[col] = df[col] * factor
            except Exception as e:
                logger.warning("获取 %s 复权因子失败: %s", ts_code, e)

        return self._df_to_quotes(df)

    def _df_to_quotes(self, df: pd.DataFrame) -> list[dict]:
        records = []
        for _, row in df.iterrows():
            records.append({
                "ts_code": row["ts_code"],
                "trade_date": _to_date(row["trade_date"]),
                "open": float(row.get("open", 0) or 0),
                "high": float(row.get("high", 0) or 0),
                "low": float(row.get("low", 0) or 0),
                "close": float(row.get("close", 0) or 0),
                "vol": float(row.get("vol", 0) or 0),
                "amount": float(row.get("amount", 0) or 0),
                "pct_chg": float(row.get("pct_chg", 0) or 0),
                "pre_close": float(row.get("pre_close", 0) or 0),
            })
        return records

    # ===== 每日指标 =====
    def get_daily_basic(self, trade_date: date) -> dict[str, dict]:
        date_str = _fmt_date(trade_date)
        result = {}
        try:
            df: pd.DataFrame = self.client.daily_basic(
                trade_date=date_str,
                fields="ts_code,pe,pb,total_mv,turnover_rate,volume_ratio",
            )
            if df is not None and not df.empty:
                for _, row in df.iterrows():
                    ts_code = row["ts_code"]
                    result[ts_code] = {
                        "pe": float(row.get("pe", 0) or 0),
                        "pb": float(row.get("pb", 0) or 0),
                        "total_mv": float(row.get("total_mv", 0) or 0),
                        "turnover_rate": float(row.get("turnover_rate", 0) or 0),
                        "volume_ratio": float(row.get("volume_ratio", 0) or 0),
                    }
        except Exception as e:
            logger.warning("获取每日指标失败: %s", e)
        return result

    # ===== 财务数据 =====
    def get_financial_data(self, ts_code: str, period: Optional[str] = None) -> dict:
        result = {
            "roe": None,
            "gross_profit_margin": None,
            "debt_ratio": None,
            "ocf_to_np": None,
            "net_profit_growth": None,
        }

        time.sleep(_API_INTERVAL)
        try:
            df: pd.DataFrame = self.client.fina_indicator(ts_code=ts_code, period=period)
            if df is not None and not df.empty:
                latest = df.iloc[0]
                result["roe"] = float(latest.get("roe", 0) or 0)
                result["gross_profit_margin"] = float(latest.get("grossprofit_margin", 0) or 0)
                ocf = float(latest.get("ocfps", 0) or 0)
                eps = float(latest.get("eps", 0) or 0)
                if eps != 0:
                    result["ocf_to_np"] = ocf / eps
                elif pd.notna(latest.get("ocf_to_np")):
                    result["ocf_to_np"] = float(latest["ocf_to_np"])
                if pd.notna(latest.get("nprofit_rate")):
                    result["net_profit_growth"] = float(latest["nprofit_rate"])
                elif pd.notna(latest.get("profit_yoy")):
                    result["net_profit_growth"] = float(latest["profit_yoy"])
        except Exception as e:
            logger.warning("获取 %s 财务指标失败: %s", ts_code, e)

        time.sleep(_API_INTERVAL)
        try:
            df: pd.DataFrame = self.client.balancesheet(ts_code=ts_code, period=period)
            if df is not None and not df.empty:
                latest = df.iloc[0]
                total_assets = float(latest.get("total_assets", 0) or 0)
                total_liab = float(latest.get("total_liab", 0) or 0)
                if total_assets > 0:
                    result["debt_ratio"] = (total_liab / total_assets) * 100
        except Exception as e:
            logger.warning("获取 %s 资产负债表失败: %s", ts_code, e)

        return result

    # ===== 最新交易日 =====
    def get_latest_trade_date(self) -> Optional[date]:
        today = date.today()
        start = today - timedelta(days=30)
        df: pd.DataFrame = self.client.trade_cal(
            exchange="SSE",
            start_date=_fmt_date(start),
            end_date=_fmt_date(today),
        )
        if df is None or df.empty:
            return None
        df = df[df["is_open"] == 1]
        df = df.sort_values("cal_date", ascending=False)
        if df.empty:
            return None
        return _to_date(df.iloc[0]["cal_date"])
