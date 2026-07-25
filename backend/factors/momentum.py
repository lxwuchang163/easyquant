"""动量因子计算

基于 RSI、ROC、相对强度排名判断股票动量。
"""
from typing import Optional
import numpy as np
import pandas as pd


def calc_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """计算 RSI（相对强弱指标）

    RSI > 50 表示偏强，70 以上超买，30 以下超卖。
    """
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    return rsi.fillna(50)


def calc_roc(close: pd.Series, period: int = 20) -> pd.Series:
    """计算 ROC（价格变动率，%）"""
    return (close - close.shift(period)) / close.shift(period) * 100


def compute_momentum_factor(
    df: pd.DataFrame,
    rsi_period: int = 14,
    roc_period: int = 20,
) -> Optional[dict]:
    """计算单只股票的动量因子

    Args:
        df: 含 close 列的 DataFrame，按日期升序
        rsi_period: RSI 周期
        roc_period: ROC 周期

    Returns:
        dict 包含：
            - rsi: 当前 RSI
            - rsi_strong: RSI > 50 (0/1)
            - roc: 当前 ROC (%)
            - pct_chg_20: 20日涨幅 (%)
            - score: 动量原始分
        数据不足返回 None
    """
    n = len(df)
    if n < max(rsi_period, roc_period) + 5:
        return None

    close = df["close"]
    rsi = calc_rsi(close, rsi_period)
    roc = calc_roc(close, roc_period)

    last_idx = n - 1
    rsi_val = rsi.iloc[last_idx]
    roc_val = roc.iloc[last_idx]
    if np.isnan(rsi_val):
        rsi_val = 50
    if np.isnan(roc_val):
        roc_val = 0

    rsi_strong = int(rsi_val > 50)
    pct_chg_20 = float(roc_val)

    # 原始综合分：RSI 强度 + ROC 涨幅
    # RSI 50-70 区间为理想动量区间，高于 70 适度惩罚（超买）
    rsi_component = rsi_val
    if rsi_val > 70:
        rsi_component = 70 - (rsi_val - 70) * 0.5
    score = rsi_component * 0.4 + roc_val * 0.6

    return {
        "rsi": round(float(rsi_val), 4),
        "rsi_strong": rsi_strong,
        "roc": round(float(roc_val), 4),
        "pct_chg_20": round(pct_chg_20, 4),
        "score": round(score, 4),
    }
