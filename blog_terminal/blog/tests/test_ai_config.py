# -*- coding: utf-8 -*-
"""AI 配置与 SSRF 防护测试：Key 加密/打码/保留、解密失败兜底、URL 校验、连通性测试权限"""

from types import SimpleNamespace
from unittest import mock

from django.test import TestCase, override_settings

from blog import ai_rag
from blog.ai_graph import make_llm
from blog.crypto import ENCRYPTED_PREFIX, SecretCryptoError
from blog.models import AIConfig
from blog.tests.helpers import (
    OTHER_FERNET_KEY,
    TEST_FERNET_KEY,
    api_client,
    make_superuser,
    make_user,
)
from blog.url_safety import validate_llm_base_url

CONFIG_URL = "/api/ai/config/"
TEST_URL = "/api/ai/config/test/"
PLAIN_KEY = "sk-1234567890abcdef"


def llm_payload(**overrides) -> dict:
    group = {
        "provider": "deepseek",
        "model": "deepseek-chat",
        "base_url": "https://api.deepseek.com",
        "api_key": PLAIN_KEY,
    }
    group.update(overrides)
    return {"llm": group}


@override_settings(
    AI_CONFIG_ENCRYPTION_KEY=TEST_FERNET_KEY,
    AI_LLM_ALLOW_PRIVATE_HOSTS=False,
    AI_LLM_ALLOWED_HOSTS=["api.deepseek.com"],
)
class AIConfigApiTests(TestCase):
    def setUp(self):
        self.user = make_user(username="reader")
        self.owner = make_superuser(username="owner")
        self.client_user = api_client(self.user)

    def test_put_encrypts_key_and_returns_masked_value(self):
        resp = self.client_user.put(CONFIG_URL, llm_payload(), format="json")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["can_edit"])
        self.assertEqual(body["llm"]["api_key"], "sk-1******cdef")
        self.assertTrue(body["llm"]["configured"])

        cfg = AIConfig.objects.get(user=self.user)
        self.assertTrue(cfg.llm_api_key.startswith(ENCRYPTED_PREFIX))
        self.assertNotIn(PLAIN_KEY, cfg.llm_api_key)
        self.assertEqual(cfg.llm_api_key_plain, PLAIN_KEY)

        get_resp = self.client_user.get(CONFIG_URL)
        self.assertEqual(get_resp.status_code, 200)
        self.assertEqual(get_resp.json()["llm"]["api_key"], "sk-1******cdef")
        self.assertEqual(get_resp.json()["llm"]["model"], "deepseek-chat")

    def test_blank_or_masked_key_keeps_existing_and_new_key_overwrites(self):
        self.client_user.put(CONFIG_URL, llm_payload(), format="json")

        blank = self.client_user.put(CONFIG_URL, llm_payload(api_key=""), format="json")
        self.assertEqual(blank.status_code, 200)
        self.assertEqual(blank.json()["llm"]["api_key"], "sk-1******cdef")
        cfg = AIConfig.objects.get(user=self.user)
        self.assertEqual(cfg.llm_api_key_plain, PLAIN_KEY)

        masked = self.client_user.put(
            CONFIG_URL, llm_payload(api_key="sk-1******cdef"), format="json"
        )
        self.assertEqual(masked.status_code, 200)
        cfg.refresh_from_db()
        self.assertEqual(cfg.llm_api_key_plain, PLAIN_KEY)

        new_key = "sk-new-key-00001111"
        updated = self.client_user.put(CONFIG_URL, llm_payload(api_key=new_key), format="json")
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["llm"]["api_key"], "sk-n******1111")
        cfg.refresh_from_db()
        self.assertEqual(cfg.llm_api_key_plain, new_key)

    def test_decrypt_failure_returns_fixed_mask(self):
        self.client_user.put(CONFIG_URL, llm_payload(), format="json")
        with self.settings(AI_CONFIG_ENCRYPTION_KEY=OTHER_FERNET_KEY):
            cfg = AIConfig.objects.get(user=self.user)
            self.assertEqual(cfg.masked_llm_api_key(), "******")
            with self.assertRaises(SecretCryptoError):
                _ = cfg.llm_api_key_plain
            resp = self.client_user.get(CONFIG_URL)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["llm"]["api_key"], "******")

    def test_save_without_encryption_key_returns_500(self):
        with self.settings(AI_CONFIG_ENCRYPTION_KEY=""):
            resp = self.client_user.put(CONFIG_URL, llm_payload(), format="json")
        self.assertEqual(resp.status_code, 500)
        self.assertTrue(resp.json()["detail"].startswith("API Key 保存失败"))

    def test_put_rejects_private_or_non_https_base_url(self):
        legacy = self.client_user.put(
            CONFIG_URL, llm_payload(base_url="http://api.deepseek.com"), format="json"
        )
        self.assertEqual(legacy.status_code, 400)
        self.assertEqual(legacy.json()["detail"], "接口地址必须使用 HTTPS")

        private_ip = self.client_user.put(
            CONFIG_URL, llm_payload(base_url="https://127.0.0.1:11434/v1"), format="json"
        )
        self.assertEqual(private_ip.status_code, 400)
        self.assertEqual(private_ip.json()["detail"], "接口地址不允许指向内网或本机地址")

        metadata = self.client_user.put(
            CONFIG_URL,
            llm_payload(base_url="https://169.254.169.254/latest/meta-data"),
            format="json",
        )
        self.assertEqual(metadata.status_code, 400)
        self.assertEqual(metadata.json()["detail"], "接口地址不允许指向内网或本机地址")

    def test_mask_key_short_or_empty(self):
        self.assertEqual(AIConfig.mask_key(""), "")
        self.assertEqual(AIConfig.mask_key("short"), "******")
        self.assertEqual(AIConfig.mask_key(PLAIN_KEY), "sk-1******cdef")


@override_settings(
    AI_LLM_ALLOW_PRIVATE_HOSTS=False,
    AI_LLM_ALLOWED_HOSTS=["api.deepseek.com"],
)
class UrlSafetyTests(TestCase):
    def test_basic_scheme_and_format_checks(self):
        self.assertEqual(validate_llm_base_url(""), "接口地址不能为空")
        self.assertEqual(
            validate_llm_base_url("ftp://api.deepseek.com"),
            "接口地址需以 http:// 或 https:// 开头",
        )
        self.assertEqual(validate_llm_base_url("https://"), "接口地址格式不正确")
        self.assertIsNone(validate_llm_base_url("https://api.deepseek.com"))

    def test_https_required_when_private_hosts_not_allowed(self):
        self.assertEqual(
            validate_llm_base_url("http://api.deepseek.com"), "接口地址必须使用 HTTPS"
        )
        self.assertEqual(
            validate_llm_base_url("http://127.0.0.1:11434/v1"), "接口地址必须使用 HTTPS"
        )

    def test_private_and_metadata_addresses_rejected(self):
        self.assertEqual(
            validate_llm_base_url("https://127.0.0.1/v1"),
            "接口地址不允许指向内网或本机地址",
        )
        self.assertEqual(
            validate_llm_base_url("https://169.254.169.254/latest"),
            "接口地址不允许指向内网或本机地址",
        )

    def test_dns_resolution_branches(self):
        with mock.patch(
            "blog.url_safety.socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("10.0.0.5", 443))],
        ):
            self.assertEqual(
                validate_llm_base_url("https://example.com/v1"),
                "接口地址不允许指向内网或本机地址",
            )
        with mock.patch(
            "blog.url_safety.socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("93.184.216.34", 443))],
        ):
            self.assertIsNone(validate_llm_base_url("https://example.com/v1"))
        with mock.patch("blog.url_safety.socket.getaddrinfo", side_effect=OSError("dns fail")):
            self.assertEqual(
                validate_llm_base_url("https://example.com/v1"), "接口地址域名无法解析"
            )

    def test_allow_private_hosts_switch_permits_local_ollama(self):
        with self.settings(AI_LLM_ALLOW_PRIVATE_HOSTS=True):
            self.assertIsNone(validate_llm_base_url("http://127.0.0.1:11434/v1"))

    def test_make_llm_validates_and_disables_redirects(self):
        with self.assertRaises(ai_rag.RAGConfigError) as ctx:
            make_llm("", "deepseek-chat", "sk-test")
        self.assertIn("没有配置大模型", str(ctx.exception))

        with self.assertRaises(ai_rag.RAGConfigError) as ctx2:
            make_llm("http://127.0.0.1:11434/v1", "deepseek-chat", "sk-test")
        self.assertIn("HTTPS", str(ctx2.exception))

        llm = make_llm("https://api.deepseek.com", "deepseek-chat", "sk-test")
        self.assertIs(llm.root_client._client.follow_redirects, False)


@override_settings(
    AI_CONFIG_ENCRYPTION_KEY=TEST_FERNET_KEY,
    AI_LLM_ALLOW_PRIVATE_HOSTS=False,
    AI_LLM_ALLOWED_HOSTS=["api.deepseek.com"],
)
class AIConfigTestEndpointTests(TestCase):
    def setUp(self):
        self.user = make_user(username="reader")
        self.owner = make_superuser(username="owner")

    def test_embed_test_only_superuser(self):
        with mock.patch("blog.ai_rag.make_embedder") as make_embedder:
            resp = api_client(self.user).post(TEST_URL, {"kind": "embed"}, format="json")
            self.assertEqual(resp.status_code, 403)
            self.assertEqual(resp.json()["detail"], "仅博主可测试全站嵌入模型")
            make_embedder.assert_not_called()

        embedder = mock.Mock()
        embedder.embed_query.return_value = [0.0] * 1536
        with mock.patch("blog.ai_rag.make_embedder", return_value=embedder):
            ok = api_client(self.owner).post(TEST_URL, {"kind": "embed"}, format="json")
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.json()["ok"])
        self.assertIn("向量维度 1536", ok.json()["detail"])

    def test_llm_test_calls_make_llm_and_reports_result(self):
        fake = SimpleNamespace(content="连接成功")
        fake_llm = mock.Mock()
        fake_llm.invoke.return_value = fake
        with mock.patch("blog.views.make_llm", return_value=fake_llm) as make_llm_fn:
            resp = api_client(self.user).post(
                TEST_URL,
                {
                    "kind": "llm",
                    "model": "deepseek-chat",
                    "base_url": "https://api.deepseek.com",
                    "api_key": PLAIN_KEY,
                },
                format="json",
            )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])
        self.assertIn("连接成功", resp.json()["detail"])
        make_llm_fn.assert_called_once()
        fake_llm.invoke.assert_called_once()

    def test_llm_test_missing_fields_and_invalid_url(self):
        client = api_client(self.user)
        missing = client.post(TEST_URL, {"kind": "llm"}, format="json")
        self.assertEqual(missing.status_code, 200)
        self.assertFalse(missing.json()["ok"])
        self.assertEqual(missing.json()["detail"], "模型 / 接口地址 / API Key 未填写完整")

        with mock.patch("blog.views.make_llm") as make_llm_fn:
            bad = client.post(
                TEST_URL,
                {
                    "kind": "llm",
                    "model": "deepseek-chat",
                    "base_url": "http://127.0.0.1:11434/v1",
                    "api_key": PLAIN_KEY,
                },
                format="json",
            )
            make_llm_fn.assert_not_called()
        self.assertEqual(bad.status_code, 400)
        self.assertFalse(bad.json()["ok"])
        self.assertEqual(bad.json()["detail"], "接口地址必须使用 HTTPS")
