"""Data Provider 抽象基类

定义统一的数据访问接口，所有数据源（tushare / akshare / ...）都实现此接口。
上层业务（data_fetcher、因子计算等）只依赖接口，不依赖具体实现。
"""
from abc import ABC, abstractmethod
from datetime import date
from typing import Optional


class ProviderError(Exception):
    """Provider 调用失败（网络异常 / 限流 / 数据源错误），可重试。

    与"合法无数据"（返回空列表）区分开，便于同步引擎做重试决策。
    """


class DataProvider(ABC):
    """数据提供者抽象接口"""

    @abstractmethod
    def get_stock_basic(self) -> list[dict]:
        """获取全部 A 股基本信息

        Returns:
            [{ ts_code, name, industry, list_date, is_st }]
            - ts_code: 代码（如 000001.SZ）
            - name: 名称
            - industry: 行业
            - list_date: date 或 None
            - is_st: 1=ST, 0=正常
        """

    @abstractmethod
    def get_daily_quotes(self, trade_date: date, adj: str = "qfq") -> list[dict]:
        """获取某日全市场日线行情

        Args:
            trade_date: 交易日
            adj: 复权方式 qfq=前复权 hfq=后复权 ""=不复权

        Returns:
            [{ ts_code, trade_date, open, high, low, close, vol, amount, pct_chg, pre_close }]
        """

    @abstractmethod
    def get_stock_history(
        self,
        ts_code: str,
        start_date: date,
        end_date: date,
        adj: str = "qfq",
    ) -> list[dict]:
        """获取个股历史日线（lenient：失败时返回空列表）

        Returns:
            同 get_daily_quotes；失败返回 []
        """

    def get_stock_history_strict(
        self,
        ts_code: str,
        start_date: date,
        end_date: date,
        adj: str = "qfq",
    ) -> list[dict]:
        """获取个股历史日线（strict：失败时抛出 ProviderError，可重试）

        默认实现直接委托给 lenient 版本。具体 Provider 可覆写以区分
        "网络/限流错误"（抛 ProviderError）与"合法无数据"（返回 []）。

        Returns:
            同 get_stock_history；失败抛 ProviderError
        """
        return self.get_stock_history(ts_code, start_date, end_date, adj=adj)

    @abstractmethod
    def get_daily_basic(self, trade_date: date) -> dict[str, dict]:
        """获取某日全市场每日指标（PE/PB/市值等）

        Returns:
            { ts_code: { pe, pb, total_mv, turnover_rate, volume_ratio } }
            - total_mv: 总市值（万元）
        """

    @abstractmethod
    def get_financial_data(self, ts_code: str, period: Optional[str] = None) -> dict:
        """获取个股最新财务数据

        Returns:
            { roe, gross_profit_margin, debt_ratio, ocf_to_np, net_profit_growth }
            无数据时字段值为 None
        """

    @abstractmethod
    def get_latest_trade_date(self) -> Optional[date]:
        """获取最近交易日"""
