---
AIGC:
    Label: "1"
    ContentProducer: 001191440300708461136T1XGW3
    ProduceID: 654ba81edf7df9bc5c40d22527f5230c_cf3199e7b1bf11f197a3525400248c00
    ReservedCode1: +YtDoJHSvwoQIGgPWytu1ha+z86h++cLxrR9EHMxbc7q2LUAEu4FJkColg/RpBXbIPqRm8X0n/9idXawZSS0eQfkK8BiipjeN17xu+Cz2/2VEascgG+ZZXmf9FSsvaueYZkxBpGFW5Jdzax9Dnyo8mHH23n7p+DGlRsbVKEAhQoCnGcp/XOpFLLG1eQ=
    ContentPropagator: 001191440300708461136T1XGW3
    PropagateID: 654ba81edf7df9bc5c40d22527f5230c_cf3199e7b1bf11f197a3525400248c00
    ReservedCode2: +YtDoJHSvwoQIGgPWytu1ha+z86h++cLxrR9EHMxbc7q2LUAEu4FJkColg/RpBXbIPqRm8X0n/9idXawZSS0eQfkK8BiipjeN17xu+Cz2/2VEascgG+ZZXmf9FSsvaueYZkxBpGFW5Jdzax9Dnyo8mHH23n7p+DGlRsbVKEAhQoCnGcp/XOpFLLG1eQ=
---

# 个人博客前端（blog/）

个人博客前端项目（Vue 3 + Vite + TypeScript 单页应用）。项目由 Next.js 蓝本重写而来，页面组件、卡片布局与站点主题配置均对齐蓝本效果；文章、歌单、统计、认证与 AI 助手均接通 Django 后端（见第 5 节与 `blog_terminal/`）。

本文档面向接手本项目的开发同学，覆盖启动方式、目录职责、内容来源与后端接入点。

---

## 1. 技术栈及版本

版本取自 `package.json`（依赖按 `^` / `~` 声明，实际安装版本以 `package-lock.json` 为准）。

| 类别 | 依赖 | package.json 声明版本 |
| --- | --- | --- |
| 框架 | vue | ^3.5.13 |
| 构建 | vite | ^6.0.5 |
| 构建插件 | @vitejs/plugin-vue | ^5.2.1 |
| 语言 | typescript | ~5.6.3 |
| 类型检查 | vue-tsc | ^2.2.0 |
| 样式 | tailwindcss / @tailwindcss/postcss | ^4.0.0 |
| 状态管理 | pinia | ^2.3.0 |
| 路由 | vue-router | ^4.5.0 |
| HTTP | axios | ^1.7.9 |
| 日期 | dayjs | ^1.11.13 |
| Markdown 渲染 | marked | ^15.0.6 |
| 代码高亮 | shiki | ^1.26.1 |
| 数学公式 | katex | ^0.16.21 |
| HTML 清洗 | dompurify | ^3.2.4 |
| 图标 | lucide-vue-next | ^0.469.0 |
| 富文本编辑器 | tinymce / @tinymce/tinymce-vue | ^7.9.3 / ^6.3.0 |
| 类型定义 | @types/node | ^22.10.2 |

样式方案为 Tailwind CSS v4，通过 `postcss.config.mjs` 中的 `@tailwindcss/postcss` 插件接入（无 `tailwind.config.js`，主题变量在 CSS 内声明并由 JS 动态注入）。

---

## 2. 环境要求

| 项 | 要求 |
| --- | --- |
| Node.js | 建议 20 及以上（本项目开发环境实测 v22.17.0） |
| npm | 建议 10 及以上（本项目开发环境实测 11.7.0） |
| 浏览器 | 支持 ES2020、CSS 变量与 `backdrop-filter` 的现代浏览器 |

构建目标为 `ES2020`（见 `tsconfig.json`）。首屏会请求 Google Fonts 加载站点标题字体（`index.html` 中的 `Averia Gruesa Libre`），无外网时会回退到系统字体，不影响功能。

---

## 3. 快速开始

```bash
npm install       # 安装依赖

npm run dev       # 启动开发服务器：http://localhost:2026
npm run build     # 类型检查 + 生产构建：vue-tsc -b && vite build，产物输出到 dist/
npm run preview   # 本地预览 dist/ 构建产物
```

开发服务器固定端口 `2026`，并开启了 `host: true`（同网段设备可通过本机 IP 访问），不自动打开浏览器，配置见 `vite.config.ts`；开发期 `/api`、`/media`（音乐等媒体文件）、`/sitemap.xml` 与 `/robots.txt`（SEO 端点）请求代理到后端 `http://127.0.0.1:8080`（`server.proxy`），`/ws` 的 WebSocket（AI 流式问答）同样经代理转发（`ws: true`）。

### 启动后端（登录/注册认证所需）

认证接口位于同级目录 `blog_terminal/`（Django + DRF + SimpleJWT + django-cors-headers），数据库为 **MySQL**：

```bash
cd ../blog_terminal
pip install -r requirements.txt   # 安装后端依赖（含 mysqlclient 驱动、channels/daphne ASGI 服务）
# 前提：本地 MySQL 已启动，且已创建数据库 blog_vue_django（utf8mb4）
python manage.py migrate          # 首次运行：在 MySQL 中建表
python manage.py runserver 127.0.0.1:8080
```

后端已切换为 ASGI（Django Channels + daphne）：`runserver` 实际由 daphne 接管，同一端口同时提供 REST 与 WebSocket（AI 助手流式问答，见 5.6 节）。

数据库连接参数默认值为 `root:root@127.0.0.1:3306/blog_vue_django`；可通过环境变量或 `blog_terminal/.env`（存在时自动加载）覆盖：`MYSQL_DATABASE` / `MYSQL_USER` / `MYSQL_PASSWORD` / `MYSQL_HOST` / `MYSQL_PORT`（配置见 `blog_terminal/blog_terminal/settings.py`）。`blog_terminal/.env` 是后端凭证的唯一入口（模板见同级 `.env.example`，已被 `.gitignore` 忽略），AI 嵌入模型、Milvus 连接与检索参数也一并在其中维护。

前端开发服务器会把 `/api`、`/media` 请求转发到该后端、`/ws` 转发 WebSocket；文章、歌单、统计、认证与 AI 均依赖后端，浏览全站前需先启动后端与 MySQL。

### 启动 Milvus（AI 助手 RAG 知识库所需）

AI 助手使用 Milvus 作为向量数据库（独立数据库 `blogRAG`）。本地开发用 Docker 启动 standalone 版即可：

```bash
docker compose -f <milvus-standalone-docker-compose.yml 所在目录>/milvus-standalone-docker-compose.yml up -d
```

默认连接 `http://127.0.0.1:19530`（可用环境变量 `MILVUS_URI` 覆盖，见 `blog_terminal/blog_terminal/settings.py`）。未启动 Milvus 时浏览文章与登录不受影响，仅 AI 助手与知识库管理不可用。

前端项目当前没有 `.env` 文件，也无须配置任何环境变量即可直接启动（默认 API 前缀为 `/api`，经 Vite 代理到 8080，见 5.1 节）；后端启用注册邀请码时可在 `blog/.env` 设 `VITE_REGISTRATION_INVITE_REQUIRED=true` 让注册表单显示邀请码输入框；域名确定后可设 `VITE_SITE_URL=https://blog.example.com` 让 canonical / OG / JSON-LD 输出绝对地址（未设置时输出站内相对路径）；后端首次运行先执行 `copy .env.example .env`，本地开发需显式写 `DJANGO_DEBUG=true`（`DEBUG` 默认 `False`，未设置会触发生产启动校验报错），并填写 `AI_EMBED_API_KEY`；本地开发下缺失 `AI_EMBED_API_KEY` 时仅 AI 问答与知识库管理不可用，浏览文章、登录等其余功能不受影响（数据库参数不填时使用上述默认值）。

---

## 4. 目录结构

```
blog/
├── index.html                    # 入口 HTML：默认 title/description、og:site_name、字体预连接、favicon 三行 link
├── package.json                  # 依赖与脚本
├── postcss.config.mjs            # Tailwind v4 的 PostCSS 接入
├── vite.config.ts                # 别名 @ -> src、开发端口 2026、/api、/media、/ws、/sitemap.xml、/robots.txt 代理到 Django 后端
├── tsconfig.json                 # 应用侧 TS 配置（含 vite.config.ts，引用 tsconfig.node.json）
├── tsconfig.node.json            # Node 侧 TS 配置（composite: true）
├── public/
│   ├── favicon.ico               # 站点图标（由 images/avatar.jpg 生成）
│   ├── favicon-32x32.png         # 32×32 图标（同上来源）
│   ├── apple-touch-icon.png      # 180×180 图标（同上来源）
│   ├── images/                   # avatar.jpg、cute.gif（AI 入口动图）、art/ 三张美术图
│   └── tinymce/                  # TinyMCE 7 自托管资源（207 个文件）
├── src/
│   ├── main.ts                   # 应用入口：Pinia、Router、主题变量与日夜主题初始化
│   ├── App.vue                   # 根组件：AppLayout + 路由过渡动画
│   ├── consts.ts                 # 全局常量（卡片间距、动画延迟、localStorage 前缀）
│   ├── api/                      # 数据访问层（文章 CRUD / 图片上传 / .docx 导入 blog.ts、站点内容 content.ts、统计 stats.ts、AI 助手 / 摘要 / 排版 ai.ts、axios 封装 client.ts）
│   ├── components/               # 通用组件（AI 入口、音乐歌单、弹窗、ImageLightbox 大图预览等）+ cards/ 首页卡片 + icons/
│   ├── composables/              # useCenter / useSize 响应式视口封装、useAiChat（AI 流式对话 + 会话管理）、usePageMeta（动态 meta / OG / JSON-LD）
│   ├── config/                   # site-content.json 站点配置、card-styles.json 卡片布局、ai-models.ts 模型预设
│   ├── layout/AppLayout.vue      # 全站布局：背景、导航卡、日夜切换、音乐入口、回到顶部
│   ├── router/index.ts           # 路由表、标题设置与路由切换时重置页面元信息（afterEach resetPageMeta）
│   ├── stores/                   # Pinia stores（config / theme / size / center / auth / read-articles / music / share-links / life-records / projects）
│   ├── styles/                   # globals.css 全局样式、article.css 正文排版、theme.css 主题
│   ├── types/                    # blog.ts 文章类型、content.ts 站点内容类型（项目 / 生活 / 分享 / 关于）
│   ├── utils/                    # markdown 渲染、主题注入、认证存储/事件、TinyMCE 配置（粘贴清洗 / 导入 Word / AI 排版）、html-clean（规则分段与清洗）、article-text、cn、噪点背景
│   └── views/                    # 页面：HomeView / BlogListView / BlogDetailView / BlogEditView / AboutView / ProjectListView / LifeView / ShareView
└── dist/                         # 构建产物（可重新生成，不参与交接）
```

各目录职责要点：

| 路径 | 说明 |
| --- | --- |
| `src/api/blog.ts` | 文章数据接口（服务端 Article 表为唯一数据源）：列表 / 详情 / 发布 / 编辑 / 删除、分类；另含编辑器图片上传 `uploadArticleImage` 与 Word 导入 `importDocxToHtml`（`POST /blogs/import-docx/`）；接口失败如实抛错，不做本地降级 |
| `src/api/content.ts` | 站点内容接口（服务端为唯一数据源）：我的项目 / 生活记录 / 分享链接 / 关于页；读接口游客可用、写接口仅博主，失败抛错（文案取后端 detail），不做本地降级；生活配图上传 `POST /life/upload/` 返回原图 + 缩略图（`{ url, thumb }`） |
| `src/api/stats.ts` | 文章统计接口（Django 后端）：单篇统计 / 浏览量 +1 / 点赞（一人一赞）/ 列表批量统计 |
| `src/api/client.ts` | axios 实例封装：`baseURL` 与超时、JWT 注入（请求拦截器）、401 自动登出与弹窗引导（响应拦截器） |
| `src/config/site-content.json` | 站点文案、主题色、背景色、美术图、社交按钮、备案信息等 |
| `src/config/card-styles.json` | 首页卡片宽高、偏移与入场顺序 |
| `src/utils/markdown.ts` | Markdown 渲染链路：marked 解析 + shiki 代码高亮（含复制按钮）+ KaTeX 公式 + DOMPurify 清洗 + 标题锚点/TOC 收集；另提供 `enhanceHtmlContent` 增强富文本 HTML（编辑保存的文章同样高亮 / 公式 / 锚点） |
| `src/utils/tinymce.ts` | TinyMCE 自托管初始化配置（`makeTinyMceInit`），写文章弹窗、文章编辑页与关于页编辑共用；含粘贴预处理（规则分段 / Word 标题与列表识别 / 列表结构整理 / 保守多级编号标题 / 空段清理 / 破图占位）、剪贴板单图上传与工具栏「整理段落」「导入 Word」「AI 排版」 |
| `src/utils/html-clean.ts` | 编辑器 / 渲染端共用的 HTML 清洗：剥 Word 特征、拆平 div、段内 br 拆分、Word 标题 / 列表识别、列表结构整理（重复标记剥离 / 空壳 li 提升 / 相邻列表合并）、保守多级编号标题识别、空段清理、Word 本地破图占位、内联颜色夜间亮度自适应；导出 `normalizeEditorHtml` / `preparePastedHtml` |
| `src/utils/article-text.ts` | 仅保留 `htmlToPlainText`：正文纯文本提取，用于表单非空校验与 AI 摘要输入（RAG 结构化提取已移到后端，不再由前端提交纯文本） |
| `src/composables/usePageMeta.ts` | 页面 SEO 元信息组合式函数：写入 / 更新 title、description、OG、Twitter Card、canonical 与 JSON-LD（文章详情为 `BlogPosting`）；`VITE_SITE_URL` 拼装绝对地址（未设置输出相对路径）；`resetPageMeta` 供路由切换清理上一页动态标签 |
| `src/stores/` | 主题、视口、站点配置、登录态、已读记录等状态 |
| `src/stores/auth.ts` | 登录态（Pinia + localStorage）：真实后端认证、启动时 token 预检与 `/auth/me` 校验（同步 `is_superuser` 博主身份）、401 同步登出 |
| `src/stores/music.ts` | 全局音乐播放器：歌单来自后端 `GET /api/music/`（音频存 `MEDIA_ROOT/music/`，后端解析 ID3）、博主上传（`POST /api/music/upload/`，后端鉴权）、audio 单例、单曲循环 / 列表循环、进度与错误提示（左下角入口 / 歌单弹窗 / 首页音乐卡共享） |
| `src/stores/share-links.ts` | 推荐分享链接（服务端存储）：`GET/POST/DELETE /api/share/`，新增追加末尾；首页随机推荐卡与分享页共用；加载失败记录 loadError 供页面重试 |
| `src/stores/life-records.ts` | 生活记录（服务端存储）：`GET/POST/PUT/DELETE /api/life/`，按日期倒序、同日新建在前；时间线页与编辑弹窗共用 |
| `src/stores/projects.ts` | 我的项目（服务端存储）：`GET/POST/PUT/DELETE /api/projects/`，新增排最前；项目页与编辑弹窗共用 |
| `src/styles/globals.css` | Tailwind 引入、CSS 变量、`.card` 等公共类、`html.night` 夜间样式 |

---

## 5. 后端接入说明

### 5.1 文章数据接口（服务端为唯一数据源）

`src/api/blog.ts` 全部走 Django 后端，不再有本地数据源开关；axios 实例（`src/api/client.ts`）的 `API_BASE` 取 `VITE_API_BASE_URL`，默认 `/api`，超时 15 秒；开发代理目标默认 `http://127.0.0.1:8080`，可用 `blog/.env` 的 `VITE_DEV_PROXY_TARGET` 覆盖（`/ws` 自动换算为 `ws://`）：

| 用途 | 请求 | 权限 / 说明 |
| --- | --- | --- |
| 文章列表 | `GET /blogs/?q=关键词` | 游客；关键词由数据库检索（标题 / 摘要 / slug），按日期倒序 |
| 文章详情 | `GET /blogs/<slug>/` | 游客；返回 `{ slug, config, content, format }`，前端统一渲染（Markdown 走 marked 管线，富文本经 enhanceHtmlContent 增强） |
| 发布文章 | `POST /blogs/` | 仅博主；slug 由后端按标题生成并自动去重，摘要缺省时由正文生成；同一事务内写入 `IndexJob` 索引任务，由后端 worker 异步同步知识库 |
| 编辑文章 | `PUT /blogs/<slug>/` | 仅博主；全量提交 title / category / content，slug 不变；发布态写入 `IndexJob`（下架产生 `delete` 任务） |
| 删除文章 | `DELETE /blogs/<slug>/` | 仅博主；物理删除，并级联清理同 slug 的统计与点赞记录；同一事务内写入 `IndexJob` delete 任务（向量由后端队列清理） |
| 分类列表 | `GET /categories/` | 游客；返回固定分类清单（fullstack / videoclip / ai），发布 / 编辑表单下拉用 |
| 导入 Word | `POST /blogs/import-docx/` | 仅博主；multipart 字段 `file`（仅 `.docx`，≤20MB、图片 ≤50 张、解压后 ≤150MB）；先由 `docx_math.py` 将 Word 原生公式（OMML）转为 `$...$` / `$$...$$` LaTeX 文本（阅读页 KaTeX 渲染），再由 `docx_structure.py` 解析 `document.xml` / `styles.xml` / `numbering.xml` 生成段落计划（标题样式与继承链、自动编号文本还原、多级编号视觉标题 / 普通段落判定、无样式视觉标题保守转 h2、连续代码段合并 `<pre><code>`），再经 mammoth `transform_document` 重建语义 HTML（Title→h1、Heading 1/2/3→h2/h3/h4），内嵌图片与 EMF / WMF 公式图片（Windows 用 Pillow GDI，Linux 用本机 soffice / inkscape 转 PNG）校验后写入 `media/blogs/_drafts/` 并替换 URL；返回 `{ ok, html, warnings }`（不支持的图片 / 转换失败的公式图片跳过并占位提示） |

**站点内容接口（我的项目 / 生活记录 / 分享链接 / 关于页，`src/api/content.ts`）**

| 用途 | 请求 | 权限 / 说明 |
| --- | --- | --- |
| 我的项目 | `GET/POST /projects/` | 读游客；写仅博主。新增自动置顶（sort_order 取当前最小值 -10），`PUT/DELETE /projects/{id}/` |
| 生活记录 | `GET/POST /life/` | 读游客；写仅博主。列表按日期倒序、同日新建在前，`PUT/DELETE /life/{id}/`；列表 / 单条响应附带只读 `image_thumbs`（与 `images` 一一对应，空串回退原图） |
| 生活配图上传 | `POST /life/upload/` | 仅博主；multipart 单文件（jpg / png / webp / gif，上限 10MB）；存后端 `MEDIA_ROOT/life/` 并生成 `life/thumbs/` 缩略图（长边 ≤960px JPEG），返回 `{ ok, image: { file, url, thumb } }`（GIF 的 thumb 为空串，前端回退原图） |
| 分享链接 | `GET/POST /share/` | 读游客；写仅博主。新增追加末尾，`DELETE /share/{id}/` |
| 关于页 | `GET/PUT /about/` | 读游客；写仅博主。单例 `{ title, html }`（富文本），正文纯文本非空校验 |

接口失败（网络异常 / 404 / 403）如实抛错，页面展示错误态，不做本地降级——避免掩盖权限或数据问题。

### 5.2 文章写入链路（发布 / 编辑 / 删除）

- **发布**：写文章弹窗校验通过后 `POST /blogs/` 入库，成功后刷新列表与首页「最新文章」；后端在同一事务写入 `IndexJob`（草稿不索引，发布态产生 `index` 任务），由后台 `run_index_worker` 读取数据库原文结构化提取并同步 AI 知识库；前端不再调用任何 rag 接口。
- **编辑**：编辑页载入 `GET /blogs/<slug>/` 的原始内容（Markdown 原样、富文本原样进 TinyMCE），保存走 `PUT /blogs/<slug>/`；后端按规则入队（结果 published → `index`；published→draft 下架 → `delete`），不依赖浏览器保持打开。
- **删除**：详情页博主操作区二次确认后 `DELETE /blogs/<slug>/`；后端在同一事务写入 `IndexJob` delete 任务，由 worker 异步清理该文章向量（删除后立即对问答隐藏，由检索端按数据库 published 状态过滤孤儿向量兜底）。
- **权限**：写文章 / 编辑 / 删除入口仅对 `is_superuser` 渲染，最终权限由后端校验（401 / 403 如实提示）。

### 5.3 后端接入常量清单

| 文件 | 常量 | 当前值 | 说明 |
| --- | --- | --- | --- |
| `src/api/client.ts` | `API_BASE` | `VITE_API_BASE_URL`，默认 `'/api'` | axios 实例 baseURL（经 Vite 代理到 8080） |
| `src/stores/auth.ts` | `AUTH_LOGIN_ENDPOINT` 等 | `'/auth/login/'` 等 | 相对 `API_BASE=/api`；登录/注册 `POST { username, password, invite_code? }` → `{ token, refresh, user }`，`/auth/me/` 受保护、`/auth/logout/` 登出；密码至少 8 位（登录不校验长度，注册 / 重置 / 改密校验）；`VITE_REGISTRATION_INVITE_REQUIRED=true` 时注册必填邀请码并显示输入框；认证全部走后端，无本地占位分支 |
| `src/components/AIChatEntry.vue` | — | — | AI 助手面板：WebSocket 流式问答（左上角图标菜单：新建对话 / 历史记录；历史会话可进入继续聊 / 删除 / 返回）、回答来源展示、标题栏「设置」按钮（仅登录可见，打开 AISettingsModal） |
| `src/composables/useAiChat.ts` | — | — | AI 流式对话 composable：WS 连接与重连（先取一次性 ticket，`?ticket=` 握手；4402 自动重取重连、4401 凭证过期引导重新登录）、token 流式渲染（done 以完整回复覆盖）、会话（thread_id）管理 |
| `src/api/ai.ts` | — | — | AI 助手接口封装：WS 一次性连接票据（`/ai/ws-ticket/`）、问答（REST 兜底）、模型配置（读 / 存 / 测试）、文章摘要（`/ai/summarize/`）、AI 排版（`/ai/segment/`）、知识库（全量重建无参 / 状态）、会话历史（列表 / 详情 / 删除），已全部接入真实后端（已移除 `ragIndexArticle` / `ragDeleteArticle`） |
| `src/config/ai-models.ts` | — | — | 大模型预设清单：厂商 → 接口地址（选择后自动填充）+ 常见模型列表（嵌入模型全站固定，不参与配置） |

认证与 AI 请求统一走 `src/api/client.ts` 的 axios 实例：请求自动携带 `Authorization: Bearer <token>`，响应 401 时清除本地登录态并弹登录窗引导重新登录（事件机制见 `src/utils/auth-events.ts`）。开发期 `/api`、`/media` 请求与 `/ws` WebSocket 均由 `vite.config.ts` 的 `server.proxy` 转发到 `http://127.0.0.1:8080`。

登录/注册/当前用户/登出接口，以及文章 CRUD（`/api/blogs/`）与文章统计接口（浏览量 / 点赞）已由 Django 后端实现（`blog_terminal/`，路由见其 `blog/urls.py`，统一错误格式 `{ "detail": "..." }`）；AI 助手（流式 RAG 问答 / 对话记忆 / 历史记录 / 模型配置 / 知识库管理）已完整实现，见 5.6 节。

### 5.4 文章统计接口（浏览量 / 点赞）

统计接口（`src/api/stats.ts`）与文章正文同源：互动数据存后端 MySQL（模型见 `blog_terminal/blog/models.py` 的 `ArticleStats` / `ArticleLike`）。

| 用途 | 请求 | 说明 |
| --- | --- | --- |
| 单篇统计 | `GET /articles/{slug}/stats/` | 返回 `{ slug, views, likes, liked }`；游客可访问，登录时 `liked` 反映当前用户是否已点赞（点赞按钮还原状态） |
| 浏览量 +1 | `POST /articles/{slug}/view/` | 游客可访问；进入文章详情页时调用，返回自增后的最新统计 |
| 点赞 | `POST /articles/{slug}/like/` | **需登录**（未登录 401）；数据库「用户 + slug」唯一约束保证**一个用户只能赞一次**，重复请求幂等返回、不重复计数 |
| 批量统计 | `GET /articles/stats/?slugs=a,b,c` | 列表页用；按请求顺序返回 `[{ slug, views, likes }]`，未统计过的文章补零，单次最多 200 篇 |

前端使用：列表页 `/blog` 每篇文章行显示浏览量 / 点赞数（批量接口，失败时静默降级不展示）；详情页进入时浏览量自动 +1，文章最下方展示浏览量 / 点赞数统计行；点赞按钮（详情页侧栏与关于页）登录后才能点赞，未登录点击会弹登录窗、登录成功后自动完成本次点赞，已点赞再点仅提示「每人只能点赞一次哦」。数据可在 Django Admin（`/admin/`）中查看。

### 5.5 音乐歌单与上传（后端）

歌单与上传均走后端（`src/stores/music.ts` 消费）：

| 用途 | 请求 | 说明 |
| --- | --- | --- |
| 歌单 | `GET /api/music/` | 扫描后端 `MEDIA_ROOT/music/`，返回文件名 + ID3 解析的歌名 / 艺术家；播放地址 `/media/music/<file>` |
| 上传 | `POST /api/music/upload/` | 仅博主（JWT 由后端校验）；multipart 单文件，扩展名白名单 mp3 / m4a / aac / ogg / oga / wav / flac，上限 100MB（`MUSIC_UPLOAD_MAX_MB`） |

歌名与作者解析优先级：ID3v2（TIT2 / TPE1）> ID3v1 尾标签 > 「作者 - 歌名」文件名 > 「未知艺术家」。开发期 `/media` 由 Vite 代理到 Django（`DEBUG=True` 直接 serve），生产由 Nginx alias 提供（见 `blog_terminal/deploy/nginx.conf.example`）。

### 5.6 AI 助手：RAG 问答系统（LangChain + LangGraph + Milvus + Channels）

AI 助手已从「前端模拟回复」升级为完整 RAG 问答系统（流式输出 + 对话记忆），入口仍为首页右下角猫咪按钮（需登录）。技术链路的后端实现位于 `blog_terminal/blog/article_text.py`（结构化提取）、`indexing.py`（IndexJob 队列编排）、`ai_rag.py`（索引与检索）、`ai_graph.py`（问答编排）、`checkpointer.py`（对话记忆持久化）与 `consumers.py`（WebSocket 流式）；**嵌入模型全站固定**（`openai:text-embedding-3-small`，1536 维，服务端 `settings.AI_EMBED_*` 统一维护，用户不可配置），**大模型按用户隔离**（每个登录用户配置自己的 API Key，对话消耗各自额度）：

| 环节 | 实现 |
| --- | --- |
| 向量数据库 | Milvus（Docker standalone），独立数据库 `blogRAG`，版本化集合 `blog_chunks_v<unix_ts>`（活跃集合由 `.rag_active_collection.json` 指针确定，`.rag_embed_meta.json` 记录 `model` + `collection`；字段：`id VARCHAR(255)` 稳定主键 `{slug}:{chunk_index}` / slug / title / chunk_index / text / heading_path / tags / published_at / vector，COSINE + AUTOINDEX，Milvus Lite 用 FLAT） |
| 结构化提取 | 后端 `blog/article_text.py` 从数据库原文提取 section（HTML 用 lxml：标题栈 / 围栏代码保留缩进 / 表格 / 图片 alt / 列表与引用前缀，丢弃 script/style；Markdown 用 markdown-it-py：保留标题层级 / 围栏代码 / 表格 / `$...$` 与 `$$...$$` 公式原文 / 图片 alt） |
| 文档分块 | 每个 section（继承 `heading_path`）内用 LangChain `RecursiveCharacterTextSplitter`（chunk_size 500 / overlap 80，中文分隔符含换行、句号、问号等）；嵌入输入拼 `《标题》/小节路径\n原块`，落库 `text` 为原块原文；chunk 带 `heading_path / tags（JSON 字符串） / published_at` |
| 混合检索 | BM25（`rank_bm25` + jieba 中文分词，过滤疑问词 / 虚词）与向量检索各取 Top 8，RRF 融合（k=60）后按 slug 去重（每篇最多 2 条）取 Top 4；命中判定多信号融合：英文 / 数字专名主题区检查（最前）→ 向量 ≥ `AI_RAG_SCORE_THRESHOLD`（0.35）高置信命中，或向量 ≥ `AI_RAG_SCORE_THRESHOLD_LOW`（0.22）且 BM25 最高分 > 0、查询 token 覆盖率 ≥ `AI_RAG_BM25_COVERAGE_MIN`（0.5）的补充命中；返回 `best_sim / bm25_best / bm25_coverage / rrf_best` 信号字段；检索结果携带元数据，`ai_graph` 检索后按数据库 `status=published` 过滤孤儿 / 草稿向量；嵌入调用受 `AI_EMBED_DAILY_BUDGET` 日预算保护（超限提示「今日 AI 检索额度已用完，请明天再试」） |
| 问答编排 | LangGraph 状态图：query rewrite（多轮才启用；单轮跳过；5 秒超时 / 异常 / 空白回退原问题；结果写入内部 `search_query` 不写入 messages）→ 检索（与联网搜索用改写问题）→ 命中则基于博客片段生成回答（上下文格式 `[片段i]《标题》/ 小节路径（日期 · 标签）\n正文…`；来源仅展示回答实际引用的文章）；未命中先表述「博客中没有找到相应内容」，再联网搜索补充（Tavily / Serper / Brave 官方 API 优先 + Bing 回退 + 缓存 600s + URL 清洗；附清洗后的 http/https 网页来源，无有效结果或信息不足时直接拒答，`used_web=true` 且 `sources=[]`）；生成与拒答用原问题 |
| 会话历史 | 全量消息由 checkpointer 按会话持久化（存 MySQL）；生成时将最近 6 条注入上下文（本轮提问自动去重） |

**流式输出与对话记忆（WebSocket）**

- 实时流式：Django Channels + daphne（ASGI），`ws(s)://host/ws/ai/chat/?ticket=<ticket>`（页面 HTTPS 时自动用 `wss://`；浏览器 WebSocket 无法自定义请求头，前端先带 Bearer 调 `POST /api/ai/ws-ticket/` 换取一次性票据——60 秒内有效、握手成功即消费删除，避免长期 JWT 落进 URL / 访问日志 / 浏览器历史；未带凭证以 4401 关闭，前端清除登录态并引导重新登录；ticket 无效 / 过期 / 已使用以 4402 关闭，前端不清登录态，自动重新取票重连并补发当前提问一次）；服务端按 `start` / `token` / `done` / `error` 帧下发，前端打字机式逐段渲染（打字光标），`done` 帧携带完整回复覆盖增量并附来源。开发期由 Vite `/ws` 代理转发（`ws: true`）；
- 对话记忆：自研 Django ORM checkpointer（`blog_terminal/blog/checkpointer.py`，实现 LangGraph `BaseCheckpointSaver` 全部同步 + 异步接口），图状态（消息序列）按 thread_id 持久化到 MySQL（`ChatThread` / `ThreadCheckpoint` / `ThreadWrite` 三表）；同一会话多轮提问自动携带历史上下文，跨刷新 / 换设备有效；删除会话时记忆数据一并清除；
- 会话管理：面板左上角动态图标点击弹出菜单——「新建对话」（清空上下文重新开始）、「历史记录」（切换为历史会话列表视图）；历史列表支持点击进入继续聊、行内删除（二次确认）、加载失败重试，顶部返回按钮回到对话视图。

后端接口（路由见 `blog_terminal/blog/urls.py`，REST 均经 `/api` 前缀由 Vite 代理，WebSocket 经 `/ws` 代理）：

| 用途 | 请求 | 权限与说明 |
| --- | --- | --- |
| 获取 WS 票据 | `POST /ai/ws-ticket/` | 登录；签发一次性 WS 连接票据（60 秒有效、用后即焚，30 次/分钟）→ `{ ticket, expires_in }` |
| 流式对话 | `WS /ws/ai/chat/` | 登录（先取一次性 ticket，再以 `?ticket=` 握手，握手即消费）；发送 `{type:"chat", message, thread_id?}` → `start` / `token`* / `done` / `error` 帧；thread_id 为空自动新建会话并回传 |
| 对话（兜底） | `POST /ai/chat/` | 登录；`{ message }` → `{ reply, sources, used_web }`（一次性返回，无记忆） |
| 读取配置 | `GET /ai/config/` | 登录，读取自己的配置（API Key 打码返回） |
| 保存配置 | `PUT /ai/config/` | 登录即可；**按用户隔离**保存自己的大模型配置，`api_key` 传空或原打码值表示不修改 |
| 测试连通性 | `POST /ai/config/test/` | 登录；`{ kind: 'llm', model, base_url, api_key }` → `{ ok, detail }`（测试自己的大模型配置，SSRF 校验 + 禁止跟随重定向）；`{ kind: 'embed' }` 测试全站固定嵌入模型**仅博主**可用（普通用户 403「仅博主可测试全站嵌入模型」） |
| AI 排版 | `POST /ai/segment/` | 博主；`{ text }`（≤8000 字）→ `{ paragraphs: [{ start, end, type }] }`（0 基、左闭右开字符偏移，`type` ∈ `paragraph` / `h2` / `h3` / `h4`）；后端校验偏移有序不重叠、覆盖全部非空白字符，模型输出非法时带反馈重试一次（两次失败 502）；使用用户自配大模型（timeout 45s），限流 `ai-format: 10/min` |
| 重建知识库 | `POST /ai/rag/rebuild/` | 仅博主；无参（后端读取全部已发布文章原文 → 结构化提取 → 写入版本化影子集合校验 → 原子切换活跃指针；失败清理新集合，旧知识库不变；成功后将已覆盖文章的 pending index 任务置 done，重建期间新入队任务不受影响；收尾清理 best-effort，失败仅记 WARNING 不推翻重建结果） |
| 知识库状态 | `GET /ai/rag/status/` | 仅博主；Milvus 连接 / 活跃集合名 `collection` / 文章数 / 分块数 / 已索引 slug |
| 会话列表 | `GET /ai/threads/` | 登录；`{ threads: [{ id, title, updated_at }] }`（按最近活跃排序，最多 50 条） |
| 会话详情 | `GET /ai/threads/<id>/` | 登录（校验归属）；会话信息 + 全量消息（从 checkpointer 最新状态回读，含来源） |
| 删除会话 | `DELETE /ai/threads/<id>/` | 登录（校验归属）；连同 checkpointer 记忆数据一并删除 |

**配置与使用**

1. 启动 Milvus（见第 3 节）与后端；后端依赖新增 langchain / langgraph / langchain-openai / langchain-text-splitters / pymilvus / rank_bm25 / jieba / lxml / markdown-it-py（已写入 `requirements.txt`）；执行 `python manage.py migrate`（含 `0013_indexjob`）。
2. 任意登录用户 → 打开 AI 助手面板 → 点标题栏「设置」（关闭按钮左侧）→ 配置**自己的大模型**（选择厂商后接口地址自动生成，也可选「自定义」手动填写；填入 API Key 后可点「测试连通性」验证）。嵌入模型全站固定，无需也不能配置。
3. 存量文章与旧版集合升级：博主账号在设置弹窗「知识库」区块点「重建知识库」做一次全量收录（无参；后端读取数据库全部已发布文章原文，由 `blog/article_text.py` 结构化提取 → 写入版本化影子集合校验 → 原子切换活跃集合指针，失败自动清理新集合且旧知识库不变；旧 schema 集合经此次重建升级为新结构；重建成功后已覆盖文章的 pending index 任务置 done，避免 worker 重复嵌入）。
4. 启动后台 worker：`python manage.py run_index_worker`（常驻，空队列每 5 秒轮询；或 cron / systemd timer 定时 `python manage.py run_index_worker --once`）。此后发布 / 编辑文章在同一事务写入 `IndexJob`，由 worker 异步同步向量库（同 slug 稳定主键覆盖并清理尾部残留）；下架 / 删除入队 `delete` 任务清理对应向量；AI 面板提问即走「知识库检索 → 未命中联网搜索」流程，回答逐字流式渲染、下方展示来源（博客文章可点击跳转，网页为新窗口外链）；点击面板左上角图标可新建对话或查看历史记录（历史会话由 checkpointer 持久化，支持进入继续聊与删除）。

**说明与约束**

- 嵌入模型全站固定（`openai:text-embedding-3-small`，1536 维，服务端 `settings.AI_EMBED_*`）；如需更换，修改服务端配置并重建知识库（向量空间会变化；acedata 的 ada-002 实测语义区分失效，请勿换回）。
- **索引同步已后端化**：前端不再调用 `POST /ai/rag/index/`、`POST /ai/rag/delete/`（这两个接口及路由已删除），也不再向重建接口传文章纯文本；`src/utils/article-text.ts` 仅保留 `htmlToPlainText` 用于表单非空校验与 AI 摘要。
- **后台 worker 必须运行**：`IndexJob` 任务按 `select_for_update(skip_locked=True)` 认领，失败累计 attempts（3 次置 failed），活跃集合仍为旧 schema 时保持 pending 不计次数、等待重建后继续；重建知识库成功后，快照内已覆盖文章的 pending index 任务会直接置 done，避免 worker 重复嵌入；检索端 `ai_graph` 会按数据库 published 状态过滤孤儿 / 草稿向量。
- **部署注意**：上线需 `pip install -r requirements.txt`（新增 `markdown-it-py>=3.0`）、执行 `migrate` 并配置 worker（systemd 示例见 `blog_terminal/deploy/blog-index-worker.service.example`）；`.rag_active_collection.json` 为运行时活跃集合指针（已加入 `.gitignore`），与 `.rag_embed_meta.json` 一同由后端原子写入。
- 所有模型接口走 OpenAI 兼容协议（`langchain-openai` 直连），预设含 DeepSeek / 阿里云百炼 / 智谱 / Kimi / 硅基流动 / OpenAI / 本地 Ollama 与自定义。
- 联网搜索优先官方搜索 API（后端 `.env` 配 `WEB_SEARCH_PROVIDER` = `tavily` / `serper` / `brave` 与 `WEB_SEARCH_API_KEY`），未配置或失败且 `WEB_SEARCH_FALLBACK_BING=true`（默认）时回退 Bing 网页搜索（免 Key）；结果按规范化 query 缓存 `WEB_SEARCH_CACHE_TTL`（默认 600s）；来源仅保留清洗后的 http/https 链接；仅在知识库未命中时使用（最多 5 条，无有效结果或信息不足时直接拒答）。
- **配置权限**：所有登录用户都可以在设置弹窗配置自己的大模型（对话消耗各自账号的额度，互不影响）；知识库全量重建仅博主（`is_superuser`）可操作（嵌入额度由站点统一承担）。API Key 仅保存在后端数据库（按用户隔离），前端不回显明文。
- **WebSocket 依赖**：后端以 ASGI（daphne）方式启动（`channels` / `daphne` 已加入 `requirements.txt`，`daphne` 置于 `INSTALLED_APPS` 首位后 `runserver` 自动接管）；生产部署需由反向代理（Nginx 等）将 `/ws/` 转发到 ASGI 服务（保留 Upgrade 头），`/api` 同理转发。
- **成本与注册策略**：全站嵌入调用受 `AI_EMBED_DAILY_BUDGET`（默认 0=不限）日预算保护，超限时问答 / 重建返回「今日 AI 检索额度已用完，请明天再试」；公开注册可用后端 `ALLOW_REGISTRATION=false` 关闭，或用 `REGISTRATION_INVITE_CODE` 启用邀请码（前端设 `VITE_REGISTRATION_INVITE_REQUIRED=true` 显示邀请码输入框）；
- **检索评测与自动化测试**：调阈值前先跑 `python manage.py eval_rag`（`_eval/rag_queries.jsonl`：8 命中 + 4 拒答，输出 TP/FP/FN/TN 与错例，`--strict` 有误判非零退出）；后端 `python manage.py test blog.tests -v 2` 共 197 项（含 `test_web_search.py` 18 项、`test_seo.py` 8 项、`test_docx_import.py` 21 项、`test_docx_math.py` 14 项、`test_index_jobs.py` 16 项与 `test_ai_segment.py` 17 项；外部依赖全部 mock，断网可跑），CI 见根目录 `.github/workflows/ci.yml`。

### 5.7 SEO（动态 meta / sitemap / robots / 分享预渲染）

SPA 的原始 HTML 只有全站 title / description，不执行 JS 的爬虫抓不到文章标题、摘要与正文。当前采用阶段 A 低成本方案（完整 SSR/SSG 留档于阶段 B）：

- **前端动态 meta**：`src/composables/usePageMeta.ts` 按页面写入 `document.title`、`meta[name=description]`、`og:*`、`twitter:*`、`link[rel=canonical]` 与 `script#page-jsonld`；`router.afterEach` 先 `resetPageMeta()` 清除上一页动态标签并恢复默认标题，目标页组件 setup 时再由 `usePageMeta` 覆盖（不在 `onUnmounted` 恢复，避免卸载与路由切换竞争）。已接入：`BlogDetailView`（标题 / 摘要 / 封面 / `og:type=article` / canonical `/blog/<slug>` / `BlogPosting` JSON-LD：headline、description、datePublished、dateModified、author、mainEntityOfPage、条件 image、keywords；详情接口暂无更新时间，`dateModified` 暂以发布日期代替）、`BlogListView`（`/blog`）、`AboutView`（`/about`）。
- **绝对地址占位**：`VITE_SITE_URL`（`blog/.env`，构建期注入）用于拼装 canonical / OG / JSON-LD 绝对地址；未设置时 `absoluteSiteUrl` 输出站内相对路径（如 `/blog/<slug>`），域名确定后填入 `https://blog.example.com` 重新构建即生效，无需改代码。
- **后端 SEO 端点**（`blog_terminal/blog/seo.py`，挂在根路径，不在 `/api/` 下）：
  - `GET /sitemap.xml`：静态页 `/`、`/blog`、`/about` + 全部已发布文章 `/blog/<slug>`（草稿不出现，`lastmod` 取 `updated_at` 日期、无则 `date`）；
  - `GET /robots.txt`：`User-agent: *`、`Disallow: /admin`、`Disallow: /api/`、`Sitemap: {站点}/sitemap.xml`；
  - `GET /share/blog/<slug>`：分享预渲染最小 HTML（title / description / canonical / `og:*` / `twitter:*` / JSON-LD / 摘要 / 封面 / 「阅读全文」链接），草稿与不存在返回 404；无封面时 `twitter:card=summary` 且省略图片标签，摘要缺省取正文纯文本截断 150 字 + `…`；模板变量自动转义、JSON-LD 转义 `<` / `>` / `&` 防 `</script>` 逃逸。
- **开发代理**：`vite.config.ts` 已将 `/sitemap.xml`、`/robots.txt` 代理到后端 8080。
- **生产 Nginx**：`/sitemap.xml`、`/robots.txt` 反代后端；`/blog/<slug>` 对社交 / 搜索引擎爬虫 UA（`facebookexternalhit` / `Twitterbot` / `TelegramBot` / `WhatsApp` / `Slackbot` / `Discordbot` / `Baiduspider` / `bingbot`）内部重写到 `/share/blog/<slug>`，普通浏览器仍走 SPA；`/share/blog/` 仅 `internal` 可访问。完整 Nginx 示例见 `blog_terminal/deploy/nginx.conf.example`（含爬虫 UA `map`、sitemap/robots 反代与内部重写）与根 `README.md` 5.8 节。
- **已知边界**：不执行 JS 的爬虫仅在 `/blog/<slug>` 由 Nginx 按 UA 返回预渲染 HTML，其他路径仍为 SPA 外壳；Googlebot 可执行 JS 可走 SPA；绝对地址需域名确定后配置 `VITE_SITE_URL` 与后端 `SITE_URL`。

---

## 6. 富文本编辑器自托管资源

“写文章”弹窗、文章编辑页与关于页编辑使用 TinyMCE 7，编辑器资源以自托管方式放在 `public/tinymce/`（共 207 个文件，为完整发行包），不依赖 CDN 与云服务，离线开发可用。

`src/utils/tinymce.ts`（写文章弹窗、文章编辑页与关于页编辑共用 `makeTinyMceInit(height, placeholder)`）中的关键配置：

```ts
{
  license_key: 'gpl',
  base_url: '/tinymce',
  suffix: '.min',
  plugins: 'lists link code table image preview fullscreen',
  skin: 'oxide'
  // 组件上另有 tinymce-script-src="/tinymce/tinymce.min.js"
}
```

说明与约束：

- 初始化配置另含 `promotion: false`、`branding: false`、`menubar: false`、`height: 340`（文章编辑页 480、关于页 320），以及工具栏项（撤销/重做、段落、字号、加粗/斜体/下划线、颜色、有序/无序列表、链接、图片、表格、整理段落、导入 Word、AI 排版、源码、预览、全屏）。
- 正文根块固定为 `<p>` 且 `<div>` 被列为非法元素（`forced_root_block: 'p'`、`invalid_elements: 'div'`）：载入旧草稿前（`normalizeEditorHtml`）与粘贴预处理（`preparePastedHtml`）会将多层 `div` 包裹拆平为段落，并把 `div` 上的颜色 / 字号 / 对齐 / 背景等展示样式下传给子块或转换后的 `<p>`，既不丢样式也避免状态栏路径出现一长串 `div > div > ...`；段内用多个 `<br>` 换行的多行内容会被拆成独立 `<p>`（不再整块同属一个段落，设置标题只影响当前行）；粘贴只剥离 Word 特征（`mso-*`、字体、命名颜色），保留作者设置的 hex / rgb 颜色与 px 字号。
- **规则分段与粘贴清洗**（`html-clean.ts`，粘贴预处理 / 旧草稿载入 / 工具栏「整理段落」共用）：拆平多层 `div` 并下传展示样式 → 段内多个 `<br>` 拆为独立 `<p>` → Word 标题识别（`MsoTitle` → `h1`，`MsoHeadingN` / `mso-outline-level` → `h2` / `h3` / `h4`）→（仅粘贴 / 整理段落启用）保守多级编号标题识别（`1.1` / `1.1.1` 开头 + 整段加粗 + ≤60 字 + 无句末标点，跳过代码特征段落；已有标题时编号标题下沉一级）→ Word / 纯文本列表识别（`MsoListParagraph`、`•` / `-` / `1.` 等连续段落转真实 `ul` / `ol`，剥离段首标记；多级数字编号不当作列表项）→ 列表结构整理（重复标记剥离 / 空 `li` 清理 / 空壳 `li` 提升并顺延 `ol start` / 相邻同类列表合并）→ 温和样式清理（`mso-*`、字体、命名颜色）→ Word 剪贴板本地破图（`file:///` / `msohtmlclip`）替换为文字占位提示 → 空段清理；`pre` / `code` / 列表 / 表格内不参与拆分与推断。工具栏「整理段落」对当前正文一键执行同一套规则（可一步撤销）；旧草稿载入不启用编号标题推断，避免误改存量文章。
- **剪贴板单图优先上传**：`paste` 事件捕获到图片文件且剪贴板 HTML 无可见文字（Word 单张图片复制）时，跳过含 `file:///` 的 HTML 粘贴，直接调用 `POST /api/blogs/upload/` 上传并插入正文（可一步撤销）。
- **导入 Word（.docx）**：工具栏「导入 Word」选择本地 `.docx` → `POST /api/blogs/import-docx/`（后端 `docx_structure` 结构分析 + `docx_math` OMML 公式转 LaTeX + mammoth 解析，图片与 EMF / WMF 公式图片写入 `media/blogs/_drafts/`；Word 原生公式在编辑区显示 `$...$` / `$$...$$` 源码，阅读页由 KaTeX 渲染）→ 经 `preparePastedHtml` 清洗后替换正文（已有内容先确认替换，可一步撤销；跳过 / 超限等提示以 warning 通知展示）。不支持旧版 `.doc`。
- **AI 排版**：工具栏「AI 排版」采集顶层可排版文本块（`p` / `h1`~`h6`，跳过含 `pre` / 列表 / 表格 / 引用的块与纯图块，块间以 `\n` 拼接）发送 `POST /api/ai/segment/` → 按返回的字符偏移用 `Range.extractContents` 拆分原块并换标签：保留行内样式 / 链接 / 图片，复制原块属性（去 `id`；转标题时剥离 `font-size` / `font-weight` / `font-style` / `line-height`）；整次排版包在 `editor.undoManager.transact` 中可一步撤销。失败（未配置大模型 / 接口错误 / 输出非法）原正文不变，提示并弹确认可降级为规则「整理段落」；正文超 8000 字仅提示不请求；粘贴后单个段落超 500 字延迟弹出轻提示询问是否 AI 排版（默认不自动调用，10 秒内不重复）。
- 编辑器界面文案随发行包自带，切换语言需另行引入对应语言包。
- 升级 TinyMCE 时，直接用新版本发行包替换 `public/tinymce/` 目录，并同步 `package.json` 中 `tinymce` 与 `@tinymce/tinymce-vue` 的版本。
- `license_key: 'gpl'` 对应 GPL 授权，用于避免未注册域名的授权提示；如需商业授权，请替换为自有 Key。

---

## 7. 已实现功能清单

**站点框架**

- 路由：首页 `/`、文章列表 `/blog`、文章详情 `/blog/:slug`、文章编辑 `/blog/:slug/edit`（requiresAuth + 页面内校验 is_superuser，仅博主）、关于 `/about`、我的项目 `/projects`、生活记录 `/life`、推荐分享 `/share`，未匹配路径重定向到首页；按路由 `meta.title` 设置 `document.title`，格式为「页面名 - Partick」；页面级动态 description / OG / Twitter Card / canonical / JSON-LD 见 5.7 节。
- 滚动行为：带锚点跳转时平滑滚动并预留 90px 顶部间距，浏览器前进/后退时恢复原滚动位置。
- 布局：彩色气泡背景（`BlurredBubblesBackground`）、导航卡、回到顶部按钮（移动端显示）、路由切换淡入淡出过渡。
- 导航卡两种形态：首页为左侧竖排完整卡（头像 + 站点名 + 5 个导航项 + 悬停高亮罩），其他页面为左上角横向图标胶囊，移动端强制图标形态。
- 响应式：以 640px 为断点（`stores/size.ts`），移动端卡片改为纵向流式布局。

**首页卡片**

- 美术图卡（点击新窗口打开原图）、问候卡、实时时钟卡、日历卡、音乐卡（播放/暂停控制，与左下角歌单入口共享同一播放器）、最新文章卡（取列表首条）、社交按钮卡、分享卡（从分享链接列表随机取一条）、备案卡、写文章入口按钮。
- 卡片尺寸、偏移与入场顺序由 `src/config/card-styles.json` 统一配置，桌面端以视口中心为锚点绝对定位（`useCenter` + `HomeDraggableLayer`），并按 `order` 依次播放入场动画。
- 右下角常驻 AI 聊天入口（猫咪动图按钮）；左下角常驻音乐入口按钮（打开歌单弹窗，播放中图标高亮）。

**文章模块**

- 列表页：关键词搜索（后端数据库检索标题 / 摘要 / slug，点击按钮或回车触发），按分类分为全栈、视频剪辑、AI 三块展示，各块篇数实时统计，内容区固定高度内部滚动；已读文章有标记（`stores/read-articles.ts` 持久化已读 slug 列表）；每篇文章行显示浏览量 / 点赞数（后端统计接口，见 5.4 节）。
- 详情页：Markdown 渲染（代码高亮 + 代码块复制按钮、KaTeX 公式、标题锚点）、目录 TOC 侧栏（移动端底部目录入口）、封面与摘要展示、点赞按钮（计数来自后端，登录后一人一赞；未登录点击弹登录窗，登录成功后自动完成本次点赞）；进入页面浏览量自动 +1，文章卡片最下方展示浏览量 / 点赞数统计行；博主操作区（仅 `is_superuser` 可见）：“编辑本页内容”（进入编辑页）与“删除文章”（二次确认后删除并回列表；后端同事务写入 `IndexJob` delete 任务，由后台队列异步清理 AI 知识库中该文章的向量，检索端按数据库 published 状态过滤孤儿），游客与普通读者不渲染该区域。
- 关于页：正文为服务端单例富文本（`GET /api/about/`，DOMPurify 清洗后渲染）；博主编辑模式使用 TinyMCE（标题 + 正文，经 `PUT /api/about/` 保存到后端数据库并即时生效，正文纯文本非空前端 / 后端双重校验）；「编辑本页内容」入口位于页面内容下方、仅博主（`is_superuser`）可见，与正文以分隔线区隔；加载失败展示错误与重试。

**内容页与音乐**

- 我的项目页 `/projects`：项目卡片列表（名称 / 描述 / 技术栈标签 / 可选访问链接）；数据来自 `GET /api/projects/`；博主可添加项目（弹窗：名称 / 链接（自动补 https://）/ 标签（逗号分隔）/ 描述）、编辑与删除（内联二次确认），写操作仅博主（后端校验），新增项目展示在列表最前；加载失败展示错误与重试。
- 生活记录页 `/life`：时间线布局（左侧日期 + 节点圆点 + 右侧卡片，支持心情 emoji 与配图；移动端日期移至卡片内）；数据来自 `GET /api/life/`（日期倒序、同日新建在前）；配图与照片墙一致：时间线卡片与编辑弹窗用 `image_thumbs` 缩略图展示（缺失或非本站生活配图时回退原图），点击缩略图以 `ImageLightbox` 查看原图大图（点任意处 / Esc 关闭，编辑弹窗内 Esc 仅关闭预览不关闭弹窗）；博主可添加动态、编辑每条记录与删除（内联二次确认），配图多选上传（`POST /api/life/upload/`，上传即生成缩略图），写操作仅博主（后端校验）；加载失败展示错误与重试。
- 推荐分享页 `/share`：分享链接列表（标题与「访问」按钮均可点击跳转新窗口）；数据来自 `GET /api/share/`；博主可添加链接（弹窗表单，自动补全 https://）与删除链接（内联二次确认），写操作仅博主（后端校验）；首页随机推荐卡从同一数据源取数；加载失败展示错误与重试。
- 音乐播放器：左下角入口按钮打开歌单弹窗，点击歌单行切歌；支持上一曲 / 下一曲 / 播放暂停与单曲循环（Repeat1）/ 列表循环（Repeat）切换，可点击进度条跳转；播放状态由 `stores/music.ts` 全局管理，切换页面不中断；歌单来自后端 `GET /api/music/`（扫描 `MEDIA_ROOT/music/`，歌名 / 作者优先解析 ID3、无标签时按「作者 - 歌名」文件名解析），博主可在歌单弹窗点右上角 + 上传本地音频（`POST /api/music/upload/`，后端校验权限），上传成功后歌单自动刷新；文件缺失时弹窗内提示。

**内容发布**

- “写文章”弹窗：仅博主（`is_superuser`）可见首页写文章入口；TinyMCE 富文本编辑，标题（最多 80 字）、分类下拉（取自后端 `GET /categories/`）、正文必填，三项校验均通过后才可发布；支持 Esc 或点击遮罩关闭，提交过程中禁止关闭；提交时前端拦截非博主，后端再校权限。
- slug 由后端根据标题生成（`make_slug`：非中文部分转为连字符，纯中文标题退化为 `post-<时间戳>`），与已有文章冲突时自动追加序号（`-2`、`-3`…）。
- 编辑器工具栏提供「整理段落」（按粘贴规则一键整理当前正文）、「导入 Word」（.docx 图文与公式导入，图片自动上传草稿区）与「AI 排版」（调用博主自配大模型做语义分段与标题识别，按偏移拆分原段落保留样式，可一步撤销；失败可降级规则整理），详见第 6 节。
- 摘要缺省时由后端从正文纯文本自动截取，发布日期缺省取当天；`POST /api/blogs/` 成功后立即出现在列表页与首页“最新文章”中。发布成功后后端在同一事务写入 `IndexJob` 索引任务，由后台 worker 自动同步该文章进 AI 知识库（前端不再调用 rag 接口），提示 1.5 秒后弹窗自动关闭。
- 文章编辑页 `/blog/:slug/edit`：入口仅博主可见（游客由路由守卫拦截并弹登录窗，登录的非博主显示“无权限”提示）；从 `GET /blogs/<slug>/` 载入原始内容进 TinyMCE（Markdown 文章原样展示，保存时格式不变）；`PUT /blogs/<slug>/` 保存后详情页统一渲染（富文本经 `enhanceHtmlContent` 增强：shiki 高亮 + 复制按钮、KaTeX 公式、标题锚点，与 Markdown 文章渲染样式一致）；保存后后端按规则入队同步 AI 知识库（发布态 `index` / 下架 `delete`，由后台 worker 异步执行；前端不再调用 rag 接口）并返回详情页。

**主题与视觉**

- 日夜主题切换：右上角常驻按钮，夜间在 `<html>` 挂 `.night` 类并持久化偏好（`localStorage` 键 `yysuni_night_mode`）；切换时背景/卡片/文字以 500ms 渐变过渡（`.theme-transition` 过渡窗口 + 常驻背景/星点图层 opacity 渐变，无闪烁），刷新时由 `index.html` 内联脚本在首屏渲染前恢复夜间主题。
- 主题色由 `site-content.json` 的 `theme` 字段注入为 CSS 变量，全站卡片、按钮、正文同步变化。
- 站点图标（`favicon.ico` 多尺寸 / `favicon-32x32.png` / `apple-touch-icon.png`）由 `public/images/avatar.jpg` 生成，`index.html` 中以三行 `link` 引用。

**登录与 AI**

- 登录/注册弹窗（`AuthModal`）：用户名 3-20 字符、密码至少 8 位（注册 / 重置 / 改密校验长度，登录不校验长度），前端与后端双重校验（后端调用 Django 密码校验器拒绝常见 / 纯数字密码并返回中文原因）；`VITE_REGISTRATION_INVITE_REQUIRED=true` 时注册表单显示邀请码输入框；已接通 Django 真实认证，注册即自动登录并签发 7 天有效期 JWT，**无任何预置测试账号**，注册仅创建普通读者用户；博主身份由后端 `is_superuser`（超级管理员）决定（数据库开通，前端据此控制写文章 / 编辑 / 删除入口）。
- 登录态持久化在 localStorage（键 `blog-auth-user`），刷新后由 `/api/auth/me` 校验 token；启动时若本地 token 已过期则直接清理不弹窗，服务端返回 401 时自动登出并弹登录窗引导重新登录。
- 游客可浏览全部站点内容；点赞需登录（未登录点击点赞按钮会弹出登录/注册弹窗，登录成功后自动完成本次点赞；一个用户只能赞一次，重复点击仅提示）；点击 AI 入口会先弹出登录/注册弹窗，登录成功后自动打开 AI 面板。
- AI 面板为 WebSocket 流式 RAG 问答（LangChain + LangGraph + Milvus 混合检索，未命中联网搜索），回答逐字流式渲染、下方展示来源（博客文章可点击跳转 / 网页新窗口外链）；对话记忆按会话持久化于服务端，左上角图标菜单支持「新建对话」与「历史记录」（历史会话可进入继续聊 / 删除，返回按钮回到对话）；标题栏另提供「设置」（打开模型 / 知识库配置弹窗）与「退出登录」（确认弹窗 `LogoutConfirmModal`，确认后清除登录态并关闭面板）入口，核心链路见 5.6 节。
- 路由已提供 `requiresAuth` 前置守卫（未登录回首页并弹登录窗），当前用于文章编辑页 `/blog/:slug/edit`；页面内再校验 `is_superuser`，登录的非博主访问时显示无权限提示。

---

## 8. 常见问题

**Q1：构建后根目录为什么会出现 `vite.config.js`、`vite.config.d.ts`、`tsconfig.tsbuildinfo`、`tsconfig.node.tsbuildinfo`？**

这 4 个文件是 `npm run build` 中 `vue-tsc -b` 的执行副产物，不是手写源码，可以删除。成因是 `tsconfig.node.json` 设置了 `composite: true` 且 `include` 了 `vite.config.ts`，被 `tsconfig.json` 以 `references` 引用，增量构建时会把该配置编译输出到源目录并写入构建信息文件；下次构建会重新生成，属预期行为。

需要注意：一旦根目录同时存在 `vite.config.js` 与 `vite.config.ts`，Vite 加载配置时 `.js` 的优先级高于 `.ts`，若修改了 `vite.config.ts` 却不删除旧的 `vite.config.js`，改动不会生效。这些产物已加入 `.gitignore`，但本地残留的 `vite.config.js` 仍会被 Vite 优先读取，改配置前请先删除它。

**Q2：为什么项目里没有 `.env` 文件？**

前端默认 API 前缀为 `/api`，经 Vite 代理到 `127.0.0.1:8080`，无需环境变量；后端换地址时新建 `blog/.env` 设置 `VITE_DEV_PROXY_TARGET`（开发代理目标），需要直连其他 API 前缀时再设 `VITE_API_BASE_URL`（见 5.1 节）；正式域名确定后可设 `VITE_SITE_URL` 让 canonical / OG / JSON-LD 输出绝对地址（见 5.7 节）。

**Q3：开发服务器为什么固定在 2026 端口？改端口要动哪里？**

端口写在 `vite.config.ts` 的 `server.port`，修改该值即可；`server.host: true` 使局域网内其他设备可通过本机 IP 访问。

**Q4：文章内容在哪里改？**

文章存于后端 MySQL 的 Article 表：通过页面「写文章 / 编辑 / 删除」维护，也可在 Django Admin 中管理；前端不再打包演示文章。

**Q5：写文章发布的内容存在哪里？换台电脑还能看到吗？**

能看到。文章经 `POST /api/blogs/` 存入后端数据库，所有设备访问同一后端即可看到；删除为物理删除，同 slug 的统计、点赞与知识库向量一并清理。

**Q6：TinyMCE 会请求外部 CDN 或需要配置 API Key 吗？**

不需要。编辑器脚本、皮肤、插件全部从 `public/tinymce/` 加载，`license_key: 'gpl'`，无外部依赖。

**Q7：部署后直接刷新 `/blog/xxx` 出现 404 怎么办？**

路由使用 history 模式，Web 服务器需将未匹配到静态资源的请求回退到 `index.html`（Nginx 用 `try_files $uri $uri/ /index.html;`，其他平台同理）。`dist/` 中的构建产物本身不包含该回退逻辑。

**Q8：本项目在 localStorage 中使用了哪些键？**

站点内容（我的项目 / 生活记录 / 分享链接 / 关于页）已全部服务端化，仅以下键保留在 localStorage：

| 键 | 用途 |
| --- | --- |
| `yysuni_night_mode` | 日夜主题偏好（`1` 为夜间） |
| `yysuni_blog_read_articles` | 已读文章 slug 列表 |
| `blog-auth-user` | 当前登录用户（用户名、JWT token/refresh、登录时间），后端认证凭据 |
| `yysuni_blog_` | 前两处前缀常量（`BLOG_SLUG_KEY`），非独立键 |

**Q9：`dist/` 和 `node_modules/` 需要一起交接吗？**

不需要。`dist/` 可用 `npm run build` 重新生成，`node_modules/` 可用 `npm install` 重新安装。仓库根目录已配置 `.gitignore`（忽略 `node_modules/`、`dist/`、`tsconfig*.tsbuildinfo`、`vite.config.js` / `.d.ts` 等构建产物）。

---

## 9. 已知限制

- 存量文章与旧版集合结构需由博主在「AI 设置 → 重建知识库」做一次全量收录 / 升级（嵌入模型已固定）；此后发布 / 编辑 / 下架 / 删除由后端 `IndexJob` 队列同步，需保持 `python manage.py run_index_worker` 常驻或配置定时 `--once` 任务。
- 后端已配置自动化测试（`blog/tests/` 197 项，外部依赖全部 mock）与 CI（`.github/workflows/ci.yml`：后端测试 + 前端构建 / ESLint）；前端仍无单测，回归依赖构建与手工验证。
- 编辑器 Word 导入仅支持 `.docx`（旧版 `.doc` 需先另存为 `.docx`），复杂版式（分栏 / 文本框 / 艺术字 / SmartArt）无法 1:1 还原，标题 / 自动编号 / 代码块为基于 `styles.xml` / `numbering.xml` 与视觉信号的启发式识别（结构分析失败时降级为 mammoth 默认转换）；Word 原生公式（OMML）转为 LaTeX 文本导入（编辑区显示源码、阅读页 KaTeX 渲染，不支持的 OMML 结构跳过并提示；MathType / 公式编辑器 3.0 等 EMF / WMF 公式图片转 PNG 导入、不能还原为 LaTeX）；EMF / WMF 在 Windows 下由 Pillow GDI 转换，Linux 需本机安装 `libreoffice` / `soffice` 或 `inkscape`（未安装或转换失败时跳过并提示），SVG 图片跳过并提示；Word 图文直接 Ctrl+V 粘贴无法带入本地 `file:///` 图片（已替换为占位提示），图片需单独复制粘贴或改用「导入 Word」。
- AI 排版单次上限 8000 字（超长仅提示），依赖博主在 AI 设置中配置的大模型，正文会发送到所配置的模型服务。
- 生产部署需手工执行构建与 Nginx / ASGI 配置（详见根目录 README 的 FAQ Q8）；音乐上传仅做扩展名与大小校验，建议同时在 Nginx 层限制请求体大小。
- SEO 为阶段 A（动态 meta / sitemap / robots / 分享预渲染页），未做 SSR/SSG；不执行 JS 的爬虫仅在 `/blog/<slug>` 由 Nginx 按 UA 重写到预渲染页；域名绝对地址需填 `VITE_SITE_URL` 与后端 `SITE_URL`。
- 通道层默认单进程内存实现（memory），多 worker 部署需切换 redis 通道层（`CHANNEL_LAYER_BACKEND=redis`）。
*（内容由AI生成，仅供参考）*
