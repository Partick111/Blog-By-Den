"""
站点内容接口：我的项目 / 生活记录 / 分享链接 / 关于页 / 文章分类。

说明：
- 四个领域已从早期前端 localStorage 迁移为服务端存储（数据库为唯一数据源）；
- 读接口对游客开放；写接口需登录 + is_superuser（与文章权限一致，前端据此控制入口显隐）；
- 删除为物理删除（默认内容同样入库，不再需要「隐藏列表 / 编辑覆盖」机制）；
- 排序规则与原前端合并逻辑保持一致：
  - 项目：新增排最前（sort_order 取当前最小值 - 10）；
  - 生活记录：按日期倒序，同日新建在前（-date, -id）；
  - 分享链接：新增追加末尾（sort_order 取当前最大值 + 10）。
"""
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .assets import ABOUT_DIR, settle_blog_html
from .models import AboutContent, LifeRecord, Project, ShareLink
from .serializers import (
    AboutContentSerializer,
    LifeRecordSerializer,
    ProjectSerializer,
    ShareLinkSerializer,
)
from .permissions import require_superuser
from .uploads import purge_unused_life_images

# 文章分类固定三类：列表页分块归属（categories[0]）与发布弹窗下拉共用
CATEGORIES = [
    {"slug": "fullstack", "name": "全栈"},
    {"slug": "videoclip", "name": "视频剪辑"},
    {"slug": "ai", "name": "AI"},
]


class CategoryListView(APIView):
    """GET /api/categories/ — 分类清单（公开）。"""

    permission_classes = [AllowAny]

    def get(self, request):
        return Response(CATEGORIES)


# -------------------- 我的项目 --------------------


def _next_head_order() -> int:
    """新增项目排最前：当前最小 sort_order - 10（空表从 0 开始）"""
    current = (
        Project.objects.order_by("sort_order").values_list("sort_order", flat=True).first()
    )
    return (current if current is not None else 10) - 10


class ProjectListView(APIView):
    """GET /api/projects/ 项目列表（公开，顺序即展示顺序）
    POST /api/projects/ 新增项目（仅博主，排最前）
    """

    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAuthenticated()]
        return [AllowAny()]

    def get(self, request):
        return Response(ProjectSerializer(Project.objects.all(), many=True).data)

    def post(self, request):
        denied = require_superuser(request)
        if denied:
            return denied
        serializer = ProjectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(sort_order=_next_head_order())
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ProjectDetailView(APIView):
    """PUT / DELETE /api/projects/<pk>/ — 编辑 / 删除（仅博主）"""

    permission_classes = [IsAuthenticated]

    @staticmethod
    def _find(pk: int):
        return Project.objects.filter(pk=pk).first()

    def put(self, request, pk):
        denied = require_superuser(request)
        if denied:
            return denied
        project = self._find(pk)
        if project is None:
            return Response({"detail": "项目不存在或已被删除"}, status=status.HTTP_404_NOT_FOUND)
        serializer = ProjectSerializer(project, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request, pk):
        denied = require_superuser(request)
        if denied:
            return denied
        project = self._find(pk)
        if project is None:
            return Response({"detail": "项目不存在或已被删除"}, status=status.HTTP_404_NOT_FOUND)
        project.delete()
        return Response({"ok": True, "id": pk})


# -------------------- 生活记录 --------------------


class LifeRecordListView(APIView):
    """GET /api/life/ 生活记录列表（公开，按日期倒序）
    POST /api/life/ 新增记录（仅博主）
    """

    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAuthenticated()]
        return [AllowAny()]

    def get(self, request):
        return Response(LifeRecordSerializer(LifeRecord.objects.all(), many=True).data)

    def post(self, request):
        denied = require_superuser(request)
        if denied:
            return denied
        serializer = LifeRecordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class LifeRecordDetailView(APIView):
    """PUT / DELETE /api/life/<pk>/ — 编辑 / 删除（仅博主）"""

    permission_classes = [IsAuthenticated]

    @staticmethod
    def _find(pk: int):
        return LifeRecord.objects.filter(pk=pk).first()

    def put(self, request, pk):
        denied = require_superuser(request)
        if denied:
            return denied
        record = self._find(pk)
        if record is None:
            return Response({"detail": "记录不存在或已被删除"}, status=status.HTTP_404_NOT_FOUND)
        old_images = record.images if isinstance(record.images, list) else []
        serializer = LifeRecordSerializer(record, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        # 保存后清理被移除且不再被任何记录引用的配图文件（含缩略图）
        purge_unused_life_images(old_images)
        return Response(serializer.data)

    def delete(self, request, pk):
        denied = require_superuser(request)
        if denied:
            return denied
        record = self._find(pk)
        if record is None:
            return Response({"detail": "记录不存在或已被删除"}, status=status.HTTP_404_NOT_FOUND)
        old_images = record.images if isinstance(record.images, list) else []
        record.delete()
        # 记录删除后清理其不再被其他记录引用的配图文件（含缩略图）
        purge_unused_life_images(old_images)
        return Response({"ok": True, "id": pk})


# -------------------- 分享链接 --------------------


def _next_tail_order() -> int:
    """新增分享链接追加末尾：当前最大 sort_order + 10（空表从 0 开始）"""
    current = (
        ShareLink.objects.order_by("-sort_order").values_list("sort_order", flat=True).first()
    )
    return (current if current is not None else 0) + 10


class ShareLinkListView(APIView):
    """GET /api/share/ 分享链接列表（公开）
    POST /api/share/ 新增链接（仅博主，追加末尾）
    """

    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAuthenticated()]
        return [AllowAny()]

    def get(self, request):
        return Response(ShareLinkSerializer(ShareLink.objects.all(), many=True).data)

    def post(self, request):
        denied = require_superuser(request)
        if denied:
            return denied
        serializer = ShareLinkSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(sort_order=_next_tail_order())
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ShareLinkDetailView(APIView):
    """DELETE /api/share/<pk>/ — 删除链接（仅博主，物理删除）"""

    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        denied = require_superuser(request)
        if denied:
            return denied
        link = ShareLink.objects.filter(pk=pk).first()
        if link is None:
            return Response({"detail": "链接不存在或已被删除"}, status=status.HTTP_404_NOT_FOUND)
        link.delete()
        return Response({"ok": True, "id": pk})


# -------------------- 关于页（单例） --------------------


class AboutView(APIView):
    """GET /api/about/ 关于页内容（公开）
    PUT /api/about/ 保存内容（仅博主）

    单例存储（pk=1）：title + 富文本 html；未编辑过时为迁移写入的默认内容。
    """

    def get_permissions(self):
        if self.request.method == "PUT":
            return [IsAuthenticated()]
        return [AllowAny()]

    def get(self, request):
        return Response(AboutContentSerializer(AboutContent.load()).data)

    def put(self, request):
        denied = require_superuser(request)
        if denied:
            return denied
        about = AboutContent.load()
        # 图片资产归位：编辑器插图移入 media/blogs/_about/（关于页无 slug）
        payload = request.data.copy()
        payload["html"] = settle_blog_html(str(payload.get("html") or ""), ABOUT_DIR)
        serializer = AboutContentSerializer(about, data=payload)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
