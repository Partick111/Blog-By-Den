from django.contrib import admin

from .models import (
    AboutContent,
    ArticleLike,
    ArticleStats,
    ArtCover,
    LifeRecord,
    Project,
    SecurityProfile,
    ShareLink,
)


@admin.register(ArticleStats)
class ArticleStatsAdmin(admin.ModelAdmin):
    """文章浏览量统计（列表页可按浏览量排序，快速查看热门文章）"""

    list_display = ("slug", "views", "updated_at")
    search_fields = ("slug",)
    ordering = ("-views",)


@admin.register(ArticleLike)
class ArticleLikeAdmin(admin.ModelAdmin):
    """文章点赞记录（一人一赞；可按用户 / 文章筛选）"""

    list_display = ("user", "slug", "created_at")
    list_filter = ("user",)
    search_fields = ("slug", "user__username")


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    """我的项目（sort_order 越小越靠前）"""

    list_display = ("name", "url", "sort_order", "created_at")
    search_fields = ("name", "description")
    ordering = ("sort_order", "id")


@admin.register(LifeRecord)
class LifeRecordAdmin(admin.ModelAdmin):
    """生活记录（按日期倒序）"""

    list_display = ("date", "title", "mood", "created_at")
    search_fields = ("title", "content")
    ordering = ("-date", "-id")


@admin.register(ShareLink)
class ShareLinkAdmin(admin.ModelAdmin):
    """推荐分享链接"""

    list_display = ("name", "url", "sort_order", "created_at")
    search_fields = ("name", "url", "description")
    ordering = ("sort_order", "id")


@admin.register(AboutContent)
class AboutContentAdmin(admin.ModelAdmin):
    """关于页内容（单例）"""

    list_display = ("title", "updated_at")

    def has_add_permission(self, request):
        # 单例：已有记录时隐藏新增入口
        return not AboutContent.objects.exists()


@admin.register(ArtCover)
class ArtCoverAdmin(admin.ModelAdmin):
    """首页美术图封面（单例，存照片墙图片地址）"""

    list_display = ("image_url", "updated_at")

    def has_add_permission(self, request):
        # 单例：已有记录时隐藏新增入口
        return not ArtCover.objects.exists()


@admin.register(SecurityProfile)
class SecurityProfileAdmin(admin.ModelAdmin):
    """账号密保（只读：密保由用户注册时设置，后台不展示答案哈希）"""

    list_display = ("user", "question", "updated_at")
    search_fields = ("user__username", "question")
    readonly_fields = ("user", "question", "answer_hash", "updated_at")

    def has_add_permission(self, request):
        # 密保随注册写入，后台不手工新增
        return False
