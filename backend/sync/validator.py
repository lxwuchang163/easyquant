"""个股行情数据校验

在写入数据库前对每条行情记录做完整性校验，丢弃非法记录并记录原因。
校验规则：
- OHLC 非空且 > 0（停牌日 akshare 不返回，0 视为可疑）
- high >= max(open, close, low)（含浮点容忍度）
- low <= min(open, close, high)
- vol >= 0, amount >= 0
- pct_chg 与 (close/pre_close - 1)*100 一致（容忍 0.5 个百分点）
"""
from typing import Optional

# 涨跌幅容忍度（百分点）
_PCT_CHG_TOL = 0.5
# 浮点比较容忍度
_EPS = 0.01


def validate_quotes(records: list[dict]) -> tuple[list[dict], int, list[dict]]:
    """校验行情记录

    Args:
        records: provider 返回的原始记录列表

    Returns:
        (valid_records, dropped_count, error_details)
        - valid_records: 通过校验的记录
        - dropped_count: 丢弃的记录数
        - error_details: [{"trade_date": ..., "reason": ...}, ...]
    """
    valid: list[dict] = []
    dropped = 0
    errors: list[dict] = []

    for r in records:
        reason = _validate_one(r)
        if reason:
            dropped += 1
            errors.append({
                "trade_date": str(r.get("trade_date", "")),
                "reason": reason,
            })
        else:
            valid.append(r)

    return valid, dropped, errors


def _validate_one(r: dict) -> Optional[str]:
    """校验单条记录。返回 None 表示合法，否则返回错误原因。"""
    # OHLC 非空且 > 0
    for f in ("open", "high", "low", "close"):
        v = r.get(f)
        if v is None or v <= 0:
            return f"{f} 缺失或非正: {v}"

    o, h, l, c = r["open"], r["high"], r["low"], r["close"]

    if h < max(o, c, l) - _EPS:
        return f"high({h}) < max(o,c,l)({max(o, c, l)})"
    if l > min(o, c, h) + _EPS:
        return f"low({l}) > min(o,c,h)({min(o, c, h)})"

    if r.get("vol", 0) < 0:
        return f"vol<0: {r['vol']}"
    if r.get("amount", 0) < 0:
        return f"amount<0: {r['amount']}"

    pre = r.get("pre_close")
    pct = r.get("pct_chg")
    if pre and pre > 0 and pct is not None:
        expected = (c - pre) / pre * 100
        if abs(pct - expected) > _PCT_CHG_TOL:
            return f"pct_chg({pct}) 与计算值({expected:.4f})偏差超限"

    return None
