"""tushare 客户端封装"""
import tushare as ts
from backend.config import get_tushare_token

_client = None


def get_client() -> ts.pro_api:
    """获取 tushare pro 客户端（单例）"""
    global _client
    if _client is None:
        _client = ts.pro_api(get_tushare_token())
    return _client
