"""因子预处理流水线

标准多因子预处理流程：
1. MAD 去极值（Median Absolute Deviation）
2. Z-score 标准化
3. 行业中性化（行业哑变量回归取残差）
4. 市值中性化（市值回归取残差）

用法：
    from backend.factors.preprocess import preprocess_factors
    result = preprocess_factors(df, factor_cols, industry_series, mcap_series)
"""
import numpy as np
import pandas as pd


# ===== MAD 去极值 =====

def mad_winsorize(series: pd.Series, n_mad: float = 3.0) -> pd.Series:
    """MAD（中位数绝对偏差）去极值

    比标准差法更稳健，不受极端值影响。
    公式：MAD = median(|x - median(x)|)
         上界 = median + n_mad * 1.4826 * MAD
         下界 = median - n_mad * 1.4826 * MAD

    Args:
        series: 待处理的因子值序列
        n_mad: MAD 倍数，通常取 3~5

    Returns:
        去极值后的序列
    """
    s = series.dropna()
    if len(s) == 0:
        return series
    med = s.median()
    mad = (s - med).abs().median()
    # 1.4826 是正态分布下 MAD 与标准差的换算系数
    threshold = n_mad * 1.4826 * mad
    upper = med + threshold
    lower = med - threshold
    return series.clip(lower=lower, upper=upper)


# ===== Z-score 标准化 =====

def zscore_standardize(series: pd.Series) -> pd.Series:
    """Z-score 标准化

    使因子均值为 0，标准差为 1。
    """
    mean = series.mean()
    std = series.std(ddof=0)
    if std == 0 or np.isnan(std):
        return pd.Series([0.0] * len(series), index=series.index)
    return (series - mean) / std


# ===== 行业中性化 =====

def neutralize_by_industry(
    factor_series: pd.Series,
    industry_series: pd.Series,
) -> pd.Series:
    """行业中性化：对行业哑变量做线性回归，取残差

    消除因子在行业间的系统性偏差，使因子收益只来自行业内选股。

    Args:
        factor_series: 因子值，索引为股票代码
        industry_series: 行业分类，索引为股票代码，值为行业名

    Returns:
        行业中性化后的因子残差
    """
    # 对齐索引
    common_idx = factor_series.index.intersection(industry_series.index)
    if len(common_idx) == 0:
        return factor_series

    factor = factor_series.loc[common_idx].astype(float)
    industries = industry_series.loc[common_idx].astype(str)

    # 行业太少时不做中性化
    if industries.nunique() < 2:
        return factor_series

    # 生成行业哑变量（去掉第一列避免完全多重共线性）
    dummies = pd.get_dummies(industries, drop_first=True, prefix='ind')
    dummies = dummies.astype(float)

    # 加截距
    X = np.column_stack([np.ones(len(dummies)), dummies.values])
    y = factor.values

    # 最小二乘回归（用 lstsq 更稳健）
    try:
        beta, _, _, _ = np.linalg.lstsq(X, y, rcond=None)
        residual = y - X @ beta
    except Exception:
        return factor_series

    result = pd.Series(residual, index=common_idx)
    # 回填原序列中未出现的
    full_result = factor_series.copy().astype(float)
    full_result.loc[common_idx] = result
    return full_result


# ===== 市值中性化 =====

def neutralize_by_market_cap(
    factor_series: pd.Series,
    mcap_series: pd.Series,
    use_log: bool = True,
) -> pd.Series:
    """市值中性化：对市值（对数）做线性回归，取残差

    消除因子与市值的相关性，避免因子收益被市值风格暴露解释。

    Args:
        factor_series: 因子值
        mcap_series: 市值（亿元或元均可，统一即可）
        use_log: 是否对市值取对数（推荐，市值分布右偏严重）

    Returns:
        市值中性化后的因子残差
    """
    common_idx = factor_series.index.intersection(mcap_series.index)
    if len(common_idx) == 0:
        return factor_series

    factor = factor_series.loc[common_idx].astype(float)
    mcap = mcap_series.loc[common_idx].astype(float)

    # 过滤无效市值
    valid = (mcap > 0) & (~mcap.isna()) & (~factor.isna())
    if valid.sum() < 10:
        return factor_series

    factor_valid = factor[valid]
    mcap_valid = mcap[valid]

    if use_log:
        mcap_x = np.log(mcap_valid.values)
    else:
        mcap_x = mcap_valid.values

    X = np.column_stack([np.ones(len(mcap_x)), mcap_x])
    y = factor_valid.values

    try:
        beta, _, _, _ = np.linalg.lstsq(X, y, rcond=None)
        residual = y - X @ beta
    except Exception:
        return factor_series

    # 构造结果
    result = pd.Series(np.nan, index=common_idx)
    result.loc[valid.index] = residual
    # 回填
    full_result = factor_series.copy().astype(float)
    full_result.loc[common_idx] = result
    return full_result


# ===== 完整预处理流水线 =====

def preprocess_factors(
    df: pd.DataFrame,
    factor_cols: list[str],
    industry: pd.Series | None = None,
    market_cap: pd.Series | None = None,
    n_mad: float = 3.0,
    do_industry_neutral: bool = True,
    do_mcap_neutral: bool = True,
) -> pd.DataFrame:
    """对多个因子做完整预处理

    流程：MAD去极值 → Z-score → 行业中性 → 市值中性

    Args:
        df: DataFrame，索引为股票代码，包含各因子列
        factor_cols: 要处理的因子列名列表
        industry: 行业序列，索引为股票代码
        market_cap: 市值序列，索引为股票代码
        n_mad: MAD 倍数
        do_industry_neutral: 是否做行业中性化
        do_mcap_neutral: 是否做市值中性化

    Returns:
        处理后的 DataFrame（只包含因子列）
    """
    result = df[factor_cols].copy().astype(float)

    for col in factor_cols:
        series = result[col]

        # 1. MAD 去极值
        series = mad_winsorize(series, n_mad=n_mad)

        # 2. Z-score 标准化
        series = zscore_standardize(series)

        # 3. 行业中性化
        if do_industry_neutral and industry is not None:
            series = neutralize_by_industry(series, industry)
            # 中性化后再标准化一次
            series = zscore_standardize(series)

        # 4. 市值中性化
        if do_mcap_neutral and market_cap is not None:
            series = neutralize_by_market_cap(series, market_cap)
            # 中性化后再标准化一次
            series = zscore_standardize(series)

        result[col] = series

    return result
