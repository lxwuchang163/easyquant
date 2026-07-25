"""数据抓取与因子计算正确性测试

分两部分：
A. 数据抓取与存储：用 Mock tushare 客户端，模拟 API 返回数据，验证抓取→转换→入库全流程
B. 因子计算公式正确性：用手工构造的已知数据验证每个因子公式

运行: python tests/test_data_and_factors.py
"""
import sys
import os
import tempfile
import numpy as np
import pandas as pd
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch, MagicMock

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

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
# Part A: 数据抓取与存储测试
# ====================================================================

def test_stock_basic_fetch_and_store():
    """测试股票基本信息抓取与存储"""
    print("\n=== A1: 股票基本信息抓取与存储 ===")
    from backend.fetcher import data_fetcher
    from backend.storage.models import Base, StockBasic
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    # Mock tushare 返回数据
    mock_df = pd.DataFrame([
        {"ts_code": "000001.SZ", "symbol": "000001", "name": "平安银行", "area": "深圳",
         "industry": "银行", "list_date": "19910403"},
        {"ts_code": "000002.SZ", "symbol": "000002", "name": "万科A", "area": "深圳",
         "industry": "房地产", "list_date": "19910129"},
        {"ts_code": "600519.SH", "symbol": "600519", "name": "贵州茅台", "area": "遵义",
         "industry": "白酒", "list_date": "20010827"},
        {"ts_code": "000005.SZ", "symbol": "000005", "name": "ST星源", "area": "深圳",
         "industry": "环保", "list_date": "19901210"},
    ])

    mock_client = MagicMock()
    mock_client.stock_basic.return_value = mock_df

    with patch("backend.fetcher.data_fetcher.get_client", return_value=mock_client):
        stocks = data_fetcher.fetch_stock_basic()

    check("抓取4条股票", len(stocks) == 4, f"len={len(stocks)}")
    check("ts_code正确", stocks[0]["ts_code"] == "000001.SZ")
    check("name正确", stocks[0]["name"] == "平安银行")
    check("industry正确", stocks[0]["industry"] == "银行")
    check("list_date转date对象", stocks[0]["list_date"] == date(1991, 4, 3),
          f"list_date={stocks[0]['list_date']}")
    check("ST标记正确", stocks[3]["is_st"] == 1, f"is_st={stocks[3]['is_st']}")
    check("非ST标记正确", stocks[0]["is_st"] == 0)

    # 测试入库
    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    os.close(db_fd)
    engine = create_engine(f"sqlite:///{db_path}", echo=False, future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    session = Session()

    from backend.storage import repository as repo
    count = repo.upsert_stocks(session, stocks)
    session.commit()
    check("入库4条", count == 4)

    all_stocks = repo.get_all_stocks(session)
    check("读取4条", len(all_stocks) == 4)
    check("查到平安银行", any(s.ts_code == "000001.SZ" and s.name == "平安银行" for s in all_stocks))

    # 测试 upsert 更新
    update = [{"ts_code": "000001.SZ", "name": "平安银行(更新)", "industry": "银行II",
               "list_date": date(1991, 4, 3), "is_st": 0}]
    repo.upsert_stocks(session, update)
    session.commit()
    updated = repo.get_stock(session, "000001.SZ")
    check("upsert更新名称", updated.name == "平安银行(更新)", f"name={updated.name}")

    session.close()
    engine.dispose()
    os.unlink(db_path)


def test_daily_quotes_fetch_and_store():
    """测试日线行情抓取与存储"""
    print("\n=== A2: 日线行情抓取与存储 ===")
    from backend.fetcher import data_fetcher
    from backend.storage.models import Base, DailyQuote
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    # Mock tushare daily 返回
    mock_daily_df = pd.DataFrame([
        {"ts_code": "000001.SZ", "trade_date": "20240105", "open": 10.0,
         "high": 10.5, "low": 9.8, "close": 10.2, "vol": 1000000,
         "amount": 10200000, "pct_chg": 2.0, "pre_close": 10.0},
        {"ts_code": "600519.SH", "trade_date": "20240105", "open": 1700.0,
         "high": 1750.0, "low": 1690.0, "close": 1740.0, "vol": 50000,
         "amount": 87000000, "pct_chg": 2.4, "pre_close": 1700.0},
    ])

    # Mock adj_factor 返回（复权因子 1.0 表示不调整）
    mock_adj_df = pd.DataFrame([
        {"ts_code": "000001.SZ", "trade_date": "20240105", "adj_factor": 1.0},
        {"ts_code": "600519.SH", "trade_date": "20240105", "adj_factor": 1.0},
    ])

    mock_client = MagicMock()
    mock_client.daily.return_value = mock_daily_df
    mock_client.adj_factor.return_value = mock_adj_df

    with patch("backend.fetcher.data_fetcher.get_client", return_value=mock_client):
        quotes = data_fetcher.fetch_daily_quotes(date(2024, 1, 5), adj="qfq")

    check("抓取2条行情", len(quotes) == 2, f"len={len(quotes)}")
    check("ts_code正确", quotes[0]["ts_code"] == "000001.SZ")
    check("trade_date转date", quotes[0]["trade_date"] == date(2024, 1, 5),
          f"trade_date={quotes[0]['trade_date']}")
    check("close正确", quotes[0]["close"] == 10.2, f"close={quotes[0]['close']}")
    check("vol正确", quotes[0]["vol"] == 1000000, f"vol={quotes[0]['vol']}")
    check("pct_chg正确", quotes[0]["pct_chg"] == 2.0, f"pct_chg={quotes[0]['pct_chg']}")
    check("pre_close正确", quotes[0]["pre_close"] == 10.0, f"pre_close={quotes[0]['pre_close']}")

    # 测试复权因子 != 1 的情况
    mock_adj_df2 = pd.DataFrame([
        {"ts_code": "000001.SZ", "trade_date": "20240105", "adj_factor": 2.0},
        {"ts_code": "600519.SH", "trade_date": "20240105", "adj_factor": 1.5},
    ])
    mock_client2 = MagicMock()
    mock_client2.daily.return_value = mock_daily_df
    mock_client2.adj_factor.return_value = mock_adj_df2

    with patch("backend.fetcher.data_fetcher.get_client", return_value=mock_client2):
        quotes_adj = data_fetcher.fetch_daily_quotes(date(2024, 1, 5), adj="qfq")

    # close 应 = 原 close * adj_factor
    check("复权close正确", quotes_adj[0]["close"] == 20.4, f"close={quotes_adj[0]['close']}")
    check("复权high正确", quotes_adj[0]["high"] == 21.0, f"high={quotes_adj[0]['high']}")
    check("复权open正确", quotes_adj[0]["open"] == 20.0, f"open={quotes_adj[0]['open']}")

    # 测试入库
    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    os.close(db_fd)
    engine = create_engine(f"sqlite:///{db_path}", echo=False, future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    session = Session()

    from backend.storage import repository as repo
    count = repo.upsert_daily_quotes(session, quotes)
    session.commit()
    check("入库2条", count == 2)

    db_quotes = repo.get_daily_quotes(session, "000001.SZ")
    check("读取1条", len(db_quotes) == 1)
    check("close值匹配", db_quotes[0].close == 10.2)
    check("vol值匹配", db_quotes[0].vol == 1000000)

    # 测试 upsert 覆盖
    update_quotes = [{"ts_code": "000001.SZ", "trade_date": date(2024, 1, 5),
                     "open": 10.1, "high": 10.6, "low": 9.9, "close": 10.3,
                     "vol": 1100000, "amount": 11300000, "pct_chg": 3.0, "pre_close": 10.0}]
    repo.upsert_daily_quotes(session, update_quotes)
    session.commit()
    session.expire_all()
    updated_q = repo.get_daily_quotes(session, "000001.SZ")
    check("upsert覆盖close", updated_q[0].close == 10.3, f"close={updated_q[0].close}")

    session.close()
    engine.dispose()
    os.unlink(db_path)


def test_daily_basic_fetch():
    """测试每日指标(PE/PB/市值)抓取"""
    print("\n=== A3: 每日指标抓取 ===")
    from backend.fetcher import data_fetcher

    mock_df = pd.DataFrame([
        {"ts_code": "000001.SZ", "pe": 5.5, "pb": 0.6, "total_mv": 25000000,
         "turnover_rate": 1.2, "volume_ratio": 0.8},
        {"ts_code": "600519.SH", "pe": 30.0, "pb": 10.0, "total_mv": 220000000,
         "turnover_rate": 0.5, "volume_ratio": 1.1},
    ])

    mock_client = MagicMock()
    mock_client.daily_basic.return_value = mock_df

    with patch("backend.fetcher.data_fetcher.get_client", return_value=mock_client):
        result = data_fetcher.fetch_daily_basic(date(2024, 1, 5))

    check("返回2只股票", len(result) == 2, f"len={len(result)}")
    check("含000001.SZ", "000001.SZ" in result)
    check("PE正确", result["000001.SZ"]["pe"] == 5.5, f"pe={result['000001.SZ']['pe']}")
    check("PB正确", result["000001.SZ"]["pb"] == 0.6)
    check("total_mv正确", result["000001.SZ"]["total_mv"] == 25000000)
    check("茅台PE正确", result["600519.SH"]["pe"] == 30.0)
    check("茅台市值正确", result["600519.SH"]["total_mv"] == 220000000)

    # 测试空数据
    mock_client2 = MagicMock()
    mock_client2.daily_basic.return_value = pd.DataFrame()
    with patch("backend.fetcher.data_fetcher.get_client", return_value=mock_client2):
        empty_result = data_fetcher.fetch_daily_basic(date(2024, 1, 5))
    check("空数据返回空dict", empty_result == {})

    # 测试异常不崩溃
    mock_client3 = MagicMock()
    mock_client3.daily_basic.side_effect = Exception("API Error")
    with patch("backend.fetcher.data_fetcher.get_client", return_value=mock_client3):
        error_result = data_fetcher.fetch_daily_basic(date(2024, 1, 5))
    check("异常返回空dict", error_result == {})


def test_financial_data_fetch():
    """测试财务数据抓取"""
    print("\n=== A4: 财务数据抓取 ===")
    from backend.fetcher import data_fetcher

    # Mock fina_indicator 返回
    mock_fina_df = pd.DataFrame([{
        "ts_code": "000001.SZ",
        "roe": 12.5,
        "grossprofit_margin": 40.0,
        "ocfps": 2.0,
        "eps": 1.5,
        "profit_yoy": 15.0,
    }])

    # Mock balancesheet 返回
    mock_bal_df = pd.DataFrame([{
        "ts_code": "000001.SZ",
        "total_assets": 500000000000,
        "total_liab": 400000000000,
    }])

    mock_client = MagicMock()
    mock_client.fina_indicator.return_value = mock_fina_df
    mock_client.balancesheet.return_value = mock_bal_df

    with patch("backend.fetcher.data_fetcher.get_client", return_value=mock_client):
        with patch("time.sleep"):  # 跳过 API 间隔
            result = data_fetcher.fetch_financial_data("000001.SZ")

    check("ROE正确", result["roe"] == 12.5, f"roe={result['roe']}")
    check("OCF/NP正确(2.0/1.5)", abs(result["ocf_to_np"] - 2.0/1.5) < 0.001,
          f"ocf_to_np={result['ocf_to_np']}")
    check("净利增长正确", result["net_profit_growth"] == 15.0,
          f"growth={result['net_profit_growth']}")
    check("资产负债率正确(80%)", abs(result["debt_ratio"] - 80.0) < 0.01,
          f"debt_ratio={result['debt_ratio']}")

    # 测试 eps=0 的情况
    mock_fina_df2 = pd.DataFrame([{
        "ts_code": "000001.SZ", "roe": 10.0, "grossprofit_margin": 30.0,
        "ocfps": 1.0, "eps": 0, "profit_yoy": 5.0,
    }])
    mock_client2 = MagicMock()
    mock_client2.fina_indicator.return_value = mock_fina_df2
    mock_client2.balancesheet.return_value = pd.DataFrame()
    with patch("backend.fetcher.data_fetcher.get_client", return_value=mock_client2):
        with patch("time.sleep"):
            result2 = data_fetcher.fetch_financial_data("000001.SZ")
    check("eps=0时ocf_to_np为None", result2["ocf_to_np"] is None,
          f"ocf_to_np={result2['ocf_to_np']}")

    # 测试空数据
    mock_client3 = MagicMock()
    mock_client3.fina_indicator.return_value = pd.DataFrame()
    mock_client3.balancesheet.return_value = pd.DataFrame()
    with patch("backend.fetcher.data_fetcher.get_client", return_value=mock_client3):
        with patch("time.sleep"):
            result3 = data_fetcher.fetch_financial_data("000001.SZ")
    check("空数据ROE为None", result3["roe"] is None)


def test_date_parsing():
    """测试日期解析函数"""
    print("\n=== A5: 日期解析 ===")
    from backend.fetcher.data_fetcher import _to_date, _fmt_tushare_date

    # YYYYMMDD 格式
    check("8位日期解析", _to_date("20240105") == date(2024, 1, 5))
    # ISO 格式
    check("ISO日期解析", _to_date("2024-01-05") == date(2024, 1, 5))
    check("带T的日期解析", _to_date("2024-01-05T00:00:00") == date(2024, 1, 5))
    # date 对象
    d = date(2024, 1, 5)
    check("date对象直接返回", _to_date(d) == d)
    # 格式化
    check("格式化为tushare日期", _fmt_tushare_date(date(2024, 1, 5)) == "20240105")


# ====================================================================
# Part B: 因子计算公式正确性测试
# ====================================================================

def test_bias_calculation():
    """测试 BIAS20 乖离率计算"""
    print("\n=== B1: BIAS20 乖离率 ===")
    from backend.factors.technical import calc_bias

    # 手工构造：20日均线 = 均值，BIAS = (close - MA) / MA * 100
    closes = pd.Series(list(range(20, 40)), dtype=float)  # 20,21,...,39
    bias = calc_bias(closes, period=20)
    last_bias = float(bias.iloc[-1])

    # MA20 = mean(20..39) = 29.5
    # close = 39
    # BIAS = (39 - 29.5) / 29.5 * 100 = 32.2034
    expected = (39 - 29.5) / 29.5 * 100
    check("BIAS值正确", abs(last_bias - expected) < 0.01,
          f"got={last_bias:.4f}, expected={expected:.4f}")

    # 价格在均线之上 → BIAS > 0
    check("BIAS > 0（价格在均线上方）", last_bias > 0)

    # 价格在均线下方 → BIAS < 0
    falling = pd.Series(list(range(40, 20, -1)), dtype=float)  # 40,39,...,21
    bias_fall = calc_bias(falling, period=20)
    check("BIAS < 0（价格在均线下方）", float(bias_fall.iloc[-1]) < 0)

    # 数据不足 → NaN
    short = pd.Series([1, 2, 3], dtype=float)
    bias_short = calc_bias(short, period=20)
    check("数据不足返回NaN", pd.isna(bias_short.iloc[-1]))


def test_momentum_calculation():
    """测试 60 日动量计算"""
    print("\n=== B2: 60日动量 ===")
    from backend.factors.technical import calc_momentum

    # 前5天 close=10，之后60天从10涨到15
    # momentum60 在最后一天 = close[-1]/close[-61] = 15/10
    closes = pd.Series([10.0] * 5 + list(np.linspace(10, 15, 60)), dtype=float)
    mom = calc_momentum(closes, period=60)
    last_mom = float(mom.iloc[-1])

    # 60天前 close = 10, 现在 close = 15
    # 动量 = (15/10 - 1) * 100 = 50%
    expected = (15 / 10 - 1) * 100
    check("动量值正确(50%)", abs(last_mom - expected) < 0.1,
          f"got={last_mom:.4f}, expected={expected:.4f}")

    # 下跌动量为负
    falling = pd.Series(np.linspace(15, 10, 65), dtype=float)
    mom_fall = calc_momentum(falling, period=60)
    check("下跌动量为负", float(mom_fall.iloc[-1]) < 0)

    # 数据不足 → NaN
    short = pd.Series([1, 2, 3], dtype=float)
    check("数据不足返回NaN", pd.isna(calc_momentum(short, period=60).iloc[-1]))


def test_volatility_calculation():
    """测试 20 日波动率计算"""
    print("\n=== B3: 20日波动率 ===")
    from backend.factors.technical import calc_volatility

    # 构造固定收益率序列
    pct = pd.Series([1.0] * 25)  # 每天涨 1%
    vol = calc_volatility(pct, period=20)
    last_vol = float(vol.iloc[-1])

    # 常量序列的 std = 0
    check("常量序列波动率为0", last_vol == 0, f"vol={last_vol}")

    # 构造交替涨跌序列
    alternating = pd.Series([1.0, -1.0] * 15)
    vol_alt = calc_volatility(alternating, period=20)
    last_vol_alt = float(vol_alt.iloc[-1])
    check("交替序列波动率 > 0", last_vol_alt > 0, f"vol={last_vol_alt}")

    # 手算验证：std([1,-1,...] * 10, ddof=1) = sqrt(20/19) ≈ 1.0260
    expected_vol = np.sqrt(20 / 19)
    check("交替序列波动率≈1.026", abs(last_vol_alt - expected_vol) < 0.01,
          f"got={last_vol_alt:.4f}, expected={expected_vol:.4f}")

    # 数据不足
    check("数据不足返回NaN", pd.isna(calc_volatility(pd.Series([1, 2]), period=20).iloc[-1]))


def test_amount_trend_calculation():
    """测试成交额趋势计算"""
    print("\n=== B4: 成交额趋势 ===")
    from backend.factors.technical import calc_amount_trend

    # 构造 25 天数据，前 20 天 amount=1000，后 5 天 amount=2000
    amounts = pd.Series([1000.0] * 20 + [2000.0] * 5)
    trend = calc_amount_trend(amounts, short=5, long=20)
    last_trend = float(trend.iloc[-1])

    # MA5 = mean(2000 * 5) = 2000
    # MA20 = mean(1000*15 + 2000*5) = (15000+10000)/20 = 1250
    # trend = 2000 / 1250 = 1.6
    expected = 2000 / 1250
    check("成交额趋势值正确", abs(last_trend - expected) < 0.01,
          f"got={last_trend:.4f}, expected={expected:.4f}")

    # 放量 → trend > 1
    check("放量时 trend > 1", last_trend > 1)

    # 缩量 → trend < 1
    shrink = pd.Series([2000.0] * 20 + [1000.0] * 5)
    trend_shrink = calc_amount_trend(shrink, short=5, long=20)
    check("缩量时 trend < 1", float(trend_shrink.iloc[-1]) < 1)

    # 数据不足
    check("数据不足返回NaN", pd.isna(calc_amount_trend(pd.Series([1, 2]), short=5, long=20).iloc[-1]))


def test_technical_factors_integration():
    """测试技术因子整合函数"""
    print("\n=== B5: 技术因子整合函数 ===")
    from backend.factors.technical import compute_technical_factors

    # 构造 90 天数据（满足所有因子最小数据要求）
    np.random.seed(42)
    n = 90
    df = pd.DataFrame({
        "close": np.cumsum(np.random.randn(n) * 0.5) + 10,
        "pct_chg": np.random.randn(n) * 2,
        "amount": np.random.rand(n) * 1000000 + 500000,
    })

    result = compute_technical_factors(df)
    check("返回dict", isinstance(result, dict))
    check("含bias20", "bias20" in result)
    check("含momentum60", "momentum60" in result)
    check("含volatility20", "volatility20" in result)
    check("含amount_trend", "amount_trend" in result)
    check("bias20是数字", isinstance(result["bias20"], (int, float)))
    check("momentum60是数字", isinstance(result["momentum60"], (int, float)))

    # 数据不足
    short_df = pd.DataFrame({
        "close": [10, 11, 12],
        "pct_chg": [1, 1, 1],
        "amount": [1000, 2000, 3000],
    })
    check("数据不足返回None", compute_technical_factors(short_df) is None)

    # 最后一行 NaN 不影响
    df_nan = df.copy()
    df_nan.loc[df_nan.index[-1], "close"] = np.nan
    result_nan = compute_technical_factors(df_nan)
    # 最后一行 NaN 时返回 0（根据代码逻辑）
    check("NaN行返回0而非崩溃", result_nan is not None)


def test_quality_factors():
    """测试质量因子计算"""
    print("\n=== B6: 质量因子计算 ===")
    from backend.factors.quality import compute_quality_factors

    # 正常数据
    financial = {
        "roe": 15.5,
        "ocf_to_np": 1.2,
        "net_profit_growth": 25.0,
    }
    result = compute_quality_factors(financial)
    check("ROE正确", result["roe"] == 15.5, f"roe={result['roe']}")
    check("OCF/NP正确", result["ocf_to_np"] == 1.2)
    check("净利增长正确", result["net_profit_growth"] == 25.0)

    # OCF/NP 截断测试
    high_ocf = compute_quality_factors({"roe": 10, "ocf_to_np": 10, "net_profit_growth": 0})
    check("OCF/NP截断到5", high_ocf["ocf_to_np"] == 5, f"ocf={high_ocf['ocf_to_np']}")

    neg_ocf = compute_quality_factors({"roe": 10, "ocf_to_np": -10, "net_profit_growth": 0})
    check("OCF/NP截断到-5", neg_ocf["ocf_to_np"] == -5, f"ocf={neg_ocf['ocf_to_np']}")

    # 净利增长截断
    high_growth = compute_quality_factors({"roe": 10, "ocf_to_np": 0.5, "net_profit_growth": 300})
    check("净利增长截断到200", high_growth["net_profit_growth"] == 200,
          f"growth={high_growth['net_profit_growth']}")

    neg_growth = compute_quality_factors({"roe": 10, "ocf_to_np": 0.5, "net_profit_growth": -200})
    check("净利增长截断到-100", neg_growth["net_profit_growth"] == -100,
          f"growth={neg_growth['net_profit_growth']}")

    # 缺失 OCF/NP → 默认 0.5
    no_ocf = compute_quality_factors({"roe": 10, "net_profit_growth": 5})
    check("缺失OCF默认0.5", no_ocf["ocf_to_np"] == 0.5)

    # 缺失增长 → 默认 0
    no_growth = compute_quality_factors({"roe": 10, "ocf_to_np": 0.5})
    check("缺失增长默认0", no_growth["net_profit_growth"] == 0)

    # ROE 为 None → 返回 None
    no_roe = compute_quality_factors({"ocf_to_np": 0.5})
    check("缺失ROE返回None", no_roe is None)

    # 空字典
    check("空字典返回None", compute_quality_factors({}) is None)
    check("None返回None", compute_quality_factors(None) is None)


def test_value_factors():
    """测试估值因子计算"""
    print("\n=== B7: 估值因子计算 ===")
    from backend.factors.value import compute_value_factors, compute_market_cap_factor

    # 正常数据
    result = compute_value_factors({"pe": 15.5, "pb": 2.3})
    check("PE正确", result["pe"] == 15.5, f"pe={result['pe']}")
    check("PB正确", result["pb"] == 2.3)

    # PE <= 0 → 999
    neg_pe = compute_value_factors({"pe": -5, "pb": 1.0})
    check("负PE设为999", neg_pe["pe"] == 999.0, f"pe={neg_pe['pe']}")

    # PE = 0 → 999
    zero_pe = compute_value_factors({"pe": 0, "pb": 1.0})
    check("零PE设为999", zero_pe["pe"] == 999.0)

    # PE 过大 → 截断到 500
    huge_pe = compute_value_factors({"pe": 1000, "pb": 1.0})
    check("PE截断到500", huge_pe["pe"] == 500, f"pe={huge_pe['pe']}")

    # PB <= 0 → 999
    neg_pb = compute_value_factors({"pe": 10, "pb": -1})
    check("负PB设为999", neg_pb["pb"] == 999.0)

    # PB 过大 → 截断到 50
    huge_pb = compute_value_factors({"pe": 10, "pb": 100})
    check("PB截断到50", huge_pb["pb"] == 50, f"pb={huge_pb['pb']}")

    # 空数据
    check("空数据返回None", compute_value_factors({}) is None)
    check("None返回None", compute_value_factors(None) is None)

    # 市值计算
    mcap = compute_market_cap_factor({"total_mv": 25000000})  # 万元
    check("市值转换正确(万元→亿元)", mcap == 2500.0, f"mcap={mcap}")

    mcap2 = compute_market_cap_factor({"total_mv": 220000000})
    check("茅台市值22000亿", mcap2 == 22000.0, f"mcap={mcap2}")

    # 市值为 0
    check("市值为0返回None", compute_market_cap_factor({"total_mv": 0}) is None)
    check("空数据返回None", compute_market_cap_factor({}) is None)
    check("None返回None", compute_market_cap_factor(None) is None)


def test_full_factor_pipeline_with_mock_data():
    """测试完整因子计算流程（模拟数据→因子计算→验证一致性）"""
    print("\n=== B8: 完整因子计算流程 ===")
    from backend.factors.technical import compute_technical_factors
    from backend.factors.quality import compute_quality_factors
    from backend.factors.value import compute_value_factors, compute_market_cap_factor

    # 构造一只股票的完整模拟数据
    np.random.seed(123)
    n = 90
    close = np.cumsum(np.random.randn(n) * 0.3) + 10
    # 正确计算 pct_chg：长度 = n
    pct_chg = np.zeros(n)
    pct_chg[1:] = (close[1:] / close[:-1] - 1) * 100
    df = pd.DataFrame({
        "close": close,
        "pct_chg": pct_chg,
        "amount": np.random.rand(n) * 5000000 + 1000000,
    })

    # 技术因子
    tech = compute_technical_factors(df)
    check("技术因子非None", tech is not None)
    check("bias20在合理范围", -20 < tech["bias20"] < 20, f"bias20={tech['bias20']}")
    check("momentum60在合理范围", -50 < tech["momentum60"] < 100, f"mom={tech['momentum60']}")
    check("volatility20 > 0", tech["volatility20"] > 0, f"vol={tech['volatility20']}")
    check("amount_trend > 0", tech["amount_trend"] > 0, f"trend={tech['amount_trend']}")

    # 质量因子
    financial = {"roe": 14.0, "ocf_to_np": 0.8, "net_profit_growth": 12.0}
    quality = compute_quality_factors(financial)
    check("质量因子ROE一致", quality["roe"] == 14.0)
    check("质量因子OCF一致", quality["ocf_to_np"] == 0.8)

    # 估值因子
    daily_basic = {"pe": 8.5, "pb": 0.7, "total_mv": 30000000}
    value = compute_value_factors(daily_basic)
    check("估值因子PE一致", value["pe"] == 8.5)
    check("估值因子PB一致", value["pb"] == 0.7)
    mcap = compute_market_cap_factor(daily_basic)
    check("市值一致", mcap == 3000.0, f"mcap={mcap}")

    # 验证各因子值的精度（round 4 位）
    check("精度保留4位", tech["bias20"] == round(tech["bias20"], 4))
    check("质量因子精度4位", quality["roe"] == round(14.0, 4))


def test_factor_direction_consistency():
    """验证因子方向与CORE_FACTOR_DIRECTION一致"""
    print("\n=== B9: 因子方向一致性 ===")
    from backend.storage.models import CORE_FACTOR_DIRECTION

    # 越高越好的因子
    higher_better = [k for k, v in CORE_FACTOR_DIRECTION.items() if v == True]
    lower_better = [k for k, v in CORE_FACTOR_DIRECTION.items() if v == False]

    check("ROE越高越好", "roe" in higher_better)
    check("OCF/NP越高越好", "ocf_to_np" in higher_better)
    check("净利增长越高越好", "net_profit_growth" in higher_better)
    check("BIAS20越高越好", "bias20" in higher_better)
    check("动量越高越好", "momentum60" in higher_better)
    check("成交额趋势越高越好", "amount_trend" in higher_better)

    check("PE越低越好", "pe" in lower_better)
    check("PB越低越好", "pb" in lower_better)
    check("波动率越低越好", "volatility20" in lower_better)
    check("市值越小越好", "market_cap" in lower_better)

    # 总数 = 10
    check("总因子数10", len(higher_better) + len(lower_better) == 10,
          f"higher={len(higher_better)}, lower={len(lower_better)}")


# ====================================================================
# 主入口
# ====================================================================
if __name__ == "__main__":
    print("=" * 60)
    print("数据抓取与因子计算正确性测试")
    print("=" * 60)

    # Part A: 数据抓取与存储
    test_stock_basic_fetch_and_store()
    test_daily_quotes_fetch_and_store()
    test_daily_basic_fetch()
    test_financial_data_fetch()
    test_date_parsing()

    # Part B: 因子计算公式
    test_bias_calculation()
    test_momentum_calculation()
    test_volatility_calculation()
    test_amount_trend_calculation()
    test_technical_factors_integration()
    test_quality_factors()
    test_value_factors()
    test_full_factor_pipeline_with_mock_data()
    test_factor_direction_consistency()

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
