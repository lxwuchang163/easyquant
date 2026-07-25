"""SQLAlchemy 数据模型"""
from datetime import date, datetime
from sqlalchemy import (
    Column, Integer, String, Float, Date, DateTime, Boolean, Text,
    UniqueConstraint, Index, BigInteger
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


# ---- 10 个核心因子对应的字段名 ----
#  1. roe               - ROE（质量/盈利）
#  2. ocf_to_np         - 经营现金流/净利润（质量/现金含量）
#  3. net_profit_growth - 净利润增长率（成长）
#  4. pe                - PE 市盈率（估值，越低越好）
#  5. pb                - PB 市净率（估值，越低越好）
#  6. bias20            - BIAS20 乖离率（技术）
#  7. momentum60        - 60日动量（动量）
#  8. volatility20      - 20日波动率（风险，越低越好）
#  9. amount_trend      - 成交额趋势（量能）
# 10. market_cap        - 总市值（规模）

CORE_FACTOR_NAMES = [
    "roe", "ocf_to_np", "net_profit_growth",
    "pe", "pb",
    "bias20", "momentum60", "volatility20",
    "amount_trend", "market_cap",
]

# 因子方向：True=越高越好，False=越低越好
CORE_FACTOR_DIRECTION = {
    "roe": True,
    "ocf_to_np": True,
    "net_profit_growth": True,
    "pe": False,
    "pb": False,
    "bias20": True,
    "momentum60": True,
    "volatility20": False,
    "amount_trend": True,
    "market_cap": False,
}


class StockBasic(Base):
    """股票基本信息"""
    __tablename__ = "stock_basic"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts_code = Column(String(20), unique=True, nullable=False, index=True)
    name = Column(String(50), nullable=False)
    industry = Column(String(50))
    list_date = Column(Date)
    is_st = Column(Integer, default=0)

    def to_dict(self) -> dict:
        return {
            "ts_code": self.ts_code,
            "name": self.name,
            "industry": self.industry,
            "list_date": self.list_date.isoformat() if self.list_date else None,
            "is_st": self.is_st,
        }


class DailyQuote(Base):
    """日线行情（前复权）"""
    __tablename__ = "daily_quotes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts_code = Column(String(20), nullable=False, index=True)
    trade_date = Column(Date, nullable=False, index=True)
    open = Column(Float)
    high = Column(Float)
    low = Column(Float)
    close = Column(Float)
    vol = Column(Float)
    amount = Column(Float)
    pct_chg = Column(Float)
    pre_close = Column(Float)

    __table_args__ = (
        UniqueConstraint("ts_code", "trade_date", name="uq_code_date"),
        Index("ix_code_date", "ts_code", "trade_date"),
    )

    def to_dict(self) -> dict:
        return {
            "ts_code": self.ts_code,
            "trade_date": self.trade_date.isoformat() if self.trade_date else None,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "vol": self.vol,
            "amount": self.amount,
            "pct_chg": self.pct_chg,
            "pre_close": self.pre_close,
        }


class FactorScore(Base):
    """因子得分（10 核心因子 + 综合得分）"""
    __tablename__ = "factor_scores"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts_code = Column(String(20), nullable=False, index=True)
    trade_date = Column(Date, nullable=False, index=True)

    # ---- 10 个核心因子原始值 ----
    roe = Column(Float)
    ocf_to_np = Column(Float)
    net_profit_growth = Column(Float)
    pe = Column(Float)
    pb = Column(Float)
    bias20 = Column(Float)
    momentum60 = Column(Float)
    volatility20 = Column(Float)
    amount_trend = Column(Float)
    market_cap = Column(Float)

    # ---- 10 个因子标准化得分（Z-score，已考虑方向）----
    roe_z = Column(Float)
    ocf_to_np_z = Column(Float)
    net_profit_growth_z = Column(Float)
    pe_z = Column(Float)
    pb_z = Column(Float)
    bias20_z = Column(Float)
    momentum60_z = Column(Float)
    volatility20_z = Column(Float)
    amount_trend_z = Column(Float)
    market_cap_z = Column(Float)

    # 分组得分
    quality_z = Column(Float)        # ROE + OCF/NP
    growth_z = Column(Float)         # 净利润增长率
    value_z = Column(Float)          # PE + PB
    momentum_z = Column(Float)       # BIAS20 + 60日动量 + 成交额趋势
    risk_z = Column(Float)           # 波动率 + 市值

    # 综合得分
    composite_score = Column(Float)

    # 原始快照（JSON）
    raw_factors = Column(String)

    __table_args__ = (
        UniqueConstraint("ts_code", "trade_date", name="uq_factor_code_date"),
    )

    def to_dict(self) -> dict:
        return {
            "ts_code": self.ts_code,
            "trade_date": self.trade_date.isoformat() if self.trade_date else None,
            "roe": self.roe,
            "ocf_to_np": self.ocf_to_np,
            "net_profit_growth": self.net_profit_growth,
            "pe": self.pe,
            "pb": self.pb,
            "bias20": self.bias20,
            "momentum60": self.momentum60,
            "volatility20": self.volatility20,
            "amount_trend": self.amount_trend,
            "market_cap": self.market_cap,
            "roe_z": self.roe_z,
            "ocf_to_np_z": self.ocf_to_np_z,
            "net_profit_growth_z": self.net_profit_growth_z,
            "pe_z": self.pe_z,
            "pb_z": self.pb_z,
            "bias20_z": self.bias20_z,
            "momentum60_z": self.momentum60_z,
            "volatility20_z": self.volatility20_z,
            "amount_trend_z": self.amount_trend_z,
            "market_cap_z": self.market_cap_z,
            "quality_z": self.quality_z,
            "growth_z": self.growth_z,
            "value_z": self.value_z,
            "momentum_z": self.momentum_z,
            "risk_z": self.risk_z,
            "composite_score": self.composite_score,
        }


class SelectionResult(Base):
    """选股结果"""
    __tablename__ = "selection_results"

    id = Column(Integer, primary_key=True, autoincrement=True)
    trade_date = Column(Date, nullable=False, index=True)
    ts_code = Column(String(20), nullable=False, index=True)
    name = Column(String(50))
    industry = Column(String(50))
    rank = Column(Integer, nullable=False)
    composite_score = Column(Float, nullable=False)
    quality_z = Column(Float)
    growth_z = Column(Float)
    value_z = Column(Float)
    momentum_z = Column(Float)
    risk_z = Column(Float)
    market_cap = Column(Float)

    __table_args__ = (
        UniqueConstraint("trade_date", "ts_code", name="uq_selection_date_code"),
    )

    def to_dict(self) -> dict:
        return {
            "trade_date": self.trade_date.isoformat() if self.trade_date else None,
            "ts_code": self.ts_code,
            "name": self.name,
            "industry": self.industry,
            "rank": self.rank,
            "composite_score": self.composite_score,
            "quality_z": self.quality_z,
            "growth_z": self.growth_z,
            "value_z": self.value_z,
            "momentum_z": self.momentum_z,
            "risk_z": self.risk_z,
            "market_cap": self.market_cap,
        }


class SyncSchedule(Base):
    """个股行情同步计划（周期性配置模板）"""
    __tablename__ = "sync_schedules"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts_code = Column(String(20), nullable=False, index=True)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=True)            # NULL = 无限期
    frequency = Column(String(10), nullable=False, default="daily")  # once/daily/weekly
    adj = Column(String(10), default="qfq")
    data_source = Column(String(20), default="akshare")
    enabled = Column(Boolean, default=True, nullable=False)
    next_run_at = Column(DateTime, index=True)        # 下次运行时间（本地时区）
    last_run_at = Column(DateTime)
    last_task_id = Column(String(36))
    timezone = Column(String(50), default="Asia/Shanghai")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        Index("ix_schedule_enabled_next", "enabled", "next_run_at"),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "ts_code": self.ts_code,
            "start_date": self.start_date.isoformat() if self.start_date else None,
            "end_date": self.end_date.isoformat() if self.end_date else None,
            "frequency": self.frequency,
            "adj": self.adj,
            "data_source": self.data_source,
            "enabled": self.enabled,
            "next_run_at": self.next_run_at.isoformat() if self.next_run_at else None,
            "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
            "last_task_id": self.last_task_id,
            "timezone": self.timezone,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class SyncTask(Base):
    """单次同步任务执行实例"""
    __tablename__ = "sync_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(String(36), unique=True, nullable=False, index=True)  # uuid
    schedule_id = Column(Integer, nullable=True, index=True)               # 来源计划 ID（可空）
    ts_code = Column(String(20), nullable=False, index=True)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    adj = Column(String(10), default="qfq", nullable=False)
    data_source = Column(String(20), default="akshare", nullable=False)

    status = Column(String(20), default="pending", nullable=False, index=True)
    # pending / running / completed / failed / cancelled

    records_fetched = Column(Integer, default=0)       # 从 provider 取到的记录数
    records_upserted = Column(Integer, default=0)      # 实际写入 DB 的记录数
    records_skipped = Column(Integer, default=0)       # 校验丢弃的记录数
    validation_error_count = Column(Integer, default=0)
    validation_details = Column(Text)                  # JSON 字符串

    last_synced_date = Column(Date)                    # 最后成功写入的 trade_date（断点续传）
    error_message = Column(Text)
    attempt = Column(Integer, default=0)               # 任务级重试计数

    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        Index("ix_task_status_created", "status", "created_at"),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "schedule_id": self.schedule_id,
            "ts_code": self.ts_code,
            "start_date": self.start_date.isoformat() if self.start_date else None,
            "end_date": self.end_date.isoformat() if self.end_date else None,
            "adj": self.adj,
            "data_source": self.data_source,
            "status": self.status,
            "records_fetched": self.records_fetched,
            "records_upserted": self.records_upserted,
            "records_skipped": self.records_skipped,
            "validation_error_count": self.validation_error_count,
            "validation_details": self.validation_details,
            "last_synced_date": self.last_synced_date.isoformat() if self.last_synced_date else None,
            "error_message": self.error_message,
            "attempt": self.attempt,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class FinancialData(Base):
    """财务数据缓存（季度更新，避免因子计算时逐只实时抓取）

    来源：akshare stock_financial_analysis_indicator_em + 三大报表
    TTL：financial_cache_days（默认 7 天），超期重新抓取
    """
    __tablename__ = "financial_data_cache"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts_code = Column(String(20), unique=True, nullable=False, index=True)
    roe = Column(Float)
    gross_profit_margin = Column(Float)
    debt_ratio = Column(Float)
    ocf_to_np = Column(Float)
    net_profit_growth = Column(Float)
    report_date = Column(String(20))           # 财报期 e.g. 2025-12-31
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "ts_code": self.ts_code,
            "roe": self.roe,
            "gross_profit_margin": self.gross_profit_margin,
            "debt_ratio": self.debt_ratio,
            "ocf_to_np": self.ocf_to_np,
            "net_profit_growth": self.net_profit_growth,
            "report_date": self.report_date,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
