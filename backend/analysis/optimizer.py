"""因子权重优化模块

基于历史 IC / Rank IC 计算最优因子权重。

方法：
1. IC 均值法：权重 = IC均值 / sum(IC均值)
2. ICIR 法：权重 = ICIR / sum(ICIR)（考虑了稳定性）
3. 等权法：所有权重相等（基准）
"""
import logging
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)


def optimize_weights(
    ic_results: dict[str, dict],
    method: str = "icir",
    min_ic: float = 0.0,
) -> dict[str, float]:
    """根据 IC 分析结果优化因子权重

    Args:
        ic_results: analyze_factors 返回的结果 dict
                     { factor_name: { ic_mean, icir, rank_ic_mean, ... } }
        method: 权重计算方法
                - "equal"    : 等权
                - "ic"       : 按 IC 均值加权
                - "icir"     : 按 ICIR 加权（推荐，兼顾收益与稳定性）
                - "rank_ic"  : 按 Rank IC 均值加权
                - "rank_icir": 按 Rank ICIR 加权
        min_ic: 最低 IC 阈值，IC 低于此值的因子权重为 0

    Returns:
        { factor_name: weight }，所有权重之和为 1
    """
    if not ic_results:
        return {}

    factor_names = list(ic_results.keys())

    if method == "equal":
        n = len(factor_names)
        return {f: 1.0 / n for f in factor_names}

    # 收集每个因子的得分
    scores = {}
    for fname, res in ic_results.items():
        score = 0.0
        if method == "ic":
            score = res.get("ic_mean") or 0.0
        elif method == "icir":
            score = res.get("icir") or 0.0
        elif method == "rank_ic":
            score = res.get("rank_ic_mean") or 0.0
        elif method == "rank_icir":
            score = res.get("rank_icir") or 0.0
        else:
            raise ValueError(f"未知的权重优化方法: {method}")

        # 过滤 IC 太低的因子
        ic_val = res.get("ic_mean") or 0.0
        if abs(ic_val) < min_ic:
            score = 0.0

        scores[fname] = max(0.0, score)  # 只取正向因子（负值设为 0）

    total = sum(scores.values())
    if total == 0:
        # 全部为 0，退回等权
        n = len(factor_names)
        return {f: 1.0 / n for f in factor_names}

    weights = {f: s / total for f, s in scores.items()}
    return weights


def group_weights_from_factor_weights(
    factor_weights: dict[str, float],
    factor_groups: dict[str, list[str]],
) -> dict[str, float]:
    """从单因子权重聚合为组权重

    Args:
        factor_weights: { factor_name: weight }
        factor_groups: { group_name: [factor_names] }

    Returns:
        { group_name: weight }，各组权重之和为 1
    """
    group_w = {}
    for gname, flist in factor_groups.items():
        w = sum(factor_weights.get(f, 0) for f in flist)
        group_w[gname] = w
    total = sum(group_w.values())
    if total > 0:
        group_w = {k: v / total for k, v in group_w.items()}
    return group_w


def factor_weights_within_groups(
    factor_weights: dict[str, float],
    factor_groups: dict[str, list[str]],
) -> dict[str, dict[str, float]]:
    """计算各组内因子权重（组内权重和为 1）

    Returns:
        { group_name: { factor_name: weight } }
    """
    result = {}
    for gname, flist in factor_groups.items():
        group_total = sum(factor_weights.get(f, 0) for f in flist)
        if group_total > 0:
            result[gname] = {f: factor_weights.get(f, 0) / group_total for f in flist}
        else:
            n = len(flist)
            result[gname] = {f: 1.0 / n for f in flist}
    return result
