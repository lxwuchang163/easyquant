"""每日运行流水线：抓取 → 因子计算 → 选股"""
from datetime import date, timedelta
import logging

from backend.fetcher.data_fetcher import (
    update_stock_basic, update_daily_quotes, fetch_latest_trade_date, init_history
)
from backend.factors.composite import compute_all_factors
from backend.selector.stock_selector import run_selection

logger = logging.getLogger(__name__)


def run_daily_pipeline(trade_date: date | None = None) -> dict:
    """执行完整每日流程

    Args:
        trade_date: 指定交易日，None 则自动获取最新交易日

    Returns:
        dict 包含各步骤执行结果
    """
    result = {"trade_date": None, "quotes": 0, "factors": 0, "selection": 0, "status": "ok"}

    try:
        # 1. 确定交易日
        if trade_date is None:
            trade_date = fetch_latest_trade_date()
            if trade_date is None:
                trade_date = date.today()
        result["trade_date"] = trade_date.isoformat() if hasattr(trade_date, "isoformat") else str(trade_date)
        logger.info("=== 开始每日流水线 %s ===", trade_date)

        # 2. 更新股票基本信息（仅在数据库为空时）
        from backend.storage import get_session, repository as repo
        with get_session() as session:
            existing_count = len(repo.get_all_stocks(session))
        if existing_count == 0:
            update_stock_basic()
        else:
            logger.info("股票基本信息已存在（%d 条），跳过更新", existing_count)

        # 3. 抓取当日行情
        n_quotes = update_daily_quotes(trade_date)
        result["quotes"] = n_quotes
        if n_quotes == 0:
            logger.warning("当日无行情数据，可能是非交易日")
            result["status"] = "no_quotes"
            return result

        # 4. 检查历史数据是否足够（因子计算需要约 65 个交易日）
        min_history_days = 65
        history_ok = False
        with get_session() as session:
            sample_stock = repo.get_all_stocks(session)
            if sample_stock:
                sample_history = repo.get_daily_quotes(session, sample_stock[0].ts_code)
                if len(sample_history) >= min_history_days:
                    history_ok = True
                    logger.info("历史数据充足（%d 天）", len(sample_history))
                else:
                    logger.info("历史数据不足（仅 %d 天），因子计算可能跳过部分股票", len(sample_history))

        # 4. 计算因子
        n_factors = compute_all_factors(trade_date)
        result["factors"] = n_factors

        # 5. 选股
        n_selection = run_selection(trade_date)
        result["selection"] = n_selection

        logger.info("=== 每日流水线完成 %s ===", trade_date)
    except Exception as e:
        logger.exception("每日流水线执行失败")
        result["status"] = f"error: {e}"
    return result
