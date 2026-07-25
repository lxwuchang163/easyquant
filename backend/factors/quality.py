"""质量类因子计算

包含：
- ROE（净资产收益率）
- OCF/NP（经营现金流/净利润，现金含量）
- 净利润增长率
"""
from typing import Optional


def compute_quality_factors(
    financial: dict,
    min_roe: float = 0.0,
) -> Optional[dict]:
    """计算质量类因子

    Args:
        financial: 财务数据 dict
            { roe, ocf_to_np, net_profit_growth, gross_profit_margin, debt_ratio }
        min_roe: ROE 下限（低于此值惩罚）

    Returns:
        { roe, ocf_to_np, net_profit_growth }
        无 ROE 数据返回 None
    """
    if not financial:
        return None

    roe = financial.get("roe")
    ocf_to_np = financial.get("ocf_to_np")
    net_profit_growth = financial.get("net_profit_growth")

    if roe is None:
        return None

    roe_val = float(roe)

    # 经营现金流/净利润：无数据默认 0.5（中性）
    ocf_val = float(ocf_to_np) if ocf_to_np is not None else 0.5
    # 截断到合理范围 [-5, 5]，避免极端值
    ocf_val = max(-5, min(5, ocf_val))

    # 净利润增长率：无数据默认 0
    growth_val = float(net_profit_growth) if net_profit_growth is not None else 0
    # 截断到 [-100, 200]%
    growth_val = max(-100, min(200, growth_val))

    return {
        "roe": round(roe_val, 4),
        "ocf_to_np": round(ocf_val, 4),
        "net_profit_growth": round(growth_val, 4),
    }
