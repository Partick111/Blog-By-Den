# -*- coding: utf-8 -*-
"""测试公共辅助：用户工厂、APIClient 默认 host、JWT 认证、样本文章、限流覆盖"""

from datetime import date
from unittest import mock

from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib.auth.models import User
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken

from blog.models import Article

# 测试专用 Fernet 密钥（导入时随机生成，不依赖 .env 中的真实密钥）
TEST_FERNET_KEY = Fernet.generate_key().decode()
OTHER_FERNET_KEY = Fernet.generate_key().decode()

API_HOST = "127.0.0.1"


def api_client(user=None) -> APIClient:
    """构造测试客户端：默认 Host 固定 127.0.0.1；传入 user 自动带 Bearer JWT"""
    client = APIClient()
    client.defaults["HTTP_HOST"] = API_HOST
    if user is not None:
        token = str(RefreshToken.for_user(user).access_token)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


def make_user(username="reader", password="StrongPass123!", **extra) -> User:
    return User.objects.create_user(username=username, password=password, **extra)


def make_superuser(username="owner", password="StrongPass123!") -> User:
    return User.objects.create_superuser(username=username, email="", password=password)


def make_article(slug="demo", **overrides) -> Article:
    data = {
        "slug": slug,
        "title": "示例文章",
        "summary": "示例摘要",
        "content": "<p>示例正文内容，用于测试文章接口与检索过滤。</p>",
        "format": Article.FORMAT_HTML,
        "status": Article.STATUS_PUBLISHED,
        "categories": ["tech"],
        "tags": ["测试"],
        "date": date(2026, 12, 1),
    }
    data.update(overrides)
    return Article.objects.create(**data)


def throttle_rates(**overrides):
    """临时覆盖 DRF 限流速率（SimpleRateThrottle.THROTTLE_RATES 导入时已绑定 settings）"""
    rates = {**settings.REST_FRAMEWORK.get("DEFAULT_THROTTLE_RATES", {}), **overrides}
    return mock.patch.object(SimpleRateThrottle, "THROTTLE_RATES", rates)
