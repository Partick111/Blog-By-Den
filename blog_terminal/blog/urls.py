"""blog 应用路由（挂载于根 urls 的 /api/ 前缀下）"""

from django.urls import path

from . import views
from .content import (
    AboutView,
    CategoryListView,
    LifeRecordDetailView,
    LifeRecordListView,
    ProjectDetailView,
    ProjectListView,
    ShareLinkDetailView,
    ShareLinkListView,
)
from .music import MusicDeleteView, MusicListView, MusicUploadView
from .art import ArtCoverView, ArtDeleteView, ArtListView, ArtUploadView
from .uploads import BlogImageUploadView, LifeImageCleanupView, LifeImageUploadView
from .docx_import import BlogDocxImportView

urlpatterns = [
    # 认证
    path("auth/register/", views.RegisterView.as_view(), name="auth-register"),
    path("auth/login/", views.LoginView.as_view(), name="auth-login"),
    path("auth/me/", views.MeView.as_view(), name="auth-me"),
    path("auth/logout/", views.LogoutView.as_view(), name="auth-logout"),
    # 认证扩展：动态验证码 / 密保找回 / 修改密码 / 注销账号
    path("auth/captcha/", views.CaptchaView.as_view(), name="auth-captcha"),
    path(
        "auth/security-question/",
        views.SecurityQuestionView.as_view(),
        name="auth-security-question",
    ),
    path("auth/reset-password/", views.ResetPasswordView.as_view(), name="auth-reset-password"),
    path("auth/password/", views.ChangePasswordView.as_view(), name="auth-change-password"),
    path(
        "auth/delete-account/",
        views.DeleteAccountView.as_view(),
        name="auth-delete-account",
    ),
    # 文章（内容入库：列表 / 检索 / 详情 / 发布 / 编辑 / 删除）——upload / publish 必须在 <slug> 之前匹配
    path("blogs/", views.ArticleListCreateView.as_view(), name="article-list"),
    path("blogs/upload/", BlogImageUploadView.as_view(), name="blog-image-upload"),
    path("blogs/import-docx/", BlogDocxImportView.as_view(), name="blog-import-docx"),
    path("blogs/<str:slug>/publish/", views.ArticlePublishView.as_view(), name="article-publish"),
    path("blogs/<str:slug>/", views.ArticleDetailView.as_view(), name="article-detail"),
    # 文章统计（浏览量 / 点赞）
    path("articles/stats/", views.ArticleStatsBatchView.as_view(), name="article-stats-batch"),
    path("articles/<str:slug>/stats/", views.ArticleStatsView.as_view(), name="article-stats"),
    path("articles/<str:slug>/view/", views.ArticleViewCountView.as_view(), name="article-view"),
    path("articles/<str:slug>/like/", views.ArticleLikeView.as_view(), name="article-like"),
    # 音乐（歌单公开；上传 / 删除仅博主）——upload 必须在 <filename> 之前匹配
    path("music/", MusicListView.as_view(), name="music-list"),
    path("music/upload/", MusicUploadView.as_view(), name="music-upload"),
    path("music/<str:filename>/", MusicDeleteView.as_view(), name="music-delete"),
    # 照片墙（列表公开；上传 / 删除仅博主；首页封面读写）——upload / cover 必须在 <filename> 之前匹配
    path("art/", ArtListView.as_view(), name="art-list"),
    path("art/upload/", ArtUploadView.as_view(), name="art-upload"),
    path("art/cover/", ArtCoverView.as_view(), name="art-cover"),
    path("art/<str:filename>/", ArtDeleteView.as_view(), name="art-delete"),
    # 站点内容（读公开、写仅博主）：我的项目 / 生活记录 / 分享链接 / 关于页
    path("projects/", ProjectListView.as_view(), name="project-list"),
    path("projects/<int:pk>/", ProjectDetailView.as_view(), name="project-detail"),
    path("life/", LifeRecordListView.as_view(), name="life-list"),
    path("life/upload/", LifeImageUploadView.as_view(), name="life-upload"),
    path("life/cleanup/", LifeImageCleanupView.as_view(), name="life-image-cleanup"),
    path("life/<int:pk>/", LifeRecordDetailView.as_view(), name="life-detail"),
    path("share/", ShareLinkListView.as_view(), name="share-list"),
    path("share/<int:pk>/", ShareLinkDetailView.as_view(), name="share-detail"),
    path("about/", AboutView.as_view(), name="about"),
    # 文章分类清单（列表页分块 / 发布弹窗下拉共用）
    path("categories/", CategoryListView.as_view(), name="categories"),
    # AI（RAG 问答 + 模型配置 + 知识库管理 + 会话历史）
    path("ai/ws-ticket/", views.AIWsTicketView.as_view(), name="ai-ws-ticket"),
    path("ai/chat/", views.AIChatView.as_view(), name="ai-chat"),
    path("ai/threads/", views.ChatThreadListView.as_view(), name="ai-threads"),
    path("ai/threads/<str:thread_id>/", views.ChatThreadDetailView.as_view(), name="ai-thread-detail"),
    path("ai/config/", views.AIConfigView.as_view(), name="ai-config"),
    path("ai/config/test/", views.AIConfigTestView.as_view(), name="ai-config-test"),
    path("ai/summarize/", views.AISummarizeView.as_view(), name="ai-summarize"),
    path("ai/segment/", views.AISegmentView.as_view(), name="ai-segment"),
    path("ai/rag/rebuild/", views.AIRagRebuildView.as_view(), name="ai-rag-rebuild"),
    path("ai/rag/status/", views.AIRagStatusView.as_view(), name="ai-rag-status"),
]
