# -*- coding: utf-8 -*-
"""认证接口测试：注册策略/密码强度、验证码一次性、密保找回、改密、注销、限流"""

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings

from blog.captcha import CACHE_PREFIX, verify_captcha
from blog.models import ChatThread, SecurityProfile, ThreadCheckpoint, ThreadWrite
from blog.tests.helpers import api_client, make_superuser, make_user, throttle_rates

REGISTER_URL = "/api/auth/register/"
LOGIN_URL = "/api/auth/login/"
CAPTCHA_URL = "/api/auth/captcha/"


def register_payload(**overrides) -> dict:
    data = {
        "username": "newreader",
        "password": "StrongPass123!",
        "security_question": "你的小学名字？",
        "security_answer": "小明",
    }
    data.update(overrides)
    return data


class RegistrationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = api_client()

    def test_register_success_creates_user_and_security_profile(self):
        resp = self.client.post(REGISTER_URL, register_payload(), format="json")
        self.assertEqual(resp.status_code, 201)
        body = resp.json()
        self.assertIn("token", body)
        self.assertIn("refresh", body)
        self.assertEqual(body["user"]["username"], "newreader")
        self.assertFalse(body["user"]["is_superuser"])
        user = User.objects.get(username="newreader")
        self.assertTrue(user.check_password("StrongPass123!"))
        profile = SecurityProfile.objects.get(user=user)
        self.assertEqual(profile.question, "你的小学名字？")
        self.assertTrue(profile.check_answer("小明"))
        self.assertNotIn("小明", profile.answer_hash)

    def test_short_password_rejected_with_chinese_reason(self):
        resp = self.client.post(
            REGISTER_URL, register_payload(password="123456"), format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "密码至少 8 位")
        self.assertFalse(User.objects.filter(username="newreader").exists())

    def test_common_password_rejected_by_django_validator(self):
        resp = self.client.post(
            REGISTER_URL, register_payload(password="password"), format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("太常见", resp.json()["detail"])
        self.assertFalse(User.objects.filter(username="newreader").exists())

    def test_numeric_password_rejected_by_django_validator(self):
        resp = self.client.post(
            REGISTER_URL, register_payload(password="7391826450"), format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("只包含数字", resp.json()["detail"])

    def test_duplicate_username_case_insensitive(self):
        make_user(username="Reader")
        resp = self.client.post(
            REGISTER_URL, register_payload(username="reader"), format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "该用户名已被注册")

    @override_settings(ALLOW_REGISTRATION=False)
    def test_registration_closed_returns_403(self):
        resp = self.client.post(REGISTER_URL, register_payload(), format="json")
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()["detail"], "当前站点已关闭注册")
        self.assertFalse(User.objects.filter(username="newreader").exists())

    @override_settings(REGISTRATION_INVITE_CODE="invite-2026")
    def test_invite_code_required_when_configured(self):
        missing = self.client.post(REGISTER_URL, register_payload(), format="json")
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(missing.json()["detail"], "邀请码不正确")

        wrong = self.client.post(
            REGISTER_URL,
            register_payload(invite_code="wrong-code"),
            format="json",
        )
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(wrong.json()["detail"], "邀请码不正确")

        ok = self.client.post(
            REGISTER_URL,
            register_payload(invite_code="  invite-2026  "),
            format="json",
        )
        self.assertEqual(ok.status_code, 201)
        self.assertTrue(User.objects.filter(username="newreader").exists())

    def test_register_rate_limited_429(self):
        with throttle_rates(**{"auth-register": "2/min"}):
            self.assertEqual(self.client.post(REGISTER_URL, {}, format="json").status_code, 400)
            self.assertEqual(self.client.post(REGISTER_URL, {}, format="json").status_code, 400)
            resp = self.client.post(REGISTER_URL, {}, format="json")
            self.assertEqual(resp.status_code, 429)
            self.assertIn("detail", resp.json())


class CaptchaAndLoginTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = api_client()
        self.user = make_user(username="reader")

    def _captcha(self):
        resp = self.client.get(CAPTCHA_URL)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        code = cache.get(f"{CACHE_PREFIX}{data['id']}")
        self.assertTrue(code)
        return data, code

    def test_captcha_image_and_one_time_verify(self):
        data, code = self._captcha()
        self.assertEqual(data["expires_in"], 90)
        self.assertTrue(data["image"].startswith("data:image/png;base64,"))
        # 忽略大小写与空白；校验一次后立即失效
        self.assertTrue(verify_captcha(data["id"], f"  {code.lower()}  "))
        self.assertFalse(verify_captcha(data["id"], code))

        # 校验失败同样消费验证码，防止暴力穷举
        data2, code2 = self._captcha()
        self.assertFalse(verify_captcha(data2["id"], "zzzz"))
        self.assertFalse(verify_captcha(data2["id"], code2))

    def test_captcha_expired_returns_false(self):
        data, code = self._captcha()
        cache.delete(f"{CACHE_PREFIX}{data['id']}")
        self.assertFalse(verify_captcha(data["id"], code))

    def test_login_requires_valid_captcha(self):
        resp = self.client.post(LOGIN_URL, {}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "请输入验证码")

        data, code = self._captcha()
        bad = self.client.post(
            LOGIN_URL,
            {
                "username": "reader",
                "password": "StrongPass123!",
                "captcha_id": data["id"],
                "captcha_text": "0000" if code != "0000" else "1111",
            },
            format="json",
        )
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(bad.json()["detail"], "验证码错误或已过期，请重新输入")

    def test_login_success_and_failures(self):
        data, code = self._captcha()
        wrong_pw = self.client.post(
            LOGIN_URL,
            {
                "username": "reader",
                "password": "WrongPass123!",
                "captcha_id": data["id"],
                "captcha_text": code,
            },
            format="json",
        )
        self.assertEqual(wrong_pw.status_code, 400)
        self.assertEqual(wrong_pw.json()["detail"], "用户名或密码错误")

        # 大小写不敏感用户名登录成功
        data, code = self._captcha()
        ok = self.client.post(
            LOGIN_URL,
            {
                "username": "READER",
                "password": "StrongPass123!",
                "captcha_id": data["id"],
                "captcha_text": code.lower(),
            },
            format="json",
        )
        self.assertEqual(ok.status_code, 200)
        self.assertIn("token", ok.json())
        self.assertEqual(ok.json()["user"]["username"], "reader")

        # 同一验证码重放失败
        replay = self.client.post(
            LOGIN_URL,
            {
                "username": "READER",
                "password": "StrongPass123!",
                "captcha_id": data["id"],
                "captcha_text": code,
            },
            format="json",
        )
        self.assertEqual(replay.status_code, 400)
        self.assertEqual(replay.json()["detail"], "验证码错误或已过期，请重新输入")


class PasswordRecoveryTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = api_client()
        self.user = make_user(username="reader")
        SecurityProfile.set_for_user(self.user, "你的小学名字？", "Answer")

    def test_security_question_lookup(self):
        missing = self.client.get("/api/auth/security-question/")
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(missing.json()["detail"], "请输入用户名")

        not_found = self.client.get("/api/auth/security-question/?username=nobody")
        self.assertEqual(not_found.status_code, 404)

        other = make_user(username="legacy")
        no_profile = self.client.get(f"/api/auth/security-question/?username={other.username}")
        self.assertEqual(no_profile.status_code, 400)
        self.assertIn("未设置密保", no_profile.json()["detail"])

        ok = self.client.get("/api/auth/security-question/?username=READER")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json(), {"username": "reader", "question": "你的小学名字？"})

    def test_reset_password_validates_strength_answer_and_normalizes(self):
        url = "/api/auth/reset-password/"
        weak = self.client.post(
            url,
            {"username": "reader", "security_answer": "answer", "new_password": "123456"},
            format="json",
        )
        self.assertEqual(weak.status_code, 400)
        self.assertEqual(weak.json()["detail"], "密码至少 8 位")

        wrong = self.client.post(
            url,
            {
                "username": "reader",
                "security_answer": "wrong",
                "new_password": "NewStrongPass456!",
            },
            format="json",
        )
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(wrong.json()["detail"], "密保答案不正确")

        ok = self.client.post(
            url,
            {
                "username": "READER",
                "security_answer": "  ANSWER  ",
                "new_password": "NewStrongPass456!",
            },
            format="json",
        )
        self.assertEqual(ok.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NewStrongPass456!"))

    def test_change_password_flow(self):
        client = api_client(self.user)
        url = "/api/auth/password/"

        weak = client.post(
            url, {"old_password": "StrongPass123!", "new_password": "password"}, format="json"
        )
        self.assertEqual(weak.status_code, 400)
        self.assertIn("太常见", weak.json()["detail"])

        wrong_old = client.post(
            url,
            {"old_password": "WrongPass123!", "new_password": "AnotherPass456!"},
            format="json",
        )
        self.assertEqual(wrong_old.status_code, 400)
        self.assertEqual(wrong_old.json()["detail"], "当前密码不正确")

        same = client.post(
            url,
            {"old_password": "StrongPass123!", "new_password": "StrongPass123!"},
            format="json",
        )
        self.assertEqual(same.status_code, 400)
        self.assertEqual(same.json()["detail"], "新密码不能与当前密码相同")

        ok = client.post(
            url,
            {"old_password": "StrongPass123!", "new_password": "AnotherPass456!"},
            format="json",
        )
        self.assertEqual(ok.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("AnotherPass456!"))


class DeleteAccountTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_delete_account_removes_user_and_ai_thread_data(self):
        user = make_user(username="reader")
        thread = ChatThread.objects.create(user=user, title="会话")
        ThreadCheckpoint.objects.create(
            thread_id=str(thread.thread_id),
            checkpoint_ns="",
            checkpoint_id="cp-1",
            type="json",
            checkpoint=b"{}",
        )
        ThreadWrite.objects.create(
            thread_id=str(thread.thread_id),
            checkpoint_ns="",
            checkpoint_id="cp-1",
            task_id="t-1",
            idx=0,
            channel="messages",
            type="json",
            value=b"[]",
        )
        url = "/api/auth/delete-account/"

        wrong = api_client(user).post(url, {"password": "WrongPass123!"}, format="json")
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(wrong.json()["detail"], "密码不正确")

        ok = api_client(user).post(url, {"password": "StrongPass123!"}, format="json")
        self.assertEqual(ok.status_code, 200)
        self.assertFalse(User.objects.filter(pk=user.pk).exists())
        self.assertFalse(ChatThread.objects.filter(thread_id=thread.thread_id).exists())
        self.assertEqual(
            ThreadCheckpoint.objects.filter(thread_id=str(thread.thread_id)).count(), 0
        )
        self.assertEqual(ThreadWrite.objects.filter(thread_id=str(thread.thread_id)).count(), 0)

    def test_superuser_cannot_self_delete(self):
        owner = make_superuser(username="owner")
        resp = api_client(owner).post(
            "/api/auth/delete-account/", {"password": "StrongPass123!"}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "博主账号不支持自助注销，请到后台操作")
        self.assertTrue(User.objects.filter(pk=owner.pk).exists())
