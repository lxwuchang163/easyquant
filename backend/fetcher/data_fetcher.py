"""数据抓取与入库

通过 DataProvider 抽象层访问不同数据源（tushare / akshare）。
上层业务只需调用本模块函数，无需关心具体数据源。

数据源切换：在 config/settings.yaml 中修改 data_source
"""
from datetime import date, datetime, timedelta
from typing import Optional
import logging
import time

from tqdm import tqdm

from backend.config import load_config
from backend.storage import get_session
from backend.storage import repository as repo
from .base import DataProvider
from .tushare_provider import TushareProvider
from .akshare_provider import AkshareProvider

logger = logging.getLogger(__name__)

_provider: Optional[DataProvider] = None


def get_provider() -> DataProvider:
    """获取当前配置的数据源 provider（单例）"""
    global _provider
    if _provider is not None:
        return _provider

    cfg = load_config()
    source = cfg.get("data_source", "tushare").lower()

    if source == "tushare":
        tushare_cfg = cfg.get("tushare", {})
        adj = tushare_cfg.get("adj", "qfq")
        _provider = TushareProvider(adj=adj)
    elif source == "akshare":
        akshare_cfg = cfg.get("akshare", {})
        adj = akshare_cfg.get("adj", "qfq")
        _provider = AkshareProvider(adj=adj)
    else:
        raise ValueError(f"未知的数据源: {source}，可选: tushare, akshare")

    logger.info("使用数据源: %s", source)
    return _provider


def make_provider(source: Optional[str] = None, adj: Optional[str] = None) -> DataProvider:
    """创建一个新的 provider 实例（非单例），供同步引擎使用。

    每个 SyncTask 拥有独立 provider 实例，避免共享可变状态。
    source 优先级：显式参数 -> sync.data_source -> 全局 data_source。
    """
    cfg = load_config()
    sync_cfg = cfg.get("sync", {})
    src = (source or sync_cfg.get("data_source") or cfg.get("data_source", "tushare")).lower()

    if src == "tushare":
        tushare_cfg = cfg.get("tushare", {})
        return TushareProvider(adj=adj or tushare_cfg.get("adj", "qfq"))
    elif src == "akshare":
        akshare_cfg = cfg.get("akshare", {})
        return AkshareProvider(adj=adj or akshare_cfg.get("adj", "qfq"))
    else:
        raise ValueError(f"未知的数据源: {src}，可选: tushare, akshare")


def _to_date(d) -> date:
    if isinstance(d, date) and not isinstance(d, datetime):
        return d
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, str):
        d = str(d)
        if len(d) == 8:
            return datetime.strptime(d, "%Y%m%d").date()
        if len(d) == 10:
            return datetime.strptime(d, "%Y-%m-%d").date()
        if "T" in d or " " in d:
            d = d.split("T")[0].split(" ")[0]
            return datetime.strptime(d, "%Y-%m-%d").date()
    raise ValueError(f"无法识别的日期格式: {d}")


def _fmt_date(d: date) -> str:
    return d.strftime("%Y%m%d")


# ============= 股票基本信息 =============

def fetch_stock_basic() -> list[dict]:
    """抓取全部 A 股基本信息"""
    return get_provider().get_stock_basic()


# ============= 日线行情 =============

def fetch_daily_quotes(
    trade_date: date,
    adj: Optional[str] = None,
) -> list[dict]:
    """抓取某交易日全市场日线行情"""
    if adj is None:
        cfg = load_config()
        adj = cfg.get("tushare", {}).get("adj", "qfq") if cfg.get("data_source") == "tushare" \
            else cfg.get("akshare", {}).get("adj", "qfq")
    return get_provider().get_daily_quotes(trade_date, adj=adj)


def fetch_stock_history(
    ts_code: str,
    start_date: date,
    end_date: date,
    adj: Optional[str] = None,
) -> list[dict]:
    """抓取个股历史日线"""
    if adj is None:
        cfg = load_config()
        adj = cfg.get("tushare", {}).get("adj", "qfq") if cfg.get("data_source") == "tushare" \
            else cfg.get("akshare", {}).get("adj", "qfq")
    return get_provider().get_stock_history(ts_code, start_date, end_date, adj=adj)


# ============= 每日指标 =============

def fetch_daily_basic(trade_date: date) -> dict[str, dict]:
    """抓取某交易日全市场每日指标"""
    return get_provider().get_daily_basic(trade_date)


# ============= 财务数据 =============

def fetch_financial_data(ts_code: str, period: Optional[str] = None) -> dict:
    """抓取个股最新财务数据（带缓存）

    优先读 DB 缓存（TTL = financial_cache_days，默认 7 天）；
    缓存缺失或过期时从 provider 实时抓取并回写缓存。
    """
    cfg = load_config().get("factors", {})
    cache_days = cfg.get("financial_cache_days", 7)

    # 1. 查缓存
    with get_session() as session:
        cached = repo.get_financial_data_cached(session, ts_code, max_age_days=cache_days)
    if cached is not None:
        return cached

    # 2. 缓存缺失：实时抓取
    data = get_provider().get_financial_data(ts_code, period=period)

    # 3. 回写缓存
    cache_entry = {"ts_code": ts_code, **data}
    with get_session() as session:
        repo.upsert_financial_data(session, cache_entry)

    return data


def update_financial_data_bulk(
    stock_list: list[str] = None,
    skip_ocf: bool = False,
) -> dict:
    """批量预抓取财务数据并写入缓存

    Args:
        stock_list: 股票代码列表，None 则取全部
        skip_ocf: True 则跳过 ocf_to_np（省 2 次 API 调用/股，速度提升 3 倍）

    Returns:
        { total, success, failed, skipped, elapsed }
    """
    import time
    from tqdm import tqdm

    if stock_list is None:
        with get_session() as session:
            stock_list = [s.ts_code for s in repo.get_all_stocks(session)]

    cfg = load_config().get("factors", {})
    cache_days = cfg.get("financial_cache_days", 7)
    provider = get_provider()

    # 过滤已有有效缓存的股票
    todo: list[str] = []
    with get_session() as session:
        for ts_code in stock_list:
            cached = repo.get_financial_data_cached(session, ts_code, max_age_days=cache_days)
            if cached is None:
                todo.append(ts_code)

    logger.info(
        "批量财务数据: 总 %d, 已缓存 %d, 待抓取 %d (skip_ocf=%s)",
        len(stock_list), len(stock_list) - len(todo), len(todo), skip_ocf,
    )

    success = failed = 0
    t0 = time.time()
    for ts_code in tqdm(todo, desc="财务数据抓取", unit="股"):
        try:
            if skip_ocf:
                # 仅抓指标，跳过 ocf_to_np（3 次 API → 1 次）
                indicator = provider._fetch_financial_indicator(ts_code)
                if indicator:
                    data = {
                        "roe": indicator.get("roe"),
                        "gross_profit_margin": indicator.get("gross_profit_margin"),
                        "debt_ratio": indicator.get("debt_ratio"),
                        "net_profit_growth": indicator.get("net_profit_growth"),
                        "ocf_to_np": None,
                        "report_date": indicator.get("report_date"),
                    }
                else:
                    data = {
                        "roe": None, "gross_profit_margin": None, "debt_ratio": None,
                        "ocf_to_np": None, "net_profit_growth": None, "report_date": None,
                    }
            else:
                data = provider.get_financial_data(ts_code)

            with get_session() as session:
                repo.upsert_financial_data(session, {"ts_code": ts_code, **data})
            success += 1
        except Exception as e:
            logger.warning("抓取 %s 财务数据失败: %s", ts_code, str(e)[:100])
            failed += 1

    elapsed = time.time() - t0
    result = {
        "total": len(stock_list),
        "success": success,
        "failed": failed,
        "skipped": len(stock_list) - len(todo),
        "elapsed": round(elapsed, 1),
    }
    logger.info(
        "批量财务数据完成: 成功 %d, 失败 %d, 跳过 %d, 耗时 %.0fs",
        success, failed, result["skipped"], elapsed,
    )
    return result


# ============= 交易日历 =============

def fetch_latest_trade_date() -> Optional[date]:
    """获取最新交易日"""
    return get_provider().get_latest_trade_date()


# ============= 高层入库流程 =============

def update_stock_basic() -> int:
    stocks = fetch_stock_basic()
    with get_session() as session:
        count = repo.upsert_stocks(session, stocks)
    logger.info("更新股票基本信息: %d 条", count)
    return count


def update_daily_quotes(trade_date: date) -> int:
    cfg = load_config()
    source = cfg.get("data_source", "tushare")
    adj = cfg.get(source, {}).get("adj", "qfq")
    quotes = fetch_daily_quotes(trade_date, adj=adj)
    with get_session() as session:
        count = repo.upsert_daily_quotes(session, quotes)
    logger.info("入库 %s 日线行情: %d 条", trade_date, count)
    return count


def update_stock_history(
    ts_code: str,
    days: int = 120,
    end_date: Optional[date] = None,
) -> int:
    end = end_date or date.today()
    start = end - timedelta(days=days)
    cfg = load_config()
    source = cfg.get("data_source", "tushare")
    adj = cfg.get(source, {}).get("adj", "qfq")
    quotes = fetch_stock_history(ts_code, start, end, adj=adj)
    with get_session() as session:
        count = repo.upsert_daily_quotes(session, quotes)
    return count


def init_history(start_date: date, end_date: date) -> None:
    """初始化历史行情

    注意：akshare 数据源不支持单日全市场批量抓取，会改用逐只遍历方式，速度较慢。
    """
    cfg = load_config()
    source = cfg.get("data_source", "tushare")

    # 获取交易日历
    provider = get_provider()
    latest_td = provider.get_latest_trade_date()
    if not latest_td:
        logger.error("无法获取交易日历")
        return

    # 简单用日期区间估算交易日数量，实际遍历按日抓取
    total_days = (end_date - start_date).days
    logger.info("初始化历史行情: %s ~ %s, 共约 %d 天 (数据源: %s)",
                 start_date, end_date, total_days, source)

    if source == "tushare":
        # tushare 支持单日全市场批量，按日遍历
        from datetime import timedelta as td
        current = start_date
        trade_days = []
        while current <= end_date:
            trade_days.append(current)
            current += td(days=1)

        for td_date in tqdm(trade_days, desc="抓取历史行情"):
            try:
                update_daily_quotes(td_date)
            except Exception as e:
                logger.error("抓取 %s 失败: %s", td_date, e)
            time.sleep(0.3)
    else:
        # akshare 按个股历史批量获取，先获取股票列表再逐只抓
        logger.info("akshare 数据源: 逐只股票抓取历史行情")
        stocks = fetch_stock_basic()
        logger.info("共 %d 只股票", len(stocks))
        for stock in tqdm(stocks, desc="抓取个股历史"):
            try:
                update_stock_history(stock["ts_code"], days=(end_date - start_date).days, end_date=end_date)
            except Exception as e:
                logger.error("抓取 %s 失败: %s", stock["ts_code"], e)
            time.sleep(0.3)
