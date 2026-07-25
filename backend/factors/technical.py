"""技术类因子计算

包含：
- BIAS20 乖离率
- 60日动量（mom60）
- 20日波动率（volatility20）
- 成交额趋势（amount_trend）
"""
from typing import Optional
import numpy as np
import pandas as pd


def calc_bias(close: pd.Series, period: int = 20) -> pd.Series:
    """BIAS 乖离率：(收盘价 - MA) / MA * 100

    BIAS > 0 表示价格在均线之上，趋势偏强。
    """
    ma = close.rolling(window=period, min_periods=period).mean()
    return (close - ma) / ma * 100


def calc_momentum(close: pd.Series, period: int = 60) -> pd.Series:
    """动量：period 日涨跌幅（%）"""
    return (close / close.shift(period) - 1) * 100


def calc_volatility(pct_chg: pd.Series, period: int = 20) -> pd.Series:
    """波动率：period 日收益率的标准差（年化前，直接百分比）"""
    return pct_chg.rolling(window=period, min_periods=period).std()


def calc_amount_trend(amount: pd.Series, short: int = 5, long: int = 20) -> pd.Series:
    """成交额趋势：短期成交额均量 / 长期成交额均量

    > 1 表示近期放量，< 1 表示缩量。
    """
    ma_short = amount.rolling(window=short, min_periods=short).mean()
    ma_long = amount.rolling(window=long, min_periods=long).mean()
    return ma_short / ma_long


def compute_technical_factors(
    df: pd.DataFrame,
    bias_period: int = 20,
    momentum_period: int = 60,
    volatility_period: int = 20,
    amount_short: int = 5,
    amount_long: int = 20,
) -> Optional[dict]:
    """计算技术类因子

    Args:
        df: 含 close/pct_chg/amount 列的 DataFrame，按日期升序

    Returns:
        { bias20, momentum60, volatility20, amount_trend }
        数据不足返回 None
    """
    n = len(df)
    min_period = max(momentum_period, volatility_period, amount_long, bias_period)
    if n < min_period:
        return None

    close = df["close"]
    pct_chg = df["pct_chg"]
    amount = df["amount"]

    bias = calc_bias(close, bias_period)
    mom = calc_momentum(close, momentum_period)
    vol = calc_volatility(pct_chg, volatility_period)
    amt_trend = calc_amount_trend(amount, amount_short, amount_long)

    last_idx = n - 1
    bias_val = float(bias.iloc[last_idx]) if not np.isnan(bias.iloc[last_idx]) else 0
    mom_val = float(mom.iloc[last_idx]) if not np.isnan(mom.iloc[last_idx]) else 0
    vol_val = float(vol.iloc[last_idx]) if not np.isnan(vol.iloc[last_idx]) else 0
    amt_val = float(amt_trend.iloc[last_idx]) if not np.isnan(amt_trend.iloc[last_idx]) else 1.0

    return {
        "bias20": round(bias_val, 4),
        "momentum60": round(mom_val, 4),
        "volatility20": round(vol_val, 4),
        "amount_trend": round(amt_val, 4),
    }
