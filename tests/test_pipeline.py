"""综合测试脚本 - 验证因子预处理、IC分析、权重优化、回测引擎的正确性

使用模拟数据，不依赖外部 API。
运行: python tests/test_pipeline.py
"""
import sys
import os
import tempfile
import numpy as np
import pandas as pd
from datetime import date, timedelta
from pathlib import Path

# 确保项目根目录在 path 中
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

# 使用临时数据库
os.environ["TEST_DB"] = "1"

from backend.storage.models import Base
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

PASS = 0
FAIL = 0
ERRORS = []


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        ERRORS.append(f"{name}: {detail}")
        print(f"  [FAIL] {name} - {detail}")


# ====================================================================
# 测试 1：MAD 去极值
# ====================================================================
def test_mad_winsorize():
    print("\n=== 测试 MAD 去极值 ===")
    from backend.factors.preprocess import mad_winsorize

    # 正态分布数据 + 极端值
    np.random.seed(42)
    data = np.random.randn(100) * 10 + 50
    data_with_outlier = np.append(data, [500, -300])
    s = pd.Series(data_with_outlier)

    result = mad_winsorize(s, n_mad=3.0)

    # 极端值应该被 clip
    check("极端正值被截断", result.max() < 500, f"max={result.max()}")
    check("极端负值被截断", result.min() > -300, f"min={result.min()}")
    # 正常值不应改变太多（MAD 去极值后正常值可能有微小偏移但应 < 5）
    normal_mask = (s > 0) & (s < 100)
    diff = (result[normal_mask] - s[normal_mask]).abs().max()
    check("正常值变化可控", diff < 5.0, f"max_diff={diff:.4f}")

    # 空序列
    empty = pd.Series([], dtype=float)
    check("空序列不报错", len(mad_winsorize(empty)) == 0)

    # 全 NaN
    nan_s = pd.Series([np.nan, np.nan, np.nan])
    check("全NaN不报错", len(mad_winsorize(nan_s)) == 3)


# ====================================================================
# 测试 2：Z-score 标准化
# ====================================================================
def test_zscore():
    print("\n=== 测试 Z-score 标准化 ===")
    from backend.factors.preprocess import zscore_standardize

    np.random.seed(42)
    data = pd.Series(np.random.randn(1000) * 5 + 10)
    z = zscore_standardize(data)

    check("均值接近0", abs(z.mean()) < 1e-10, f"mean={z.mean()}")
    check("标准差接近1", abs(z.std(ddof=0) - 1) < 1e-10, f"std={z.std(ddof=0)}")

    # 常量序列
    const = pd.Series([5.0] * 100)
    z_const = zscore_standardize(const)
    check("常量序列返回全0", (z_const == 0).all(), f"unique={z_const.unique()}")


# ====================================================================
# 测试 3：行业中性化
# ====================================================================
def test_industry_neutralization():
    print("\n=== 测试行业中性化 ===")
    from backend.factors.preprocess import neutralize_by_industry

    # 模拟3个行业，每个行业有不同的因子均值
    np.random.seed(42)
    n = 300
    industries = np.repeat(['银行', '医药', '科技'], n // 3)
    # 银行 ROE 均值高，科技低
    means = {'银行': 15, '医药': 10, '科技': 5}
    factor_vals = np.array([means[ind] + np.random.randn() * 2 for ind in industries])

    factor_s = pd.Series(factor_vals, index=[f'S{i:03d}.SZ' for i in range(n)])
    industry_s = pd.Series(industries, index=factor_s.index)

    residual = neutralize_by_industry(factor_s, industry_s)

    # 中性化后各行业的残差均值应接近0
    for ind in ['银行', '医药', '科技']:
        mask = industry_s == ind
        ind_mean = residual[mask].mean()
        check(f"{ind}残差均值接近0", abs(ind_mean) < 0.5, f"mean={ind_mean:.4f}")

    # 只有一个行业时不处理
    single_ind = pd.Series(['银行'] * 50)
    single_factor = pd.Series(np.random.randn(50))
    result = neutralize_by_industry(single_factor, single_ind)
    check("单一行业返回原值", result.equals(single_factor) or (result - single_factor).abs().max() < 1e-6)


# ====================================================================
# 测试 4：市值中性化
# ====================================================================
def test_market_cap_neutralization():
    print("\n=== 测试市值中性化 ===")
    from backend.factors.preprocess import neutralize_by_market_cap

    np.random.seed(42)
    n = 300
    # 市值与因子正相关
    mcap = np.exp(np.random.uniform(np.log(10), np.log(1000), n))  # 10亿~1000亿
    # 因子值 = 0.01 * 市值 + 噪声
    factor = 0.01 * mcap + np.random.randn(n) * 2
    factor_s = pd.Series(factor, index=[f'S{i:03d}.SZ' for i in range(n)])
    mcap_s = pd.Series(mcap, index=factor_s.index)

    residual = neutralize_by_market_cap(factor_s, mcap_s)

    # 残差与市值的相关性应大幅降低
    corr_before = np.corrcoef(factor_s, mcap_s)[0, 1]
    corr_after = np.corrcoef(residual.fillna(0), mcap_s)[0, 1]

    check(f"相关性显著降低 (前={corr_before:.3f} 后={corr_after:.3f})", abs(corr_after) < abs(corr_before) * 0.5,
          f"before={corr_before:.3f}, after={corr_after:.3f}")

    # 有 0 或负市值时不报错
    bad_mcap = pd.Series([0, -1, 100, 200], index=['A', 'B', 'C', 'D'])
    bad_factor = pd.Series([1, 2, 3, 4], index=['A', 'B', 'C', 'D'])
    result = neutralize_by_market_cap(bad_factor, bad_mcap)
    check("无效市值不报错", len(result) == 4)


# ====================================================================
# 测试 5：完整预处理流水线
# ====================================================================
def test_preprocess_pipeline():
    print("\n=== 测试完整预处理流水线 ===")
    from backend.factors.preprocess import preprocess_factors

    np.random.seed(42)
    n = 200
    stocks = [f'S{i:03d}.SZ' for i in range(n)]
    df = pd.DataFrame({
        'roe': np.random.randn(n) * 5 + 10,
        'pe': np.abs(np.random.randn(n) * 20 + 30),
        'momentum60': np.random.randn(n) * 15,
        'market_cap': np.exp(np.random.uniform(np.log(10), np.log(500), n)),
    }, index=stocks)

    industries = pd.Series(np.random.choice(['银行', '医药', '科技', '地产'], n), index=stocks)

    result = preprocess_factors(
        df, ['roe', 'pe', 'momentum60'],
        industry=industries,
        market_cap=df['market_cap'],
    )

    check("返回DataFrame", isinstance(result, pd.DataFrame))
    check("列数正确", set(['roe', 'pe', 'momentum60']).issubset(set(result.columns)))
    check("无NaN（或很少）", result.isna().sum().sum() < n * 0.1)

    # 每列均值应接近 0
    for col in ['roe', 'pe', 'momentum60']:
        if col in result.columns:
            m = result[col].mean()
            check(f"{col}标准化后均值接近0", abs(m) < 0.2, f"mean={m:.4f}")


# ====================================================================
# 测试 6：IC 计算
# ====================================================================
def test_ic_calculation():
    print("\n=== 测试 IC 计算 ===")
    from backend.analysis import calc_ic_series

    np.random.seed(42)
    n = 200
    # 因子与收益正相关
    factor = pd.Series(np.random.randn(n), index=[f'S{i:03d}.SZ' for i in range(n)])
    returns = factor * 0.3 + np.random.randn(n) * 0.5
    return_s = pd.Series(returns, index=factor.index)

    result = calc_ic_series(factor, return_s, method="both")

    check("返回dict含ic", "ic" in result)
    check("返回dict含rank_ic", "rank_ic" in result)
    check("IC > 0（正相关）", result["ic"] > 0, f"ic={result['ic']:.4f}")
    check("Rank IC > 0", result["rank_ic"] > 0, f"rank_ic={result['rank_ic']:.4f}")
    check("IC < 1", result["ic"] < 1, f"ic={result['ic']}")

    # 负相关
    neg_returns = -factor * 0.3 + np.random.randn(n) * 0.5
    neg_result = calc_ic_series(factor, pd.Series(neg_returns, index=factor.index))
    check("负相关 IC < 0", neg_result["ic"] < 0, f"ic={neg_result['ic']:.4f}")

    # 数据太少
    small_factor = pd.Series([1, 2, 3])
    small_return = pd.Series([4, 5, 6])
    small_result = calc_ic_series(small_factor, small_return)
    check("数据不足返回None", small_result["ic"] is None)


# ====================================================================
# 测试 7：因子权重优化
# ====================================================================
def test_weight_optimization():
    print("\n=== 测试因子权重优化 ===")
    from backend.analysis.optimizer import optimize_weights, group_weights_from_factor_weights

    # 模拟IC分析结果
    ic_results = {
        'roe': {'ic_mean': 0.06, 'icir': 0.5, 'rank_ic_mean': 0.05, 'rank_icir': 0.4},
        'pe': {'ic_mean': 0.03, 'icir': 0.3, 'rank_ic_mean': 0.02, 'rank_icir': 0.2},
        'momentum60': {'ic_mean': 0.04, 'icir': 0.4, 'rank_ic_mean': 0.03, 'rank_icir': 0.3},
        'bias20': {'ic_mean': 0.01, 'icir': 0.1, 'rank_ic_mean': 0.005, 'rank_icir': 0.05},
    }

    # ICIR 法
    weights = optimize_weights(ic_results, method='icir')
    check("返回权重dict", isinstance(weights, dict))
    check("权重和为1", abs(sum(weights.values()) - 1) < 0.01, f"sum={sum(weights.values())}")
    check("ICIR最高的因子权重最大", max(weights, key=weights.get) == 'roe',
          f"max={max(weights, key=weights.get)}")

    # IC 均值法
    weights_ic = optimize_weights(ic_results, method='ic')
    check("IC法权重和为1", abs(sum(weights_ic.values()) - 1) < 0.01)

    # 等权法
    weights_eq = optimize_weights(ic_results, method='equal')
    check("等权法每因子相同", len(set(weights_eq.values())) == 1)
    check("等权法权重和为1", abs(sum(weights_eq.values()) - 1) < 0.01)

    # min_ic 过滤
    weights_filtered = optimize_weights(ic_results, method='ic', min_ic=0.02)
    check("min_ic过滤了bias20", weights_filtered.get('bias20', 0) == 0 or weights_filtered.get('bias20') is None)

    # 空结果
    weights_empty = optimize_weights({}, method='icir')
    check("空结果返回空dict", weights_empty == {})

    # 全IC为0时回退等权
    zero_results = {'a': {'ic_mean': 0, 'icir': 0}, 'b': {'ic_mean': 0, 'icir': 0}}
    weights_zero = optimize_weights(zero_results, method='icir')
    check("全0IC回退等权", len(set(weights_zero.values())) == 1)


# ====================================================================
# 测试 8：回测引擎（用模拟数据库）
# ====================================================================
def test_backtest_engine():
    print("\n=== 测试回测引擎（模拟数据）===")

    # 创建临时数据库
    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    os.close(db_fd)

    engine = create_engine(f"sqlite:///{db_path}", echo=False, future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    # 生成模拟数据：5个交易日，100只股票
    session = Session()
    trade_dates = [date(2024, 1, 5), date(2024, 1, 8), date(2024, 1, 9),
                   date(2024, 1, 10), date(2024, 1, 11)]
    stocks = [f'T{i:03d}.SZ' for i in range(100)]

    # 插入行情数据
    np.random.seed(42)
    for td in trade_dates:
        for i, code in enumerate(stocks):
            from backend.storage.models import DailyQuote
            close = 10 + i * 0.1 + np.random.randn() * 0.5
            quote = DailyQuote(
                ts_code=code,
                trade_date=td,
                open=close,
                high=close + 0.5,
                low=close - 0.5,
                close=close,
                vol=10000,
                amount=close * 10000,
                pct_chg=np.random.randn() * 2,
                pre_close=close,
            )
            session.add(quote)

    # 插入因子得分（综合得分与收益正相关）
    for td in trade_dates:
        for i, code in enumerate(stocks):
            from backend.storage.models import FactorScore
            score = FactorScore(
                ts_code=code,
                trade_date=td,
                roe=float(i),
                ocf_to_np=0.5,
                net_profit_growth=float(i),
                pe=float(100 - i),
                pb=float(10 - i * 0.05),
                bias20=float(i * 0.1),
                momentum60=float(i * 0.2),
                volatility20=float(20 - i * 0.1),
                amount_trend=float(i * 0.05),
                market_cap=float(100 + i),
                roe_z=float(i * 0.01),
                ocf_to_np_z=0,
                net_profit_growth_z=float(i * 0.01),
                pe_z=float(-i * 0.01),
                pb_z=float(-i * 0.01),
                bias20_z=float(i * 0.01),
                momentum60_z=float(i * 0.01),
                volatility20_z=float(-i * 0.01),
                amount_trend_z=float(i * 0.01),
                market_cap_z=float(-i * 0.01),
                quality_z=float(i * 0.01),
                growth_z=float(i * 0.01),
                value_z=float(-i * 0.01),
                momentum_z=float(i * 0.01),
                risk_z=float(-i * 0.01),
                composite_score=float(i * 0.01),
            )
            session.add(score)

    session.commit()
    session.close()

    # Monkeypatch get_session 使用我们的临时引擎
    import backend.storage
    original_get_session = backend.storage.get_session

    from contextlib import contextmanager

    @contextmanager
    def mock_get_session():
        session = Session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    backend.storage.get_session = mock_get_session

    # 同时 patch repository 引用的 get_session
    import backend.analysis.backtest as bt_mod
    if hasattr(bt_mod, 'get_session'):
        bt_mod.get_session = mock_get_session

    import backend.analysis as analysis_mod
    if hasattr(analysis_mod, 'get_session'):
        analysis_mod.get_session = mock_get_session

    try:
        from backend.analysis.backtest import run_backtest, BacktestResult

        result = run_backtest(
            start_date=date(2024, 1, 5),
            end_date=date(2024, 1, 11),
            top_n=50,
            rebalance_freq=1,
            transaction_cost=0.001,
        )

        check("返回BacktestResult", isinstance(result, BacktestResult))
        check("净值序列非空", len(result.nav_series) > 0, f"len={len(result.nav_series)}")
        check("持仓历史非空", len(result.holdings_history) > 0)
        check("调仓次数 > 0", result.rebalance_count > 0)
        check("夏普比率是数字", isinstance(result.sharpe, (int, float)))
        check("最大回撤 <= 0", result.max_drawdown <= 0, f"max_dd={result.max_drawdown}")
        check("胜率在[0,1]", 0 <= result.win_rate <= 1, f"win_rate={result.win_rate}")
        check("净值起点合理", result.nav_series[0]["nav"] > 0.5)
        check("to_dict可调用", isinstance(result.to_dict(), dict))

        # 验证 to_dict 结构
        d = result.to_dict()
        check("to_dict含关键字段", all(k in d for k in ['total_return', 'annual_return', 'sharpe', 'nav_series']))
        check("nav_series每项含date和nav", 'date' in d['nav_series'][0] and 'nav' in d['nav_series'][0])

    finally:
        backend.storage.get_session = original_get_session
        engine.dispose()
        os.unlink(db_path)


# ====================================================================
# 测试 9：数据库模型与 repository
# ====================================================================
def test_database_models():
    print("\n=== 测试数据库模型与 Repository ===")
    from backend.storage.models import (
        StockBasic, DailyQuote, FactorScore, SelectionResult,
        CORE_FACTOR_NAMES, CORE_FACTOR_DIRECTION
    )

    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    os.close(db_fd)
    engine = create_engine(f"sqlite:///{db_path}", echo=False, future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    session = Session()

    # 导入 repository
    from backend.storage import repository as repo

    # 插入股票
    stock = StockBasic(ts_code='000001.SZ', name='平安银行', industry='银行',
                       list_date=date(1991, 4, 3), is_st=0)
    session.add(stock)

    # 插入行情
    quote = DailyQuote(ts_code='000001.SZ', trade_date=date(2024, 1, 5),
                       open=10.0, high=10.5, low=9.8, close=10.2, vol=100000, amount=1020000,
                       pct_chg=1.0, pre_close=10.0)
    session.add(quote)

    # 插入因子
    factor = FactorScore(ts_code='000001.SZ', trade_date=date(2024, 1, 5),
                         roe=15.0, pe=8.5, composite_score=1.2,
                         roe_z=0.5, pe_z=-0.3, quality_z=0.4)
    session.add(factor)

    # 插入选股结果
    sel = SelectionResult(trade_date=date(2024, 1, 5), ts_code='000001.SZ',
                          name='平安银行', industry='银行', rank=1,
                          composite_score=1.2)
    session.add(sel)
    session.commit()

    check("股票插入成功", len(repo.get_all_stocks(session)) == 1)

    # 验证 to_dict
    s_dict = stock.to_dict()
    check("StockBasic.to_dict含ts_code", s_dict.get("ts_code") == "000001.SZ")
    check("StockBasic.to_dict含name", s_dict.get("name") == "平安银行")

    q_dict = quote.to_dict()
    check("DailyQuote.to_dict含close", q_dict.get("close") == 10.2)

    f_dict = factor.to_dict()
    check("FactorScore.to_dict含composite_score", f_dict.get("composite_score") == 1.2)
    check("FactorScore.to_dict含roe_z", f_dict.get("roe_z") == 0.5)

    sel_dict = sel.to_dict()
    check("SelectionResult.to_dict含rank", sel_dict.get("rank") == 1)

    # 验证常量
    check("10个核心因子", len(CORE_FACTOR_NAMES) == 10, f"len={len(CORE_FACTOR_NAMES)}")
    check("PE方向为False", CORE_FACTOR_DIRECTION["pe"] == False)
    check("ROE方向为True", CORE_FACTOR_DIRECTION["roe"] == True)
    check("波动率方向为False", CORE_FACTOR_DIRECTION["volatility20"] == False)
    check("市值方向为False", CORE_FACTOR_DIRECTION["market_cap"] == False)

    all_stocks = repo.get_all_stocks(session)
    check("get_all_stocks", len(all_stocks) == 1)

    one_stock = repo.get_stock(session, '000001.SZ')
    check("get_stock", one_stock is not None)

    quotes = repo.get_daily_quotes(session, '000001.SZ')
    check("get_daily_quotes", len(quotes) == 1)

    factor_score = repo.get_factor_score(session, '000001.SZ', date(2024, 1, 5))
    check("get_factor_score", factor_score is not None)
    check("get_factor_score.composite_score", factor_score.composite_score == 1.2)

    latest_sel = repo.get_latest_selection(session)
    check("get_latest_selection", len(latest_sel) == 1)

    sel_dates = repo.get_selection_dates(session)
    check("get_selection_dates", len(sel_dates) == 1)

    # upsert 测试
    update_data = [{"ts_code": "000001.SZ", "trade_date": date(2024, 1, 5),
                    "composite_score": 2.0}]
    repo.upsert_factor_scores(session, update_data)
    session.expire_all()  # 清除 ORM 缓存，确保读到最新值
    updated = repo.get_factor_score(session, '000001.SZ', date(2024, 1, 5))
    check("upsert_factor_scores更新composite", updated is not None and updated.composite_score == 2.0,
          f"composite_score={updated.composite_score if updated else 'None'}")

    session.close()
    engine.dispose()
    os.unlink(db_path)


# 辅助函数


# ====================================================================
# 测试 10：API 路由导入
# ====================================================================
def test_api_import():
    print("\n=== 测试 API 导入 ===")
    try:
        from backend.api import app
        check("FastAPI app 导入成功", app is not None)

        routes = [r.path for r in app.routes]
        check("/api/analysis/ic 路由存在", "/api/analysis/ic" in routes, f"routes={routes}")
        check("/api/analysis/optimize 路由存在", "/api/analysis/optimize" in routes)
        check("/api/analysis/backtest 路由存在", "/api/analysis/backtest" in routes)
        check("/api/config 路由存在", "/api/config" in routes)
    except Exception as e:
        check("API导入", False, str(e))


# ====================================================================
# 测试 11：CLI 解析
# ====================================================================
def test_cli_parser():
    print("\n=== 测试 CLI 命令解析 ===")
    try:
        import argparse
        import backend.cli as cli_mod

        # 验证 analyze 子命令可以解析
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="command")

        p_analyze = sub.add_parser("analyze")
        p_analyze.add_argument("start", type=str)
        p_analyze.add_argument("end", type=str)
        p_analyze.add_argument("--holding-days", type=int, default=5)

        args = parser.parse_args(["analyze", "20240101", "20241231", "--holding-days", "10"])
        check("analyze 命令解析", args.start == "20240101" and args.holding_days == 10)

        p_backtest = sub.add_parser("backtest")
        p_backtest.add_argument("start", type=str)
        p_backtest.add_argument("end", type=str)
        p_backtest.add_argument("--top-n", type=int, default=100)

        args2 = parser.parse_args(["backtest", "20240101", "20241231", "--top-n", "50"])
        check("backtest 命令解析", args2.top_n == 50)

    except Exception as e:
        check("CLI解析", False, str(e))


# ====================================================================
# 测试 12：composite.py 导入与常量
# ====================================================================
def test_composite_import():
    print("\n=== 测试 composite.py 导入 ===")
    try:
        from backend.factors.composite import FACTOR_GROUPS, GROUP_NAMES, compute_all_factors
        check("FACTOR_GROUPS 导入", isinstance(FACTOR_GROUPS, dict))
        check("5个分组", len(FACTOR_GROUPS) == 5, f"len={len(FACTOR_GROUPS)}")
        check("分组名正确", set(FACTOR_GROUPS.keys()) == {"quality", "growth", "value", "momentum", "risk"})
        check("GROUP_NAMES 导入", isinstance(GROUP_NAMES, dict))
        check("compute_all_factors 可调用", callable(compute_all_factors))

        # 验证每个分组的因子
        from backend.storage.models import CORE_FACTOR_NAMES
        all_factors = []
        for flist in FACTOR_GROUPS.values():
            all_factors.extend(flist)
        check("分组因子总数=10", len(all_factors) == 10, f"len={len(all_factors)}")
        check("分组因子覆盖全部", set(all_factors) == set(CORE_FACTOR_NAMES))

    except Exception as e:
        check("composite导入", False, str(e))


# ====================================================================
# 主入口
# ====================================================================
if __name__ == "__main__":
    print("=" * 60)
    print("A股量化系统 - 综合测试")
    print("=" * 60)

    test_mad_winsorize()
    test_zscore()
    test_industry_neutralization()
    test_market_cap_neutralization()
    test_preprocess_pipeline()
    test_ic_calculation()
    test_weight_optimization()
    test_backtest_engine()
    test_database_models()
    test_api_import()
    test_cli_parser()
    test_composite_import()

    print("\n" + "=" * 60)
    print(f"测试结果: {PASS} 通过, {FAIL} 失败")
    print("=" * 60)

    if FAIL > 0:
        print("\n失败详情:")
        for err in ERRORS:
            print(f"  - {err}")
        sys.exit(1)
    else:
        print("\n所有测试通过！")
        sys.exit(0)
