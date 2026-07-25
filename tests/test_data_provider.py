"""多数据源抽象层测试

验证 TushareProvider、AkshareProvider 都能正确实现 DataProvider 接口，
并且 data_fetcher 的工厂函数能根据配置正确切换。
"""
import sys
import os
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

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
# 测试 1：TushareProvider
# ====================================================================
def test_tushare_provider_interface():
    """验证 TushareProvider 实现所有接口方法"""
    print("\n=== T1: TushareProvider 接口实现 ===")
    from backend.fetcher.tushare_provider import TushareProvider
    from backend.fetcher.base import DataProvider

    provider = TushareProvider(adj="qfq")
    check("是 DataProvider 子类", isinstance(provider, DataProvider))
    check("有 get_stock_basic", callable(getattr(provider, "get_stock_basic", None)))
    check("有 get_daily_quotes", callable(getattr(provider, "get_daily_quotes", None)))
    check("有 get_stock_history", callable(getattr(provider, "get_stock_history", None)))
    check("有 get_daily_basic", callable(getattr(provider, "get_daily_basic", None)))
    check("有 get_financial_data", callable(getattr(provider, "get_financial_data", None)))
    check("有 get_latest_trade_date", callable(getattr(provider, "get_latest_trade_date", None)))


def test_tushare_provider_stock_basic():
    """TushareProvider 股票列表字段格式"""
    print("\n=== T2: TushareProvider 股票列表 ===")
    from backend.fetcher.tushare_provider import TushareProvider
    import pandas as pd

    mock_df = pd.DataFrame([
        {"ts_code": "000001.SZ", "symbol": "000001", "name": "平安银行",
         "area": "深圳", "industry": "银行", "list_date": "19910403"},
        {"ts_code": "600519.SH", "symbol": "600519", "name": "*ST茅台",
         "area": "遵义", "industry": "白酒", "list_date": "20010827"},
    ])

    mock_client = MagicMock()
    mock_client.stock_basic.return_value = mock_df

    provider = TushareProvider(adj="qfq")
    provider._client = mock_client

    result = provider.get_stock_basic()
    check("返回2条", len(result) == 2, f"len={len(result)}")
    check("ts_code字段正确", result[0]["ts_code"] == "000001.SZ")
    check("name字段正确", result[0]["name"] == "平安银行")
    check("industry字段正确", result[0]["industry"] == "银行")
    check("list_date是date对象", result[0]["list_date"] == date(1991, 4, 3))
    check("ST标记正确", result[1]["is_st"] == 1, f"is_st={result[1]['is_st']}")
    check("非ST标记正确", result[0]["is_st"] == 0)


def test_tushare_provider_daily_quotes():
    """TushareProvider 日线行情字段与复权"""
    print("\n=== T3: TushareProvider 日线行情 ===")
    from backend.fetcher.tushare_provider import TushareProvider
    import pandas as pd

    mock_daily = pd.DataFrame([
        {"ts_code": "000001.SZ", "trade_date": "20240105",
         "open": 10.0, "high": 10.5, "low": 9.8, "close": 10.2,
         "vol": 1000000, "amount": 10200000, "pct_chg": 2.0, "pre_close": 10.0},
    ])
    mock_adj = pd.DataFrame([
        {"ts_code": "000001.SZ", "trade_date": "20240105", "adj_factor": 2.0},
    ])

    mock_client = MagicMock()
    mock_client.daily.return_value = mock_daily
    mock_client.adj_factor.return_value = mock_adj

    provider = TushareProvider(adj="qfq")
    provider._client = mock_client

    result = provider.get_daily_quotes(date(2024, 1, 5))
    check("返回1条", len(result) == 1)
    check("ts_code正确", result[0]["ts_code"] == "000001.SZ")
    check("trade_date是date", result[0]["trade_date"] == date(2024, 1, 5))
    check("复权后close正确(10.2*2)", result[0]["close"] == 20.4, f"close={result[0]['close']}")
    check("复权后open正确(10*2)", result[0]["open"] == 20.0, f"open={result[0]['open']}")
    check("vol正确", result[0]["vol"] == 1000000)
    check("amount正确", result[0]["amount"] == 10200000)
    check("pct_chg正确", result[0]["pct_chg"] == 2.0)


def test_tushare_provider_daily_basic():
    """TushareProvider 每日指标"""
    print("\n=== T4: TushareProvider 每日指标 ===")
    from backend.fetcher.tushare_provider import TushareProvider
    import pandas as pd

    mock_df = pd.DataFrame([
        {"ts_code": "000001.SZ", "pe": 5.5, "pb": 0.6, "total_mv": 25000000,
         "turnover_rate": 1.2, "volume_ratio": 0.8},
    ])

    mock_client = MagicMock()
    mock_client.daily_basic.return_value = mock_df

    provider = TushareProvider()
    provider._client = mock_client

    result = provider.get_daily_basic(date(2024, 1, 5))
    check("返回1只股票", len(result) == 1)
    check("含000001.SZ", "000001.SZ" in result)
    check("PE正确", result["000001.SZ"]["pe"] == 5.5)
    check("PB正确", result["000001.SZ"]["pb"] == 0.6)
    check("total_mv正确", result["000001.SZ"]["total_mv"] == 25000000)
    check("换手率正确", result["000001.SZ"]["turnover_rate"] == 1.2)

    # 空数据
    mock_client.daily_basic.return_value = pd.DataFrame()
    result_empty = provider.get_daily_basic(date(2024, 1, 5))
    check("空数据返回空dict", result_empty == {})


def test_tushare_provider_financial():
    """TushareProvider 财务数据"""
    print("\n=== T5: TushareProvider 财务数据 ===")
    from backend.fetcher.tushare_provider import TushareProvider
    import pandas as pd

    mock_fina = pd.DataFrame([{
        "roe": 12.5, "grossprofit_margin": 40.0,
        "ocfps": 2.0, "eps": 1.5, "profit_yoy": 15.0,
    }])
    mock_bal = pd.DataFrame([{
        "total_assets": 500000000000, "total_liab": 400000000000,
    }])

    mock_client = MagicMock()
    mock_client.fina_indicator.return_value = mock_fina
    mock_client.balancesheet.return_value = mock_bal

    provider = TushareProvider()
    provider._client = mock_client

    # 用 patch 跳过 time.sleep
    with patch("backend.fetcher.tushare_provider.time.sleep"):
        result = provider.get_financial_data("000001.SZ")

    check("ROE正确", result["roe"] == 12.5)
    check("OCF/NP正确(2.0/1.5)", abs(result["ocf_to_np"] - 2.0/1.5) < 0.01, f"ocf={result['ocf_to_np']}")
    check("净利增长正确", result["net_profit_growth"] == 15.0)
    check("资产负债率正确(80%)", abs(result["debt_ratio"] - 80.0) < 0.01, f"debt={result['debt_ratio']}")
    check("毛利率正确", result["gross_profit_margin"] == 40.0)


# ====================================================================
# 测试 2：AkshareProvider
# ====================================================================
def test_akshare_provider_interface():
    """验证 AkshareProvider 实现所有接口方法"""
    print("\n=== T6: AkshareProvider 接口实现 ===")
    from backend.fetcher.akshare_provider import AkshareProvider
    from backend.fetcher.base import DataProvider

    provider = AkshareProvider(adj="qfq")
    check("是 DataProvider 子类", isinstance(provider, DataProvider))
    check("有 get_stock_basic", callable(getattr(provider, "get_stock_basic", None)))
    check("有 get_daily_quotes", callable(getattr(provider, "get_daily_quotes", None)))
    check("有 get_stock_history", callable(getattr(provider, "get_stock_history", None)))
    check("有 get_daily_basic", callable(getattr(provider, "get_daily_basic", None)))
    check("有 get_financial_data", callable(getattr(provider, "get_financial_data", None)))
    check("有 get_latest_trade_date", callable(getattr(provider, "get_latest_trade_date", None)))


def test_akshare_code_conversion():
    """akshare 代码转换工具"""
    print("\n=== T7: Akshare 代码转换 ===")
    from backend.fetcher.akshare_provider import _ak_code_to_ts, _ts_code_to_ak, _detect_market

    check("深市转ts格式", _ak_code_to_ts("000001") == "000001.SZ")
    check("沪市转ts格式", _ak_code_to_ts("600519") == "600519.SH")
    check("创业板转ts格式", _ak_code_to_ts("300001") == "300001.SZ")
    check("补零后转换", _ak_code_to_ts("1") == "000001.SZ")

    check("ts转ak格式", _ts_code_to_ak("000001.SZ") == "000001")
    check("ts转ak格式(沪)", _ts_code_to_ak("600519.SH") == "600519")

    check("深市市场识别", _detect_market("000001") == "sz")
    check("沪市市场识别", _detect_market("600519") == "sh")
    check("ts_code识别深市", _detect_market("000001.SZ") == "sz")


def test_akshare_provider_stock_history():
    """AkshareProvider 个股历史日线字段映射"""
    print("\n=== T8: AkshareProvider 个股历史 ===")
    from backend.fetcher.akshare_provider import AkshareProvider
    import pandas as pd

    mock_df = pd.DataFrame([
        {"日期": "2024-01-05", "开盘": 10.0, "收盘": 10.2, "最高": 10.5, "最低": 9.8,
         "成交量": 1000000, "成交额": 10200000, "涨跌幅": 2.0, "昨收": 10.0},
        {"日期": "2024-01-08", "开盘": 10.3, "收盘": 10.5, "最高": 10.8, "最低": 10.1,
         "成交量": 1200000, "成交额": 12600000, "涨跌幅": 2.94, "昨收": 10.2},
    ])

    mock_ak = MagicMock()
    mock_ak.stock_zh_a_hist.return_value = mock_df

    provider = AkshareProvider(adj="qfq")
    provider._ak = mock_ak

    with patch("backend.fetcher.akshare_provider.time.sleep"):
        result = provider.get_stock_history(
            "000001.SZ", date(2024, 1, 5), date(2024, 1, 8)
        )

    check("返回2条", len(result) == 2, f"len={len(result)}")
    check("ts_code正确", result[0]["ts_code"] == "000001.SZ")
    check("trade_date正确", result[0]["trade_date"] == date(2024, 1, 5))
    check("open正确", result[0]["open"] == 10.0)
    check("close正确", result[0]["close"] == 10.2)
    check("high正确", result[0]["high"] == 10.5)
    check("low正确", result[0]["low"] == 9.8)
    check("vol正确", result[0]["vol"] == 1000000)
    check("amount正确", result[0]["amount"] == 10200000)
    check("pct_chg正确", result[0]["pct_chg"] == 2.0)
    check("pre_close正确", result[0]["pre_close"] == 10.0)


def test_akshare_provider_daily_basic():
    """AkshareProvider 每日指标字段映射"""
    print("\n=== T9: AkshareProvider 每日指标 ===")
    from backend.fetcher.akshare_provider import AkshareProvider
    import pandas as pd

    mock_df = pd.DataFrame([
        {"股票代码": "000001", "市盈率": 5.5, "市净率": 0.6,
         "总市值": 2500.0, "换手率": 1.2},  # akshare 总市值单位是亿
    ])

    mock_ak = MagicMock()
    mock_ak.stock_a_indicator_lg.return_value = mock_df

    provider = AkshareProvider()
    provider._ak = mock_ak

    result = provider.get_daily_basic(date(2024, 1, 5))
    check("返回1只", len(result) == 1)
    check("ts_code格式正确", "000001.SZ" in result)
    check("PE正确", result["000001.SZ"]["pe"] == 5.5)
    check("PB正确", result["000001.SZ"]["pb"] == 0.6)
    # 单位转换：akshare 是亿元，我们要万元
    check("total_mv单位转换正确(亿→万)", result["000001.SZ"]["total_mv"] == 25000000)
    check("换手率正确", result["000001.SZ"]["turnover_rate"] == 1.2)


# ====================================================================
# 测试 3：工厂函数与配置切换
# ====================================================================
def test_provider_factory_tushare():
    """工厂函数默认返回 TushareProvider"""
    print("\n=== T10: Provider工厂 - tushare ===")
    from backend.fetcher.data_fetcher import get_provider
    from backend.fetcher.tushare_provider import TushareProvider

    # 重置单例
    import backend.fetcher.data_fetcher as mod
    mod._provider = None

    # Mock tushare client 初始化
    with patch("backend.fetcher.tushare_client.get_client"):
        with patch.dict("os.environ", {}, clear=False):
            provider = get_provider()
            check("默认是TushareProvider", isinstance(provider, TushareProvider))


def test_provider_factory_akshare():
    """工厂函数配置 akshare 时返回 AkshareProvider"""
    print("\n=== T11: Provider工厂 - akshare ===")
    from backend.fetcher.data_fetcher import get_provider
    from backend.fetcher.akshare_provider import AkshareProvider
    from backend.fetcher.tushare_provider import TushareProvider
    import backend.fetcher.data_fetcher as mod

    mod._provider = None

    # 用 mock 替换 load_config
    mock_cfg = {"data_source": "akshare", "akshare": {"adj": "qfq"},
                "tushare": {"token": "", "adj": "qfq"}}
    with patch("backend.fetcher.data_fetcher.load_config", return_value=mock_cfg):
        provider = get_provider()
        check("akshare配置返回AkshareProvider", isinstance(provider, AkshareProvider))
        check("不是TushareProvider", not isinstance(provider, TushareProvider))


def test_provider_factory_unknown():
    """未知数据源抛异常"""
    print("\n=== T12: Provider工厂 - 未知源 ===")
    from backend.fetcher.data_fetcher import get_provider
    import backend.fetcher.data_fetcher as mod

    mod._provider = None

    mock_cfg = {"data_source": "unknown", "tushare": {}, "akshare": {}}
    with patch("backend.fetcher.data_fetcher.load_config", return_value=mock_cfg):
        try:
            get_provider()
            check("未知数据源抛异常", False, "未抛异常")
        except ValueError as e:
            check("未知数据源抛ValueError", "未知的数据源" in str(e), str(e))


# ====================================================================
# 测试 4：data_fetcher 高层函数兼容性
# ====================================================================
def test_data_fetcher_fetch_functions():
    """data_fetcher 顶层函数仍能正常调用（向后兼容）"""
    print("\n=== T13: data_fetcher 顶层函数 ===")
    from backend.fetcher import data_fetcher
    import backend.fetcher.data_fetcher as mod

    mod._provider = None

    mock_provider = MagicMock()
    mock_provider.get_stock_basic.return_value = [{"ts_code": "000001.SZ", "name": "测试"}]
    mock_provider.get_daily_quotes.return_value = []
    mock_provider.get_stock_history.return_value = []
    mock_provider.get_daily_basic.return_value = {}
    mock_provider.get_financial_data.return_value = {"roe": 10}
    mock_provider.get_latest_trade_date.return_value = date(2024, 1, 5)

    with patch.object(mod, "_provider", mock_provider):
        # 只验证函数能调用，结果透传
        stocks = data_fetcher.fetch_stock_basic()
        check("fetch_stock_basic可调用", len(stocks) == 1)

        basic = data_fetcher.fetch_daily_basic(date(2024, 1, 5))
        check("fetch_daily_basic可调用", isinstance(basic, dict))

        fin = data_fetcher.fetch_financial_data("000001.SZ")
        check("fetch_financial_data可调用", fin["roe"] == 10)

        td = data_fetcher.fetch_latest_trade_date()
        check("fetch_latest_trade_date可调用", td == date(2024, 1, 5))


# ====================================================================
# 主入口
# ====================================================================
if __name__ == "__main__":
    print("=" * 60)
    print("多数据源抽象层测试")
    print("=" * 60)

    test_tushare_provider_interface()
    test_tushare_provider_stock_basic()
    test_tushare_provider_daily_quotes()
    test_tushare_provider_daily_basic()
    test_tushare_provider_financial()

    test_akshare_provider_interface()
    test_akshare_code_conversion()
    test_akshare_provider_stock_history()
    test_akshare_provider_daily_basic()

    test_provider_factory_tushare()
    test_provider_factory_akshare()
    test_provider_factory_unknown()

    test_data_fetcher_fetch_functions()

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
