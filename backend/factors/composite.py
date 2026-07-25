"""多因子合成引擎（完整研究流水线版）

完整流水线：
  股票池过滤 → 10因子计算 → MAD去极值 → Z-score → 行业中性 → 市值中性
  → 因子权重优化（可选） → 综合评分 → Top N 选股

因子分组：
- 质量组：roe, ocf_to_np
- 成长组：net_profit_growth
- 估值组：pe, pb
- 动量组：bias20, momentum60, amount_trend
- 风险组：volatility20, market_cap
"""
import json
from datetime import date
from typing import Optional
import logging
import time

import numpy as np
import pandas as pd
from tqdm import tqdm

from backend.config import load_config
from backend.fetcher.data_fetcher import (
    fetch_financial_data, fetch_daily_basic,
)
from backend.storage import get_session
from backend.storage import repository as repo
from backend.storage.models import CORE_FACTOR_NAMES, CORE_FACTOR_DIRECTION
from backend.factors.quality import compute_quality_factors
from backend.factors.value import compute_value_factors, compute_market_cap_factor
from backend.factors.technical import compute_technical_factors
from backend.factors.preprocess import preprocess_factors

logger = logging.getLogger(__name__)

_HISTORY_DAYS = 90

FACTOR_GROUPS = {
    "quality": ["roe", "ocf_to_np"],
    "growth": ["net_profit_growth"],
    "value": ["pe", "pb"],
    "momentum": ["bias20", "momentum60", "amount_trend"],
    "risk": ["volatility20", "market_cap"],
}

GROUP_NAMES = {
    "quality": "质量",
    "growth": "成长",
    "value": "估值",
    "momentum": "动量",
    "risk": "风险",
}


def compute_all_factors(
    trade_date: date,
    use_neutralization: bool = True,
    custom_factor_weights: Optional[dict[str, float]] = None,
) -> int:
    """计算某交易日全市场 10 核心因子并入库

    Args:
        trade_date: 交易日
        use_neutralization: 是否启用行业+市值中性化
        custom_factor_weights: 自定义单因子权重，None 则用配置文件

    Returns:
        入库条数
    """
    cfg = load_config()
    factor_cfg = cfg["factors"]
    group_weights_cfg = factor_cfg["weights"]
    factor_weights_cfg = factor_cfg.get("factor_weights", {})
    selection_cfg = factor_cfg["selection"]
    preprocess_cfg = factor_cfg.get("preprocess", {})
    n_mad = preprocess_cfg.get("n_mad", 3.0)
    do_industry_neutral = preprocess_cfg.get("industry_neutralization", use_neutralization)
    do_mcap_neutral = preprocess_cfg.get("market_cap_neutralization", use_neutralization)

    with get_session() as session:
        # 1. 当日行情
        latest_quotes = repo.get_latest_quotes_for_all(session, trade_date)
        if not latest_quotes:
            logger.warning("交易日 %s 无行情数据", trade_date)
            return 0

        # 2. 每日指标（PE/PB/市值），全市场一次调用
        daily_basic_map = fetch_daily_basic(trade_date)
        logger.info("获取每日指标: %d 只股票", len(daily_basic_map))

        # 3. 股票池过滤
        min_turnover = selection_cfg.get("min_turnover", 0)
        exclude_st = selection_cfg.get("exclude_st", True)
        exclude_new_days = selection_cfg.get("exclude_new", 60)
        max_pe = selection_cfg.get("max_pe", 300)
        min_pe = selection_cfg.get("min_pe", 0)

        stocks = {s.ts_code: s for s in repo.get_all_stocks(session)}

        filtered_codes = []
        for q in latest_quotes:
            stock = stocks.get(q.ts_code)
            if stock is None:
                continue
            if exclude_st and stock.is_st:
                continue
            if exclude_new_days > 0 and stock.list_date:
                days_since_list = (trade_date - stock.list_date).days
                if days_since_list < exclude_new_days:
                    continue
            if min_turnover > 0 and (q.amount or 0) * 1000 < min_turnover:
                continue
            db = daily_basic_map.get(q.ts_code)
            if db and db.get("pe", 0) > 0:
                if max_pe and db["pe"] > max_pe:
                    continue
                if min_pe and db["pe"] < min_pe:
                    continue
            filtered_codes.append(q.ts_code)

        logger.info("交易日 %s 参与因子计算的股票: %d 只", trade_date, len(filtered_codes))

        # 4. 批量加载财务数据缓存（避免逐只 API 调用）
        financial_map = repo.get_all_financial_cache(session)
        cached_count = len(financial_map)
        total_codes = len(filtered_codes)
        hit = sum(1 for c in filtered_codes if c in financial_map)
        logger.info(
            "财务数据缓存: %d 条, 命中 %d/%d (%.0f%%)",
            cached_count, hit, total_codes, 100 * hit / max(total_codes, 1),
        )

        # 5. 逐只计算原始因子
        records = []
        for ts_code in tqdm(filtered_codes, desc="计算原始因子"):
            try:
                history = repo.get_daily_quotes(
                    session, ts_code, end_date=trade_date, limit=_HISTORY_DAYS
                )
                if len(history) < 60:
                    continue

                df = pd.DataFrame([q.to_dict() for q in history])
                df["trade_date"] = pd.to_datetime(df["trade_date"])
                df = df.sort_values("trade_date").reset_index(drop=True)

                tech = compute_technical_factors(df)
                if tech is None:
                    continue

                daily_basic = daily_basic_map.get(ts_code)
                value = compute_value_factors(daily_basic) if daily_basic else None
                mcap = compute_market_cap_factor(daily_basic) if daily_basic else None

                # 从缓存读取财务数据（无缓存则用默认值）
                financial = financial_map.get(ts_code)
                quality = compute_quality_factors(financial)
                if quality is None:
                    quality = {"roe": 0, "ocf_to_np": 0.5, "net_profit_growth": 0}

                record = {
                    "ts_code": ts_code,
                    "trade_date": trade_date,
                    "roe": quality["roe"],
                    "ocf_to_np": quality["ocf_to_np"],
                    "net_profit_growth": quality["net_profit_growth"],
                    "pe": value["pe"] if value else 999.0,
                    "pb": value["pb"] if value else 999.0,
                    "bias20": tech["bias20"],
                    "momentum60": tech["momentum60"],
                    "volatility20": tech["volatility20"],
                    "amount_trend": tech["amount_trend"],
                    "market_cap": mcap if mcap else 9999.0,
                }
                records.append(record)
                time.sleep(0.03)
            except Exception as e:
                logger.warning("计算 %s 因子失败: %s", ts_code, e)

        if not records:
            logger.warning("无有效因子数据")
            return 0

        # 5. 因子预处理：MAD → Z-score → 行业中性 → 市值中性
        df_factors = pd.DataFrame(records)
        df_factors.set_index("ts_code", inplace=True)

        # 准备行业和市值数据
        industry_series = None
        mcap_series = None
        if do_industry_neutral or do_mcap_neutral:
            stock_list = repo.get_all_stocks(session)
            stock_map = {s.ts_code: s for s in stock_list}
            if do_industry_neutral:
                ind_dict = {c: stock_map[c].industry if c in stock_map else "其他"
                           for c in df_factors.index if c in stock_map}
                industry_series = pd.Series(ind_dict)
            if do_mcap_neutral:
                mcap_series = df_factors["market_cap"]

        # 方向化：所有因子转为"越高越好"
        for fname in CORE_FACTOR_NAMES:
            if not CORE_FACTOR_DIRECTION.get(fname, True):
                df_factors[fname] = -df_factors[fname]

        # 预处理
        processed = preprocess_factors(
            df_factors,
            factor_cols=list(CORE_FACTOR_NAMES),
            industry=industry_series,
            market_cap=mcap_series,
            n_mad=n_mad,
            do_industry_neutral=do_industry_neutral,
            do_mcap_neutral=do_mcap_neutral,
        )

        # 6. 因子加权 → 分组得分
        for gname, flist in FACTOR_GROUPS.items():
            zcols = [f for f in flist if f in processed.columns]
            if not zcols:
                continue
            group_fw = factor_weights_cfg.get(gname, {})
            w = np.array([group_fw.get(f, 1.0 / len(zcols)) for f in zcols])
            w = w / w.sum()
            df_factors[f"{gname}_z"] = (processed[zcols].values * w).sum(axis=1)
            # 把每个因子的标准化值也存回去
            for f in zcols:
                df_factors[f"{f}_z"] = processed[f]

        # 7. 分组加权 → 综合得分
        if custom_factor_weights:
            # 使用自定义单因子权重直接加权
            zcols = [f for f in CORE_FACTOR_NAMES if f"{f}_z" in df_factors.columns]
            weights = np.array([custom_factor_weights.get(f, 0) for f in zcols])
            if weights.sum() > 0:
                weights = weights / weights.sum()
            df_factors["composite_score"] = (df_factors[[f"{f}_z" for f in zcols]].values * weights).sum(axis=1)
        else:
            group_cols = [f"{g}_z" for g in FACTOR_GROUPS.keys() if f"{g}_z" in df_factors.columns]
            gw = np.array([group_weights_cfg.get(g, 0.2) for g in FACTOR_GROUPS.keys() if f"{g}_z" in df_factors.columns])
            gw = gw / gw.sum()
            df_factors["composite_score"] = (df_factors[group_cols].values * gw).sum(axis=1)

        # 8. 入库
        df_factors.reset_index(inplace=True)
        df_factors["trade_date"] = trade_date

        upsert_records = []
        for _, row in df_factors.iterrows():
            raw_dict = {f: float(row[f]) if f in row.index and pd.notna(row[f]) else None
                       for f in CORE_FACTOR_NAMES}
            upsert_records.append({
                "ts_code": row["ts_code"],
                "trade_date": row["trade_date"],
                **{f: raw_dict[f] for f in CORE_FACTOR_NAMES},
                **{f"{f}_z": round(float(row[f"{f}_z"]), 4) if f"{f}_z" in row.index and pd.notna(row[f"{f}_z"]) else None
                   for f in CORE_FACTOR_NAMES},
                "quality_z": round(float(row["quality_z"]), 4) if "quality_z" in row.index and pd.notna(row["quality_z"]) else None,
                "growth_z": round(float(row["growth_z"]), 4) if "growth_z" in row.index and pd.notna(row["growth_z"]) else None,
                "value_z": round(float(row["value_z"]), 4) if "value_z" in row.index and pd.notna(row["value_z"]) else None,
                "momentum_z": round(float(row["momentum_z"]), 4) if "momentum_z" in row.index and pd.notna(row["momentum_z"]) else None,
                "risk_z": round(float(row["risk_z"]), 4) if "risk_z" in row.index and pd.notna(row["risk_z"]) else None,
                "composite_score": round(float(row["composite_score"]), 4),
                "raw_factors": json.dumps(raw_dict, ensure_ascii=False, default=str),
            })

        count = repo.upsert_factor_scores(session, upsert_records)
        logger.info("入库因子得分 %d 条", count)
        return count
