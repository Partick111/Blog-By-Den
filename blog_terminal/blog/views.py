"""博客后端接口视图

范围：
- 认证：注册 / 登录 / 当前用户（受保护）/ 登出
- 文章：列表（含关键词检索）/ 详情 / 发布 / 编辑 / 删除（写操作仅博主）
- 文章统计：浏览量（游客可计数）+ 点赞（登录后一人一赞）
- AI 助手（RAG 问答）：对话（LangGraph 编排）、模型配置、知识库重建 / 状态（文章索引同步由 IndexJob 队列后台处理）

统一约定：
- 成功响应：注册/登录返回 { token, refresh, user: { id, username, is_superuser } }
- 错误响应：统一 { "detail": "..." }（由 blog/exceptions.py 全局处理）
"""

import logging
import secrets
import uuid

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from . import ai_graph, ai_rag, ai_segment, indexing
from .ai_graph import make_llm, run_qa
from .assets import remove_blog_folder, settle_blog_html, settle_blog_url
from .captcha import issue_captcha, verify_captcha
from .crypto import SecretCryptoError
from .models import (
    AIConfig,
    Article,
    ArticleLike,
    ArticleStats,
    ChatThread,
    IndexJob,
    SecurityProfile,
    ThreadCheckpoint,
    ThreadWrite,
)
from .permissions import require_superuser
from .serializers import (
    ArticleDetailSerializer,
    ArticleListSerializer,
    ArticleWriteSerializer,
    ChangePasswordSerializer,
    DeleteAccountSerializer,
    RegisterSerializer,
    ResetPasswordSerializer,
    UserSerializer,
    make_slug,
    make_summary,
)
from .url_safety import validate_llm_base_url
from .ws_ticket import WS_TICKET_TTL, issue_ws_ticket

logger = logging.getLogger(__name__)


def auth_payload(user: User) -> dict:
    """签发 JWT：access 作为业务 token 返回，refresh 一并返回供后续静默续期预留"""
    refresh = RefreshToken.for_user(user)
    return {
        "token": str(refresh.access_token),
        "refresh": str(refresh),
        "user": UserSerializer(user).data,
    }


class RegisterView(APIView):
    """POST /api/auth/register/ 注册（仅普通读者账号，博主由后台开通）

    入参：{ username, password, security_question, security_answer, invite_code? }
    密保用于忘记密码时自助重置，答案仅存哈希（不存明文）。
    注册策略（settings）：ALLOW_REGISTRATION=false 时返回 403；
    REGISTRATION_INVITE_CODE 非空时必须携带一致 invite_code，否则 400。
    """

    throttle_scope = "auth-register"

    def post(self, request):
        if not settings.ALLOW_REGISTRATION:
            return Response(
                {"detail": "当前站点已关闭注册"}, status=status.HTTP_403_FORBIDDEN
            )
        expected_code = str(settings.REGISTRATION_INVITE_CODE or "").strip()
        if expected_code:
            provided = str(request.data.get("invite_code") or "").strip()
            if not provided or not secrets.compare_digest(provided, expected_code):
                return Response(
                    {"detail": "邀请码不正确"}, status=status.HTTP_400_BAD_REQUEST
                )
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = User.objects.create_user(
            username=data["username"],
            password=data["password"],
        )
        SecurityProfile.set_for_user(user, data["security_question"], data["security_answer"])
        return Response(auth_payload(user), status=status.HTTP_201_CREATED)


class CaptchaView(APIView):
    """GET /api/auth/captcha/ 动态验证码（登录前获取）

    响应：{ id, image, expires_in }——image 为 PNG data URL，答案存服务端（一次性）。
    """

    throttle_scope = "auth-captcha"

    def get(self, request):
        return Response(issue_captcha())


class LoginView(APIView):
    """POST /api/auth/login/ 登录（用户名大小写不敏感）

    入参：{ username, password, captcha_id, captcha_text }
    验证码先行校验（一次性失效），失败不消耗账号密码尝试次数。
    """

    throttle_scope = "auth-login"

    def post(self, request):
        captcha_id = str(request.data.get("captcha_id", "")).strip()
        captcha_text = str(request.data.get("captcha_text", "")).strip()
        if not captcha_id or not captcha_text:
            return Response({"detail": "请输入验证码"}, status=status.HTTP_400_BAD_REQUEST)
        if not verify_captcha(captcha_id, captcha_text):
            return Response(
                {"detail": "验证码错误或已过期，请重新输入"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        username = str(request.data.get("username", "")).strip()
        password = str(request.data.get("password", ""))
        if not username or not password:
            return Response({"detail": "请输入用户名与密码"}, status=status.HTTP_400_BAD_REQUEST)

        # authenticate 对 username 精确匹配，先按 iexact 取回真实用户名以支持大小写不敏感登录
        matched = User.objects.filter(Q(username__iexact=username)).first()
        user = authenticate(request, username=matched.username, password=password) if matched else None
        if user is None:
            return Response({"detail": "用户名或密码错误"}, status=status.HTTP_400_BAD_REQUEST)
        return Response(auth_payload(user))


class SecurityQuestionView(APIView):
    """GET /api/auth/security-question/?username= 查询密保问题（忘记密码第一步）

    响应：{ username, question }；未设置密保的老账号返回 400，提示联系博主。
    """

    throttle_scope = "auth-recover"

    def get(self, request):
        username = str(request.query_params.get("username", "")).strip()
        if not username:
            return Response({"detail": "请输入用户名"}, status=status.HTTP_400_BAD_REQUEST)
        user = User.objects.filter(username__iexact=username).first()
        if user is None:
            return Response({"detail": "用户名不存在"}, status=status.HTTP_404_NOT_FOUND)
        profile = SecurityProfile.objects.filter(user=user).first()
        if profile is None:
            return Response(
                {"detail": "该账号未设置密保问题，无法自助找回，请联系博主重置密码"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({"username": user.username, "question": profile.question})


class ResetPasswordView(APIView):
    """POST /api/auth/reset-password/ 忘记密码（用户名 + 密保答案验证后重置）

    入参：{ username, security_answer, new_password }
    """

    throttle_scope = "auth-recover"

    def post(self, request):
        serializer = ResetPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        user = User.objects.filter(username__iexact=data["username"]).first()
        if user is None:
            return Response({"detail": "用户名不存在"}, status=status.HTTP_400_BAD_REQUEST)
        profile = SecurityProfile.objects.filter(user=user).first()
        if profile is None:
            return Response(
                {"detail": "该账号未设置密保问题，无法自助找回，请联系博主重置密码"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not profile.check_answer(data["security_answer"]):
            return Response({"detail": "密保答案不正确"}, status=status.HTTP_400_BAD_REQUEST)

        user.set_password(data["new_password"])
        user.save(update_fields=["password"])
        return Response({"detail": "密码已重置，请使用新密码登录"})


class ChangePasswordView(APIView):
    """POST /api/auth/password/ 修改密码（登录后可用）

    入参：{ old_password, new_password }；修改成功后前端应重新登录。
    """

    permission_classes = [IsAuthenticated]
    throttle_scope = "auth-password"

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        if not request.user.check_password(data["old_password"]):
            return Response({"detail": "当前密码不正确"}, status=status.HTTP_400_BAD_REQUEST)
        if data["old_password"] == data["new_password"]:
            return Response(
                {"detail": "新密码不能与当前密码相同"}, status=status.HTTP_400_BAD_REQUEST
            )

        request.user.set_password(data["new_password"])
        request.user.save(update_fields=["password"])
        return Response({"detail": "密码已修改，请使用新密码重新登录"})


class DeleteAccountView(APIView):
    """POST /api/auth/delete-account/ 注销账号（密码二次确认，不可恢复）

    入参：{ password }
    数据影响：AI 配置 / 对话记录 / 点赞 / 密保随账号级联删除；已发布文章保留（作者置空）。
    博主（is_superuser）不支持自助注销，需到后台操作。
    """

    permission_classes = [IsAuthenticated]
    throttle_scope = "auth-delete"

    def post(self, request):
        serializer = DeleteAccountSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        if request.user.is_superuser:
            return Response(
                {"detail": "博主账号不支持自助注销，请到后台操作"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not request.user.check_password(serializer.validated_data["password"]):
            return Response({"detail": "密码不正确"}, status=status.HTTP_400_BAD_REQUEST)

        # 对话记忆（checkpointer）按 thread_id 独立存储，不随用户级联删除，需先行清理
        thread_ids = [
            str(tid)
            for tid in ChatThread.objects.filter(user=request.user).values_list(
                "thread_id", flat=True
            )
        ]
        if thread_ids:
            ThreadCheckpoint.objects.filter(thread_id__in=thread_ids).delete()
            ThreadWrite.objects.filter(thread_id__in=thread_ids).delete()

        username = request.user.username
        request.user.delete()
        return Response({"detail": f"账号 {username} 已注销"})


class MeView(APIView):
    """GET /api/auth/me/ 当前登录用户（受保护：token 缺失/失效返回 401）"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(UserSerializer(request.user).data)


class LogoutView(APIView):
    """POST /api/auth/logout/ 登出预留

    JWT 无状态，前端清除本地 token 即完成登出；
    本接口不校验登录态（token 已过期时登出也应成功），供后续吊销/审计扩展。
    """

    def post(self, request):
        return Response({"detail": "ok"})


class AIWsTicketView(APIView):
    """POST /api/ai/ws-ticket/ 签发 WebSocket 一次性连接票据（60 秒有效，用后即焚）

    浏览器 WebSocket 无法自定义请求头；前端先用 Bearer token 取票，再以
    /ws/ai/chat/?ticket=<ticket> 握手，避免长期 JWT 出现在 URL（访问日志 /
    浏览器历史 / 明文抓包）。票据存 Django cache（多进程部署切 Redis 后共享）。
    响应：{ ticket, expires_in }
    """

    permission_classes = [IsAuthenticated]
    throttle_scope = "ai-ws-ticket"

    def post(self, request):
        ticket = issue_ws_ticket(request.user.pk)
        return Response({"ticket": ticket, "expires_in": WS_TICKET_TTL})


class AIChatView(APIView):
    """POST /api/ai/chat/ AI 对话（RAG 问答，登录后可用；同步单轮兜底路径）

    由 LangGraph 编排：博客知识库混合检索（BM25+向量）命中 → 基于博客内容回答；
    未命中 → 先表述「博客中没有相应内容」，再 Bing 联网搜索后回答。
    说明：前端对话已改用 WebSocket（/ws/ai/chat/，流式输出 + 对话记忆），
    本接口为同步单轮兜底（不写对话记忆）。
    请求：{ message }
    响应：{ reply, sources: [{ type: 'blog' | 'web', title, slug?, url? }], used_web }
    """

    permission_classes = [IsAuthenticated]
    # 每用户 30 次/分钟（限速配置见 settings REST_FRAMEWORK 的 ai-chat）
    throttle_scope = "ai-chat"
    MAX_MESSAGE_LEN = 2000

    def post(self, request):
        message = str(request.data.get("message", "")).strip()
        if not message:
            return Response({"detail": "消息不能为空"}, status=status.HTTP_400_BAD_REQUEST)
        if len(message) > self.MAX_MESSAGE_LEN:
            return Response(
                {"detail": f"消息过长（最多 {self.MAX_MESSAGE_LEN} 字）"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            result = run_qa(message, request.user)
        except ai_rag.RAGConfigError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:  # noqa: BLE001
            logger.exception("AI 对话失败")
            return Response(
                {"detail": f"AI 服务暂时不可用：{str(e)[:200]}"},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        return Response(result)


class ArticleListCreateView(APIView):
    """GET /api/blogs/ 文章列表（关键词检索，游客可访问）
    POST /api/blogs/ 发布 / 保存草稿（仅博主）

    GET 参数：
    - q：标题 / 摘要 / slug 关键词（后端检索，MySQL 默认不区分大小写）
    - limit：返回条数上限（默认 200，最大 200）
    - status：缺省仅返回已发布文章；draft 仅草稿（仅博主）；all 全部（仅博主）
    响应：[{ slug, title, date, cover, summary, categories, tags, status }]（按日期倒序）

    说明：搜索下沉到数据库后，前端不再在内存里做标题/摘要匹配；
    分类分块仍由前端按 categories[0] 分组（数据量小，无需后端聚合）。
    草稿对游客完全不可见（列表 / 搜索 / 详情均不可读）。
    """

    MAX_LIST = 200

    def get_permissions(self):
        # 发布需登录（并在视图内二次校验博主身份）；浏览 / 搜索对游客开放
        if self.request.method == "POST":
            return [IsAuthenticated()]
        return [AllowAny()]

    def get(self, request):
        try:
            limit = int(request.query_params.get("limit") or self.MAX_LIST)
        except (TypeError, ValueError):
            limit = self.MAX_LIST
        limit = max(1, min(limit, self.MAX_LIST))

        is_superuser = bool(request.user.is_authenticated and request.user.is_superuser)
        status_param = str(request.query_params.get("status") or "").strip().lower()

        qs = Article.objects.all()
        if status_param == "draft":
            # 草稿列表仅博主可读
            if not is_superuser:
                return Response(
                    {"detail": "仅博主可查看草稿"}, status=status.HTTP_403_FORBIDDEN
                )
            qs = qs.filter(status=Article.STATUS_DRAFT).order_by("-updated_at")
        elif status_param == "all":
            if not is_superuser:
                return Response(
                    {"detail": "仅博主可查看全部文章"}, status=status.HTTP_403_FORBIDDEN
                )
        else:
            qs = qs.filter(status=Article.STATUS_PUBLISHED)

        keyword = str(request.query_params.get("q") or "").strip()
        if keyword:
            qs = qs.filter(
                Q(title__icontains=keyword)
                | Q(summary__icontains=keyword)
                | Q(slug__icontains=keyword)
            )
        return Response(ArticleListSerializer(qs[:limit], many=True).data)

    def post(self, request):
        denied = require_superuser(request)
        if denied:
            return denied
        serializer = ArticleWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        fmt = data.get("format", Article.FORMAT_HTML)
        article_status = data.get("status", Article.STATUS_PUBLISHED)

        slug = str(data.get("slug") or "").strip()
        if slug:
            if Article.objects.filter(slug=slug).exists():
                return Response(
                    {"detail": f"slug「{slug}」已存在"}, status=status.HTTP_400_BAD_REQUEST
                )
        else:
            taken = set(Article.objects.values_list("slug", flat=True))
            slug = make_slug(data["title"], taken)

        # 图片资产归位：正文 / 封面引用的临时区图片移入 media/blogs/<slug>/，库里只存最终 URL。
        # 先封面后正文并共用 moves 缓存：同一张图被封面与正文共同引用时只搬一次、两处 URL 同步重写
        moves: dict[str, str | None] = {}
        cover = settle_blog_url(str(data.get("cover") or "").strip(), slug, moves)
        content = settle_blog_html(data.get("content") or "", slug, moves)

        # 草稿正文可为空，摘要保持为空；发布时才从正文自动截取
        summary = str(data.get("summary") or "").strip()
        if not summary and article_status != Article.STATUS_DRAFT:
            summary = make_summary(content, fmt)

        with transaction.atomic():
            article = Article.objects.create(
                slug=slug,
                title=data["title"],
                summary=summary,
                content=content,
                format=fmt,
                status=article_status,
                categories=[data["category"]] if data.get("category") else [],
                tags=data.get("tags") or [],
                cover=cover,
                date=data.get("date") or timezone.localdate(),
                author=request.user,
            )
            # 草稿不入知识库；发布态文章在同一事务内入队索引（由 run_index_worker 异步消费）
            if article_status == Article.STATUS_PUBLISHED:
                indexing.enqueue_index_job(article.slug, IndexJob.ACTION_INDEX)
        return Response(
            ArticleDetailSerializer(article).data, status=status.HTTP_201_CREATED
        )


class ArticleDetailView(APIView):
    """GET/PUT/DELETE /api/blogs/<slug>/ 文章详情 / 编辑 / 删除

    GET：已发布文章游客可读；草稿仅博主可读（游客 404）；
    PUT：博主编辑（全量提交 title / category / content，date 缺省保留原值；
         未显式传 status 时沿用文章当前状态——草稿编辑不强制正文/分类）；
    DELETE：博主删除（物理删除，并级联清理该 slug 的统计与点赞记录）。
    """

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]

    @staticmethod
    def _find(slug: str):
        return Article.objects.filter(slug=slug).first()

    def get(self, request, slug):
        article = self._find(slug)
        # 草稿对外完全隐藏：非博主一律 404（与不存在不可区分）
        if article is None or (
            article.status == Article.STATUS_DRAFT
            and not (request.user.is_authenticated and request.user.is_superuser)
        ):
            return Response(
                {"detail": "文章不存在或已被删除"}, status=status.HTTP_404_NOT_FOUND
            )
        return Response(ArticleDetailSerializer(article).data)

    def put(self, request, slug):
        denied = require_superuser(request)
        if denied:
            return denied
        article = self._find(slug)
        if article is None:
            return Response(
                {"detail": "文章不存在或已被删除"}, status=status.HTTP_404_NOT_FOUND
            )

        # 未显式传 status 时沿用当前状态：草稿编辑不强制正文/分类必填
        payload = request.data
        if "status" not in payload:
            payload = {**payload, "status": article.status}
        serializer = ArticleWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        fmt = data.get("format", article.format)
        prev_status = article.status
        next_status = data.get("status", article.status)

        article.title = data["title"]
        # 图片资产归位（幂等）：新插入的图移入 media/blogs/<slug>/ 并重写 URL。
        # 先封面后正文并共用 moves 缓存，避免两者引用同一张图时后处理方保留失效 URL
        moves: dict[str, str | None] = {}
        if "cover" in data:
            article.cover = settle_blog_url(
                str(data.get("cover") or "").strip(), article.slug, moves
            )
        article.content = settle_blog_html(data.get("content") or "", article.slug, moves)
        article.format = fmt
        article.status = next_status
        article.categories = [data["category"]] if data.get("category") else []
        summary = str(data.get("summary") or "").strip()
        if not summary and next_status != Article.STATUS_DRAFT:
            summary = make_summary(article.content, fmt)
        article.summary = summary
        if "tags" in data:
            article.tags = data.get("tags") or []
        if data.get("date"):
            article.date = data["date"]
        with transaction.atomic():
            article.save()
            # 索引同步规则：结果状态 published → index；published → draft（下架）→ delete；草稿不索引
            if next_status == Article.STATUS_PUBLISHED:
                indexing.enqueue_index_job(article.slug, IndexJob.ACTION_INDEX)
            elif prev_status == Article.STATUS_PUBLISHED and next_status == Article.STATUS_DRAFT:
                indexing.enqueue_index_job(article.slug, IndexJob.ACTION_DELETE)
        return Response(ArticleDetailSerializer(article).data)

    def delete(self, request, slug):
        denied = require_superuser(request)
        if denied:
            return denied
        article = self._find(slug)
        if article is None:
            return Response(
                {"detail": "文章不存在或已被删除"}, status=status.HTTP_404_NOT_FOUND
            )
        with transaction.atomic():
            article.delete()
            # 统计与点赞按 slug 字符串关联（无外键），文章删除后一并清掉，
            # 避免孤儿数据被将来 slug 相同的文章继承
            ArticleStats.objects.filter(slug=slug).delete()
            ArticleLike.objects.filter(slug=slug).delete()
            # 向量清理交由后台队列执行（失败可重试，不阻塞删除请求）
            indexing.enqueue_index_job(slug, IndexJob.ACTION_DELETE)
        # 图片目录 media/blogs/<slug>/ 随文章一并删除（_drafts / _about 不受影响）
        remove_blog_folder(slug)
        return Response({"ok": True, "slug": slug})


class ArticlePublishView(APIView):
    """POST /api/blogs/<slug>/publish/ 发布草稿（仅博主）

    - 草稿 status → published；已发布的文章重复调用幂等（直接返回当前详情）；
    - 摘要为空时补生成（取正文开头）；日期保留草稿创建时填写值，需改期请走编辑接口；
    - 发布成功时在同一事务内写入 IndexJob，由 run_index_worker 后台同步 AI 知识库。
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, slug):
        denied = require_superuser(request)
        if denied:
            return denied
        article = Article.objects.filter(slug=slug).first()
        if article is None:
            return Response(
                {"detail": "文章不存在或已被删除"}, status=status.HTTP_404_NOT_FOUND
            )
        if article.status != Article.STATUS_PUBLISHED:
            with transaction.atomic():
                article.status = Article.STATUS_PUBLISHED
                if not article.summary:
                    article.summary = make_summary(article.content, article.format)
                article.save()
                indexing.enqueue_index_job(article.slug, IndexJob.ACTION_INDEX)
        return Response(ArticleDetailSerializer(article).data)


class AIConfigView(APIView):
    """GET/PUT /api/ai/config/ AI 助手大模型配置（按用户隔离）

    GET：登录用户读取自己的配置（api_key 基于明文打码返回，解密失败返回固定 ******）；
    PUT：登录用户保存自己的配置（api_key 加密后落库）；提交空值 / 原样回传的打码值表示「Key 保持不变」。
    说明：嵌入模型全站固定（settings.AI_EMBED_*），不在此接口配置。
    """

    permission_classes = [IsAuthenticated]

    @staticmethod
    def _group(cfg: AIConfig) -> dict:
        return {
            "provider": cfg.llm_provider,
            "model": cfg.llm_model,
            "base_url": cfg.llm_base_url,
            "api_key": cfg.masked_llm_api_key(),
            "configured": bool(cfg.llm_model and cfg.llm_base_url and cfg.llm_api_key),
        }

    def _payload(self, cfg: AIConfig) -> dict:
        return {"llm": self._group(cfg), "can_edit": True}

    def get(self, request):
        return Response(self._payload(AIConfig.load(request.user)))

    def put(self, request):
        cfg = AIConfig.load(request.user)
        data = request.data or {}
        group = data.get("llm")
        if group is not None:
            if not isinstance(group, dict):
                return Response(
                    {"detail": "大模型配置格式错误"}, status=status.HTTP_400_BAD_REQUEST
                )
            base_url = str(group.get("base_url") or "").strip()[:300]
            # 允许清空 base_url；非空时统一做 SSRF 安全校验（见 url_safety.py）
            if base_url:
                url_err = validate_llm_base_url(base_url)
                if url_err:
                    return Response({"detail": url_err}, status=status.HTTP_400_BAD_REQUEST)
            cfg.llm_provider = str(group.get("provider") or "").strip()[:50]
            cfg.llm_model = str(group.get("model") or "").strip()[:100]
            cfg.llm_base_url = base_url
            key_in = str(group.get("api_key") or "").strip()
            # 空值 / 原样回传的打码值 → 视为未修改，保留原 Key
            if key_in and key_in != cfg.masked_llm_api_key():
                try:
                    cfg.set_llm_api_key(key_in[:300])
                except SecretCryptoError as e:
                    return Response(
                        {"detail": f"API Key 保存失败：{e}"},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    )
        try:
            cfg.save()
        except SecretCryptoError as e:
            return Response(
                {"detail": f"API Key 保存失败：{e}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        return Response(self._payload(cfg))


class AIConfigTestView(APIView):
    """POST /api/ai/config/test/ 测试模型连通性（登录即可）

    请求：{ kind: 'llm' | 'embed', model, base_url, api_key }
    kind=llm：测试当前用户已保存（或本次提交）的大模型配置；
    kind=embed：测试全站固定嵌入模型（仅博主可用，普通用户 403；请求参数忽略）；
    （api_key 为空或为打码值时使用已保存的 Key，便于先保存再测试）
    响应：{ ok, detail }
    """

    permission_classes = [IsAuthenticated]
    # 每用户 10 次/分钟：每次测试都会真实请求外部模型，防高频刷嵌入 Key 额度
    throttle_scope = "ai-config-test"

    def post(self, request):
        kind = str(request.data.get("kind") or "llm")
        if kind == "embed":
            # 嵌入模型使用全站唯一 Key，仅博主可测试，避免普通账号刷额度
            denied = require_superuser(request, "仅博主可测试全站嵌入模型")
            if denied:
                return denied
            try:
                embedder = ai_rag.make_embedder()
                vector = embedder.embed_query("连接测试")
                return Response(
                    {"ok": True, "detail": f"固定嵌入模型连接成功，向量维度 {len(vector)}"}
                )
            except Exception as e:  # noqa: BLE001
                return Response({"ok": False, "detail": f"{type(e).__name__}: {str(e)[:300]}"})

        cfg = AIConfig.load(request.user)
        model = str(request.data.get("model") or "").strip()[:100]
        base_url = str(request.data.get("base_url") or "").strip()[:300]
        key_in = str(request.data.get("api_key") or "").strip()
        if key_in and key_in != cfg.masked_llm_api_key():
            api_key = key_in
        else:
            try:
                api_key = cfg.llm_api_key_plain
            except SecretCryptoError as e:
                return Response({"ok": False, "detail": str(e)})
        if not model or not base_url or not api_key:
            return Response({"ok": False, "detail": "模型 / 接口地址 / API Key 未填写完整"})

        # SSRF 防护：此入口无需先保存即可触发服务器外呼，必须先校验地址再请求（见 url_safety.py）
        url_err = validate_llm_base_url(base_url)
        if url_err:
            return Response({"ok": False, "detail": url_err}, status=status.HTTP_400_BAD_REQUEST)

        try:
            llm = make_llm(base_url, model, api_key, timeout=20)
            reply = llm.invoke("请只回复四个字：连接成功")
            return Response(
                {"ok": True, "detail": f"连接成功，模型回复：{str(reply.content)[:60]}"}
            )
        except Exception as e:  # noqa: BLE001
            return Response({"ok": False, "detail": f"{type(e).__name__}: {str(e)[:300]}"})


class AISummarizeView(APIView):
    """POST /api/ai/summarize/ 用当前用户配置的大模型为文章正文生成摘要（仅博主）

    请求：{ content }（纯文本；超长自动截取前部用于概括）
    响应：{ summary }（生成后仍可在发布 / 编辑表单中手改；留空则后端按正文自动截取）
    """

    permission_classes = [IsAuthenticated]
    # 每用户 10 次/分钟：每次都会真实请求外部大模型
    throttle_scope = "ai-summarize"
    MAX_INPUT = 4000
    MAX_SUMMARY = 300  # 与 Article.summary max_length 一致

    def post(self, request):
        denied = require_superuser(request)
        if denied:
            return denied
        content = str(request.data.get("content") or "").strip()
        if not content:
            return Response(
                {"detail": "正文为空，无法生成摘要"}, status=status.HTTP_400_BAD_REQUEST
            )
        cfg = AIConfig.load(request.user)
        if not (cfg.llm_model and cfg.llm_base_url and cfg.llm_api_key):
            return Response(
                {"detail": "请先在 AI 设置中配置大模型（模型 / 接口地址 / API Key）"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            api_key = cfg.llm_api_key_plain
        except SecretCryptoError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        prompt = (
            "请为以下文章写一段中文摘要：不超过 80 字，概括核心内容，"
            "直接输出摘要正文，不要任何前缀、引号或解释。\n\n"
            f"文章内容：\n{content[: self.MAX_INPUT]}"
        )
        try:
            llm = make_llm(cfg.llm_base_url, cfg.llm_model, api_key, timeout=45)
            reply = llm.invoke(prompt)
            summary = str(reply.content or "").strip()
        except Exception as e:  # noqa: BLE001
            return Response(
                {"detail": f"摘要生成失败：{type(e).__name__}: {str(e)[:200]}"},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        # 模型偶发会用引号包裹，去掉首尾成对引号 / 换行
        summary = summary.strip("「」『』“”\"' \n")
        if not summary:
            return Response(
                {"detail": "模型未返回摘要内容，请重试"}, status=status.HTTP_502_BAD_GATEWAY
            )
        return Response({"summary": summary[: self.MAX_SUMMARY]})


class AISegmentView(APIView):
    """POST /api/ai/segment/ 用当前用户配置的大模型对正文做语义分段与标题识别（仅博主）

    请求：{ text }（纯文本，段落之间以换行分隔；偏移按该文本计算，不截断）
    响应：{ paragraphs: [{ start, end, type }] }，type 为 paragraph / h2 / h3 / h4；
          前端按偏移拆分原 DOM 保留行内样式。模型输出不合法时自动重试一次。
    """

    permission_classes = [IsAuthenticated]
    # 每用户 10 次/分钟：每次都会真实请求外部大模型（输出不合法重试会再消耗一次）
    throttle_scope = "ai-format"

    def post(self, request):
        denied = require_superuser(request)
        if denied:
            return denied
        text = str(request.data.get("text") or "")
        if not text.strip():
            return Response(
                {"detail": "正文为空，无法进行 AI 排版"}, status=status.HTTP_400_BAD_REQUEST
            )
        if len(text) > ai_segment.MAX_INPUT:
            return Response(
                {
                    "detail": (
                        f"正文过长（{len(text)} 字），"
                        f"AI 排版仅支持 {ai_segment.MAX_INPUT} 字以内"
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        cfg = AIConfig.load(request.user)
        if not (cfg.llm_model and cfg.llm_base_url and cfg.llm_api_key):
            return Response(
                {"detail": "请先在 AI 设置中配置大模型（模型 / 接口地址 / API Key）"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            api_key = cfg.llm_api_key_plain
        except SecretCryptoError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            llm = make_llm(cfg.llm_base_url, cfg.llm_model, api_key, timeout=45)
        except Exception as e:  # noqa: BLE001
            return Response(
                {"detail": f"AI 排版失败：{type(e).__name__}: {str(e)[:200]}"},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        # 模型输出不合法（非 JSON / 偏移越界 / 未覆盖全文等）时附带失败原因重试一次
        feedback: str | None = None
        last_err = "未知错误"
        for _attempt in range(2):
            prompt = ai_segment.build_prompt(text, feedback=feedback)
            try:
                reply = llm.invoke(prompt)
                raw = str(reply.content or "")
            except Exception as e:  # noqa: BLE001
                return Response(
                    {"detail": f"AI 排版失败：{type(e).__name__}: {str(e)[:200]}"},
                    status=status.HTTP_502_BAD_GATEWAY,
                )
            spans, err = ai_segment.parse_llm_reply(raw, text)
            if spans is not None:
                return Response({"paragraphs": spans})
            last_err = err or "未知错误"
            feedback = last_err
        return Response(
            {
                "detail": (
                    f"AI 返回的分段结果不合法（{last_err}），请重试或改用「整理段落」"
                )
            },
            status=status.HTTP_502_BAD_GATEWAY,
        )


class AIRagRebuildView(APIView):
    """POST /api/ai/rag/rebuild/ 全量重建知识库（仅博主；无参，后端读取全部已发布文章）

    流程：读取数据库已发布文章原文 → 后端结构化提取 → 新建影子集合写入 → 校验后原子切换指针；
    任一步失败清理新集合，旧集合与指针保持不变。
    响应：{ ok, indexed, chunks, failed: [{ slug, error }] }
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        denied = require_superuser(request)
        if denied:
            return denied
        # 先记录已发布文章的 pending index 任务 id，再读重建快照：
        # 重建期间文章若再次编辑/发布，新任务不会被本轮清理误标为 done
        published_slugs = list(
            Article.objects.filter(status=Article.STATUS_PUBLISHED).values_list("slug", flat=True)
        )
        pending_job_ids = indexing.pending_index_job_ids(published_slugs)
        payloads = indexing.published_article_payloads()
        if not payloads:
            return Response({"detail": "没有可索引的已发布文章"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            stats = ai_rag.rebuild(payloads)
        except ai_rag.RAGConfigError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ai_rag.RAGError as e:
            return Response({"detail": str(e)}, status=status.HTTP_502_BAD_GATEWAY)
        # 重建已覆盖快照内全部已发布文章：把对应 pending index 任务置 done，避免 worker 重复嵌入。
        # 清理属于收尾优化：失败不能推翻已切换成功的重建结果，仅记日志，任务留给 worker 幂等补做
        if not stats.get("failed") and stats.get("indexed", 0) > 0:
            try:
                indexing.complete_index_jobs(pending_job_ids, [item["slug"] for item in payloads])
            except Exception as e:  # noqa: BLE001
                logger.warning("重建知识库后清理 pending index 任务失败（不影响重建结果）：%s", e)
        return Response({"ok": True, **stats})


class AIRagStatusView(APIView):
    """GET /api/ai/rag/status/ 知识库状态（仅博主；设置弹窗知识库区块展示）

    普通用户不展示知识库，避免暴露 Milvus 连接失败等内部技术细节。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        denied = require_superuser(request)
        if denied:
            return denied
        return Response(ai_rag.get_status())


class ChatThreadListView(APIView):
    """GET /api/ai/threads/ 当前用户的 AI 会话列表（历史记录，按最近活跃排序）"""

    permission_classes = [IsAuthenticated]
    MAX_THREADS = 50

    def get(self, request):
        qs = ChatThread.objects.filter(user=request.user).order_by("-updated_at")[
            : self.MAX_THREADS
        ]
        return Response(
            {
                "threads": [
                    {
                        "id": str(t.thread_id),
                        "title": t.title,
                        "updated_at": t.updated_at.isoformat(),
                    }
                    for t in qs
                ]
            }
        )


class ChatThreadDetailView(APIView):
    """GET/DELETE /api/ai/threads/<thread_id>/ 会话详情

    GET：该会话的消息列表（从 checkpointer 最新状态读取，含来源）；
    DELETE：删除会话（校验归属 → 清 checkpointer 数据 + 会话记录）。
    """

    permission_classes = [IsAuthenticated]

    @staticmethod
    def _get_thread(user, thread_id):
        try:
            uuid.UUID(str(thread_id))
        except (ValueError, TypeError):
            return None
        return ChatThread.objects.filter(user=user, thread_id=thread_id).first()

    def get(self, request, thread_id):
        thread = self._get_thread(request.user, thread_id)
        if thread is None:
            return Response({"detail": "会话不存在"}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {
                "thread": {
                    "id": str(thread.thread_id),
                    "title": thread.title,
                    "updated_at": thread.updated_at.isoformat(),
                },
                "messages": ai_graph.load_thread_messages(str(thread.thread_id)),
            }
        )

    def delete(self, request, thread_id):
        if not ai_graph.delete_thread_data(request.user, thread_id):
            return Response({"detail": "会话不存在"}, status=status.HTTP_404_NOT_FOUND)
        return Response({"ok": True})


def article_stats_payload(slug: str, user) -> dict:
    """组装单篇文章统计：浏览量 + 点赞数 + 当前用户是否已点赞（游客恒为 False）"""
    stats = ArticleStats.objects.filter(slug=slug).first()
    liked = bool(
        user is not None
        and user.is_authenticated
        and ArticleLike.objects.filter(user=user, slug=slug).exists()
    )
    return {
        "slug": slug,
        "views": stats.views if stats else 0,
        "likes": ArticleLike.objects.filter(slug=slug).count(),
        "liked": liked,
    }


class ArticleStatsView(APIView):
    """GET /api/articles/<slug>/stats/ 单篇文章统计（游客可访问）

    登录访问时附加 liked 字段（当前用户是否已点赞），供点赞按钮还原状态；
    未统计过的文章返回全 0（不建记录，浏览量只在 POST view 时产生）。
    """

    def get(self, request, slug):
        return Response(article_stats_payload(slug, request.user))


class ArticleViewCountView(APIView):
    """POST /api/articles/<slug>/view/ 浏览量 +1（游客可访问，进入详情页时调用）"""

    def post(self, request, slug):
        ArticleStats.objects.get_or_create(slug=slug)
        # F 表达式原子自增，避免并发读改写丢失计数
        ArticleStats.objects.filter(slug=slug).update(views=F("views") + 1)
        return Response(article_stats_payload(slug, request.user))


class ArticleLikeView(APIView):
    """POST /api/articles/<slug>/like/ 点赞（登录后一人一赞）

    - 未登录：401（前端在点击前拦截并弹登录窗）；
    - 已点赞再次请求：幂等处理，不报错、不重复计数，直接返回当前统计；
    - 唯一约束（user + slug）兜底并发重复点赞。
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, slug):
        try:
            ArticleLike.objects.get_or_create(user=request.user, slug=slug)
        except IntegrityError:
            # 并发下 get_or_create 可能撞唯一约束，视同已点过赞，幂等返回
            pass
        return Response(article_stats_payload(slug, request.user))


class ArticleStatsBatchView(APIView):
    """GET /api/articles/stats/?slugs=a,b,c 批量统计（列表页用，游客可访问）

    按请求顺序返回 [{ slug, views, likes }]；未统计过的文章补零。
    单次最多 200 篇，避免超长 URL。
    """

    MAX_SLUGS = 200

    def get(self, request):
        raw = str(request.query_params.get("slugs", ""))
        slugs = [s.strip() for s in raw.split(",") if s.strip()][: self.MAX_SLUGS]

        view_map = {
            slug: views
            for slug, views in ArticleStats.objects.filter(slug__in=slugs).values_list(
                "slug", "views"
            )
        }
        like_map = {
            row["slug"]: row["count"]
            for row in ArticleLike.objects.filter(slug__in=slugs)
            .values("slug")
            .annotate(count=Count("id"))
        }
        return Response(
            [
                {
                    "slug": slug,
                    "views": view_map.get(slug, 0),
                    "likes": like_map.get(slug, 0),
                }
                for slug in slugs
            ]
        )
