"""序列化器与内容工具：认证校验、文章读写、站点内容、正文纯文本/摘要/slug 生成"""

import html as html_lib
import re
import time

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import AboutContent, Article, LifeRecord, Project, ShareLink
from .uploads import life_image_thumb

# 与前端 AuthModal / auth store 保持一致的校验规则
USERNAME_MIN = 3
USERNAME_MAX = 20
PASSWORD_MIN = 8
# 密保（注册时必填，忘记密码时凭答案找回）
SECURITY_QUESTION_MAX = 100
SECURITY_ANSWER_MIN = 2
SECURITY_ANSWER_MAX = 60


def _validate_password_strength(password: str) -> str:
    """统一调用 Django AUTH_PASSWORD_VALIDATORS（长度 / 常见密码 / 纯数字等）

    失败抛 DRF ValidationError（取首条中文消息，全局异常处理器转为 {detail}）。
    """
    try:
        validate_password(password, user=None)
    except DjangoValidationError as e:
        message = e.messages[0] if e.messages else "密码强度不符合要求"
        raise serializers.ValidationError(message) from e
    return password


class UserSerializer(serializers.ModelSerializer):
    """对外暴露的用户信息（绝不包含密码字段）

    权限模型：个人博客仅博主本人管理内容，统一以 is_superuser（超级管理员）判定，
    前端根据该字段控制写文章 / 编辑 / 删除入口显隐。
    """

    class Meta:
        model = User
        fields = ("id", "username", "is_superuser")


class RegisterSerializer(serializers.Serializer):
    """注册入参校验：用户名 3-20 字符、唯一；密码 ≥8 位且通过 Django 密码校验；密保必填

    invite_code 仅在服务端开启邀请码时由视图校验（默认允许为空）。
    """

    username = serializers.CharField(
        min_length=USERNAME_MIN,
        max_length=USERNAME_MAX,
        trim_whitespace=True,
        error_messages={
            "blank": "请输入用户名",
            "required": "请输入用户名",
            "min_length": f"用户名需为 {USERNAME_MIN}-{USERNAME_MAX} 个字符",
            "max_length": f"用户名需为 {USERNAME_MIN}-{USERNAME_MAX} 个字符",
        },
    )
    password = serializers.CharField(
        min_length=PASSWORD_MIN,
        write_only=True,
        error_messages={
            "blank": "请输入密码",
            "required": "请输入密码",
            "min_length": f"密码至少 {PASSWORD_MIN} 位",
        },
    )
    security_question = serializers.CharField(
        max_length=SECURITY_QUESTION_MAX,
        trim_whitespace=True,
        error_messages={
            "blank": "请选择密保问题",
            "required": "请选择密保问题",
            "max_length": f"密保问题不能超过 {SECURITY_QUESTION_MAX} 个字符",
        },
    )
    security_answer = serializers.CharField(
        min_length=SECURITY_ANSWER_MIN,
        max_length=SECURITY_ANSWER_MAX,
        trim_whitespace=True,
        write_only=True,
        error_messages={
            "blank": "请输入密保答案",
            "required": "请输入密保答案",
            "min_length": f"密保答案需为 {SECURITY_ANSWER_MIN}-{SECURITY_ANSWER_MAX} 个字符",
            "max_length": f"密保答案需为 {SECURITY_ANSWER_MIN}-{SECURITY_ANSWER_MAX} 个字符",
        },
    )
    invite_code = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        trim_whitespace=True,
        write_only=True,
        error_messages={"max_length": "邀请码格式不正确"},
    )

    def validate_username(self, value: str) -> str:
        # 大小写不敏感查重，避免 Admin / Abc 被视为两个账号
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError("该用户名已被注册")
        return value

    def validate_password(self, value: str) -> str:
        return _validate_password_strength(value)


class ResetPasswordSerializer(serializers.Serializer):
    """忘记密码入参：用户名 + 密保答案 + 新密码"""

    username = serializers.CharField(
        max_length=USERNAME_MAX,
        trim_whitespace=True,
        error_messages={"blank": "请输入用户名", "required": "请输入用户名"},
    )
    security_answer = serializers.CharField(
        max_length=SECURITY_ANSWER_MAX,
        trim_whitespace=True,
        error_messages={"blank": "请输入密保答案", "required": "请输入密保答案"},
    )
    new_password = serializers.CharField(
        min_length=PASSWORD_MIN,
        max_length=128,
        write_only=True,
        error_messages={
            "blank": "请输入新密码",
            "required": "请输入新密码",
            "min_length": f"密码至少 {PASSWORD_MIN} 位",
        },
    )

    def validate_new_password(self, value: str) -> str:
        return _validate_password_strength(value)


class ChangePasswordSerializer(serializers.Serializer):
    """修改密码入参：当前密码 + 新密码（登录后可用）"""

    old_password = serializers.CharField(
        error_messages={"blank": "请输入当前密码", "required": "请输入当前密码"},
    )
    new_password = serializers.CharField(
        min_length=PASSWORD_MIN,
        max_length=128,
        write_only=True,
        error_messages={
            "blank": "请输入新密码",
            "required": "请输入新密码",
            "min_length": f"密码至少 {PASSWORD_MIN} 位",
        },
    )

    def validate_new_password(self, value: str) -> str:
        return _validate_password_strength(value)


class DeleteAccountSerializer(serializers.Serializer):
    """注销账号入参：密码二次确认"""

    password = serializers.CharField(
        error_messages={"blank": "请输入密码以确认注销", "required": "请输入密码以确认注销"},
    )


# ==================== 文章（列表 / 详情 / 写入） ====================


class ArticleListSerializer(serializers.ModelSerializer):
    """列表项：与前端 BlogIndexItem 字段对齐（不含正文，减小响应体积）

    updated_at 供文章管理弹窗展示草稿更新时间。
    """

    date = serializers.DateField(format="%Y-%m-%d")
    updated_at = serializers.DateTimeField(format="%Y-%m-%d %H:%M", read_only=True)

    class Meta:
        model = Article
        fields = (
            "slug",
            "title",
            "date",
            "updated_at",
            "cover",
            "summary",
            "categories",
            "tags",
            "status",
        )


class ArticleDetailSerializer(serializers.ModelSerializer):
    """详情：config 与前端 BlogConfig 对齐；正文与格式由前端统一渲染"""

    config = serializers.SerializerMethodField()

    class Meta:
        model = Article
        fields = ("slug", "config", "content", "format")

    def get_config(self, obj: Article) -> dict:
        return {
            "title": obj.title,
            "date": obj.date.strftime("%Y-%m-%d"),
            "summary": obj.summary,
            "categories": obj.categories or [],
            "tags": obj.tags or [],
            "cover": obj.cover,
        }


class ArticleWriteSerializer(serializers.Serializer):
    """发布 / 编辑入参：title 必填，其余按状态区分

    - published（默认）：category / content 必填（保持原发布语义）；
    - draft 草稿：仅 title 必填，正文 / 分类 / 封面 / 摘要均可为空；
    - category 为单个分类 slug（对应 categories[0]）；
    - format 缺省 html（富文本编辑器提交）；markdown 用于接口/脚本写入；
    - slug 缺省时由标题自动生成（纯中文标题退化为时间戳 slug）。
    """

    title = serializers.CharField(
        max_length=120,
        trim_whitespace=True,
        error_messages={"blank": "请填写文章标题", "required": "请填写文章标题"},
    )
    category = serializers.CharField(
        max_length=50,
        trim_whitespace=True,
        required=False,
        allow_blank=True,
    )
    content = serializers.CharField(
        trim_whitespace=False,
        required=False,
        allow_blank=True,
    )
    format = serializers.ChoiceField(
        choices=[Article.FORMAT_HTML, Article.FORMAT_MARKDOWN],
        required=False,
        default=Article.FORMAT_HTML,
    )
    status = serializers.ChoiceField(
        choices=[Article.STATUS_DRAFT, Article.STATUS_PUBLISHED],
        required=False,
    )
    slug = serializers.SlugField(max_length=200, required=False, allow_blank=True)
    summary = serializers.CharField(max_length=300, required=False, allow_blank=True)
    cover = serializers.CharField(max_length=300, required=False, allow_blank=True)
    tags = serializers.ListField(child=serializers.CharField(max_length=50), required=False)
    date = serializers.DateField(required=False)

    def validate(self, attrs: dict) -> dict:
        # 编辑路径未显式传 status 时按 published 校验（保持原发布/编辑语义）
        if attrs.get("status") == Article.STATUS_DRAFT:
            return attrs
        # 发布 / 编辑已发布内容：正文与分类必填（富文本需剥离标签后确认非空）
        if not plain_text(attrs.get("content", ""), attrs.get("format", Article.FORMAT_HTML)):
            raise serializers.ValidationError({"content": "请填写文章正文"})
        if not str(attrs.get("category", "")).strip():
            raise serializers.ValidationError({"category": "请选择所属分类"})
        return attrs


# ==================== 站点内容（我的项目 / 生活记录 / 分享链接 / 关于页） ====================


class ProjectSerializer(serializers.ModelSerializer):
    """项目：与前端 Project 字段对齐（id 为数据库主键）"""

    class Meta:
        model = Project
        fields = ("id", "name", "description", "tags", "url")


class LifeRecordSerializer(serializers.ModelSerializer):
    """生活记录：日期以 YYYY-MM-DD 收发（与前端 date 字段一致）

    images 仍只存原图 URL（点开大图用）；image_thumbs 为只读派生字段，
    与 images 一一对应返回缩略图 URL（空串 / 非本站生活配图时前端回退原图）。
    存量 /media/life/ 配图在列表序列化时按需补生成缩略图。
    """

    date = serializers.DateField(format="%Y-%m-%d")
    image_thumbs = serializers.SerializerMethodField()

    class Meta:
        model = LifeRecord
        fields = ("id", "date", "title", "content", "mood", "images", "image_thumbs")

    def get_image_thumbs(self, obj: LifeRecord) -> list[str]:
        images = obj.images if isinstance(obj.images, list) else []
        return [life_image_thumb(url) for url in images]


class ShareLinkSerializer(serializers.ModelSerializer):
    """分享链接：name / url / description"""

    class Meta:
        model = ShareLink
        fields = ("id", "name", "url", "description")


class AboutContentSerializer(serializers.ModelSerializer):
    """关于页：单例 { title, html }"""

    class Meta:
        model = AboutContent
        fields = ("title", "html")

    def validate_html(self, value: str) -> str:
        # 富文本允许标签，但要求可见文本非空（避免「只有空段落」的正文入库）
        if not plain_text(value, Article.FORMAT_HTML):
            raise serializers.ValidationError("正文不能为空")
        return value


# ==================== 内容工具（视图与命令共用） ====================

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_RE = re.compile(r"<(script|style)[\s\S]*?</\1>", re.IGNORECASE)
_SPACE_RE = re.compile(r"\s+")


def plain_text(content: str, fmt: str = Article.FORMAT_HTML) -> str:
    """正文纯文本：html 去标签 + 反转义；markdown 剥离常见标记（与前端摘要口径一致）"""
    if not content:
        return ""
    if fmt == Article.FORMAT_MARKDOWN:
        text = re.sub(r"```[\s\S]*?```", " ", content)
        text = re.sub(r"`([^`]*)`", r"\1", text)
        text = re.sub(r"\$\$[\s\S]*?\$\$", " ", text)
        text = re.sub(r"\$([^$\n]+)\$", " ", text)
        text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
        text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
        text = re.sub(r"^\s*(?:[-*+]|\d+\.|>)\s+", "", text, flags=re.MULTILINE)
        text = re.sub(r"[*_~]", "", text)
        return _SPACE_RE.sub(" ", text).strip()

    text = _SCRIPT_RE.sub(" ", content)
    text = _TAG_RE.sub(" ", text)
    text = html_lib.unescape(text)
    return _SPACE_RE.sub(" ", text).strip()


def make_summary(content: str, fmt: str = Article.FORMAT_HTML, limit: int = 60) -> str:
    """正文自动摘要（约 60 字）：发布 / 编辑未显式提交摘要时使用"""
    text = plain_text(content, fmt)
    return f"{text[:limit]}…" if len(text) > limit else text


def make_slug(title: str, taken: set[str]) -> str:
    """由标题推导 slug（纯中文标题退化为时间戳），并在传入集合内去重"""
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or f"post-{int(time.time())}"
    slug = base
    n = 2
    while slug in taken:
        slug = f"{base}-{n}"
        n += 1
    return slug
