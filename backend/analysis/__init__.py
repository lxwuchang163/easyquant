"""因子有效性分析模块

计算 IC（信息系数）/ Rank IC（秩相关系数），评估因子的选股能力。

指标说明：
- IC (Pearson IC)：因子值与下期收益率的 Pearson 相关系数
- Rank IC：因子值排名与下期收益率排名的 Spearman 秩相关系数
- ICIR：IC 均值 / IC 标准差（信息比率）
- IC > 0 比例：IC 为正的交易日占比
- Rank IC > 0 比例：Rank IC 为正的交易日占比

IC 评判标准（经验值）：
  |IC| < 0.03  : 较弱
  0.03 ~ 0.05 : 中等
  0.05 ~ 0.10 : 较强
  > 0.10       : 很强
"""
from datetime import date, timedelta
from typing import Optional
import logging

import numpy as np
import pandas as pd
from scipy import stats

from backend.storage import get_session
from backend.storage import repository as repo
from backend.storage.models import CORE_FACTOR_NAMES, CORE_FACTOR_DIRECTION

logger = logging.getLogger(__name__)


def _forward_return(
    session, ts_code: str, trade_date: date, days: int = 1
) -> Optional[float]:
    """计算个股下期收益率

    Args:
        session: 数据库会话
        ts_code: 股票代码
        trade_date: 当期日期
        days: 持有期天数（1=明日，5=一周等）

    Returns:
        持有期收益率（小数，如 0.05 表示 5%），无数据返回 None
    """
    quotes = repo.get_daily_quotes(session, ts_code, start_date=trade_date, limit=days + 2)
    if len(quotes) < 2:
        return None
    # 第一行可能是 trade_date 当天（若交易日）
    close_list = [q.close for q in quotes if q.close and q.close > 0]
    if len(close_list) < days + 1:
        return None
    return (close_list[days] - close_list[0]) / close_list[0]


def calc_ic_series(
    factor_series: pd.Series,
    return_series: pd.Series,
    method: str = "both",
) -> dict:
    """计算单期 IC / Rank IC

    Args:
        factor_series: 因子值，索引为股票代码
        return_series: 下期收益率，索引为股票代码
        method: 'pearson' / 'spearman' / 'both'

    Returns:
        dict: { ic, rank_ic }
    """
    common = factor_series.index.intersection(return_series.index)
    if len(common) < 20:
        return {"ic": None, "rank_ic": None}

    f = factor_series.loc[common].astype(float)
    r = return_series.loc[common].astype(float)

    # 去掉 NaN
    mask = (~f.isna()) & (~r.isna()) & np.isfinite(f) & np.isfinite(r)
    f = f[mask]
    r = r[mask]
    if len(f) < 20:
        return {"ic": None, "rank_ic": None}

    result = {}
    if method in ("pearson", "both"):
        try:
            ic, _ = stats.pearsonr(f, r)
            result["ic"] = float(ic)
        except Exception:
            result["ic"] = None

    if method in ("spearman", "both"):
        try:
            rank_ic, _ = stats.spearmanr(f, r)
            result["rank_ic"] = float(rank_ic)
        except Exception:
            result["rank_ic"] = None

    return result


def analyze_factors(
    start_date: date,
    end_date: date,
    factor_names: Optional[list[str]] = None,
    holding_days: int = 5,
    direction_map: Optional[dict[str, bool]] = None,
) -> dict:
    """在指定日期区间内分析所有因子的 IC/Rank IC

    Args:
        start_date: 起始日期
        end_date: 结束日期
        factor_names: 要分析的因子名列表，默认用全部 10 核心因子
        holding_days: 持有期天数（5=周频调仓）
        direction_map: 因子方向映射，默认用 CORE_FACTOR_DIRECTION

    Returns:
        dict: {
            factor_name: {
                ic_mean, ic_std, icir, ic_positive_ratio,
                rank_ic_mean, rank_ic_std, rank_icir, rank_ic_positive_ratio,
                ic_series: [{ date, ic, rank_ic }]
            }
        }
    """
    if factor_names is None:
        factor_names = list(CORE_FACTOR_NAMES)
    if direction_map is None:
        direction_map = dict(CORE_FACTOR_DIRECTION)

    with get_session() as session:
        # 获取区间内有因子得分的所有日期
        from sqlalchemy import select, distinct
        from backend.storage.models import FactorScore

        dates_q = session.execute(
            select(distinct(FactorScore.trade_date))
            .where(FactorScore.trade_date >= start_date)
            .where(FactorScore.trade_date <= end_date)
            .order_by(FactorScore.trade_date.asc())
        ).scalars().all()
        trade_dates = list(dates_q)

        if not trade_dates:
            logger.warning("区间内无因子数据")
            return {}

        logger.info("分析 %d 个交易日的因子 IC，共 %d 个因子", len(trade_dates), len(factor_names))

        # 预加载所有因子数据（按日期）
        factor_data = {}  # { date: { factor_name: series } }
        for td in trade_dates:
            rows = session.execute(
                select(FactorScore).where(FactorScore.trade_date == td)
            ).scalars().all()
            if not rows:
                continue
            df = pd.DataFrame([r.to_dict() for r in rows]).set_index("ts_code")
            factor_data[td] = df

        # 逐因子计算 IC 序列
        results = {}
        for fname in factor_names:
            ic_list = []
            rank_ic_list = []
            ic_series = []
            direction = direction_map.get(fname, True)

            for i, td in enumerate(trade_dates[:-1]):
                try:
                    df = factor_data.get(td)
                    if df is None or fname not in df.columns:
                        continue
                    factor_vals = df[fname].copy()
                    # 调整方向：使因子方向统一为"越大越好"
                    if not direction:
                        factor_vals = -factor_vals

                    # 计算下期收益率（下一个交易日起持有 holding_days 天）
                    # 简化：取下一期因子日期的 close 作为基准
                    if i + 1 >= len(trade_dates):
                        break
                    next_td = trade_dates[i + 1]
                    next_df = factor_data.get(next_td)
                    if next_df is None:
                        continue

                    # 用因子数据里的市值反推涨跌幅不太精确，改用行情表
                    # 这里简化：取两期因子间的 pct_chg 之和
                    common_codes = df.index.intersection(next_df.index)
                    returns = {}
                    for code in common_codes[:]:
                        try:
                            fwd_ret = _forward_return(session, code, td, holding_days)
                            if fwd_ret is not None:
                                returns[code] = fwd_ret
                        except Exception:
                            continue

                    if len(returns) < 20:
                        continue

                    ret_series = pd.Series(returns)
                    f_series = factor_vals.loc[ret_series.index]

                    ic_res = calc_ic_series(f_series, ret_series, method="both")
                    if ic_res["ic"] is not None:
                        ic_list.append(ic_res["ic"])
                    if ic_res["rank_ic"] is not None:
                        rank_ic_list.append(ic_res["rank_ic"])

                    ic_series.append({
                        "date": td.isoformat(),
                        "ic": ic_res["ic"],
                        "rank_ic": ic_res["rank_ic"],
                    })
                except Exception as e:
                    logger.warning("计算 %s %s IC 失败: %s", fname, td, e)

            # 汇总指标
            summary = {
                "ic_series": ic_series,
                "periods": len(ic_list),
            }
            if ic_list:
                ic_arr = np.array(ic_list)
                summary["ic_mean"] = round(float(ic_arr.mean()), 6)
                summary["ic_std"] = round(float(ic_arr.std(ddof=0)), 6)
                summary["icir"] = round(float(ic_arr.mean() / ic_arr.std(ddof=0)), 4) if ic_arr.std() > 0 else 0
                summary["ic_positive_ratio"] = round(float((ic_arr > 0).mean()), 4)
            else:
                summary["ic_mean"] = None
                summary["ic_std"] = None
                summary["icir"] = None
                summary["ic_positive_ratio"] = None

            if rank_ic_list:
                ric_arr = np.array(rank_ic_list)
                summary["rank_ic_mean"] = round(float(ric_arr.mean()), 6)
                summary["rank_ic_std"] = round(float(ric_arr.std(ddof=0)), 6)
                summary["rank_icir"] = round(float(ric_arr.mean() / ric_arr.std(ddof=0)), 4) if ric_arr.std() > 0 else 0
                summary["rank_ic_positive_ratio"] = round(float((ric_arr > 0).mean()), 4)
            else:
                summary["rank_ic_mean"] = None
                summary["rank_ic_std"] = None
                summary["rank_icir"] = None
                summary["rank_ic_positive_ratio"] = None

            results[fname] = summary

        return results
