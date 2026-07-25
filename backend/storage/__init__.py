"""存储层初始化"""
from contextlib import contextmanager
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, Session

from backend.config import get_db_url
from backend.storage.models import Base

# 创建引擎（echo=False 关闭 SQL 日志）
# connect_args.timeout=30 设置 SQLite busy_timeout，配合 WAL 模式
# 允许调度器进程与 API 进程并发写入
engine = create_engine(
    get_db_url(),
    echo=False,
    future=True,
    connect_args={"timeout": 30},
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_conn, _connection_record):
    """每个新连接设置 SQLite PRAGMA：
    - WAL 模式：允许并发读 + 单写，显著降低锁冲突
    - synchronous=NORMAL：WAL 下安全的性能折中
    - busy_timeout=30000ms：写冲突时等待而非立即报错
    """
    cursor = dbapi_conn.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=30000")
    finally:
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def init_db() -> None:
    """创建所有表"""
    Base.metadata.create_all(bind=engine)


@contextmanager
def get_session() -> Session:
    """获取数据库会话上下文管理器"""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
