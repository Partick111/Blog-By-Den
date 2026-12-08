"""站点内容默认数据：我的项目 / 生活记录 / 分享链接 / 关于页

从早期前端 mock 配置（src/config/mock-projects.ts 等）迁移而来：
- 仅当对应表为空时写入（幂等，不覆盖已有内容）；
- 反向迁移不做删除（noop），避免误删博主后续新增 / 编辑的数据；
- 个别过时文案随现状修正（端口 2025→2026、AI 助手已接入、音乐改后端管理）。
"""

import datetime

from django.db import migrations

PROJECTS = [
    {
        "name": "Patrick Blog 个人博客站",
        "description": (
            "当前站点本身：Vue 3 + TypeScript + Vite + Tailwind v4 前端，"
            "Django + DRF + JWT 后端。含文章渲染管线（shiki 代码高亮 / KaTeX 公式 / 目录 TOC）、"
            "博主内容管理、AI 助手面板与音乐播放器。"
        ),
        "tags": ["Vue 3", "TypeScript", "Django", "Vite"],
        "url": "http://localhost:2026",
    },
    {
        "name": "AI 对话助手",
        "description": (
            "博客内置的 AI 助手面板：登录后可用，基于 LangGraph + Milvus 的 RAG 问答，"
            "回答流式输出并附来源；支持对话记忆与历史会话（按用户隔离配置大模型）。"
        ),
        "tags": ["RAG", "LangGraph", "WebSocket"],
        "url": "",
    },
    {
        "name": "视频剪辑作品集",
        "description": (
            "日常视频剪辑练习与成片集：短片叙事、调色与节奏剪辑。"
            "持续更新中，精选作品将在「生活记录」中同步分享。"
        ),
        "tags": ["剪辑", "调色", "短片"],
        "url": "",
    },
    {
        "name": "本地歌单播放器",
        "description": (
            "站内音乐播放器组件：歌单弹窗、单曲循环 / 列表循环切换、首页卡片与左下角入口"
            "共享同一播放状态；歌单由后端管理（博主可在弹窗内直接上传音频）。"
        ),
        "tags": ["Audio API", "Pinia", "组件化"],
        "url": "",
    },
]

LIFE_RECORDS = [
    {
        "date": "2026-09-12",
        "title": "博客加了音乐播放器",
        "content": (
            "给博客左下角加了一个歌单按钮，点开就能选歌，支持单曲循环和列表循环。"
            "把喜欢的歌传进后端媒体库就能听，工作的时候放点轻音乐效率高不少。"
        ),
        "mood": "🎧",
        "images": [],
    },
    {
        "date": "2026-08-30",
        "title": "周末去看了猫",
        "content": (
            "朋友家的猫长大了不少，一下午被它黏着，拍了张照片留念。"
            "天气很好，回来的路上买了杯冰美式，久违的松弛感。"
        ),
        "mood": "🐱",
        "images": ["/images/art/cat.png"],
    },
    {
        "date": "2026-08-16",
        "title": "完成了一个剪辑小短片",
        "content": (
            "把上个月的素材粗剪了一版 3 分钟的小短片，第一次尝试跟着音乐节奏卡点，"
            "比想象中难，但成片效果还挺满意的。配乐选了很久，最后用了一首很安静的钢琴曲。"
        ),
        "mood": "🎬",
        "images": ["/images/art/1c7b726fe720679b.jpg"],
    },
    {
        "date": "2026-07-28",
        "title": "开始认真学 Vue 3",
        "content": (
            "把博客从静态页面重构成了 Vue 3 + TypeScript 项目，组合式 API 写起来确实顺手。"
            "踩了不少坑，比如响应式丢失、路由缓存之类，都记在文章里了，算是边做边学的记录。"
        ),
        "mood": "💻",
        "images": ["/images/art/a46372ff45bc5524.jpg"],
    },
    {
        "date": "2026-07-05",
        "title": "换了一个新的开始",
        "content": (
            "把旧的博客关掉重新搭了一个，想让它更像自己的一个小窝：写文章、放音乐、记录生活。"
            "慢慢填内容吧，希望这份热情能坚持得久一点。"
        ),
        "mood": "🌱",
        "images": [],
    },
]

SHARE_LINKS = [
    {
        "name": "The Monolith Project",
        "url": "https://themonolithproject.net/",
        "description": (
            '奇幻宇宙的动画演绎，像看电影一样。"跨越多星之际，一座沉默的巨石碑悄然苏醒。'
            '巨石碑计划：每一次触碰，皆可重写现实。"'
        ),
    },
    {
        "name": "Uiverse",
        "url": "https://uiverse.io/",
        "description": (
            "不可错过的参考库，有很多交互效果，包括热门的 Button、Loader 设计，内容丰富，还在不断更新。"
        ),
    },
    {
        "name": "Magic UI",
        "url": "https://magicui.design/",
        "description": "shadcn/ui 伴生库，有很多实用设计。取用也很方便，可以自己复制独立的代码。",
    },
]

ABOUT = {
    "title": "关于我",
    "html": (
        "<h2>我是谁</h2>"
        "<ul>"
        "<li>前端工程师，热爱学习新技术，注重用户体验与设计细节。</li>"
        "<li>博客记录日常开发中的探索、踩坑与学习笔记。</li>"
        "</ul>"
        "<h2>这个博客</h2>"
        "<ul>"
        "<li>Vue3 + Vite + TypeScript + Tailwind CSS v4 构建。</li>"
        "<li>内容存储于后端数据库（Django REST API），富文本由 TinyMCE 编辑器维护。</li>"
        "</ul>"
    ),
}


def seed(apps, schema_editor):
    Project = apps.get_model("blog", "Project")
    if not Project.objects.exists():
        Project.objects.bulk_create(
            Project(sort_order=10 * (i + 1), **item) for i, item in enumerate(PROJECTS)
        )

    LifeRecord = apps.get_model("blog", "LifeRecord")
    if not LifeRecord.objects.exists():
        LifeRecord.objects.bulk_create(
            LifeRecord(date=datetime.date.fromisoformat(item["date"]), **{
                key: value for key, value in item.items() if key != "date"
            })
            for item in LIFE_RECORDS
        )

    ShareLink = apps.get_model("blog", "ShareLink")
    if not ShareLink.objects.exists():
        ShareLink.objects.bulk_create(
            ShareLink(sort_order=10 * (i + 1), **item) for i, item in enumerate(SHARE_LINKS)
        )

    AboutContent = apps.get_model("blog", "AboutContent")
    if not AboutContent.objects.exists():
        AboutContent.objects.create(pk=1, **ABOUT)


class Migration(migrations.Migration):
    dependencies = [("blog", "0006_aboutcontent_liferecord_project_sharelink")]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
