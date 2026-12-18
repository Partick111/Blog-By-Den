# 个人博客项目文档（Vue 3 前端 + Django 后端 + RAG AI 助手）

本仓库为个人博客全栈项目，由两个子项目组成：

| 子项目 | 目录 | 职责 |
| --- | --- | --- |
| 前端 | `blog/` | Vue 3 + Vite + TypeScript 单页应用：首页卡片、文章列表 / 详情 / 编辑、关于页、我的项目、生活记录、推荐分享、音乐播放器、AI 助手面板（WebSocket 流式对话） |
| 后端 | `blog_terminal/` | Django 6 + DRF + Channels：JWT 认证、文章 CRUD（发布 / 编辑 / 删除，仅博主）、Word `.docx` 导入（mammoth 图文解析 + OMML 公式转 LaTeX + EMF / WMF 公式图片转换 + 图片落草稿区）、统计（浏览量 / 点赞）、音乐歌单与上传、AI 助手（RAG 知识库检索 + 联网搜索 + 流式问答 + 对话记忆 + 模型配置 + AI 排版分段） |

> 说明：前端页面级细节（卡片布局、组件、localStorage 键等）另见 `blog/README.md`；本文档覆盖全栈架构、环境搭建、后端接口与 AI 系统实现，配置项以 `blog_terminal/blog_terminal/settings.py` 当前代码为准。

---

## 1. 整体架构

```
浏览器（Vue 3 SPA）
  │  http://localhost:2026（Vite dev server，host: true 允许局域网访问）
  ├── /api/** ──────代理──────▶ Django / daphne（127.0.0.1:8080）
  └── /ws/ai/chat/ ─代理(WS)──▶ Django Channels（WebSocket 流式问答）
                                    │
                                    ├── MySQL：认证 / 统计 / AI 配置 / 对话记忆 / IndexJob 索引队列
                                    ├── 后台 worker（manage.py run_index_worker）：读库结构化提取并同步向量库
                                    ├── Milvus（127.0.0.1:19530）：向量知识库 blogRAG（版本化集合 + 活跃集合指针）
                                    ├── acedata：全站固定嵌入模型 text-embedding-3-small
                                    ├── 用户自配大模型：OpenAI 兼容接口（对话生成）
                                    └── 联网搜索：官方搜索 API 优先（Tavily / Serper / Brave），未配置 / 失败回退 Bing（知识库未命中时）
```

### 端口与地址

| 服务 | 地址 | 说明 |
| --- | --- | --- |
| 前端开发服务器 | `http://localhost:2026` | Vite；`/api`、`/media`、`/ws` 代理到后端 8080 |
| 后端 | `http://127.0.0.1:8080` | daphne 接管 runserver，同一端口提供 REST 与 WebSocket |
| MySQL | `127.0.0.1:3306` | 默认库 `blog_vue_django`（utf8mb4） |
| Milvus | `http://127.0.0.1:19530` | Docker standalone；库 `blogRAG` / 版本化集合 `blog_chunks_v<unix_ts>`（活跃集合由 `.rag_active_collection.json` 指针确定） |

---

## 2. 技术栈

### 前端（blog/）

| 类别 | 技术 |
| --- | --- |
| 框架 / 构建 | Vue 3.5、Vite 6、TypeScript 5.6（`vue-tsc -b` 类型检查） |
| 状态 / 路由 | Pinia、Vue Router 4（history 模式，8 条路由 + requiresAuth 守卫） |
| 样式 | Tailwind CSS v4（PostCSS 接入，无 tailwind.config，主题变量在 CSS 内声明） |
| 内容渲染 | marked（Markdown）+ shiki（代码高亮 / 复制按钮）+ KaTeX（公式）+ DOMPurify（清洗） |
| 富文本编辑 | TinyMCE 7 自托管（`public/tinymce/`，GPL 许可，无 CDN 依赖） |
| 其它 | axios（统一封装 + JWT 注入）、dayjs、lucide-vue-next |

### 后端（blog_terminal/）

| 类别 | 技术 |
| --- | --- |
| 框架 | Django 6.0、Django REST Framework、SimpleJWT |
| ASGI / 实时 | Django Channels 4 + daphne（`daphne` 置于 INSTALLED_APPS 首位，runserver 自动接管） |
| 数据库 | MySQL（mysqlclient；django-environ 支持 `.env` 覆盖连接参数） |
| 向量库 | Milvus standalone（pymilvus 3.x；AUTOINDEX + COSINE） |
| AI 编排 | LangChain + LangGraph（固定问答状态图 + 自研 Django ORM Checkpointer） |
| 检索 | rank_bm25 + jieba（BM25 关键词通道）、向量通道、RRF 融合、专名门 + 多信号命中判定 |
| 文本提取 | lxml（HTML）+ markdown-it-py（Markdown）：保留标题层级 / 围栏代码 / 表格 / 公式 / 图片 alt |
| 联网搜索 | 官方搜索 API 优先（Tavily / Serper / Brave）+ 回退 Bing 结果页抓取（requests + lxml）+ Django cache 结果缓存 + URL 清洗 |
| 嵌入模型 | 全站固定 `openai:text-embedding-3-small`（1536 维，经 acedata 代理），用户不可配置 |

---

## 3. 目录结构

```
blog/                          # 工作区根目录
├── .github/workflows/ci.yml   # GitHub Actions：后端测试（MySQL service）+ 前端构建 / ESLint
├── blog/                      # 前端（详细说明见 blog/README.md）
│   ├── src/
│   │   ├── api/               # blog（文章 CRUD / 图片上传 / .docx 导入）/ content / stats / ai（AI 助手 + 摘要 / 排版）/ client（axios 实例）
│   │   ├── components/        # 约 30 个组件：AI 面板、认证弹窗、音乐面板、cards/ 首页卡片等
│   │   ├── composables/       # useAiChat（WS 流式对话）、usePageMeta（动态 meta / OG / JSON-LD）、useCenter、useSize
│   │   ├── config/            # site-content.json、card-styles.json、ai-models.ts（模型预设）、本地功能示例数据
│   │   ├── layout/            # AppLayout.vue（背景、导航、日夜切换、音乐入口、回到顶部）
│   │   ├── router/            # 路由表与标题设置
│   │   ├── stores/            # Pinia 10 个：auth / music / theme / size / life-records / projects / share-links 等
│   │   ├── styles/            # globals.css、article.css、theme.css
│   │   ├── types/             # 全站 TS 类型
│   │   ├── utils/             # markdown 渲染、auth 存储 / 事件、html-clean（粘贴清洗 / 规则分段）、TinyMCE 配置（导入 Word / AI 排版）、article-text、cn、噪声背景
│   │   └── views/             # Home / BlogList / BlogDetail / BlogEdit / About / ProjectList / Life / Share
│   ├── public/                # images/、tinymce/（自托管编辑器）
│   ├── vite.config.ts         # 端口 2026、/api、/media、/ws、/sitemap.xml、/robots.txt 代理
│   └── README.md              # 前端交接文档
└── blog_terminal/             # 后端
    ├── blog_terminal/
    │   ├── settings.py        # 全部后端配置（数据库 / JWT / CORS / AI_* 见第 5.1 节）
    │   ├── urls.py            # 根路由：/admin/、/api/ 与 SEO 端点（/sitemap.xml、/robots.txt、/share/blog/<slug>）
    │   └── asgi.py            # ASGI 入口：HTTP + WebSocket（AllowedHostsOriginValidator）
    ├── blog/
    │   ├── models.py          # 12 张表（文章 / 索引任务 / 统计 / 点赞 / AI 配置 / 会话 / 检查点 / 项目 / 生活 / 分享 / 关于，第 5.2 节）
    │   ├── views.py           # 全部 REST 接口视图
    │   ├── urls.py            # 应用路由（挂载于 /api/）
    │   ├── article_text.py    # 后端结构化提取（HTML lxml / Markdown markdown-it-py → ChunkDraft）
    │   ├── indexing.py        # IndexJob 编排（入队去重 / 载荷构建 / skip_locked 认领 / 重试）
    │   ├── serializers.py     # 注册校验（3-20 用户名 / ≥8 位密码 + Django 密码校验器）与用户序列化
    │   ├── docx_import.py     # Word .docx 导入（mammoth 解析 + 公式预处理 + 图片 / 公式图片落草稿区 + 上限校验，POST /api/blogs/import-docx/）
    │   ├── docx_structure.py  # Word 结构分析（标题样式 / 自动编号 / 代码块 / 视觉标题 → mammoth 段落计划）
    │   ├── docx_math.py       # OMML 公式 → LaTeX（$...$ / $$...$$）与 document.xml 预处理
    │   ├── ai_segment.py      # AI 排版：分段提示词 / 模型输出 JSON 解析 / 字符偏移严格校验
    │   ├── thumbnails.py      # 图片缩略图生成（Pillow，长边 ≤960px JPEG；照片墙与生活记录配图共用）
    │   ├── exceptions.py      # 统一错误格式 { "detail": "..." }
    │   ├── ws_ticket.py       # WebSocket 一次性连接票据（签发 / 消费，60 秒有效）
    │   ├── crypto.py          # 用户 API Key 加密存储（Fernet，密文 enc:v1: 前缀）
    │   ├── middleware.py      # WebSocket 一次性 ticket 认证（?ticket=）
    │   ├── url_safety.py      # 大模型接口地址 SSRF 校验（HTTPS / 白名单 / 私有地址 / DNS）
    │   ├── routing.py         # WebSocket 路由（ws/ai/chat/）
    │   ├── consumers.py       # AI 对话消费器（start/token/done/error 帧协议）
    │   ├── management/commands/run_index_worker.py  # 后台 worker：消费 IndexJob（--once / --sleep）
    │   ├── management/commands/eval_rag.py          # 检索评测集回归（TP/FP/FN/TN；--file / --strict）
    │   ├── ai_rag.py          # RAG 知识库：结构化分块 / 嵌入 / 影子集合 / 混合检索 / 多信号命中判定
    │   ├── ai_graph.py        # LangGraph 问答编排（query rewrite → 检索 → 生成 / 联网 → 拒答）
    │   ├── web_search.py      # 联网搜索（Tavily / Serper / Brave API 优先 + Bing 回退 + 缓存 + URL 清洗）
    │   ├── seo.py             # SEO 端点（/sitemap.xml、/robots.txt、分享预渲染页）
    │   ├── templates/blog/share_article.html  # 分享预渲染最小 HTML 模板（OG / Twitter Card / JSON-LD）
    │   ├── checkpointer.py    # Django ORM 版 LangGraph Checkpointer（对话记忆）
    │   ├── admin.py           # Admin：文章统计 / 点赞记录
    │   └── tests/             # 自动化测试包（helpers + auth / articles / index_jobs / ai_config / rag / ws / ai_graph / web_search / seo / life_images / docx_import / docx_math / ai_segment）
    ├── _eval/
    │   └── rag_queries.jsonl  # 检索评测集（8 条命中 + 4 条拒答）
    ├── deploy/
    │   ├── blog-index-worker.service.example  # 索引 worker systemd 服务示例
    │   └── nginx.conf.example                 # Nginx 生产配置示例（TLS / ASGI / WS / SEO 爬虫预渲染）
    └── requirements.txt       # 后端依赖（含 markdown-it-py、mammoth）
```

---

## 4. 快速开始

### 4.1 环境要求

| 项 | 要求 |
| --- | --- |
| Python | 3.13（后端） |
| Node.js | 建议 20+（前端） |
| MySQL | 已启动，并创建数据库 `blog_vue_django`（utf8mb4） |
| Milvus | 仅 AI 助手需要（Docker 启动 standalone 版即可） |
| Docker | 可选（运行 Milvus） |

### 4.2 启动后端

```bash
cd blog_terminal
pip install -r requirements.txt
python manage.py migrate            # 首次运行 / 升级建表（含 0013_indexjob）
python manage.py run_index_worker   # 另开终端：消费 IndexJob 队列（常驻；或定时 --once）
python manage.py runserver 127.0.0.1:8080
```

数据库连接默认 `root:root@127.0.0.1:3306/blog_vue_django`，可用环境变量或 `blog_terminal/.env`（存在时自动加载）覆盖：`MYSQL_DATABASE` / `MYSQL_USER` / `MYSQL_PASSWORD` / `MYSQL_HOST` / `MYSQL_PORT`。

> 本地开发需在 `blog_terminal/.env` 中显式设置 `DJANGO_DEBUG=true`：`DEBUG` 默认已反转为 `False`（安全默认值），未设置时会按生产模式执行启动校验并因缺少必备配置直接报错（模板见 `blog_terminal/.env.example`）。本地也需配置 `AI_CONFIG_ENCRYPTION_KEY`（用 `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` 生成），否则无法保存 / 读取用户 API Key；从旧版本升级时需先配好该密钥再执行 `python manage.py migrate`（0012 会把存量明文 Key 加密为密文）。

博主账号由后台开通：`python manage.py createsuperuser`（前端以 `is_superuser` 判定博主身份，控制写文章 / 编辑 / 删除入口）。

文章发布 / 编辑 / 下架 / 删除与 `IndexJob` 入队在数据库同一事务完成，向量同步由后台 worker 异步消费：开发时另开终端运行 `python manage.py run_index_worker`（空队列每 5 秒轮询，`--sleep` 可调），或定时执行 `python manage.py run_index_worker --once`；生产部署参考 `blog_terminal/deploy/blog-index-worker.service.example` 配置 systemd 常驻（或 `--once` + systemd timer）。worker 不运行时接口与页面不受影响，仅 AI 知识库索引会滞后（检索端会按数据库 published 过滤孤儿向量）。

### 4.3 启动 Milvus（AI 助手所需，可选）

```bash
docker compose -f <milvus-standalone-docker-compose.yml 所在目录>/milvus-standalone-docker-compose.yml up -d
```

默认连接 `http://127.0.0.1:19530`（可用环境变量 `MILVUS_URI` 覆盖）。未启动时浏览文章与登录不受影响，仅 AI 助手与知识库管理不可用。

### 4.4 启动前端

```bash
cd blog
npm install
npm run dev        # http://localhost:2026
npm run build      # 类型检查 + 生产构建（产物在 dist/）
npm run preview    # 本地预览构建产物
```

前端无需 `.env` 即可运行：`/api`、`/media`、`/ws`、`/sitemap.xml`、`/robots.txt` 由 Vite 代理到后端 8080（`VITE_API_BASE_URL` 可覆盖 API 前缀，默认 `/api`；`VITE_DEV_PROXY_TARGET` 可覆盖开发代理目标，默认 `http://127.0.0.1:8080`，`/ws` 自动换算为 `ws://`；域名确定后可在 `blog/.env` 设 `VITE_SITE_URL` 提供前端 canonical / OG 绝对地址，未设置输出相对路径）；文章、歌单、统计、认证、AI 均来自后端。

### 4.5 首次使用 AI 助手

1. 注册账号（普通读者）或使用博主账号登录；
2. 打开 AI 助手面板 → 标题栏「设置」→ 填写**自己的大模型**（选择厂商自动填接口地址，OpenAI 兼容协议）+ API Key → 点「测试连通性」；
3. 确认后台 worker 已运行（`python manage.py run_index_worker`）；博主账号在设置弹窗「知识库」区块点「重建知识库」做一次全量收录（后端读取数据库已发布文章原文结构化提取，写入版本化影子集合校验后原子切换；旧版集合结构也由此升级）；此后发布 / 编辑 / 下架 / 删除文章由 `IndexJob` 队列自动同步向量库（重建成功后会把已覆盖文章的 pending index 任务一并置 done，worker 不会重复嵌入）；
4. 面板提问即走「知识库检索（多轮先改写追问）→ 未命中联网搜索」，回答逐字流式渲染、下方展示来源。

### 4.6 自动化测试与 CI

```bash
cd blog_terminal
python manage.py test blog.tests -v 2   # 197 项测试：MySQL 测试库自动建删，外部依赖全部 mock（断网可跑）
python manage.py eval_rag               # 检索评测集回归（需 Milvus 与嵌入服务可用）；--strict 有误判则非零退出
```

- 后端测试包 `blog_terminal/blog/tests/`：`helpers.py` + `test_auth.py`（注册 / 验证码 / 登录 / 密保 / 改密 / 注销 / 限流）、`test_articles.py`（列表草稿隔离 / CRUD / 统计点赞 / IndexJob 入队）、`test_index_jobs.py`（入队去重 / 认领 / 重试 / worker `--once` / 重建后 pending 任务置 done）、`test_ai_config.py`（Key 加密打码 / SSRF / 连通性测试权限）、`test_rag.py`（结构化提取分块 / 隐式小节识别 / 专名门 / 命中融合 / 嵌入预算 / eval_rag）、`test_ws.py`（ticket / 4401·4402 / 会话归属 / 限流 / 流式帧）、`test_ai_graph.py`（query rewrite / 图节点 / 端到端）、`test_web_search.py`（URL 清洗 / 搜索 API 与 Bing 解析 / 回退 / 缓存 / 拒答分级）、`test_seo.py`（sitemap / robots / 分享预渲染页 / XSS 转义）、`test_life_images.py`（生活记录配图上传缩略图 / 列表 image_thumbs 与存量补生成 / 照片墙回归）、`test_docx_import.py`（.docx 标题映射 / 公式转 LaTeX / 元文件公式图片转换 / 图片落草稿区 / 大小与图片上限 / 非法文件拒绝）、`test_docx_math.py`（OMML→LaTeX 转换覆盖 / document.xml 预处理与 AlternateContent 回退）、`test_ai_segment.py`（AI 排版偏移校验 / 非法输出重试一次 / 权限 / 限流）；
- CI（`.github/workflows/ci.yml`，push / pull_request 触发）：backend job 使用 ubuntu-latest + MySQL 8 service + Python 3.13 运行 `blog.tests`；frontend job 使用 Node 20 执行 `npm ci`、`npm run build`、`npx eslint .`。

---

## 5. 后端设计

### 5.1 配置速查（settings.py）

| 配置项 | 当前值 | 说明 |
| --- | --- | --- |
| `DEBUG` | `False`（默认） | 安全默认值：未显式声明一律按生产处理；本地开发在 `blog_terminal/.env` 显式设 `DJANGO_DEBUG=true` |
| `SECRET_KEY` | 仅 `DEBUG=True` 有开发值 | 读取 `DJANGO_SECRET_KEY`；`DEBUG=False` 未配置直接拒绝启动（末尾生产校验还检查非开发前缀且长度 ≥32） |
| `ALLOWED_HOSTS` | `["127.0.0.1", "localhost"]` | 同时用于 WebSocket 握手的 Origin 校验（见 FAQ Q1），局域网 IP 访问需追加 |
| `CHANNEL_LAYER_BACKEND` / `CHANNEL_REDIS_URL` | `memory`（默认）/ 可切 `redis` | 默认单进程内存通道层；多进程部署设 `CHANNEL_LAYER_BACKEND=redis`（需先安装 channels-redis，地址用 `CHANNEL_REDIS_URL` 覆盖） |
| `DATABASES` | MySQL `blog_vue_django` | 连接参数可经环境变量 / `.env` 覆盖 |
| `SIMPLE_JWT` | access 7 天 / refresh 30 天 / Bearer | 个人站点减少重登频率 |
| `CORS_ALLOWED_ORIGIN_REGEXES` | localhost / 127.0.0.1 任意端口 | 前端经 Vite 代理时同源，不受跨域影响；直连 8080 时才需要 |
| `MILVUS_URI` / `MILVUS_DB_NAME` / `AI_RAG_COLLECTION` | `127.0.0.1:19530` / `blogRAG` / `blog_chunks` | 向量库连接与集合名 |
| `AI_RAG_SCORE_THRESHOLD` | `0.35` | 向量高置信命中阈值（3-small 实测：高度相关 0.55+、中等 0.35-0.5、无关 <0.3）；与下方 BM25 补充信号做多信号融合判定 |
| `AI_RAG_SCORE_THRESHOLD_LOW` | `0.22` | 多信号融合的向量下界：向量 ≥ 此值且 BM25 关键词命中时也判命中 |
| `AI_RAG_BM25_COVERAGE_MIN` | `0.5` | BM25 补充命中的查询 token 覆盖率下限（查询有效 token 在最高分 chunk 中的覆盖比例） |
| `AI_RAG_CHUNK_SIZE` / `AI_RAG_CHUNK_OVERLAP` | `500` / `80` | 分块参数 |
| `AI_RAG_TOP_K` | `4` | 混合检索融合后取前 N 条作为上下文 |
| `AI_EMBED_MODEL` | `openai:text-embedding-3-small` | **全站固定**，用户不可配置（见 5.5 注意事项） |
| `AI_EMBED_API_KEY` / `AI_EMBED_BASE_URL` | acedata 代理 | base_url 只填根地址 `https://api.acedata.cloud/openai` |
| `AI_EMBED_CTX_LENGTH` | `False` | 关闭 LangChain 的 tiktoken token 数组输入（acedata 只接受字符串，见 5.5 踩坑记录） |
| `AI_EMBED_DAILY_BUDGET` | `0`（不限） | 全局嵌入日预算：按自然日 cache 计数，超限返回「今日 AI 检索额度已用完，请明天再试」且不调用外部嵌入 |
| `ALLOW_REGISTRATION` | `True` | 是否开放公开注册；设 `false` 时注册接口返回 403「当前站点已关闭注册」 |
| `REGISTRATION_INVITE_CODE` | 空（不校验） | 非空时注册必须携带 `invite_code` 且一致，否则 400「邀请码不正确」 |
| `AI_LLM_ALLOWED_HOSTS` | 6 家预置厂商域名 | 大模型接口地址白名单（SSRF 防护，命中直接放行，不解析 DNS） |
| `AI_LLM_ALLOW_PRIVATE_HOSTS` | 跟随 `DEBUG` | 是否允许接口地址指向内网 / 本机（本地 Ollama）；生产默认禁止并强制 HTTPS |
| `AI_CONFIG_ENCRYPTION_KEY` | 空（生产必填） | 用户 API Key 加密密钥（Fernet，密文以 `enc:v1:` 前缀落库；`DEBUG=False` 启动校验要求非空；本地开发也需配置后才能保存 / 读取 Key） |
| `SITE_URL` | 空（按请求 Host 拼装） | 站点对外绝对地址（SEO 用：sitemap / robots / 分享预渲染页），形如 `https://blog.example.com`（不带末尾斜杠）；留空按请求 Host / `X-Forwarded-*` 动态拼装 |
| `WEB_SEARCH_PROVIDER` | 空（仅 Bing 回退） | 联网搜索 API 厂商：`tavily` / `serper` / `brave`；留空或未配 Key 时走 Bing 回退 |
| `WEB_SEARCH_API_KEY` | 空 | 对应厂商 API Key（官方搜索 API 优先） |
| `WEB_SEARCH_FALLBACK_BING` | `True` | API 未配置 / 失败时是否回退 Bing 结果页抓取；`false` 时未命中且无有效结果直接走拒答话术 |
| `WEB_SEARCH_CACHE_TTL` | `600` | 联网搜索结果缓存秒数（Django cache 键 `web_search:{sha1(规范化 query)}`）；`0` 关闭缓存 |
| `BLOGS_DIR` / `BLOGS_UPLOAD_MAX_MB` | `blogs` / `10` | 编辑器插图子目录（草稿区 `_drafts/`）与单文件上传上限（MB） |
| `BLOGS_IMPORT_DOCX_MAX_MB` / `_MAX_IMAGES` / `_MAX_UNZIPPED_MB` | `20` / `50` / `150` | Word `.docx` 导入限制：文件大小（MB）/ 内嵌图片张数 / 解压后总大小（MB，防 zip 炸弹） |
| `DEFAULT_THROTTLE_RATES["ai-format"]` | `10/min` | AI 排版接口（`/api/ai/segment/`）每用户限流（与摘要 / 连通性测试同档） |

### 5.2 数据模型（12 张表）

| 表 | 职责 | 关键字段与约束 |
| --- | --- | --- |
| `Article` | 文章正文（唯一数据源） | `slug`（唯一）、`title / summary / content / format / categories / tags / cover / date`；发布 / 编辑 / 删除仅博主；删除为物理删除并级联清理同 slug 的统计与点赞 |
| `IndexJob` | 知识库索引任务队列 | `slug / action(index \| delete) / status(pending \| running \| done \| failed) / attempts / last_error / created_at / finished_at`；与文章写库同事务入队，同 slug 旧 pending 合并去重；`status + created_at` 联合索引；worker 失败 3 次（`MAX_ATTEMPTS`）置 failed；重建知识库成功后已覆盖文章的 pending index 任务置 done |
| `ArticleStats` | 文章浏览量统计 | `slug`（唯一）、`views`；浏览量自增用 `F()` 原子更新防并发丢失 |
| `ArticleLike` | 点赞记录 | `(user, slug)` 数据库唯一约束保证一人一赞；并发重复请求幂等 |
| `AIConfig` | 用户大模型配置（一人一条） | `llm_provider / llm_model / llm_base_url / llm_api_key`；Key 加密存储（`enc:v1:` Fernet 密文，字段上限 1000），读接口基于明文打码返回 |
| `ChatThread` | AI 会话元数据 | `thread_id`（UUID，唯一）、`title`（首条消息截断 30 字）、归属用户 |
| `ThreadCheckpoint` | LangGraph 检查点 | 二进制序列化状态；`(thread_id, checkpoint_ns, checkpoint_id)` 唯一 |
| `ThreadWrite` | LangGraph 中间写入 | 与 checkpoint 配套；`(thread_id, ns, checkpoint_id, task_id, idx)` 唯一 |
| `Project` | 我的项目 | `name / description / tags(JSON) / url / sort_order`；新增取当前最小值-10 排最前；删除为物理删除 |
| `LifeRecord` | 生活记录 | `date / title / content / mood / images(JSON 原图 URL)`；序列化附带只读 `image_thumbs`（与 images 一一对应的缩略图 URL，空串回退原图）；按 `(-date, -id)` 排序（同日新建在前） |
| `ShareLink` | 分享链接 | `name / url / description / sort_order`；新增取当前最大值+10 追加末尾 |
| `AboutContent` | 关于页（单例，pk=1） | `title / html`；富文本由 TinyMCE 维护，正文纯文本非空校验 |

### 5.3 REST API 一览（均挂载于 `/api/`）

**认证**

| 接口 | 权限 | 说明 |
| --- | --- | --- |
| `POST /api/auth/register/` | 公开（可关闭） | 注册普通读者（用户名 3-20、密码 ≥8 并经 Django 密码校验器检查常见 / 纯数字密码、大小写不敏感查重）；`ALLOW_REGISTRATION=false` 时 403，配置 `REGISTRATION_INVITE_CODE` 时须携带 `invite_code`（否则 400）；201 返回 `{ token, refresh, user }` |
| `POST /api/auth/login/` | 公开 | 登录（用户名大小写不敏感） |
| `GET /api/auth/me/` | 登录 | 当前用户 `{ id, username, is_superuser }` |
| `POST /api/auth/logout/` | 公开 | 无状态登出（前端清除本地 token 即完成） |

**站点内容**

| 接口 | 权限 | 说明 |
| --- | --- | --- |
| `GET /api/categories/` | 游客 | 文章分类列表（`{ slug, name }`），发布 / 编辑表单下拉用 |
| `GET /api/projects/` | 游客 | 我的项目列表（按 sort_order，新增排最前） |
| `POST /api/projects/` | 博主 | 新增项目（自动置顶） |
| `PUT / DELETE /api/projects/{id}/` | 博主 | 编辑 / 物理删除项目 |
| `GET /api/life/` | 游客 | 生活记录列表（日期倒序、同日新建在前）；每条附带只读 `image_thumbs`（与 `images` 一一对应的缩略图 URL，`/media/life/` 存量图首次列表按需补生成，空串回退原图） |
| `POST /api/life/` | 博主 | 新增记录（`image_thumbs` 为只读派生，忽略客户端传值） |
| `PUT / DELETE /api/life/{id}/` | 博主 | 编辑 / 物理删除记录 |
| `POST /api/life/upload/` | 博主 | 上传生活记录配图（multipart 字段 `file`）；存 `MEDIA_ROOT/life/` 并用 Pillow 生成 `life/thumbs/<stem>.jpg` 缩略图（长边 ≤960px、JPEG 质量 78，GIF 不生成）；返回 `{ ok, image: { file, url, thumb } }`，`thumb` 为空串时前端回退原图 |
| `GET /api/share/` | 游客 | 分享链接列表（按 sort_order，新增追加末尾） |
| `POST /api/share/` | 博主 | 新增链接（追加末尾） |
| `DELETE /api/share/{id}/` | 博主 | 物理删除链接 |
| `GET /api/about/` | 游客 | 关于页单例 `{ title, html }`（富文本） |
| `PUT /api/about/` | 博主 | 保存关于页（正文纯文本非空校验） |

**文章编辑器辅助**

| 接口 | 权限 | 说明 |
| --- | --- | --- |
| `POST /api/blogs/import-docx/` | 博主 | 导入 Word `.docx`（multipart 字段 `file`）：先由 `docx_math.py` 预处理 `word/document.xml`——Word 原生公式（OMML，`m:oMathPara` / `m:oMath`）转为 `$$...$$` / `$...$` LaTeX 文本（分式 / 上下标 / 根式 / 括号 / 求和积分 / 函数极限 / 重音 / 矩阵 / 方程组 / 常见符号，阅读页由 KaTeX 渲染；`mc:AlternateContent` 优先取含公式的 Choice 分支；解析失败的公式跳过并计入 `warnings`）；再由 `docx_structure.py` 直接解析 `document.xml` + `styles.xml` + `numbering.xml` 生成段落计划——沿 `basedOn` 继承链 / `outlineLvl` / 中英文标题样式名识别标题，`numbering.xml` 还原自动编号文本（如 `1.1`）并补回标题前缀，多级数字编号段落带视觉标题信号（整段加粗 + 字号明显大于正文 + 短句无句末标点）时转对应层级标题，否则输出带编号前缀的普通段落（不再落成 `<ol>` 被显示成 `i.`），无样式手动视觉标题保守转 `h2`，连续代码段落（代码样式 / 全等宽字体 / 底纹 + 代码特征）合并为 `<pre><code>`；随后经 mammoth 的 `transform_document` 按计划重建语义 HTML（Title→h1、Heading 1/2/3→h2/h3/h4，中英文标题样式名均可，列表 / 表格由 mammoth 转换）；内嵌图片经 Pillow 校验后写入 `media/blogs/_drafts/` 并替换为草稿区 URL（SVG 或损坏图片跳过、正文保留占位并计入 `warnings`）；EMF / WMF 公式图片（MathType / 旧版公式编辑器 3.0 预览图）优先用 Pillow（Windows 自带 GDI 解码，非 placeable WMF 经 `SetWinMetaFileBits` 转 EMF）或本机 `soffice` / `inkscape`（Linux，20 秒超时）转 PNG 后导入，失败跳过并计入 `warnings`；返回 `{ ok, html, warnings }`，文章保存时由 `settle_blog_html` 归位；限制：文件 ≤ 20MB、图片 ≤ 50 张、解压后总大小 ≤ 150MB（`BLOGS_IMPORT_DOCX_*` 可配），仅支持 `.docx` |

**文章统计**

| 接口 | 权限 | 说明 |
| --- | --- | --- |
| `GET /api/articles/stats/?slugs=a,b,c` | 游客 | 批量统计（≤200 篇，按请求顺序返回，未统计补零） |
| `GET /api/articles/{slug}/stats/` | 游客 | `{ slug, views, likes, liked }`；登录时 `liked` 反映当前用户是否已赞 |
| `POST /api/articles/{slug}/view/` | 游客 | 浏览量 +1（进入详情页调用） |
| `POST /api/articles/{slug}/like/` | 登录 | 一人一赞；重复请求幂等返回，不重复计数 |

**AI 助手**

| 接口 | 权限 | 说明 |
| --- | --- | --- |
| `POST /api/ai/ws-ticket/` | 登录 | 签发 WebSocket 一次性连接票据（60 秒内有效、用后即焚，30 次/分钟）；响应 `{ ticket, expires_in }` |
| `POST /api/ai/chat/` | 登录 | 同步单轮兜底问答（无记忆）；`{ message }` → `{ reply, sources, used_web }` |
| `GET / PUT /api/ai/config/` | 登录 | 读 / 存**自己的**大模型配置（按用户隔离；Key 加密存储、打码返回，提交空值或原打码值视为不修改；接口地址做 SSRF 校验：仅厂商预设域名或公网 HTTPS，见 `blog/url_safety.py`） |
| `POST /api/ai/config/test/` | 登录（embed 仅博主） | 连通性测试：`{ kind: 'llm' \| 'embed', ... }` → `{ ok, detail }`；`llm` 先做 SSRF 校验再外呼并禁止跟随重定向（消耗用户自己的 Key）；`embed` 测试全站固定嵌入模型仅博主可用，普通用户 403「仅博主可测试全站嵌入模型」 |
| `POST /api/ai/segment/` | 博主 | AI 智能排版：`{ text }`（≤8000 字）→ `{ paragraphs: [{ start, end, type }] }`（0 基、左闭右开的字符偏移，`type` ∈ `paragraph` / `h2` / `h3` / `h4`）；后端严格校验（有序不重叠、覆盖全部非空白字符、单段非空白），模型输出非法时带反馈重试一次，两次失败返回 502；使用用户自配大模型（timeout 45s），未配置返回 400；独立限流 `ai-format: 10/min` |
| `POST /api/ai/rag/rebuild/` | 博主 | 无参；后端读取数据库全部已发布文章原文 → 结构化提取 → 向量化 → 写入版本化影子集合（数量 + 抽样检索校验）→ 原子切换活跃指针；失败清理新集合，旧知识库不变；无已发布文章返回 400；重建成功后将已覆盖文章的 pending index 任务置 done（重建期间新入队的任务与 delete / 草稿任务不受影响；收尾清理为 best-effort，失败仅记 WARNING 不推翻重建结果，任务留给 worker 幂等补做） |
| `GET /api/ai/rag/status/` | 博主 | 知识库状态（`milvus_ok / collection_exists / collection / chunks / articles / slugs`） |
| `GET /api/ai/threads/` | 登录 | 会话列表（≤50 条，按最近活跃排序） |
| `GET /api/ai/threads/{id}/` | 登录（归属校验） | 会话信息 + 全量消息（从 checkpointer 最新状态回读，含来源） |
| `DELETE /api/ai/threads/{id}/` | 登录（归属校验） | 删除会话（连同对话记忆数据一并清除） |

**SEO 端点（根路径，不挂载于 `/api/`）**

| 接口 | 权限 | 说明 |
| --- | --- | --- |
| `GET /sitemap.xml` | 游客 | 站点地图（静态页 `/`、`/blog`、`/about` + 全部已发布文章 `/blog/<slug>`，草稿不出现；`application/xml; charset=utf-8`） |
| `GET /robots.txt` | 游客 | `User-agent: *` / `Disallow: /admin` / `Disallow: /api/` / `Sitemap: {站点}/sitemap.xml`（`text/plain; charset=utf-8`） |
| `GET /share/blog/<slug>` | 游客 | 分享预渲染最小 HTML（title / description / canonical / OG / Twitter Card / JSON-LD / 摘要 / 封面 / 「阅读全文」链接）；草稿与不存在返回 404 |

### 5.4 WebSocket 流式对话协议

- 地址：`ws(s)://<host>/ws/ai/chat/?ticket=<ticket>`（页面为 HTTPS 时自动用 `wss://`）
- 鉴权：浏览器 WebSocket 无法自定义请求头，前端先带 `Authorization: Bearer` 调 `POST /api/ai/ws-ticket/` 换取一次性 ticket（60 秒有效，握手成功即消费删除），再以 `?ticket=` 握手；避免将 7 天有效期的 JWT 放进 URL（访问日志 / 浏览器历史 / 明文抓包泄露）。票据存 Django cache（多进程部署需按《升级预案》切 Redis 共享）
- 关闭码：**先 accept 再 close**（accept 前直接 close 会被 daphne 转成 HTTP 403，前端拿不到自定义关闭码）；未携带凭证以 `4401` 关闭（前端清除登录态并引导重新登录），ticket 无效 / 过期 / 已使用以 `4402` 关闭（前端不清登录态，自动重新取票重连并补发当前提问一次）
- 连接内**串行处理**：上一条消息处理中再次发送会收到 `error` 帧提示稍候

| 方向 | 帧 | 说明 |
| --- | --- | --- |
| 客户端 → 服务端 | `{ "type": "chat", "message": "...", "thread_id": "..." }` | `message` ≤ 2000 字；`thread_id` 可空——首条消息自动新建会话 |
| 服务端 → 客户端 | `{ "type": "start", "thread_id": "..." }` | 会话就绪（新建时回传新 id） |
| 服务端 → 客户端 | `{ "type": "token", "content": "增量文本" }` | 流式片段（多次） |
| 服务端 → 客户端 | `{ "type": "done", "reply", "sources", "used_web" }` | 本轮完成；`reply` 为完整文本，前端用它覆盖增量 |
| 服务端 → 客户端 | `{ "type": "error", "detail": "..." }` | 失败原因（配置缺失 / 服务异常等） |

### 5.5 AI 助手：RAG 问答系统（核心）

整体链路：`提问 → query rewrite（多轮才启用）→ 混合检索（向量 + BM25）→ 命中判定 → 命中：基于文章片段生成回答；未命中：先声明「博客中没有找到相应内容」→ 联网搜索（API 优先 + Bing 回退 + 缓存 + URL 清洗）→ 基于搜索结果生成回答（无有效结果或信息不足时直接拒答）`。全程流式输出，回答附来源。

#### ① 知识库索引管线（article_text.py / indexing.py / ai_rag.py）

| 环节 | 实现 |
| --- | --- |
| 触发与队列 | 文章发布 / 编辑 / 下架 / 删除在写库同一 `transaction.atomic()` 内写入 `IndexJob`（草稿不索引；结果 published → `index`；published→draft → `delete`；删除 → `delete`；同 slug 旧 pending 合并去重）；后台 `run_index_worker` 用 `select_for_update(skip_locked=True)` 认领任务，失败累计 `attempts`（3 次置 `failed`），旧 schema 集合抛 `RAGSchemaOutdatedError` 时保持 pending 不计次数 |
| 文本提取 | `blog/article_text.py`：HTML 用 lxml（标题栈 / 围栏代码保留缩进 / `<pre>` 内 `<br>` 保留换行 / 表格 `cell \| cell` / 图片 alt / 列表与引用前缀，丢弃 script/style）；Markdown 用 markdown-it-py（保留标题层级、围栏代码、表格、`$...$` / `$$...$$` 公式原文、图片 alt；无 Markdown 结构的纯文本笔记保留原行，避免 `====` 被当 setext 标题、有序列表被重排编号） |
| 分块 | 每个 section（继承 `heading_path`）内用 `RecursiveCharacterTextSplitter`：chunk 500 / overlap 80，中文分隔符降级链（段落 → 换行 → 。！？；，→ 空格）；无显式标题时按隐式小节标题（`一、` / `9.` / `9.1`）重切 section（小节路径「章 > 小节」，≤1.5×chunk 的完整小节整块保留，超长小节递归切分并补回标题行，同章短小节合并），避免 500 字硬切把「三大等待」这类小节拆散 |
| 嵌入 | 固定模型 text-embedding-3-small；嵌入输入拼 `《标题》/小节路径\n原块` 增强主题与路径召回，落库 `text` 为原块原文 |
| 写入 | Milvus 版本化集合 `blog_chunks_v<unix_ts>`（`id VARCHAR(255)` 稳定主键 `{slug}:{chunk_index}`、`slug / title / chunk_index / text / heading_path / tags / published_at / vector`，COSINE + AUTOINDEX，Milvus Lite 用 FLAT）；单篇以稳定主键 `upsert` + flush，并补删文章变短后的尾部残留块（嵌入失败保留旧数据）；首次索引自动建集合并原子切换指针 |
| 覆盖语义 | 同 slug 同 id 覆盖；内容为空时清理该 slug 全部分块；删除按 `slug` 过滤删除 |
| 全量重建 | 影子集合 + 原子切换：嵌入探活与全部文章向量化（任一失败中止、不触碰 Milvus）→ 新集合 `insert` + flush → `query count(*)` 数量校验 + 抽样 `search` 命中自身 → 原子替换 `.rag_active_collection.json` 指针并同步 `.rag_embed_meta.json`（`model` + `collection`）→ 失效 BM25 缓存 → best-effort drop 旧集合；任一步失败清理新集合，旧集合 / 旧指针不变；成功后把快照覆盖文章的 pending index 任务置 done（重建前记录待清理任务 id、重建后按 id + 仍为 pending 过滤，避免误吞重建期间新入队的任务与重复嵌入；收尾清理 best-effort，异常仅记 WARNING 不影响重建响应） |
| 旧集合兼容 | 旧 schema 集合（INT64 自增主键、无元数据字段）仍可状态查询 / 检索 / 删除；单篇写入抛 `RAGSchemaOutdatedError` 保持 pending，需在 AI 设置点击一次「重建知识库」升级 |
| 安全 | slug 白名单校验（`^[A-Za-z0-9_-]+$`），防 Milvus 表达式注入；VARCHAR 字段按 UTF-8 字节截断，`tags` 保证合法 JSON ≤500 字节 |

**嵌入服务（acedata）注意事项**（踩坑记录）：

- **不要换回 ada-002**：实测其语义区分失效——任意两段文本相似度 ≈0.7 平铺（「苹果手机发布」vs「苹果树修剪」给出 0.78），向量排序失去意义；
- **批量偶发坏向量**：曾实测 16 条批量整批返回正交向量（与真实结果 cos≈-0.01）；已加防御——每次批嵌入后重嵌首条抽样校验（cos > 0.9 视为正常），异常整批重试（≤3 次），仍异常则中止、不写入知识库；
- **base_url 只填根地址** `https://api.acedata.cloud/openai`（SDK 自动追加 `/embeddings`；填完整端点会请求 `.../embeddings/embeddings` 导致 404）。

#### ② 混合检索与命中判定（hybrid_search）

- 向量通道：问题向量化 → COSINE Top 8；
- BM25 通道：jieba 中文分词（**过滤「都 / 有 / 哪些」等疑问词、虚词**，避免噪声命中无关文章）→ Top 8；语料 = 标题 + 小节路径（heading_path）+ 分块文本，内存缓存（索引变更即失效，线程锁保护）；
- RRF 融合（k=60）：同一 slug + 块号合并计分；每篇最多 2 条（避免单篇霸榜）；取 Top 4 作为生成上下文；
- 返回元数据：检索结果携带 `heading_path / tags`（JSON 字符串）`/ published_at`（旧 schema 集合自动省略）；`ai_graph._retrieve_node` 在检索后按数据库 `status=published` 过滤孤儿 / 草稿向量，过滤后为空走未命中（`has_content=False`）；
- 命中判定（多信号融合，返回 `best_sim / bm25_best / bm25_coverage / rrf_best` 信号字段）：
  1. **英文 / 数字专名主题区检查（最前）**：查询中的英文 / 数字词（如软件名 cubase）必须出现在某篇文章的「标题 + 块首 80 字」内，否则直接判定「博客没有相应内容」——防止笼统语义相似误召回（实测 "cubase的基本使用" 与剪映文章相似度 0.47；中文同义词如「分块」≈「切分」不做此检查，交给阈值判断）；
  2. **高置信向量**：`strong_vector = best_sim >= AI_RAG_SCORE_THRESHOLD`（0.35）；
  3. **BM25 补充置信**：`keyword_hit = bm25_best > 0 and bm25_coverage >= AI_RAG_BM25_COVERAGE_MIN`（0.5，查询有效 token 在最高分 chunk 中的覆盖率）；与 `weak_vector_ok = best_sim >= AI_RAG_SCORE_THRESHOLD_LOW`（0.22）同时满足也判命中（挽回型号编号 / 专有名词精确命中但向量偏低）；
  - 最终 `has_content = strong_vector or (weak_vector_ok and keyword_hit)`；
- 嵌入日预算：`AI_EMBED_DAILY_BUDGET`（默认 0=不限）> 0 时在 cache 键 `ai:embed_budget:{YYYYMMDD}` 按自然日计数，超限抛 `RAGConfigError`「今日 AI 检索额度已用完，请明天再试」（REST 400 / WS `error` 帧），不调用外部嵌入；
- 评测集回归：`blog_terminal/_eval/rag_queries.jsonl`（8 条命中 + 4 条拒答）配合 `python manage.py eval_rag [--file ...] [--strict]` 输出 `TP/FP/FN/TN` 与漏召回 / 文章不符 / 误召回错例，调阈值前先跑评测集。

#### ③ 问答编排图（ai_graph.py，LangGraph 固定状态图）

```
START → rewrite ──▶ retrieve ──(命中)──▶ generate ──▶ END
                        └──(未命中)──▶ no_content ──▶ web_search ──▶ web_answer ──▶ END
```

- `rewrite`：多轮检索前用最近对话把追问改写为可独立检索的问题，写入图状态 `search_query`（仅内部状态，不写入 messages，历史回看不含改写结果）：无历史跳过 LLM（零额外成本）；历史非空但问题长度 ≥15 字且不含指代词（它 / 这个 / 上面 / 继续 / 呢 等）走快速通道跳过；调用 `llm.bind(max_tokens=80).invoke(...)` 非流式，5 秒超时 / 异常 / 空白 / 与原问题相同均回退原问题并记 WARNING；成功记录 `rewrite: 原问题 → 改写后问题`；`retrieve` 与 `web_search` 使用改写问题，生成 / 拒答仍用原问题；
- `generate`：上下文按 `[片段i]《标题》/ 小节路径（日期 · 标签）\n正文…` 拼装（多标签用顿号、旧字段缺省自动省略）；RAG_SYSTEM 提示词——只依据片段作答、用《标题》形式提及真正参考的文章、忽略无关片段；
- `no_content`：生成「关于「×」，博客中没有找到相应内容。」前缀；`web_answer` 以该前缀开篇（搜索无有效结果时返回「联网搜索也暂时没有找到有效信息，你可以换个说法再问我一次。」，此时 `used_web=true` 且 `sources=[]`，属于三态中的「没有可靠答案」）；
- 设计取舍：保留固定状态图（而非 create_agent + tools 的自主 Agent），流程可控、行为可测，便于针对检索 / 生成环节分别调优。

#### ④ 来源展示规则（_pick_sources）

`sources` 只包含回答中以《标题》形式**实际引用过**的文章（标题归一化后做子串匹配），避免无关检索片段混入来源链接；回答一篇都没提及时，兜底取向量相似度最高片段所属文章（保证答案有出处可查）。联网分支的来源仅保留清洗后的 http/https 链接（标题 + 链接，来自搜索 API 或 Bing 回退；`javascript:` / `data:` / 相对路径等非法链接被丢弃）。回答三态：`used_web=false` → 博客答案；`used_web=true` 且 `sources` 非空 → 网页答案；`used_web=true` 且 `sources` 为空 → 没有可靠答案（拒答）。

#### ⑤ 联网搜索（web_search.py）

- 入口：`web_search.search(query, max_results=5)`，由 `ai_graph._web_search_node` 调用（搜索词用 `search_query`，多轮改写后的问题）；
- **API 优先**：配置 `WEB_SEARCH_PROVIDER`（`tavily` / `serper` / `brave`）与 `WEB_SEARCH_API_KEY` 时调用对应官方搜索 API（`WebSearchProvider` 抽象，超时 10s，返回 `[{title, url, snippet}]`）；
- **Bing 回退**：未配置 Key 或 API 异常且 `WEB_SEARCH_FALLBACK_BING=True`（默认）时回退 Bing 结果页抓取（`requests` + lxml 解析 `li.b_algo`，免 Key；ddgs 系列在当前网络不可达故不再使用）；回退关闭或两路均失败返回 `[]`，不阻塞主流程，异常记 WARNING；
- **缓存**：Django cache 键 `web_search:{sha1(规范化 query)}`（规范化 = 去首尾空白 + 折叠连续空白 + 小写），TTL `WEB_SEARCH_CACHE_TTL` 默认 600s（0 关闭）；命中不发起外部请求；
- **URL 清洗**：`sanitize_url` 仅允许 `http/https` 且 host 非空的绝对地址（过滤 `javascript:` / `data:` / 相对路径 / 协议相对 / 含空白），`sanitize_results` 过滤并截断至 5 条；`_web_answer_node` 生成前再次清洗防御；
- **拒答与分级**：`WEB_SYSTEM` 含「无关或信息不足时直接说明没有找到可靠信息，不要编造；宁可拒答也不要猜测」规则；搜索结果为空或全部清洗失败时不调用大模型，直接返回拒答话术（`used_web=true, sources=[]`）；仅在知识库未命中时触发，最多 5 条，结果仅在本次回答中使用。

#### ⑥ 对话记忆（checkpointer.py）

- 自研 `DjangoCheckpointer` 实现 LangGraph `BaseCheckpointSaver` 全部同步 + 异步接口（异步经 `sync_to_async` 回同步线程——WebSocket 消费器以异步方式运行图）；
- 图状态（消息序列）按 `thread_id` 持久化到 MySQL（ThreadCheckpoint / ThreadWrite 两表），跨请求、跨连接、跨设备有效；
- 生成时注入最近 6 条对话历史（不含系统提示与本轮提问）；
- 删除会话：校验归属 → 清 checkpointer 数据 → 删 ChatThread 记录；
- 历史回读：从最新 checkpoint 还原消息（含 `sources` / `used_web`，供前端历史面板展示）。

#### ⑦ 流式输出（consumers.py + astream_qa）

LangGraph `astream`（`stream_mode=["messages","updates"]`）：仅转发 generate / web_answer 节点的 `AIMessageChunk` 增量（排除节点完成时重复产出的完整消息）；`done` 帧携带完整 `reply` 与 `sources` 覆盖增量，与持久化文本完全一致。

### 5.6 权限模型

| 角色 | 判定 | 能力 |
| --- | --- | --- |
| 游客 | 未登录 | 浏览全部站点内容、统计读取、浏览量计数 |
| 登录用户 | 任意账号 | 点赞（一人一赞）、AI 对话（消耗**自己**配置的大模型额度）、配置 / 测试自己的大模型、会话管理；不可测试全站嵌入模型（`kind: embed` 返回 403） |
| 博主 | `is_superuser` | 上方全部 + 文章发布 / 编辑 / 删除、音乐上传、知识库全量重建、测试全站嵌入模型（索引同步由后端 IndexJob 队列 + worker 自动完成；前端据此控制入口显隐，权限最终由后端校验） |

注册仅创建普通读者；博主由后台 `createsuperuser` 开通。AI 配置按用户隔离（互不影响）；嵌入模型全站固定，其调用额度由站点统一承担并受 `AI_EMBED_DAILY_BUDGET` 保护。注册策略：`ALLOW_REGISTRATION=false` 关闭公开注册；设置 `REGISTRATION_INVITE_CODE` 后注册需携带一致的邀请码（前端 `VITE_REGISTRATION_INVITE_REQUIRED=true` 时显示邀请码输入框）。

### 5.7 错误处理约定

- 所有非 2xx 响应统一为 `{ "detail": "可读提示" }`（`blog/exceptions.py` 全局处理，校验 / 鉴权错误拍平）；
- 状态码约定：`400` 参数 / 配置错误（如未配置大模型、邀请码错误、嵌入日预算超限「今日 AI 检索额度已用完，请明天再试」）、`401` 未认证或登录过期、`403` 非博主操作知识库 / 测试全站嵌入模型 / 站点关闭注册、`502` 嵌入 / Milvus / 大模型运行时错误；
- API Key 加解密：解密失败（如更换 `AI_CONFIG_ENCRYPTION_KEY`）时测试接口返回 `{ ok: false, detail }`、摘要 / 对话 / 流式返回明确中文提示要求重新保存 Key，不阻塞 GET 配置等其他请求；
- 前端 axios 响应拦截器读取 `detail` 展示；`401` 自动清除登录态并弹登录窗（WebSocket 的 4401 同义处理；4402 票据失效不清登录态，自动重取重连）。

### 5.8 SEO（阶段 A：动态 meta / sitemap / robots / 分享预渲染）

> SPA 的局限：Vue 单页应用的原始 HTML 只有全站 title / description，不执行 JS 的爬虫抓不到文章标题、摘要与正文；完整解决需 SSR/SSG（阶段 B 留档，不在当前范围）。阶段 A 以低成本补齐社交分享卡片、结构化数据与基础收录。

| 能力 | 实现 |
| --- | --- |
| 前端动态 meta | `blog/src/composables/usePageMeta.ts`：按页面写入 / 更新 `document.title`、`meta[name=description]`、`og:site_name/title/description/type/url/image`、`twitter:card/title/description/image`、`link[rel=canonical]` 与 `script#page-jsonld`；`SITE_URL` 读取 `VITE_SITE_URL`（去尾斜杠），未设置时 `absoluteSiteUrl` 输出站内相对路径（占位）；`router.afterEach` 先 `resetPageMeta()` 清除上一页动态标签并恢复默认标题 / 描述，再由目标页组件 `usePageMeta` 覆盖（不在 `onUnmounted` 恢复，避免卸载与路由切换竞争） |
| 页面接入 | `BlogDetailView`（标题 / 摘要 / 封面 / `og:type=article` / canonical `/blog/<slug>` / `BlogPosting` JSON-LD：`headline / description / datePublished / dateModified / author / mainEntityOfPage / 条件 image / keywords`，详情接口暂无更新时间，`dateModified` 暂以发布日期代替）、`BlogListView`（`/blog`）、`AboutView`（`/about`）；`index.html` 补 `og:site_name` |
| sitemap / robots | 后端 `blog/seo.py` 挂在根路径（`blog_terminal/urls.py`）：`GET /sitemap.xml` 输出静态页 `/`、`/blog`、`/about` 与全部已发布文章 `/blog/<slug>`（草稿不出现，`lastmod` 取 `updated_at` 日期、无则 `date`）；`GET /robots.txt` 输出 `User-agent: *` / `Disallow: /admin` / `Disallow: /api/` / `Sitemap: {站点}/sitemap.xml`；绝对地址优先 `settings.SITE_URL`，未配置时按请求 Host / `X-Forwarded-*` 动态拼装 |
| 分享预渲染页 | 后端 `GET /share/blog/<slug>` 渲染 `blog/templates/blog/share_article.html` 最小 HTML（title / description / canonical / og:* / twitter:* / JSON-LD / 摘要 / 封面 / 「阅读全文」链接），草稿与不存在返回 404；摘要缺省取正文纯文本截断 150 字 + `…`；无封面时省略 `og:image` / `twitter:image` 且 `twitter:card=summary`；模板变量自动转义，JSON-LD 输出前转义 `<` / `>` / `&` 防 `</script>` 逃逸 |
| 开发期代理 | `vite.config.ts` 将 `/sitemap.xml`、`/robots.txt` 代理到后端（`VITE_DEV_PROXY_TARGET`） |

**生产 Nginx 配置要点**（完整示例见 `blog_terminal/deploy/nginx.conf.example`，已包含以下片段）：

```nginx
# 识别不执行 JS 的社交平台 / 搜索引擎爬虫
map $http_user_agent $seo_prerender_bot {
    default 0;
    ~*facebookexternalhit 1;
    ~*Twitterbot 1;
    ~*TelegramBot 1;
    ~*WhatsApp 1;
    ~*Slackbot 1;
    ~*Discordbot 1;
    ~*Baiduspider 1;
    ~*bingbot 1;
}

server {
    # ... 443 server 内补充：
    location = /sitemap.xml {
        proxy_pass http://blog_asgi;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $host;
    }
    location = /robots.txt {
        proxy_pass http://blog_asgi;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $host;
    }
    # 爬虫访问文章详情：内部重写到后端分享预渲染页；普通浏览器仍走 SPA
    location ~ ^/blog/(?<seo_slug>[^/]+)$ {
        if ($seo_prerender_bot) {
            rewrite ^ /share/blog/$seo_slug last;
        }
        try_files $uri $uri/ /index.html;
    }
    location ~ ^/share/blog/[^/]+$ {
        internal;
        proxy_pass http://blog_asgi;   # regex location 内不能带 URI，原样透传 /share/blog/<slug>
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $host;
    }
}
```

**域名待定项（暂缓，已占位）**：正式域名确定后只需配置后端 `SITE_URL=https://blog.example.com`（`blog_terminal/.env`）与前端构建时 `VITE_SITE_URL=https://blog.example.com`（`blog/.env`），canonical / OG / JSON-LD / sitemap / robots 中的绝对地址即生效，无需改代码；随后在搜索引擎站长平台提交 sitemap 并校验分享预渲染页。阶段 B（SSR / SSG 或动态渲染服务）暂不实施。

---

## 6. 前端设计要点

- **文章数据**：`src/api/blog.ts` 全部走服务端接口——列表 `GET /api/blogs/`（`q` 关键词由数据库检索）、详情 `GET /api/blogs/<slug>/`、发布 / 编辑 / 删除仅博主（权限由后端校验，保存 / 删除由后端 IndexJob 队列异步同步向量库，前端不再调用 rag 接口）；接口失败如实展示错误态，不做本地降级。
- **站点内容**：我的项目 / 生活记录 / 分享链接 / 关于页全部走服务端接口（`src/api/content.ts`）——读接口游客可用，写接口仅博主（权限由后端校验）；加载失败展示错误与重试，不做本地降级。生活记录配图与照片墙一致：列表 / 编辑弹窗展示缩略图（`image_thumbs`，缺失回退原图），点击用 `ImageLightbox` 查看原图大图（点任意处 / Esc 关闭）。
- **认证**：登录态存 localStorage（键 `blog-auth-user`）；启动时 token 预检 + `/auth/me` 校验（同步 `is_superuser`）；401 / WS 4401 自动登出并弹登录窗（WS 4402 仅自动重取票据重连，不清登录态）；未登录点赞 / 打开 AI 会先弹登录窗，登录成功后自动续做原操作。
- **AI 面板**（`AIChatEntry.vue` + `useAiChat.ts`）：WebSocket 地址按当前页面协议自适应（HTTPS 用 `wss://`，否则 `ws://`，路径固定 `/ws/ai/chat/`，连接前先 `POST /api/ai/ws-ticket/` 取一次性 ticket）；打字机式流式渲染（done 帧覆盖）；左上角菜单「新建对话 / 历史记录」（历史会话可继续聊、删除）；标题栏「设置」（AISettingsModal：大模型配置 + 测试 + 知识库状态 / 重建，仅登录可见）与「退出登录」。
- **主题与视觉**：日夜主题通过 `<html>.night` 类 + localStorage（`yysuni_night_mode`），index.html 内联脚本在首屏渲染前恢复，避免闪烁；主题色由 `site-content.json` 注入 CSS 变量。
- **音乐**：歌单来自 `GET /api/music/`（音频存后端 `MEDIA_ROOT/music/`，歌名 / 艺术家由后端解析 ID3），博主可在歌单弹窗上传（`POST /api/music/upload/`，权限由后端校验）；播放器全局单例，切页不中断。
- **富文本**：写文章弹窗、文章编辑页、关于页编辑共用自托管 TinyMCE 7（配置见 `blog/src/utils/tinymce.ts`）；富文本正文经 `enhanceHtmlContent` 增强（代码高亮 / 公式 / 锚点），与 Markdown 文章渲染效果一致。编辑器增强：
  - **粘贴 / 旧草稿 / 「整理段落」统一清洗管线**（`preparePastedHtml` / `normalizeEditorHtml`，`html-clean.ts`）：拆平多层 `div` 并下传展示样式 → 段内 `<br>` 拆为独立 `<p>` → 识别 Word 标题（`MsoTitle` → h1，`MsoHeadingN` / `mso-outline-level` → h2 / h3 / h4）→ （仅粘贴 / 整理段落启用）保守识别多级编号标题（`1.1` / `1.1.1` 开头 + 整段加粗 + ≤60 字 + 无句末标点，跳过代码特征段落；已有标题时编号标题下沉一级）→ 识别 Word / 纯文本列表（`MsoListParagraph`、`•`/`-`/`1.` 等转真实 `ul` / `ol` 并剥离段首标记；多级数字编号不当作列表项）→ 列表结构整理（重复标记剥离 / 空 `li` 清理 / 空壳 `li` 提升并顺延 `ol start` / 相邻同类列表合并）→ 剥 Word 特征（`mso-*`、字体、命名颜色）→ Word 本地破图（`file:///` / `msohtmlclip`）替换为文字占位提示 → 清理空段；`<pre>` / `<code>` / 列表 / 表格内保持原样。工具栏「整理段落」对当前正文一键执行同一套规则（可一步撤销）；旧草稿载入不启用编号标题推断，避免误改存量文章。
  - **剪贴板单图优先上传**：粘贴事件捕获到图片文件且 HTML 无可见文字（Word 单张图片复制）时，跳过无法上传的 `file:///` HTML，直接走 `POST /api/blogs/upload/` 上传并插入正文（一步撤销）。
  - **导入 Word**：工具栏「导入 Word」选择 `.docx` → `POST /api/blogs/import-docx/`（后端 `docx_structure` 结构分析 + `docx_math` OMML 公式转 LaTeX + mammoth 解析 + 图片 / EMF·WMF 公式图片落草稿区）→ 经 `preparePastedHtml` 清洗后替换正文（已有内容先确认，可一步撤销；有跳过内容时以 warning 提示 `warnings`）。Word 原生公式在编辑区显示 `$...$` / `$$...$$` LaTeX 源码，文章阅读页由 KaTeX 渲染为公式。
  - **AI 排版**：工具栏「AI 排版」（仅博主可用接口）采集顶层可排版文本块（`p` / `h1`~`h6`，跳过含 `pre` / 列表 / 表格 / 引用的块与纯图块）拼接发送 `POST /api/ai/segment/` → 按返回的字符偏移用 `Range.extractContents` 拆分原块并换标签（保留行内样式 / 链接 / 图片，转标题时剥离 `font-size` / `font-weight` / `font-style` / `line-height`）；整次排版包在 `undoManager.transact` 中可一步撤销。失败（未配置 / 接口错误 / 输出非法）不动原正文，提示并询问是否降级为规则「整理段落」；正文超过 8000 字仅提示不请求；粘贴后单个段落超过 500 字延迟弹出轻提示询问是否 AI 排版（默认不自动调用，10 秒内不重复弹窗）。

常用 localStorage 键：

| 键 | 用途 |
| --- | --- |
| `blog-auth-user` | 当前登录用户（用户名、JWT token / refresh） |
| `yysuni_night_mode` | 日夜主题偏好 |
| `yysuni_blog_read_articles` | 已读文章标记 |

---

## 7. 常见问题（FAQ）

**Q1：用局域网 IP（如 `http://172.30.0.1:2026/`）打开页面后，AI 助手发不出去，提示「连接已中断，请重试」「无法连接到 AI 服务，请稍后重试」？**

AI 对话走 WebSocket，握手时浏览器会携带 `Origin = 页面地址`；后端 `asgi.py` 的 `AllowedHostsOriginValidator` 会用 `ALLOWED_HOSTS` 校验 Origin，不在清单中的地址直接被拒绝（握手阶段返回 HTTP 403）。解决：把访问用到的 IP / 域名加入 `ALLOWED_HOSTS`（当前为 `["127.0.0.1", "localhost"]`），重启后端即可。注意 HTTP 接口经 Vite 代理时 Host 已被改写成 `127.0.0.1:8080`，不受影响——所以表现为「只有 AI 坏、其他功能正常」。验证：F12 → Network → WS，修复前握手 403，修复后 101。

**Q2：`npm run build` 后根目录出现 `vite.config.js`、`vite.config.d.ts`、`tsconfig*.tsbuildinfo`？**

`vue-tsc -b` 增量构建的副产物。注意一旦 `vite.config.js` 与 `vite.config.ts` 同时存在，Vite 优先加载 `.js`，会导致对 `.ts` 的修改不生效——这些产物已加入 `.gitignore`，本地若残留 `vite.config.js` 请先删除再改配置。

**Q3：模型接口报 404（`API does not exist`）？**

OpenAI 兼容 SDK 的 `base_url` 只填根地址（如 `https://api.deepseek.com/v1`），SDK 自动追加 `/chat/completions`、`/embeddings`；填完整端点会拼出重复路径导致 404。acedata 嵌入服务同理。

**Q4：为什么 AI 回答下方只有一两篇来源？为什么有时提示「博客中没有找到相应内容」？**

来源只展示回答中**实际引用过**的文章（避免无关片段混入），一篇未提时兜底展示相似度最高的一篇——这是设计行为。提示「没有找到相应内容」说明检索命中判定均未通过（英文专名主题区检查；向量高置信阈值 0.35；以及向量 ≥0.22 且 BM25 覆盖率 ≥0.5 的补充命中），随后会自动联网搜索补充。

**Q5：Milvus 没启动会怎样？**

浏览文章、登录、点赞全部正常；AI 助手对话与知识库管理会报「Milvus 向量库连接失败（请确认 Milvus 已启动）」。索引任务仍会保留在 `IndexJob` 队列中，worker 按重试策略处理（连续失败 3 次置 `failed`），Milvus 恢复后可重新发布 / 编辑触发或点击「重建知识库」。

**Q6：为什么项目里没有 `.env`？**

`.env` 含凭证且已被 `.gitignore` 忽略，仓库只提供模板 `blog_terminal/.env.example`。前端经 Vite 代理访问 127.0.0.1:8080 无需环境变量；后端本地开发需先 `copy .env.example .env` 并显式写 `DJANGO_DEBUG=true`（`DEBUG` 默认 `False`），配置 `AI_CONFIG_ENCRYPTION_KEY`（用户 API Key 加密密钥，未配置时无法保存 / 读取用户 Key），数据库连接默认走本地 MySQL，AI 嵌入等配置按需在 `blog_terminal/.env` 覆盖（`MYSQL_*` / `MILVUS_*` / `AI_EMBED_*` 等）；注册策略（`ALLOW_REGISTRATION` / `REGISTRATION_INVITE_CODE`）与嵌入日预算（`AI_EMBED_DAILY_BUDGET`）同样可在 `.env` 配置；联网搜索（`WEB_SEARCH_PROVIDER` / `WEB_SEARCH_API_KEY` / `WEB_SEARCH_FALLBACK_BING` / `WEB_SEARCH_CACHE_TTL`）与 SEO 站点地址（`SITE_URL`）也在 `blog_terminal/.env` 配置；前端 `.env` 可设 `VITE_API_BASE_URL` / `VITE_DEV_PROXY_TARGET` / `VITE_REGISTRATION_INVITE_REQUIRED` / `VITE_SITE_URL`（域名确定后填站点地址，未设置时 canonical / OG 输出相对路径）。

**Q7：文章内容在哪里改？写文章发布的内容会丢失吗？**

文章内容存于后端 MySQL 的 Article 表：博主在页面「写文章」发布 / 编辑 / 删除，经接口入库并跨设备同步；删除为物理删除，同 slug 的统计、点赞与知识库向量一并清理（向量由 `IndexJob` delete 任务异步清理）。

**Q8：生产部署要点？**

1. 前端 `npm run build` 后用 Nginx 托管 `dist/`，history 路由需 `try_files $uri $uri/ /index.html;`；
2. 反向代理 `/api` 与 `/ws` 到 ASGI 服务（WS 需保留 `Upgrade` / `Connection` 头）；
3. 后端 `.env` 保持 `DJANGO_DEBUG=false`（默认值），配置随机长字符串 `DJANGO_SECRET_KEY`（≥32 位且不能以 `django-insecure` 开头）、`AI_CONFIG_ENCRYPTION_KEY` 与 `AI_EMBED_API_KEY`——`DEBUG=False` 启动时会做生产配置校验，缺项直接拒绝启动并给出中文原因；从旧版本升级时先配好 `AI_CONFIG_ENCRYPTION_KEY` 再执行 `python manage.py migrate`（迁移 0012 会把 `ai_config` 存量明文 Key 加密，执行前建议备份该表；更换该密钥后旧密文无法解开，用户需在 AI 设置中重新保存 Key）；域名相关项 `ALLOWED_HOSTS` / `CSRF_TRUSTED_ORIGINS` / `CORS_ALLOWED_ORIGINS` / `DJANGO_SECURE_COOKIES` 仍须按实际域名手工收紧；多进程 ASGI 部署时设 `CHANNEL_LAYER_BACKEND=redis` 并配置 `CHANNEL_REDIS_URL`（需安装 channels-redis）。公开部署还建议按额度设置 `AI_EMBED_DAILY_BUDGET`，并按需关闭注册（`ALLOW_REGISTRATION=false`）或启用 `REGISTRATION_INVITE_CODE`（前端同步设 `VITE_REGISTRATION_INVITE_REQUIRED=true` 显示邀请码输入框）。
4. AI 知识库索引依赖后台 worker：部署后端后先执行 `python manage.py migrate`（含 `0013_indexjob`），再按 `blog_terminal/deploy/blog-index-worker.service.example` 配置并启动 `python manage.py run_index_worker`（或 systemd timer / cron 定时 `--once`）；需安装依赖（`pip install -r requirements.txt`，含 `markdown-it-py>=3.0` 与 Word 导入用的 `mammoth>=1.8`）；从旧版本升级时，首次启动后由博主在 AI 设置点击一次「重建知识库」把旧版集合升级为新 schema（版本化影子集合 + 稳定主键 + 元数据字段）。
5. SEO：参考 `blog_terminal/deploy/nginx.conf.example` 与 5.8 节配置 Nginx（`/sitemap.xml`、`/robots.txt` 反代后端；爬虫 UA 访问 `/blog/<slug>` 内部重写到分享预渲染页 `/share/blog/<slug>`，普通浏览器仍走 SPA）；正式域名确定后配置后端 `SITE_URL` 与前端构建变量 `VITE_SITE_URL`，即可让 canonical / OG / JSON-LD / sitemap / robots 输出绝对地址（无需改代码）；联网搜索如需官方 API 则配置 `WEB_SEARCH_PROVIDER` + `WEB_SEARCH_API_KEY`（不配则回退 Bing 结果页抓取）。

---

## 8. 已知限制与后续方向

- 后端已配置自动化测试（`blog/tests/` 197 项，外部依赖全部 mock，断网可跑）与 GitHub Actions CI（`.github/workflows/ci.yml`：backend job 跑 `manage.py test blog.tests -v 2`，frontend job 跑 `npm run build` + `npx eslint .`）；前端仍无单测。检索阈值 / 融合参数调优请用 `python manage.py eval_rag` 回归评测集（需 Milvus 与嵌入服务可用）；
- 编辑器 Word 导入仅支持 `.docx`（旧版 `.doc` 需先在 Word 中另存为 `.docx`），复杂版式（分栏 / 文本框 / 艺术字 / SmartArt）无法 1:1 还原，标题 / 自动编号 / 代码块为基于 `styles.xml` / `numbering.xml` 与视觉信号的启发式识别（结构分析失败时降级为 mammoth 默认转换）；Word 原生公式（OMML）转为 LaTeX 文本导入（编辑区显示源码、阅读页 KaTeX 渲染，不支持的 OMML 结构跳过并提示；MathType / 公式编辑器 3.0 等以 EMF / WMF 图片保存的公式按图片转 PNG 导入，不能还原为 LaTeX）；EMF / WMF 在 Windows 下由 Pillow GDI 转换，Linux 需本机安装 `libreoffice` / `soffice` 或 `inkscape`（未安装或转换失败时跳过并提示），SVG 图片跳过并提示；Word 图文直接 Ctrl+V 粘贴受浏览器安全模型限制，图片需单独复制粘贴或改用「导入 Word」；
- AI 排版单次上限 8000 字，依赖博主自配大模型（正文会发送到所配置的模型服务），模型输出需通过偏移校验（非法自动重试一次），失败时可降级为规则「整理段落」；
- AI 知识库同步依赖后台 worker 常驻（或定时 `--once` 任务），worker 未运行时新发布 / 修改的文章要等 worker 启动后才进入向量库；
- 嵌入日预算默认 0（不限），公开部署建议按额度设置 `AI_EMBED_DAILY_BUDGET`，并按运营需要设置 `ALLOW_REGISTRATION=false` 或 `REGISTRATION_INVITE_CODE`；
- 安全默认值已收紧（`DEBUG` 默认 `False`，`DEBUG=False` 时对 `DJANGO_SECRET_KEY` / `AI_CONFIG_ENCRYPTION_KEY` / `AI_EMBED_API_KEY` 做启动校验），但域名相关的 `ALLOWED_HOSTS` / `CSRF_TRUSTED_ORIGINS` / `CORS_ALLOWED_ORIGINS` / `DJANGO_SECURE_COOKIES` 暂缓纳入启动校验，生产部署仍须按 FAQ Q8 手工收紧；
- 通道层默认单进程内存实现（memory），多 worker 部署需切换 redis 通道层；
- 文章列表搜索为数据库 LIKE 匹配（标题 / 摘要 / slug），文章量级增大后可考虑全文索引或搜索引擎；
- 联网搜索未配置 API Key 时仅回退 Bing 结果页抓取（受 Bing 改版 / 验证码影响），生产建议配置 `WEB_SEARCH_PROVIDER` + `WEB_SEARCH_API_KEY`；
- SEO 为阶段 A（动态 meta / sitemap / robots / 分享预渲染页），未做 SSR/SSG；不执行 JS 的爬虫仅在 `/blog/<slug>` 由 Nginx 按 UA 重写到预渲染页；绝对地址需域名确定后填 `SITE_URL` / `VITE_SITE_URL`。
