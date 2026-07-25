# A股量化选股系统

基于 10 核心因子的日常 A 股多因子量化选股程序。

## 功能

- **数据抓取**：tushare pro 接口，日线行情 + 每日指标 + 财务数据，前复权处理
- **10 核心因子**：

| 序号 | 因子 | 组别 | 方向 | 说明 |
|------|------|------|------|------|
| 1 | ROE | 质量 | ↑ | 净资产收益率，盈利能力 |
| 2 | 经营现金流/净利润 | 质量 | ↑ | 现金含量，盈利质量 |
| 3 | 净利润增长率 | 成长 | ↑ | 业绩增速 |
| 4 | PE | 估值 | ↓ | 市盈率，越低越便宜 |
| 5 | PB | 估值 | ↓ | 市净率，越低越便宜 |
| 6 | BIAS20 | 动量 | ↑ | 20日乖离率，短期趋势 |
| 7 | 60日动量 | 动量 | ↑ | 60日涨跌幅，中期动量 |
| 8 | 20日波动率 | 风险 | ↓ | 收益标准差，越低越稳 |
| 9 | 成交额趋势 | 动量 | ↑ | 5日均量/20日均量，量能 |
| 10 | 总市值 | 风险 | ↓ | 规模因子，越小弹性越大 |

- **合成方式**：每个因子横截面 Z-score 标准化（考虑方向）→ 组内加权 → 组间加权 → 综合得分
- **智能选股**：综合得分排名 Top N，过滤 ST / 次新 / 低流动性 / 极端PE
- **定时调度**：APScheduler 每日收盘后自动运行
- **Web 界面**：选股仪表盘、五组雷达图、10因子雷达图、K线图、历史记录

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
cd frontend && npm install
```

### 2. 配置 tushare token

编辑 `config/settings.yaml`，填入你的 tushare pro token：

```yaml
tushare:
  token: "你的-token"
```

token 申请地址：https://tushare.pro/register

### 3. 初始化数据库

```bash
python -m backend.cli init-db
```

> 表结构升级后可用 `python -m backend.cli reset-db` 重建数据库。

### 4. 运行方式

**方式一：CLI 手动运行**

```bash
# 执行完整流水线（自动取最新交易日）
python -m backend.cli run

# 指定日期运行
python -m backend.cli run 20240105

# 分步执行
python -m backend.cli update-stocks     # 更新股票列表
python -m backend.cli fetch 20240105    # 抓取某日行情
python -m backend.cli factors 20240105  # 计算因子
python -m backend.cli select 20240105   # 选股
```

**方式二：Web 界面**

```bash
# 终端 1：启动后端
python -m backend.cli serve

# 终端 2：启动前端
cd frontend && npm run dev
```

打开 http://localhost:5173

**方式三：定时调度**

```bash
python -m backend.cli schedule
```

默认每日 16:30 自动运行（可在 `config/settings.yaml` 修改）。

## 因子配置

`config/settings.yaml` 中 `factors` 部分支持两级权重配置：

```yaml
factors:
  # 分组权重（和应为 1）
  weights:
    quality: 0.25     # 质量组
    growth: 0.15      # 成长组
    value: 0.20       # 估值组
    momentum: 0.25    # 动量组
    risk: 0.15        # 风险组

  # 组内因子权重（可选，不配置则等权）
  factor_weights:
    quality:
      roe: 0.6
      ocf_to_np: 0.4
    # ...

  selection:
    top_n: 20
    min_turnover: 5000000   # 最小成交额（元）
    max_pe: 300             # PE 上限
    exclude_st: true
    exclude_new: 60         # 上市不足 N 天排除
```

## 项目结构

```
quant/
├── config/settings.yaml      # 配置文件
├── backend/                  # Python 后端
│   ├── config.py             # 配置加载
│   ├── storage/              # 数据模型 + 仓储层
│   ├── fetcher/              # tushare 数据抓取
│   ├── factors/              # 因子引擎
│   │   ├── quality.py        # 质量因子（ROE、OCF/NP、净利润增长）
│   │   ├── value.py          # 估值因子（PE、PB、市值）
│   │   ├── technical.py      # 技术因子（BIAS20、动量、波动率、成交额趋势）
│   │   └── composite.py      # 多因子合成
│   ├── selector/             # 选股器
│   ├── pipeline.py           # 每日流水线
│   ├── scheduler.py          # 定时调度
│   ├── api.py                # FastAPI 路由
│   └── cli.py                # CLI 入口
├── frontend/                 # Node.js + Vite + ECharts
└── requirements.txt
```

## API 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/selection/latest` | 最新选股结果 |
| GET | `/api/selection/history` | 选股日期列表 |
| GET | `/api/selection/{date}` | 某日选股结果 |
| GET | `/api/quotes/{code}` | 个股行情 |
| GET | `/api/factors/{code}` | 个股因子明细（10因子 + 分组 + 原始值） |
| POST | `/api/run` | 手动触发流水线 |
| GET | `/api/config` | 因子权重配置 |

## 注意事项

- tushare 接口有频率限制，全市场计算因子时（每只股票调财务接口）可能需要较长时间
- 首次部署建议先 `python -m backend.cli reset-db` 重建表结构
- 财务数据每只股票 2 次接口调用，全市场 5000 只约需半小时
- 数据存储为 SQLite，如需高性能可改用 MySQL/PostgreSQL
- 因子权重可自由调整，建议用回测验证后再实盘使用
