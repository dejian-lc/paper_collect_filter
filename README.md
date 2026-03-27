# Paper Arxiv Filter

基于 LLM 的学术论文智能筛选系统。支持从 **arxiv、DBLP、Semantic Scholar、OpenReview** 等多个学术数据源抓取论文，利用大语言模型进行相关性评分和分析，快速找到你感兴趣的论文。

> 项目包含两个版本：**V1**（单体 Gradio 应用，仅支持 arxiv）和 **V2**（前后端分离架构，支持多数据源）。

---

## 目录结构

```
paper_arxiv_filter/
├── V1/                     # 旧版：单体 Gradio 应用（仅 arxiv）
│   ├── app.py              # Gradio Web UI 与主流程
│   ├── arxiv_fetcher.py    # arxiv RSS 论文抓取
│   ├── llm_filter.py       # LLM 调用与论文评分
│   ├── prompts.py          # LLM System/User Prompt
│   ├── models.py           # 数据模型
│   ├── config_loader.py    # YAML 配置加载
│   ├── config.yaml         # 配置文件
│   └── requirements.txt    # 依赖
│
├── V2/                     # 新版：前后端分离（多数据源）
│   ├── backend/            # FastAPI 后端
│   │   ├── api.py          # REST API 端点
│   │   ├── config.py       # 配置加载 + 会议/期刊列表
│   │   ├── models.py       # Pydantic 数据模型
│   │   ├── fetchers/       # 数据源抓取器
│   │   │   ├── arxiv_fetcher.py      # arxiv (RSS + API)
│   │   │   ├── dblp_fetcher.py       # DBLP 搜索 API
│   │   │   ├── s2_fetcher.py         # Semantic Scholar API
│   │   │   └── openreview_fetcher.py # OpenReview API
│   │   └── services/       # 业务逻辑
│   │       ├── pipeline.py           # 主流程编排
│   │       ├── llm_service.py        # LLM 评分 + 翻译
│   │       └── prompts.py            # 提示词模板
│   ├── frontend/           # Gradio 前端
│   │   └── gradio_app.py   # Web UI（调用后端 API）
│   ├── run_backend.py      # 启动后端 (端口 8000)
│   ├── run_frontend.py     # 启动前端 (端口 7860)
│   ├── run_dev.py          # 同时启动后端 + 前端
│   ├── config.yaml         # 配置文件
│   ├── pyproject.toml      # uv 项目依赖声明
│   └── requirements.txt    # 兼容旧方式的依赖文件（可选）
│
├── .venv/                  # uv 自动创建的虚拟环境
└── README.md
```

---

## 数据源详解

系统整合了 4 个学术数据源，各有侧重：

### 1. arxiv — 预印本论文平台

[arxiv.org](https://arxiv.org) 是最大的学术预印本平台，研究者可以自由上传论文（无需经过同行评审）。本系统支持两种 arxiv 接入方式：

| 方式 | 地址 | 特点 | 使用场景 |
|------|------|------|----------|
| **RSS** | `rss.arxiv.org/rss/{分类}` | 仅当日新论文，速度最快 | 不选日期范围时默认使用 |
| **API** | `export.arxiv.org/api/query` | 可按日期范围/关键词/分类灵活查询历史论文 | 选择了日期范围，或 RSS 为空时自动回退 |

**执行逻辑**：
- 不选日期 → 先尝试 RSS 获取当日论文 → 如果为空（如周末/节假日）自动回退到 API 查最近 3 天
- 选了日期范围 → 直接用 API 查询
- arxiv 论文自带摘要和 PDF 链接，数据最完整

> **注意**：arxiv RSS 仅在 **美东时间工作日** 更新（约 UTC 0:00），周末和节假日没有新数据。

### 2. DBLP — 学术论文目录索引

[dblp.org](https://dblp.org) 是德国特里尔大学维护的计算机科学文献数据库，**自动收录了所有主流会议和期刊每年的每一篇论文的元数据**（标题、作者、年份、出版链接）。

- ✅ 通过 `venue:CVPR` 等语法可精确按会议/期刊筛选
- ✅ 覆盖 CVPR、ICCV、NeurIPS、ICML、ICLR、AAAI 等所有顶会的所有年份
- ❌ **不存储摘要和 PDF**，需要其他数据源补全

**数据补全流程**：DBLP 获取到论文列表 → Semantic Scholar 按标题搜索补全摘要 → 如仍无 PDF，自动用 arxiv API 按标题搜索对应的 arxiv 版本。

### 3. Semantic Scholar — 学术搜索引擎

[semanticscholar.org](https://www.semanticscholar.org) 是 Allen AI 维护的学术搜索引擎，建立了超过 2 亿篇论文的索引，包含：

- ✅ 论文摘要、引用关系、开放获取 PDF 链接
- ✅ 论文的 arxiv ID 等外部标识符（用于 PDF 回退）
- ✅ 关键词搜索 + 按年份/会议过滤

**在本系统中的角色**：主要用于为 DBLP 论文**补全摘要和 PDF 链接**。当 Semantic Scholar 返回了论文的 ArXiv ID 时，会自动生成 arxiv PDF 链接。

### 4. OpenReview — ML 顶会审稿平台

[openreview.net](https://openreview.net) 是 ICLR/NeurIPS/ICML 等 ML 顶会的审稿提交平台：

- ✅ 完整的论文 PDF、摘要、审稿意见
- ✅ 可查询特定年份特定会议的所有投稿
- ⚠️ 仅覆盖 ICLR、NeurIPS、ICML 三个会议

---

## V2 检索调度逻辑（重点）

很多同学会问：为什么查 ICML 时会看到 OpenReview 的日志，而不是先看到 DBLP？

核心结论：**V2 对多数据源是并发抓取，不是串行“先 A 后 B”。**

### 1) 前端如何决定启用哪些数据源

- 选了 arxiv 分类（如 `cs.CV`）→ 启用 `arxiv`
- 选了会议/期刊（如 `ICML`、`CVPR`）→ 启用 `dblp`
- 若选中的会议属于 OpenReview 会议（`ICLR` / `NeurIPS` / `ICML`）且你手动勾选了 OpenReview 开关 → 额外启用 `openreview`

也就是说，选择 `ICML` 时默认只查 `dblp`；只有开启开关才会同时查 `openreview`。

### 2) 后端执行方式：并发，不保证日志顺序

- 后端会把已启用的数据源一起提交并发任务
- 因为网络返回时延不同，日志打印顺序可能是 OpenReview 先出现，也可能 DBLP 先出现
- 这**不代表**系统在逻辑上“优先 OpenReview”

### 3) 各数据源在流程中的关系

- `arxiv`：预印本抓取（有摘要，通常有 PDF）
- `dblp`：会议/期刊结构化元数据（标题、作者、年份），通常无摘要
- `openreview`：ICLR/NeurIPS/ICML 的审稿平台数据（含论坛/PDF 链接）
- `semantic scholar`：主要作为补全器，为缺摘要/缺 PDF 的论文补全信息

### 3.5) 查询条件是不是“只有关键词”？

不是。当前是“结构化条件 + 关键词（可扩展）”的组合：

- arxiv：分类 + 日期范围
- DBLP：会议/期刊 + 年份范围 + 关键词
- OpenReview（可选）：会议 + 年份 + 关键词

其中关键词部分支持 `LLM 扩展关键词`（默认开启）：

- 输入你的关键词 + 研究兴趣
- LLM 自动生成若干同义/相关技术词
- DBLP 对这些词并行召回，最后统一去重并交给 LLM 做相关性精排

因此，LLM 在系统里承担两层作用：

- 检索前：扩展关键词，提升召回
- 检索后：语义相关性评分，提升精度

### 4) 为什么 ICML 会先看到 OpenReview 报错

你看到的是日志时间顺序，不是策略优先级。

此外，当前网络环境下 OpenReview 可能对匿名请求返回 `403 Forbidden`。V2 已加入回退：

- OpenReview 某年抓取返回 403
- 自动回退到 DBLP 同会议同年份抓取

因此 ICML 不会因为 OpenReview 403 而整体“查不到”。

### 5) 是否可以改成“只查 DBLP，不自动查 OpenReview”

可以，且**当前已是这个默认策略**。现在的行为是：

- 默认只启用 DBLP
- 仅当用户显式勾选 OpenReview 时才启用

---

## PDF 获取的三重回退机制

对于非 arxiv 来源（DBLP / OpenReview）的论文，系统实现了三层 PDF 检索回退：

```
1️⃣ 数据源自带 PDF   →  DBLP 的出版社链接 / OpenReview 直接下载
        ↓ 没有
2️⃣ Semantic Scholar  →  查找 openAccessPdf 或 ArXiv ID
        ↓ 仍然没有
3️⃣ arxiv API 标题搜索 →  按论文标题精确搜索 arxiv，拼接 PDF 链接
```

这确保了绝大多数论文都能获得可用的 PDF 下载链接（前提是作者在 arxiv 上传过该论文的预印本版本）。

---

## 支持的会议/期刊

### 会议 (12 个)

| 简称 | 全名 | 领域 |
|------|------|------|
| CVPR | IEEE/CVF Conf. on Computer Vision and Pattern Recognition | 计算机视觉 |
| ICCV | IEEE/CVF International Conf. on Computer Vision | 计算机视觉 |
| ECCV | European Conf. on Computer Vision | 计算机视觉 |
| NeurIPS | Advances in Neural Information Processing Systems | 机器学习 |
| ICML | International Conf. on Machine Learning | 机器学习 |
| ICLR | International Conf. on Learning Representations | 机器学习 |
| AAAI | AAAI Conf. on Artificial Intelligence | AI 综合 |
| IJCAI | International Joint Conf. on Artificial Intelligence | AI 综合 |
| MM | ACM International Conf. on Multimedia | 多媒体 |
| WWW | The Web Conference | Web |
| ACL | Annual Meeting of the ACL | NLP |
| EMNLP | Conf. on Empirical Methods in NLP | NLP |

### 期刊 (3 个)

| 简称 | 全名 |
|------|------|
| TIP | IEEE Trans. on Image Processing |
| TPAMI | IEEE Trans. on Pattern Analysis and Machine Intelligence |
| TIFS | IEEE Trans. on Information Forensics and Security |

---

## 快速开始 (V2)

### 0. 配置文件准备（首次克隆后）

项目仓库中不提交真实密钥，已提供示例配置文件：

- `config_example.yaml`
- `V1/config_example.yaml`
- `V2/config_example.yaml`

请按需复制为真实配置文件并填写你自己的 API Key：

```bash
copy config_example.yaml config.yaml
copy V1\config_example.yaml V1\config.yaml
copy V2\config_example.yaml V2\config.yaml
```

> `config.yaml` 已在 `.gitignore` 中忽略，不会上传到 GitHub。

### 1. 使用 uv 创建环境并安装依赖

```bash
cd V2
uv sync
```

首次使用若未安装 uv：

```bash
pip install uv
```

### 2. 配置 API

编辑 `V2/config.yaml`：

```yaml
# LLM API 配置（兼容 OpenAI 接口）
api_key: "your-api-key"
base_url: "https://api.openai.com/v1/"    # 或智谱、DeepSeek 等
model: "gpt-4o-mini"                      # 模型名称

# 关注的 arxiv 分类
categories:
  - "cs.CV"
  - "cs.AI"

# 关注的会议/期刊（从上表中选择简称）
venues: []

# 研究兴趣（LLM 据此评分）
research_interests:
  - "image generation and synthesis (diffusion models, GANs, etc.)"
  - "AI-generated image detection and deepfake detection"

# 相关性阈值（1-10），低于此分数的论文不展示
relevance_threshold: 6
```

> **支持的 LLM 后端**：OpenAI、智谱 GLM、DeepSeek、Moonshot、通义千问等任何兼容 OpenAI 接口的服务。

### 3. 启动服务

```bash
# 方式一：分别启动
uv run python V2/run_backend.py     # 后端 API → http://localhost:8000
uv run python V2/run_frontend.py    # 前端 UI  → http://localhost:7860

# 方式二：一键启动
uv run python V2/run_dev.py         # 同时启动后端 + 前端
```

启动后访问 http://localhost:7860 使用 Web 界面。

### 4. API 端点

后端提供以下 REST API：

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查 |
| GET | `/api/venues` | 获取支持的会议/期刊列表 |
| GET | `/api/config` | 获取当前配置 |
| POST | `/api/search` | 搜索 + LLM 评分（主接口） |
| POST | `/api/translate` | 翻译论文摘要 |
| POST | `/api/export` | 导出论文为 CSV/Markdown |

---

## 使用方法

1. 在界面左侧选择 **数据源**（arxiv / DBLP + 会议）
2. 设置 **日期范围**、**关键词**（DBLP 需要）
3. 编辑 **研究兴趣**（每行一个方向）
4. 调整 **相关性阈值**（建议 5-7）
5. 点击 **开始搜索** → 等待抓取 + LLM 评分
6. 结果按分数降序展示，支持 **CSV/Markdown 导出**

## 处理流程

```
数据抓取       摘要补全         PDF回退         去重        LLM评分       翻译
┌──────┐    ┌──────────┐    ┌──────────┐    ┌────┐    ┌─────────┐   ┌──────┐
│arxiv │    │Semantic  │    │arxiv API │    │标题│    │相关性   │   │标题  │
│DBLP  │───→│Scholar   │───→│标题搜索  │───→│去重│───→│评分 1-10│──→│摘要  │
│OpenR.│    │补全摘要  │    │补全 PDF  │    │    │    │匹配兴趣 │   │翻译  │
└──────┘    └──────────┘    └──────────┘    └────┘    └─────────┘   └──────┘
```

---

## V1 版本（旧版）

V1 是单体 Gradio 应用，仅支持 arxiv 数据源：

```bash
cd V1
uv venv
uv pip install -r requirements.txt
uv run python app.py   # → http://localhost:7860
```

> 说明：V1 保留 `requirements.txt`，V2 推荐使用 `uv + pyproject.toml`。

---

## 注意事项

- **arxiv RSS** 仅在美东时间工作日更新，周末/节假日无新论文，系统会自动回退到 API
- **DBLP** 不提供论文摘要，系统通过 Semantic Scholar 自动补全
- **PDF 链接** 会经过三重回退（数据源直链 → S2 开放获取 → arxiv 标题搜索）
- LLM API 调用会产生费用，论文数量多时注意 token 消耗
- Semantic Scholar 和 arxiv API 有速率限制，大批量查询时会自动限速
