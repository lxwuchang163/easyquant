"""选股器：按综合得分排名输出 Top N"""
from datetime import date
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import load_config
from backend.storage import get_session
from backend.storage.models import FactorScore, StockBasic
from backend.storage import repository as repo

logger = logging.getLogger(__name__)


def run_selection(trade_date: date) -> int:
    """执行选股：从因子得分表取 Top N 入库

    Args:
        trade_date: 交易日

    Returns:
        入库的选股结果条数
    """
    cfg = load_config()
    top_n = cfg["factors"]["selection"]["top_n"]

    with get_session() as session:
        stmt = (
            select(FactorScore, StockBasic)
            .join(StockBasic, FactorScore.ts_code == StockBasic.ts_code)
            .where(FactorScore.trade_date == trade_date)
            .order_by(FactorScore.composite_score.desc())
            .limit(top_n)
        )
        rows = session.execute(stmt).all()

        if not rows:
            logger.warning("交易日 %s 无因子得分，无法选股", trade_date)
            return 0

        results = []
        for rank, (factor, stock) in enumerate(rows, start=1):
            results.append({
                "trade_date": trade_date,
                "ts_code": factor.ts_code,
                "name": stock.name,
                "industry": stock.industry,
                "rank": rank,
                "composite_score": round(float(factor.composite_score), 4),
                "quality_z": round(float(factor.quality_z), 4) if factor.quality_z is not None else None,
                "growth_z": round(float(factor.growth_z), 4) if factor.growth_z is not None else None,
                "value_z": round(float(factor.value_z), 4) if factor.value_z is not None else None,
                "momentum_z": round(float(factor.momentum_z), 4) if factor.momentum_z is not None else None,
                "risk_z": round(float(factor.risk_z), 4) if factor.risk_z is not None else None,
                "market_cap": round(float(factor.market_cap), 2) if factor.market_cap is not None else None,
            })

        count = repo.save_selection_results(session, results)
        logger.info("选股完成 %s: Top %d", trade_date, count)

        for r in results:
            logger.info(
                "  #%d %s %s | 综合: %.4f 质量: %.3f 成长: %.3f 估值: %.3f 动量: %.3f 风险: %.3f 市值: %.1f亿",
                r["rank"], r["ts_code"], r["name"],
                r["composite_score"],
                r["quality_z"] or 0,
                r["growth_z"] or 0,
                r["value_z"] or 0,
                r["momentum_z"] or 0,
                r["risk_z"] or 0,
                r["market_cap"] or 0,
            )
        return count
