"""回测引擎

基于历史因子数据做选股回测：
- 调仓频率：日频 / 周频（按 factor score 日期）
- 选股方法：综合得分 Top N
- 绩效指标：年化收益、夏普比率、最大回撤、胜率等

简化假设：
- 每期末（t 日收盘后）选股，下一期（t+1 日开盘）等权买入
- 不考虑交易成本（可通过参数设置）
- 不考虑涨跌停无法成交
- 全仓等权分配
"""
from datetime import date
from typing import Optional
import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd
from sqlalchemy import select, distinct

from backend.storage import get_session
from backend.storage.models import FactorScore, StockBasic
from backend.storage import repository as repo

logger = logging.getLogger(__name__)


@dataclass
class BacktestResult:
    """回测结果"""
    start_date: str
    end_date: str
    total_return: float        # 总收益率
    annual_return: float       # 年化收益率
    annual_vol: float          # 年化波动率
    sharpe: float              # 夏普比率
    max_drawdown: float        # 最大回撤
    max_drawdown_date: str     # 最大回撤出现日期
    win_rate: float            # 胜率
    profit_factor: float       # 盈亏比
    rebalance_count: int       # 调仓次数
    nav_series: list[dict]     # 净值序列 [{date, nav}]
    holdings_history: list[dict]  # 每期持仓
    benchmark_return: Optional[float] = None  # 基准收益
    excess_return: Optional[float] = None      # 超额收益

    def to_dict(self) -> dict:
        return {
            "start_date": self.start_date,
            "end_date": self.end_date,
            "total_return": round(self.total_return, 6),
            "annual_return": round(self.annual_return, 6),
            "annual_vol": round(self.annual_vol, 6),
            "sharpe": round(self.sharpe, 4),
            "max_drawdown": round(self.max_drawdown, 6),
            "max_drawdown_date": self.max_drawdown_date,
            "win_rate": round(self.win_rate, 4),
            "profit_factor": round(self.profit_factor, 4),
            "rebalance_count": self.rebalance_count,
            "benchmark_return": round(self.benchmark_return, 6) if self.benchmark_return is not None else None,
            "excess_return": round(self.excess_return, 6) if self.excess_return is not None else None,
            "nav_series": self.nav_series,
            "holdings_history": self.holdings_history,
        }


def _get_factor_dates(session, start_date: date, end_date: date) -> list[date]:
    """获取区间内有因子数据的交易日（调仓日）"""
    dates = session.execute(
        select(distinct(FactorScore.trade_date))
        .where(FactorScore.trade_date >= start_date)
        .where(FactorScore.trade_date <= end_date)
        .order_by(FactorScore.trade_date.asc())
    ).scalars().all()
    return list(dates)


def _compute_stock_return(session, ts_code: str, start_date: date, end_date: date) -> Optional[float]:
    """计算个股在 [start_date, end_date] 区间的收益率"""
    quotes = repo.get_daily_quotes(session, ts_code, start_date=start_date, end_date=end_date)
    if len(quotes) < 2:
        return None
    prices = [q.close for q in quotes if q.close and q.close > 0]
    if len(prices) < 2:
        return None
    return (prices[-1] - prices[0]) / prices[0]


def _calc_max_drawdown(nav: pd.Series) -> tuple[float, date]:
    """计算最大回撤及发生日期"""
    peak = nav.cummax()
    drawdown = (nav - peak) / peak
    max_dd = float(drawdown.min())
    max_dd_date = drawdown.idxmin()
    if hasattr(max_dd_date, 'date'):
        max_dd_date = max_dd_date.date()
    return max_dd, max_dd_date


def run_backtest(
    start_date: date,
    end_date: date,
    top_n: int = 100,
    rebalance_freq: int = 5,
    transaction_cost: float = 0.001,
    use_group_weights: bool = False,
    custom_weights: Optional[dict[str, float]] = None,
) -> BacktestResult:
    """运行回测

    Args:
        start_date: 起始日期
        end_date: 结束日期
        top_n: 选股数量
        rebalance_freq: 调仓频率（每 N 个因子日调一次仓，1=日频 5=周频）
        transaction_cost: 单边交易成本（默认千一）
        use_group_weights: 是否使用分组权重（False 则用 composite_score）
        custom_weights: 自定义因子权重 { factor_name: weight }

    Returns:
        BacktestResult
    """
    with get_session() as session:
        # 获取所有因子日
        factor_dates = _get_factor_dates(session, start_date, end_date)
        if len(factor_dates) < 2:
            raise ValueError("区间内因子数据不足，无法回测")

        # 调仓日序列
        rebalance_dates = factor_dates[::rebalance_freq]
        if rebalance_dates[-1] != factor_dates[-1]:
            rebalance_dates.append(factor_dates[-1])

        logger.info("回测区间 %s ~ %s，因子日 %d 个，调仓 %d 次，Top %d",
                     start_date, end_date, len(factor_dates), len(rebalance_dates), top_n)

        # 预加载所有因子数据
        # { date: DataFrame(ts_code 为索引) }
        factor_data = {}
        for td in factor_dates:
            rows = session.execute(
                select(FactorScore).where(FactorScore.trade_date == td)
            ).scalars().all()
            if rows:
                df = pd.DataFrame([r.to_dict() for r in rows]).set_index("ts_code")
                factor_data[td] = df

        if not factor_data:
            raise ValueError("无因子数据")

        # 如果有自定义权重，用自定义权重重算 composite_score
        if custom_weights:
            for td, df in factor_data.items():
                composite = pd.Series(0.0, index=df.index)
                for fname, w in custom_weights.items():
                    if fname in df.columns:
                        # 用原始值方向化后再加权
                        col = df[fname].fillna(0)
                        composite += col * w
                df["composite_score"] = composite

        # 回测主循环
        nav = 1.0
        nav_series = []
        holdings_history = []
        prev_holdings = set()
        rebalance_count = 0

        # 找到对应的下一期日期（用于计算收益）
        for i, td in enumerate(rebalance_dates):
            df = factor_data.get(td)
            if df is None or "composite_score" not in df.columns:
                continue

            # 选出 Top N
            sorted_df = df.sort_values("composite_score", ascending=False)
            top_codes = list(sorted_df.head(top_n).index)
            if not top_codes:
                continue

            # 下期结束日期（下一个调仓日）
            if i + 1 < len(rebalance_dates):
                next_td = rebalance_dates[i + 1]
            else:
                next_td = factor_dates[-1] if factor_dates[-1] > td else td

            # 计算持仓平均收益率
            returns = []
            for code in top_codes:
                ret = _compute_stock_return(session, code, td, next_td)
                if ret is not None:
                    returns.append(ret)

            if not returns:
                continue

            avg_return = np.mean(returns)

            # 计算换手成本
            current_holdings = set(top_codes)
            if prev_holdings:
                turnover = len(current_holdings - prev_holdings) / len(current_holdings)
                cost = turnover * transaction_cost * 2  # 买卖双边
            else:
                cost = transaction_cost  # 首次建仓单边买入

            net_return = avg_return - cost
            nav *= (1 + net_return)

            nav_series.append({
                "date": next_td.isoformat(),
                "nav": round(nav, 6),
                "net_return": round(net_return, 6),
            })

            holdings_history.append({
                "trade_date": td.isoformat(),
                "holdings": top_codes,
                "avg_return": round(avg_return, 6),
                "net_return": round(net_return, 6),
                "turnover_cost": round(cost, 6),
            })

            prev_holdings = current_holdings
            rebalance_count += 1

        if not nav_series:
            raise ValueError("回测无有效结果")

        # 计算绩效指标
        returns_series = pd.Series([x["net_return"] for x in nav_series])
        nav_series_full = pd.Series(
            [x["nav"] for x in nav_series],
            index=pd.to_datetime([x["date"] for x in nav_series]),
        )

        total_return = nav - 1
        n_days = (end_date - start_date).days
        annual_return = (1 + total_return) ** (365 / max(n_days, 1)) - 1
        annual_vol = returns_series.std() * np.sqrt(252 / max(rebalance_freq, 1)) if len(returns_series) > 1 else 0
        sharpe = annual_return / annual_vol if annual_vol > 0 else 0

        max_dd, max_dd_date = _calc_max_drawdown(nav_series_full)

        win_rate = float((returns_series > 0).mean()) if len(returns_series) > 0 else 0
        wins = returns_series[returns_series > 0]
        losses = returns_series[returns_series < 0]
        profit_factor = (abs(wins.mean()) / abs(losses.mean())) if len(losses) > 0 and losses.mean() != 0 else float('inf')

        result = BacktestResult(
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            total_return=total_return,
            annual_return=annual_return,
            annual_vol=annual_vol,
            sharpe=sharpe,
            max_drawdown=max_dd,
            max_drawdown_date=str(max_dd_date),
            win_rate=win_rate,
            profit_factor=profit_factor,
            rebalance_count=rebalance_count,
            nav_series=nav_series,
            holdings_history=holdings_history,
        )

        logger.info(
            "回测完成: 总收益 %.2f%% 年化 %.2f%% 夏普 %.2f 最大回撤 %.2f%% 胜率 %.1f%%",
            total_return * 100, annual_return * 100, sharpe, max_dd * 100, win_rate * 100
        )
        return result
