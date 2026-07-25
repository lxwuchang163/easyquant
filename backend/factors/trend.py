"""趋势因子计算（已弃用）

本模块为旧版三因子架构遗留代码。
新版 10 核心因子架构见：
- technical.py : BIAS20、60日动量、波动率、成交额趋势
- quality.py   : ROE、经营现金流/净利润、净利润增长率
- value.py     : PE、PB、市值
- composite.py : 多因子合成引擎
"""
from typing import Optional
import numpy as np
import pandas as pd


def _ema(series: pd.Series, period: int) -> pd.Series:
    """指数移动平均"""
    return series.ewm(span=period, adjust=False).mean()


def calc_ma(close: pd.Series, period: int) -> pd.Series:
    """简单移动平均"""
    return close.rolling(window=period, min_periods=period).mean()


def calc_macd(
    close: pd.Series,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """计算 MACD

    Returns:
        (dif, dea, macd_hist)
    """
    ema_fast = _ema(close, fast)
    ema_slow = _ema(close, slow)
    dif = ema_fast - ema_slow
    dea = _ema(dif, signal)
    macd_hist = (dif - dea) * 2
    return dif, dea, macd_hist


def calc_adx(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 14,
) -> pd.Series:
    """计算 ADX（平均趋向指标）

    ADX > 25 表示强趋势。
    """
    # True Range
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

    # 方向运动 +DM / -DM
    up_move = high - high.shift(1)
    down_move = low.shift(1) - low
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    plus_dm = pd.Series(plus_dm, index=close.index)
    minus_dm = pd.Series(minus_dm, index=close.index)

    # Wilder 平滑
    atr = tr.ewm(alpha=1 / period, adjust=False).mean()
    plus_di = 100 * (plus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr.replace(0, np.nan))
    minus_di = 100 * (minus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr.replace(0, np.nan))

    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.ewm(alpha=1 / period, adjust=False).mean()
    return adx


def compute_trend_factor(
    df: pd.DataFrame,
    ma_short: int = 20,
    ma_long: int = 60,
    adx_period: int = 14,
    adx_threshold: float = 25.0,
) -> Optional[dict]:
    """计算单只股票的趋势因子

    Args:
        df: 含 close/high/low 列的 DataFrame，按日期升序
        ma_short: 短期均线周期
        ma_long: 长期均线周期
        adx_period: ADX 周期
        adx_threshold: ADX 强趋势阈值

    Returns:
        dict 包含原始因子值：
            - ma_bullish: 短期均线在长期均线上方 (0/1)
            - ma_distance: 短期/长期均线偏离度 (%)
            - macd_bullish: MACD 柱状图为正 (0/1)
            - macd_golden: MACD 金叉 (0/1)
            - adx: 当前 ADX 值
            - adx_strong: ADX > 阈值 (0/1)
            - score: 趋势原始分（用于后续标准化）
        数据不足返回 None
    """
    n = len(df)
    if n < ma_long + 5:
        return None

    close = df["close"]
    ma_s = calc_ma(close, ma_short)
    ma_l = calc_ma(close, ma_long)
    dif, dea, macd_hist = calc_macd(close)
    adx = calc_adx(df["high"], df["low"], close, adx_period)

    # 取最新值
    last_idx = n - 1
    ma_s_val = ma_s.iloc[last_idx]
    ma_l_val = ma_l.iloc[last_idx]
    macd_hist_val = macd_hist.iloc[last_idx]
    macd_hist_prev = macd_hist.iloc[last_idx - 1] if last_idx > 0 else 0
    adx_val = adx.iloc[last_idx] if not np.isnan(adx.iloc[last_idx]) else 0

    ma_bullish = int(ma_s_val > ma_l_val)
    ma_distance = ((ma_s_val - ma_l_val) / ma_l_val * 100) if ma_l_val > 0 else 0
    macd_bullish = int(macd_hist_val > 0)
    macd_golden = int(macd_hist_val > 0 and macd_hist_prev <= 0)
    adx_strong = int(adx_val > adx_threshold)

    # 原始综合分：均线偏离 + MACD信号 + ADX强度
    score = (
        ma_distance * 0.3            # 均线偏离度（连续值）
        + (ma_bullish * 10)           # 多头排列加分
        + (macd_bullish * 5)          # MACD 红柱
        + (macd_golden * 10)          # 金叉强信号
        + (adx_strong * 5)            # 趋势确认
        + min(adx_val, 50) * 0.2     # ADX 强度（截断到 50）
    )

    return {
        "ma_bullish": ma_bullish,
        "ma_distance": round(ma_distance, 4),
        "macd_bullish": macd_bullish,
        "macd_golden": macd_golden,
        "adx": round(adx_val, 4),
        "adx_strong": adx_strong,
        "score": round(score, 4),
    }
