"""估值类因子计算

包含：
- PE 市盈率（越低越好）
- PB 市净率（越低越好）
"""
from typing import Optional


def compute_value_factors(daily_basic: dict) -> Optional[dict]:
    """计算估值类因子

    Args:
        daily_basic: 每日指标 dict { pe, pb, total_mv }

    Returns:
        { pe, pb }
    """
    if not daily_basic:
        return None

    pe = daily_basic.get("pe", 0)
    pb = daily_basic.get("pb", 0)

    pe_val = float(pe) if pe else 0
    pb_val = float(pb) if pb else 0

    # 先截断正常正值范围，避免极端值影响 Z-score
    if pe_val > 0:
        pe_val = min(pe_val, 500)
    if pb_val > 0:
        pb_val = min(pb_val, 50)

    # PE/PB <= 0 的（亏损股）：设为大的惩罚值，用 999 作为极端值
    if pe_val <= 0:
        pe_val = 999.0
    if pb_val <= 0:
        pb_val = 999.0

    return {
        "pe": round(pe_val, 4),
        "pb": round(pb_val, 4),
    }


def compute_market_cap_factor(daily_basic: dict) -> Optional[float]:
    """计算总市值（万元 -> 亿元）

    Args:
        daily_basic: { total_mv: 万元 }

    Returns:
        市值（亿元）
    """
    if not daily_basic:
        return None
    mv = daily_basic.get("total_mv", 0)
    if not mv:
        return None
    # 万元转亿元
    return round(float(mv) / 10000, 4)
