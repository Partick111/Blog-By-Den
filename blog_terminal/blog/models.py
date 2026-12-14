"""博客内容模型：文章正文（服务端唯一数据源）+ 互动统计（浏览量 / 点赞）

说明：
- 文章正文存于 Article 表，发布 / 编辑 / 删除均需博主（is_superuser）权限；
- 点赞以「用户 + slug」唯一约束保证「一个用户只能赞一次」，重复请求幂等返回；
- 浏览量存于 ArticleStats.views，进入详情页（GET 之外的 POST view）时 +1。
- ArticleStats / ArticleLike 按 slug 字符串关联，文章删除时一并清理。
"""

import uuid

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import User
from django.db import models

from .crypto import SecretCryptoError, decrypt_secret, encrypt_secret, is_encrypted


class Article(models.Model):
    """博客文章（内容入库，替代早期前端 localStorage 方案）

    - slug 全局唯一，作为 URL 与统计 / 知识库向量的关联键；
    - format 区分富文本 HTML（TinyMCE）与 Markdown 源码，渲染统一在前端完成；
    - categories 保留数组结构（首元素为列表页分块归属）；
    - 删除为物理删除，该 slug 的统计与点赞记录一并清理。
    """

    FORMAT_HTML = "html"
    FORMAT_MARKDOWN = "markdown"
    FORMAT_CHOICES = [
        (FORMAT_HTML, "富文本 HTML"),
        (FORMAT_MARKDOWN, "Markdown"),
    ]

    STATUS_DRAFT = "draft"
    STATUS_PUBLISHED = "published"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "草稿"),
        (STATUS_PUBLISHED, "已发布"),
    ]

    slug = models.SlugField("文章标识", max_length=200, unique=True)
    title = models.CharField("标题", max_length=120)
    summary = models.CharField("摘要", max_length=300, blank=True, default="")
    content = models.TextField("正文")
    format = models.CharField(
        "正文格式", max_length=20, choices=FORMAT_CHOICES, default=FORMAT_HTML
    )
    status = models.CharField(
        "状态",
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PUBLISHED,
        db_index=True,
        help_text="草稿不对外展示（列表/搜索/详情均不可见），发布后才公开",
    )
    categories = models.JSONField("分类", default=list, blank=True)
    tags = models.JSONField("标签", default=list, blank=True)
    cover = models.CharField("封面", max_length=300, blank=True, default="")
    date = models.DateField("发布日期", db_index=True)
    author = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="articles",
        verbose_name="作者",
    )
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "文章"
        verbose_name_plural = "文章"
        ordering = ["-date", "-created_at"]
        indexes = [
            models.Index(fields=["-date"], name="idx_article_date"),
        ]

    def __str__(self) -> str:
        return f"{self.title}（{self.slug}）"


class IndexJob(models.Model):
    """知识库索引任务队列（文章写库与任务入队同事务，后台 worker 异步消费）

    - action：index（按 DB 当前已发布原文重建该文章向量）/ delete（移除该文章全部分块）；
    - status：pending → running → done / failed，失败未达上限回到 pending 等待重试；
    - attempts 记录失败次数（达到 MAX_ATTEMPTS 置 failed）；
    - 同 slug 的旧 pending 任务入队时合并去重（保留最新动作）。
    """

    ACTION_INDEX = "index"
    ACTION_DELETE = "delete"
    ACTION_CHOICES = [
        (ACTION_INDEX, "索引"),
        (ACTION_DELETE, "删除"),
    ]

    STATUS_PENDING = "pending"
    STATUS_RUNNING = "running"
    STATUS_DONE = "done"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "待处理"),
        (STATUS_RUNNING, "处理中"),
        (STATUS_DONE, "已完成"),
        (STATUS_FAILED, "失败"),
    ]
    MAX_ATTEMPTS = 3

    slug = models.CharField("文章标识", max_length=200, db_index=True)
    action = models.CharField(
        "动作", max_length=10, choices=ACTION_CHOICES, default=ACTION_INDEX
    )
    status = models.CharField(
        "状态",
        max_length=10,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )
    attempts = models.PositiveSmallIntegerField("尝试次数", default=0)
    last_error = models.TextField("最后错误", blank=True, default="")
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    finished_at = models.DateTimeField("完成时间", null=True, blank=True)

    class Meta:
        verbose_name = "索引任务"
        verbose_name_plural = "索引任务"
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"], name="idx_indexjob_status"),
        ]

    def __str__(self) -> str:
        return f"{self.action}:{self.slug}（{self.status}）"


class ArticleStats(models.Model):
    """文章浏览量统计（按 slug 唯一；点赞数由 ArticleLike 聚合）"""

    slug = models.CharField("文章标识", max_length=200, unique=True)
    views = models.PositiveIntegerField("浏览量", default=0)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "文章统计"
        verbose_name_plural = "文章统计"
        ordering = ["-views"]

    def __str__(self) -> str:
        return f"{self.slug} (views={self.views})"


class AIConfig(models.Model):
    """AI 助手配置（按用户隔离，一人一条）

    大模型（LLM）：每个登录用户配置自己的 API Key，对话消耗各自额度；
    嵌入模型：全站固定（settings.AI_EMBED_*，openai:text-embedding-3-small），不在此表配置；
    接口地址（base_url）由前端按所选模型自动生成，也支持手动覆盖；
    api_key 加密存储（enc:v1: 前缀的 Fernet 密文），读接口（GET）一律基于明文打码返回。
    """

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_config",
        verbose_name="用户",
    )
    llm_provider = models.CharField("大模型厂商", max_length=50, blank=True, default="")
    llm_model = models.CharField("大模型名称", max_length=100, blank=True, default="")
    llm_base_url = models.CharField("大模型接口地址", max_length=300, blank=True, default="")
    # 存 enc:v1: 密文：长度上限放大到 1000 以容纳 300 字明文加密后的 Fernet token
    llm_api_key = models.CharField("大模型 API Key", max_length=1000, blank=True, default="")
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "AI 助手配置"
        verbose_name_plural = "AI 助手配置"

    def __str__(self) -> str:
        return f"用户#{self.user_id} 的 AI 配置（LLM={self.llm_model or '未配置'}）"

    @classmethod
    def load(cls, user) -> "AIConfig":
        """读取指定用户的配置（不存在时创建空记录）"""
        obj, _ = cls.objects.get_or_create(user=user)
        return obj

    def save(self, *args, **kwargs):
        # 兜底：任何入口写入的非空明文 Key 一律加密后落库（已是密文则跳过）
        if self.llm_api_key and not is_encrypted(self.llm_api_key):
            self.llm_api_key = encrypt_secret(self.llm_api_key)
        super().save(*args, **kwargs)

    @property
    def llm_api_key_plain(self) -> str:
        """解密读取 API Key（空值返回 ""；密钥更换 / 密文损坏抛 SecretCryptoError）"""
        return decrypt_secret(self.llm_api_key)

    def set_llm_api_key(self, plain: str) -> None:
        """加密写入 API Key（空字符串 / 空白存空串）"""
        self.llm_api_key = encrypt_secret((plain or "").strip())

    def masked_llm_api_key(self) -> str:
        """读取接口展示用的打码 Key（基于解密后的明文；解密失败返回固定 "******"，不暴露密文片段）"""
        if not self.llm_api_key:
            return ""
        try:
            return self.mask_key(self.llm_api_key_plain)
        except SecretCryptoError:
            return "******"

    @staticmethod
    def mask_key(key: str) -> str:
        """明文 API Key 打码：保留首尾各 4 位供前端展示；前端原样回传时视为「未修改」"""
        if not key:
            return ""
        if len(key) <= 10:
            return "******"
        return f"{key[:4]}******{key[-4:]}"


class ArticleLike(models.Model):
    """文章点赞记录：同一用户对同一文章仅能点赞一次（数据库唯一约束保证）"""

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="article_likes",
        verbose_name="用户",
    )
    slug = models.CharField("文章标识", max_length=200, db_index=True)
    created_at = models.DateTimeField("点赞时间", auto_now_add=True)

    class Meta:
        verbose_name = "点赞记录"
        verbose_name_plural = "点赞记录"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "slug"], name="uniq_article_like_user_slug"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user.username} → {self.slug}"


class ChatThread(models.Model):
    """AI 对话会话（历史记录列表的基本单位）

    - thread_id：UUID，同时作为 LangGraph checkpointer 的 thread_id（对话记忆按此隔离）；
    - title：取首条用户消息截断生成；
    - 消息内容本身由 checkpointer（ThreadCheckpoint / ThreadWrite）持久化，不在本表。
    """

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="ai_threads",
        verbose_name="用户",
    )
    thread_id = models.UUIDField("会话标识", default=uuid.uuid4, unique=True, editable=False)
    title = models.CharField("标题", max_length=120, default="新对话")
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "AI 会话"
        verbose_name_plural = "AI 会话"
        ordering = ["-updated_at"]

    def __str__(self) -> str:
        return f"用户#{self.user_id}：{self.title}"


class ThreadCheckpoint(models.Model):
    """LangGraph checkpoint 存储（Django ORM 版 Checkpointer 的核心表）

    与官方 SqliteSaver 表结构对齐：checkpoint / metadata 存 serde.dumps_typed()
    产生的二进制序列化数据（JsonPlusSerializer，支持 LangChain 消息对象）。
    """

    thread_id = models.CharField("线程标识", max_length=64)
    checkpoint_ns = models.CharField("命名空间", max_length=255, default="", blank=True)
    checkpoint_id = models.CharField("检查点标识", max_length=64)
    parent_checkpoint_id = models.CharField("父检查点", max_length=64, null=True, blank=True)
    type = models.CharField("序列化类型", max_length=32)
    checkpoint = models.BinaryField("检查点数据")
    metadata = models.BinaryField("元数据", null=True, blank=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "AI 检查点"
        verbose_name_plural = "AI 检查点"
        constraints = [
            models.UniqueConstraint(
                fields=["thread_id", "checkpoint_ns", "checkpoint_id"],
                name="uniq_thread_checkpoint",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.thread_id}/{self.checkpoint_id}"


class ThreadWrite(models.Model):
    """LangGraph 中间写入（task 级别的 channel 写入，与 checkpoint 配套）"""

    thread_id = models.CharField("线程标识", max_length=64)
    checkpoint_ns = models.CharField("命名空间", max_length=255, default="", blank=True)
    checkpoint_id = models.CharField("检查点标识", max_length=64)
    task_id = models.CharField("任务标识", max_length=64)
    task_path = models.CharField("任务路径", max_length=255, default="", blank=True)
    idx = models.IntegerField("序号")
    channel = models.CharField("通道", max_length=100)
    type = models.CharField("序列化类型", max_length=32)
    value = models.BinaryField("写入数据")

    class Meta:
        verbose_name = "AI 写入记录"
        verbose_name_plural = "AI 写入记录"
        constraints = [
            models.UniqueConstraint(
                fields=["thread_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx"],
                name="uniq_thread_write",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.thread_id}/{self.task_id}#{self.idx}"


# ==================== 站点内容（服务端存储，替代早期前端 localStorage） ====================


class Project(models.Model):
    """我的项目（列表展示）

    - 默认数据由迁移 0006 写入，之后通过接口 / Admin 维护；
    - sort_order 越小越靠前，新增项目取当前最小值 - 10（排最前）。
    """

    name = models.CharField("名称", max_length=80)
    description = models.TextField("描述", blank=True, default="")
    tags = models.JSONField("技术栈标签", default=list, blank=True)
    url = models.CharField("项目链接", max_length=300, blank=True, default="")
    sort_order = models.IntegerField("排序", default=0, db_index=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "我的项目"
        verbose_name_plural = "我的项目"
        ordering = ["sort_order", "id"]

    def __str__(self) -> str:
        return self.name


class LifeRecord(models.Model):
    """生活记录（时间线展示）

    - 按日期倒序；同一日期内后建（id 更大）的在前，与前端原合并规则一致。
    """

    date = models.DateField("日期", db_index=True)
    title = models.CharField("标题", max_length=120)
    content = models.TextField("正文")
    mood = models.CharField("心情 emoji", max_length=8, blank=True, default="")
    images = models.JSONField("配图", default=list, blank=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "生活记录"
        verbose_name_plural = "生活记录"
        ordering = ["-date", "-id"]

    def __str__(self) -> str:
        return f"{self.date} {self.title}"


class ShareLink(models.Model):
    """推荐分享链接

    - 默认数据由迁移 0006 写入；新增链接取当前最大值 + 10（追加末尾）；
    - 删除为物理删除（入库后不再需要「隐藏列表」机制）。
    """

    name = models.CharField("名称", max_length=120)
    url = models.CharField("链接", max_length=300)
    description = models.TextField("描述", blank=True, default="")
    sort_order = models.IntegerField("排序", default=0, db_index=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "分享链接"
        verbose_name_plural = "分享链接"
        ordering = ["sort_order", "id"]

    def __str__(self) -> str:
        return f"{self.name}（{self.url}）"


class AboutContent(models.Model):
    """关于页内容（单例，固定 pk=1；富文本 HTML 由 TinyMCE 维护）"""

    title = models.CharField("标题", max_length=40, default="关于")
    html = models.TextField("正文（富文本 HTML）", blank=True, default="")
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "关于页内容"
        verbose_name_plural = "关于页内容"

    def __str__(self) -> str:
        return f"关于页：{self.title}"

    @classmethod
    def load(cls) -> "AboutContent":
        """读取单例（不存在时创建空记录）"""
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class ArtCover(models.Model):
    """首页美术图封面（单例，固定 pk=1）

    - image_url 存照片墙图片的访问地址：内置图 /images/art/... 或上传图 /media/art/...；
    - 首页 art 卡片优先展示该值，为空时前端回退到 site-content 的 currentArtImageId；
    - 被设为封面的上传图删除时自动清空，避免首页展示裂图。
    """

    image_url = models.CharField("图片地址", max_length=500, blank=True, default="")
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "首页美术图封面"
        verbose_name_plural = verbose_name

    def __str__(self) -> str:
        return self.image_url or "（未设置）"

    @classmethod
    def load(cls) -> "ArtCover":
        """读取单例（不存在时创建空记录）"""
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class SecurityProfile(models.Model):
    """账号密保（注册时设置，忘记密码时凭密保答案自助重置）

    - question：密保问题（前端提供预设问题，按自由文本存储，便于后台调整清单）；
    - answer_hash：密保答案加盐哈希（make_password），不存明文；
    - 比对前统一归一化（去首尾空白 + 转小写），避免大小写 / 空格差异导致找回失败；
    - 老账号无密保记录：忘记密码接口提示联系博主重置。
    """

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="security_profile",
        verbose_name="用户",
    )
    question = models.CharField("密保问题", max_length=100)
    answer_hash = models.CharField("密保答案（哈希）", max_length=128)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "账号密保"
        verbose_name_plural = verbose_name

    def __str__(self) -> str:
        return f"{self.user.username}（{self.question}）"

    @staticmethod
    def normalize_answer(answer: str) -> str:
        """答案归一化：去首尾空白 + 小写（注册与校验共用同一规则）"""
        return (answer or "").strip().lower()

    @classmethod
    def hash_answer(cls, answer: str) -> str:
        return make_password(cls.normalize_answer(answer))

    @classmethod
    def set_for_user(cls, user, question: str, answer: str) -> "SecurityProfile":
        """写入 / 更新密保（注册时创建；后台重置时可复用）"""
        obj, _ = cls.objects.update_or_create(
            user=user,
            defaults={"question": question, "answer_hash": cls.hash_answer(answer)},
        )
        return obj

    def check_answer(self, answer: str) -> bool:
        return check_password(self.normalize_answer(answer), self.answer_hash)
