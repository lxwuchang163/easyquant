"""数据抓取层

支持多数据源（tushare / akshare），通过 DataProvider 抽象层统一访问。
"""
from .base import DataProvider
from .tushare_provider import TushareProvider
from .akshare_provider import AkshareProvider
from .data_fetcher import get_provider

__all__ = [
    "DataProvider",
    "TushareProvider",
    "AkshareProvider",
    "get_provider",
]
