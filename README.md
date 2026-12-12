# Stocklens · 股票行情台

一个前后端分离的股票查询 Web 应用，提供股票和指数收盘走势、A 股公司公告抓取与清洗，以及基于 20 日窗口的规则选股。

- **前端**：原生 HTML / CSS / JavaScript，暗色金融风 UI，无构建步骤
- **后端**：FastAPI（Python 3.9+），同一份代码可在本地、Docker、Render、Vercel 运行
- **数据**：`app/data/` 内置 7 个标的的 20 条已核对收盘快照，离线可用；设置 `STOCKLENS_ONLINE=1` 可联网刷新
- **测试**：`pytest` 覆盖查询、场外信息、选股、鉴权和回显

> 在线演示：**<http://bupt.ibyteai.com:22957/>**（校园网 / VPN 可直接访问）
>
> 代码仓库：**<https://github.com/mingrent39-a11y/stocklens>**

## A 股 K 线看板

打开[在线首页](http://bupt.ibyteai.com:22957/#market)，输入沪深 A 股代码（如 `600519`、`000001`），切换日线和 1 分钟分时。点击图例可隐藏或恢复均线及布林带，拖动底部滑块调整时间区间。价格单位为元，成交量单位为手。

![K 线看板](docs/market.png)

- FastAPI 的 `GET /api/market/600519?period=day` 直接查询腾讯证券最近最多 240 根不复权日线。`period=m1` 返回最近交易日最多 240 根分钟线。该接口独立于旧版快照开关，需联网。按代码和周期缓存 30 秒，分时页可见时每分钟刷新，行情可能延迟。
- 后端按时间顺序计算 MA5、MA10、MA20 和布林带（MA20 ± 2 倍总体标准差），窗口不足时留空。MACD 用首根收盘价初始化 EMA12、EMA26，DIF 为两者之差，DEA 为 DIF 的 EMA9，柱值为 2 × (DIF − DEA)。分钟指标从当天第一根开始计算。
- ECharts 5.6.0 随站点部署。金色菱形标出成交量至少为此前 5 根均量两倍的时点。没有有效行情时显示错误，自动刷新失败会注明保留数据的时间。

![行情台](docs/screenshot-home.png)

![规则选股](docs/screenshot-live.png)

## 功能

| 功能 | 说明 |
| --- | --- |
| 代码查询 | `600519`、`AAPL`、`HSI`、`^IXIC` 等，支持 6 位数字或 1–5 位字母 |
| 收盘走势 | 5 日 / 20 日切换，Canvas 手绘，含区间最高 / 最低 / 前收盘 |
| 数据溯源 | 每个快照带 `source_url` 与 SHA-256，前端展示来源链接和核对状态 |
| 场外信息 | 用 A 股代码、公司名或公告关键词查询巨潮资讯，在页面上对照原始文本和清洗结果 |
| 规则选股 | 趋势强度 / 低波动 / 小回撤三种策略，返回排名、指标、入选理由与风险提示 |
| 账户（可选） | 本地模式启用 SQLite 账户，可保存每个策略的最新结果；公开演示免登录 |
| 连通性自检 | `GET /health`、`POST /echo`，与课程提供的 `test_server.py` 接口保持一致 |

## 架构

```text
┌──────────────────────────────┐
│ 浏览器                        │
│ public/index.html + app.js   │
│  · 查询表单 / Canvas 走势     │
│  · 选股策略与候选卡片          │
└──────────────┬───────────────┘
               │ fetch /api/*  (JSON)
┌──────────────▼───────────────┐
│ FastAPI  app/main.py         │
│  /api/catalog                │
│  /api/stocks/{code}          │
│  /api/screen                 │
│  /api/auth/*  (可选)          │
│  /health  /echo              │
└──────┬───────────────┬───────┘
       │               │
┌──────▼──────┐  ┌─────▼──────────┐
│ 行情快照     │  │ SQLite 账户     │
│ app/data/*  │  │ stocklens.db   │
└─────────────┘  └────────────────┘
```

前后端通过 HTTP + JSON 通信，互不共享进程状态；前端可用 `window.STOCKLENS_API_BASE` 指向独立部署的后端，后端也可用 `STOCKLENS_CORS_ORIGINS` 放行跨域来源。

## 本地运行

```bash
git clone https://github.com/mingrent39-a11y/stocklens.git
cd stocklens
./run.sh                 # 自动建 venv、装依赖，打开 http://127.0.0.1:8766/
```

或手动：

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8766
```

- 页面：<http://127.0.0.1:8766/>
- 接口文档：<http://127.0.0.1:8766/docs>
- 健康检查：<http://127.0.0.1:8766/health>

本地默认开启账户（SQLite，文件 `stocklens.db`）；公开演示用 `STOCKLENS_AUTH=off` 关闭。

## 场外信息

点击导航中的「场外信息」，输入 `600519`、`贵州茅台` 或 `中期分红`，点击「抓取公告」。A 股行情卡片的「查看公司公告」可自动带入股票代码。公告抓取独立于行情刷新，启动后即可查询。

![场外信息：原始文本与清洗结果对照](docs/screenshot-announcements-live.png)

- 后端向 [巨潮资讯网](https://www.cninfo.com.cn/new/fulltextSearch) 查询近 180 天的公告，过滤 A 股记录，最多保留 8 条，按披露日期排序。能解析的 PDF 取首页文本，也可回退到公告检索摘要或标题。
- 按公告 ID 和「股票代码＋披露日期＋清洗后标题」去重。清洗去掉检索高亮标签、多余空行和不可见字符，统一全角符号及空白，并保留原始字段、原始文本和 PDF 链接。
- SQLite 的 `announcements` 表保存公告，`announcement_searches` 表保存查询记录。重复查询使用 3 分钟缓存。来源不可访问时，优先展示上次成功抓取结果。贵州茅台另有 4 条可打开原文核对的历史快照，页面会标明来源状态。
- 自托管环境可用 `STOCKLENS_DB` 指定持久化路径。Vercel 的 `/tmp` 仅提供实例内临时缓存，课程服务器部署可使用本地磁盘保留数据。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | `{"status":"ok"}` |
| POST | `/echo` | 原样回显请求体与 Content-Type |
| GET | `/api/catalog` | 标的目录、选股策略、是否启用账户 |
| GET | `/api/stocks/{code}` | 单个标的的最新收盘、20 条日线与来源 |
| GET | `/api/announcements?q=600519` | 公司公告、原始字段、清洗文本、抓取时间与去重统计 |
| POST | `/api/screen` | `{"strategy":"momentum","market":"all"}`，返回候选 |
| GET | `/api/screen/latest` | 已登录用户最近一次选股结果 |
| POST | `/api/auth/register` / `login` / `logout` | 账户（仅本地 / 自托管） |
| GET | `/api/auth/me` | 当前用户；未启用账户时 `auth_enabled=false` |

错误统一返回 `{"error": "..."}`，HTTP 状态码区分 400 / 401 / 403 / 404 / 429 / 503。

## 测试

```bash
pip install -r requirements-dev.txt
pytest -q
```

覆盖健康检查、行情与指数别名、公告抓取流程与降级、公开选股、参数校验、回显、账户和结果缓存。

## 部署

### 课程服务器（当前在线演示）

线上实例运行在课程 Ubuntu 22.04 主机上：

- 地址：<http://bupt.ibyteai.com:22957/>（校园网 / VPN 可直接访问）
- 运行方式：`uvicorn app.main:app --host 0.0.0.0 --port 22957`
- 守护：systemd 用户服务 `stocklens.service`，已执行 `loginctl enable-linger`，注销或主机重启后自动恢复
- 依赖：`python3 -m pip install --user -r requirements.txt`（该主机未装 `python3-venv`，采用用户级安装）

仓库内已提供 `scripts/serve.sh` 和 `scripts/stocklens.service`：

```bash
git clone https://github.com/mingrent39-a11y/stocklens.git ~/stocklens
cd ~/stocklens
python3 -m pip install --user -r requirements.txt
mkdir -p ~/.config/systemd/user
cp scripts/stocklens.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now stocklens
loginctl enable-linger "$USER"
```

### Vercel（前后端同域）

1. 打开 <https://vercel.com/new/clone?repository-url=https://github.com/mingrent39-a11y/stocklens>，选择仓库并 Deploy。
2. Vercel 自动识别 `app/main.py` 中的 FastAPI 实例，`public/` 由 CDN 托管。
3. 无需数据库：Vercel 环境自动设置 `VERCEL=1`，账户功能关闭，选股免费开放。

命令行部署：

```bash
npm i -g vercel
vercel deploy --prod
```

### Render

仓库已含 `render.yaml`，在 Render 选择 **New → Blueprint** 指向本仓库即可；启动命令为 `uvicorn app.main:app --host 0.0.0.0 --port $PORT`。

### Docker

```bash
docker build -t stocklens .
docker run -p 8000:8000 -e STOCKLENS_AUTH=off stocklens
# 打开 http://127.0.0.1:8000/
```

## 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `STOCKLENS_AUTH` | 本地 `on` / Vercel `off` | 是否启用账户与 SQLite |
| `STOCKLENS_DB` | `./stocklens.db`（Vercel 为 `/tmp/stocklens.db`） | SQLite 路径 |
| `STOCKLENS_ONLINE` | `0` | `1` 时联网刷新快照（失败自动回退） |
| `STOCKLENS_CORS_ORIGINS` | 空 | 逗号分隔的跨域来源 |
| `DEEPSEEK_API_KEY` | 空 | 可选，用于生成选股解读；未配置则只展示规则结果 |

## 目录

```text
stocklens/
├── app/
│   ├── main.py        # FastAPI 路由与静态托管
│   ├── quotes.py      # 快照读取 / 可选联网刷新
│   ├── screen.py      # 规则选股引擎
│   ├── accounts.py    # SQLite 账户、会话、结果缓存
│   ├── ai.py          # 可选的模型解读
│   ├── sources.py     # 行情来源抓取
│   └── data/          # catalog + 7 个已核对快照
├── public/            # 前端（index.html / app.js / favicon）
├── tests/test_api.py
├── report/report.tex  # 1 页课程报告（LaTeX，report.pdf 为编译结果）
├── scripts/           # 启动脚本与 systemd 单元
├── docs/              # 截图
├── vercel.json / render.yaml / Dockerfile
└── run.sh
```

## 数据与免责声明

`app/data/*.json` 为课程演示用的历史收盘快照（截至 2026-12-04），来源写在每个文件的 `source_url` 中，并用 `history_sha256` 校验完整性。页面与报告中的收益、回撤均为历史样本计算，**不构成投资建议**。
