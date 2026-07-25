"""Akshare 数据提供者

基于 akshare（免费开源财经数据接口）实现 DataProvider。
无需 token，数据来源于东方财富、新浪财经等公开站点。
"""
from datetime import date, datetime, timedelta
from typing import Optional
import logging
import time

import pandas as pd
import numpy as np

from .base import DataProvider

logger = logging.getLogger(__name__)

_API_INTERVAL = 0.5


def _to_date(d) -> date:
    if isinstance(d, date) and not isinstance(d, datetime):
        return d
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, str):
        d = str(d)
        if len(d) == 8:
            return datetime.strptime(d, "%Y%m%d").date()
        if len(d) == 10:
            return datetime.strptime(d, "%Y-%m-%d").date()
        if "T" in d or " " in d:
            d = d.split("T")[0].split(" ")[0]
            return datetime.strptime(d, "%Y-%m-%d").date()
    raise ValueError(f"无法识别的日期格式: {d}")


def _fmt_ak_date(d: date) -> str:
    """akshare 大多用 YYYYMMDD"""
    return d.strftime("%Y%m%d")


def _ak_code_to_ts(code: str) -> str:
    """将 akshare 股票代码转为 tushare 格式

    000001 -> 000001.SZ
    600519 -> 600519.SH
    """
    code = str(code).zfill(6)
    if code.startswith(("6", "9")):
        return f"{code}.SH"
    elif code.startswith(("0", "3", "2")):
        return f"{code}.SZ"
    else:
        return f"{code}.SH"


def _ts_code_to_ak(ts_code: str) -> str:
    """将 tushare 代码转为 akshare 代码（纯数字）"""
    return ts_code.split(".")[0]


def _ts_code_to_em_statement(ts_code: str) -> str:
    """将 tushare 代码转为东方财富三大报表所需的符号格式

    000001.SZ -> SZ000001
    600519.SH -> SH600519
    """
    code = ts_code.split(".")[0]
    market = "SH" if code.startswith(("6", "9")) else "SZ"
    return f"{market}{code}"


def _sina_code_to_ts(sina_code: str) -> str:
    """将新浪实时行情代码转为 tushare 格式

    sh600519 -> 600519.SH
    sz000001 -> 000001.SZ
    bj920000 -> 920000.BJ
    """
    s = str(sina_code).lower().strip()
    if s.startswith("sh"):
        return f"{s[2:]}.SH"
    if s.startswith("sz"):
        return f"{s[2:]}.SZ"
    if s.startswith("bj"):
        return f"{s[2:]}.BJ"
    # fallback：按 6 位数字前缀判断
    return _ak_code_to_ts(s)


def _detect_market(code: str) -> str:
    """判断市场: sh / sz

    code 可以是 6 位数字或 ts_code 格式
    """
    if "." in code:
        code = code.split(".")[0]
    if code.startswith(("6", "9")):
        return "sh"
    return "sz"


class AkshareProvider(DataProvider):
    """Akshare 数据提供者"""

    def __init__(self, adj: str = "qfq"):
        self.adj = adj
        self._ak = None

    @property
    def ak(self):
        if self._ak is None:
            import akshare as ak
            self._ak = ak
        return self._ak

    def _adj_str(self) -> str:
        """akshare 复权字符串: qfq=前复权, hfq=后复权, ''=不复权"""
        if self.adj == "qfq":
            return "qfq"
        elif self.adj == "hfq":
            return "hfq"
        return ""

    # ===== 股票基本信息 =====
    def get_stock_basic(self) -> list[dict]:
        """用东方财富A股实时行情接口获取全部A股基本信息"""
        try:
            # stock_zh_a_spot_em：东方财富A股实时行情
            df = self.ak.stock_zh_a_spot_em()
        except Exception as e:
            logger.error("获取股票列表失败: %s", e)
            return []

        if df is None or df.empty:
            return []

        records = []
        for _, row in df.iterrows():
            code = str(row.get("代码", "")).zfill(6)
            name = str(row.get("名称", ""))
            ts_code = _ak_code_to_ts(code)
            # akshare 实时行情没有行业字段，留空（可从其他接口补）
            industry = str(row.get("所属行业", "")) if "所属行业" in row.index else ""
            records.append({
                "ts_code": ts_code,
                "name": name,
                "industry": industry,
                "list_date": None,  # 实时行情无上市日期
                "is_st": 1 if "ST" in name.upper() else 0,
            })
        return records

    # ===== 日线行情 =====
    def get_daily_quotes(self, trade_date: date, adj: str = "qfq") -> list[dict]:
        """获取某日全市场日线行情

        使用 stock_zh_a_spot（新浪实时行情源），返回最新交易日的全市场快照。
        适用于 trade_date == 最新交易日（含收盘后/周末）。
        若 trade_date 早于最新交易日，返回空并提示用 tushare 或个股同步。

        注意：新浪源不复权，adj 参数在此接口不生效。
        """
        # 1. 校验 trade_date 是否为最新交易日
        latest = self.get_latest_trade_date()
        if latest is not None and trade_date < latest:
            logger.warning(
                "请求日期 %s 早于最新交易日 %s，akshare 实时接口仅支持最新交易日；"
                "历史全市场行情请用 tushare 或个股同步 (sync)",
                trade_date, latest,
            )
            return []

        # 2. 优先用东方财富实时行情（含 PE/PB/市值），失败则回退新浪
        records = self._get_daily_quotes_em(trade_date)
        if records:
            return records

        # 3. 回退：新浪实时行情
        return self._get_daily_quotes_sina(trade_date)

    def _get_daily_quotes_em(self, trade_date: date) -> list[dict]:
        """东方财富实时行情（stock_zh_a_spot_em），含 PE/PB/市值"""
        try:
            df = self.ak.stock_zh_a_spot_em()
        except Exception as e:
            logger.warning("东方财富实时行情获取失败，回退新浪: %s", str(e)[:100])
            return []

        if df is None or df.empty:
            return []

        records = []
        for _, row in df.iterrows():
            code = str(row.get("代码", "")).zfill(6)
            if not code or code == "000000":
                continue
            ts_code = _ak_code_to_ts(code)
            try:
                records.append({
                    "ts_code": ts_code,
                    "trade_date": trade_date,
                    "open": float(row.get("今开", 0) or 0),
                    "high": float(row.get("最高", 0) or 0),
                    "low": float(row.get("最低", 0) or 0),
                    "close": float(row.get("最新价", 0) or 0),
                    "vol": float(row.get("成交量", 0) or 0),
                    "amount": float(row.get("成交额", 0) or 0),
                    "pct_chg": float(row.get("涨跌幅", 0) or 0),
                    "pre_close": float(row.get("昨收", 0) or 0),
                })
            except (ValueError, TypeError) as e:
                logger.debug("跳过 %s: %s", ts_code, e)
        logger.info("东方财富实时行情: %d 条", len(records))
        return records

    def _get_daily_quotes_sina(self, trade_date: date) -> list[dict]:
        """新浪实时行情（stock_zh_a_spot），无 PE/PB 但稳定"""
        try:
            df = self.ak.stock_zh_a_spot()
        except Exception as e:
            logger.warning("新浪实时行情获取失败: %s", str(e)[:100])
            return []

        if df is None or df.empty:
            return []

        records = []
        for _, row in df.iterrows():
            sina_code = str(row.get("代码", ""))
            if not sina_code:
                continue
            ts_code = _sina_code_to_ts(sina_code)
            try:
                records.append({
                    "ts_code": ts_code,
                    "trade_date": trade_date,
                    "open": float(row.get("今开", 0) or 0),
                    "high": float(row.get("最高", 0) or 0),
                    "low": float(row.get("最低", 0) or 0),
                    "close": float(row.get("最新价", 0) or 0),
                    "vol": float(row.get("成交量", 0) or 0),
                    "amount": float(row.get("成交额", 0) or 0),
                    "pct_chg": float(row.get("涨跌幅", 0) or 0),
                    "pre_close": float(row.get("昨收", 0) or 0),
                })
            except (ValueError, TypeError) as e:
                logger.debug("跳过 %s: %s", ts_code, e)
        logger.info("新浪实时行情: %d 条", len(records))
        return records

    def get_stock_history(
        self,
        ts_code: str,
        start_date: date,
        end_date: date,
        adj: str = "qfq",
    ) -> list[dict]:
        """获取个股历史日线（lenient：失败时返回空列表）

        接口: stock_zh_a_hist（东方财富）
        """
        code = _ts_code_to_ak(ts_code)
        adj_str = adj if adj in ("qfq", "hfq", "") else self._adj_str()

        try:
            df = self.ak.stock_zh_a_hist(
                symbol=code,
                period="daily",
                start_date=_fmt_ak_date(start_date),
                end_date=_fmt_ak_date(end_date),
                adjust=adj_str,
            )
        except Exception as e:
            logger.warning("获取 %s 历史行情失败: %s", ts_code, e)
            return []

        records = self._df_to_records(df, ts_code)
        time.sleep(_API_INTERVAL)
        return records

    def get_stock_history_strict(
        self,
        ts_code: str,
        start_date: date,
        end_date: date,
        adj: str = "qfq",
    ) -> list[dict]:
        """获取个股历史日线（strict：失败抛 ProviderError，可重试）

        与 lenient 版本的区别：网络/接口异常会抛出 ProviderError，
        便于同步引擎区分"错误"与"合法无数据"（仍返回 []）。
        """
        from .base import ProviderError

        code = _ts_code_to_ak(ts_code)
        adj_str = adj if adj in ("qfq", "hfq", "") else self._adj_str()

        try:
            df = self.ak.stock_zh_a_hist(
                symbol=code,
                period="daily",
                start_date=_fmt_ak_date(start_date),
                end_date=_fmt_ak_date(end_date),
                adjust=adj_str,
            )
        except Exception as e:
            # 错误路径也休眠，避免重试风暴（lenient 版本仅在成功路径休眠）
            time.sleep(_API_INTERVAL)
            logger.warning("获取 %s 历史行情失败: %s", ts_code, e)
            raise ProviderError(f"akshare get_stock_history failed: {e}") from e

        records = self._df_to_records(df, ts_code)
        time.sleep(_API_INTERVAL)
        return records

    def _df_to_records(self, df, ts_code: str) -> list[dict]:
        """将 stock_zh_a_hist 返回的 DataFrame 转为标准记录列表"""
        if df is None or df.empty:
            return []

        # 字段映射
        col_map = {
            "日期": "trade_date",
            "开盘": "open",
            "收盘": "close",
            "最高": "high",
            "最低": "low",
            "成交量": "vol",
            "成交额": "amount",
            "涨跌幅": "pct_chg",
            "昨收": "pre_close",
        }
        df = df.rename(columns=col_map)

        records = []
        for _, row in df.iterrows():
            records.append({
                "ts_code": ts_code,
                "trade_date": _to_date(str(row["trade_date"])),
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
        """获取每日指标（PE/PB/市值/换手率等）

        优先用东方财富实时行情（stock_zh_a_spot_em，含 PE/PB/总市值/换手率/量比）；
        若 EM 接口不可用，返回空 dict（估值因子将用默认值）。
        """
        try:
            df = self.ak.stock_zh_a_spot_em()
        except Exception as e:
            logger.warning("获取每日指标(东方财富)失败: %s", str(e)[:100])
            return {}

        if df is None or df.empty:
            return {}

        result = {}
        for _, row in df.iterrows():
            code = str(row.get("代码", "")).zfill(6)
            if not code or code == "000000":
                continue
            ts_code = _ak_code_to_ts(code)
            try:
                # 总市值单位：元 → 转为万元（与 tushare 一致）
                total_mv_yuan = float(row.get("总市值", 0) or 0)
                total_mv_wan = total_mv_yuan / 10000
                result[ts_code] = {
                    "pe": float(row.get("市盈率-动态", 0) or 0),
                    "pb": float(row.get("市净率", 0) or 0),
                    "total_mv": total_mv_wan,
                    "turnover_rate": float(row.get("换手率", 0) or 0),
                    "volume_ratio": float(row.get("量比", 0) or 0),
                }
            except (ValueError, TypeError):
                continue
        logger.info("每日指标(东方财富): %d 条", len(result))
        return result

    # ===== 财务数据 =====
    def get_financial_data(self, ts_code: str, period: Optional[str] = None) -> dict:
        """获取财务数据（东方财富源，标准列名直接取值）

        一次调用 stock_financial_analysis_indicator_em 取 ROE/毛利率/资产负债率/净利增长率；
        若需要 ocf_to_np，再分别取现金流量表与利润表合并计算。

        Args:
            ts_code: 如 000001.SZ / 600519.SH
            period: 指定报告期（YYYY-MM-DD），None 取最新一期
        """
        result = {
            "roe": None,
            "gross_profit_margin": None,
            "debt_ratio": None,
            "ocf_to_np": None,
            "net_profit_growth": None,
        }

        # 1. 财务分析指标（东方财富，symbol 直接用 ts_code 格式 000001.SZ）
        indicator = self._fetch_financial_indicator(ts_code, period)
        if indicator:
            result["roe"] = indicator.get("roe")
            result["gross_profit_margin"] = indicator.get("gross_profit_margin")
            result["debt_ratio"] = indicator.get("debt_ratio")
            result["net_profit_growth"] = indicator.get("net_profit_growth")
            report_date = indicator.get("report_date")

            # 2. ocf_to_np：从现金流量表 + 利润表合并计算
            #    若已有 report_date 则只取同期，否则取最新一期
            ocf_np = self._fetch_ocf_to_np(ts_code, report_date or period)
            if ocf_np is not None:
                result["ocf_to_np"] = ocf_np

        return result

    def _fetch_financial_indicator(
        self, ts_code: str, period: Optional[str] = None
    ) -> dict | None:
        """从 stock_financial_analysis_indicator_em 获取核心财务指标

        Returns: { roe, gross_profit_margin, debt_ratio, net_profit_growth, report_date }
        """
        try:
            df = self.ak.stock_financial_analysis_indicator_em(
                symbol=ts_code, indicator="按报告期"
            )
        except Exception as e:
            logger.warning("获取 %s 财务分析指标失败: %s", ts_code, e)
            return None

        if df is None or df.empty:
            return None

        # 按 REPORT_DATE 降序排列（akshare 默认已降序，这里保险处理）
        if "REPORT_DATE" in df.columns:
            df = df.sort_values("REPORT_DATE", ascending=False)
        latest = df.iloc[0]

        result: dict = {"report_date": None}
        if "REPORT_DATE" in df.columns:
            try:
                rd = latest["REPORT_DATE"]
                if pd.notna(rd):
                    result["report_date"] = str(rd)[:10]
            except (ValueError, TypeError):
                pass

        # 标准列名直接取值（百分比单位，NaN 保持 None）
        col_map = {
            "roe": "ROEJQ",                    # 加权净资产收益率 %
            "gross_profit_margin": "XSMLL",    # 销售毛利率 %
            "debt_ratio": "ZCFZL",             # 资产负债率 %
            "net_profit_growth": "PARENTNETPROFITTZ",  # 归母净利同比 %
        }
        for key, col in col_map.items():
            if col in df.columns:
                try:
                    val = latest[col]
                    if pd.notna(val):
                        result[key] = float(val)
                except (ValueError, TypeError):
                    pass

        time.sleep(_API_INTERVAL)
        return result

    def _fetch_ocf_to_np(
        self, ts_code: str, report_date: Optional[str] = None
    ) -> float | None:
        """计算经营现金流/净利润

        从现金流量表取 NETCASH_OPERATE，从利润表取 PARENT_NETPROFIT，
        按 REPORT_DATE 对齐合并后取最新一期或指定期。

        Args:
            report_date: 指定报告期（YYYY-MM-DD 或 YYYYMMDD），None 取最新
        """
        em_symbol = _ts_code_to_em_statement(ts_code)

        # 标准化 report_date 为 YYYY-MM-DD
        if report_date:
            report_date = str(report_date).replace("/", "-")[:10]

        # 1. 现金流量表：NETCASH_OPERATE（经营活动现金流量净额）
        ocf_by_date: dict[str, float] = {}
        try:
            df_cf = self.ak.stock_cash_flow_sheet_by_report_em(symbol=em_symbol)
            if df_cf is not None and not df_cf.empty:
                if "REPORT_DATE" in df_cf.columns and "NETCASH_OPERATE" in df_cf.columns:
                    df_cf = df_cf.sort_values("REPORT_DATE", ascending=False)
                    for _, row in df_cf.iterrows():
                        rd = row.get("REPORT_DATE")
                        ocf = row.get("NETCASH_OPERATE")
                        if pd.notna(rd) and pd.notna(ocf):
                            ocf_by_date[str(rd)[:10]] = float(ocf)
        except Exception as e:
            logger.warning("获取 %s 现金流量表失败: %s", ts_code, e)
        time.sleep(_API_INTERVAL)

        if not ocf_by_date:
            return None

        # 2. 利润表：PARENT_NETPROFIT（归母净利润）
        np_by_date: dict[str, float] = {}
        try:
            df_pl = self.ak.stock_profit_sheet_by_report_em(symbol=em_symbol)
            if df_pl is not None and not df_pl.empty:
                if "REPORT_DATE" in df_pl.columns and "PARENT_NETPROFIT" in df_pl.columns:
                    df_pl = df_pl.sort_values("REPORT_DATE", ascending=False)
                    for _, row in df_pl.iterrows():
                        rd = row.get("REPORT_DATE")
                        np_ = row.get("PARENT_NETPROFIT")
                        if pd.notna(rd) and pd.notna(np_):
                            np_by_date[str(rd)[:10]] = float(np_)
        except Exception as e:
            logger.warning("获取 %s 利润表失败: %s", ts_code, e)
        time.sleep(_API_INTERVAL)

        if not np_by_date:
            return None

        # 3. 按 report_date 对齐，取最新可用期
        if report_date:
            # 优先精确匹配，否则取最新
            ocf = ocf_by_date.get(report_date)
            np_ = np_by_date.get(report_date)
            if ocf is not None and np_ is not None and np_ != 0:
                return ocf / np_
            # 回退：取两个表共有的最新日期
            common_dates = sorted(
                set(ocf_by_date.keys()) & set(np_by_date.keys()), reverse=True
            )
        else:
            common_dates = sorted(
                set(ocf_by_date.keys()) & set(np_by_date.keys()), reverse=True
            )

        for d in common_dates:
            ocf = ocf_by_date[d]
            np_ = np_by_date[d]
            if np_ != 0:
                return ocf / np_
        return None

    # ===== 最新交易日 =====
    def get_latest_trade_date(self) -> Optional[date]:
        """获取最近交易日

        使用 tool_trade_date_hist_sina（新浪交易日历）
        """
        try:
            df = self.ak.tool_trade_date_hist_sina()
        except Exception as e:
            logger.warning("获取交易日历失败: %s", e)
            return None

        if df is None or df.empty:
            return None

        today = date.today()
        # 找 <= today 的最近交易日（trade_date 列可能是 date/datetime/str，统一转换）
        dates = []
        for v in df["trade_date"]:
            try:
                d = _to_date(v)
                if d <= today:
                    dates.append(d)
            except (ValueError, TypeError):
                continue
        if not dates:
            return None
        return max(dates)
