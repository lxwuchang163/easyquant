"""配置加载模块"""
from pathlib import Path
from typing import Any
import yaml

# 配置文件路径
CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "settings.yaml"

_config_cache: dict | None = None


def load_config() -> dict[str, Any]:
    """加载配置文件，带缓存"""
    global _config_cache
    if _config_cache is None:
        if not CONFIG_PATH.exists():
            raise FileNotFoundError(f"配置文件不存在: {CONFIG_PATH}")
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            _config_cache = yaml.safe_load(f)
    return _config_cache


def get_tushare_token() -> str:
    token = load_config().get("tushare", {}).get("token", "")
    if not token:
        raise ValueError("请在 config/settings.yaml 中配置 tushare.token")
    return token


def get_db_url() -> str:
    url = load_config().get("db", {}).get("url", "sqlite:///quant.db")
    # 相对路径的 sqlite 转为绝对路径，指向项目根目录
    if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
        db_name = url.replace("sqlite:///", "")
        if "/" not in db_name and "\\" not in db_name:
            project_root = CONFIG_PATH.parent
            return f"sqlite:///{project_root / db_name}"
    return url
