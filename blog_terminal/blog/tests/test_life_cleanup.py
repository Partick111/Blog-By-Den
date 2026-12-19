"""生活记录配图清理测试：PUT 移除 / DELETE 记录清理未引用文件（含缩略图）、cleanup 接口、孤儿清扫命令"""

import os
import time
from io import StringIO
from pathlib import Path
from urllib.parse import quote

from django.core.management import call_command
from django.test import TestCase
from PIL import Image

from blog.models import LifeRecord
from blog.tests.helpers import api_client, make_superuser, make_user
from blog.tests.test_life_images import (
    LIFE_URL,
    UPLOAD_URL,
    MediaFixtureMixin,
    make_image_upload,
)

CLEANUP_URL = "/api/life/cleanup/"


def age_file(path: Path, hours: float = 48) -> None:
    """把文件 mtime 调到 hours 小时前（模拟历史遗留孤儿）"""
    stamp = time.time() - hours * 3600
    os.utime(path, (stamp, stamp))


class LifeCleanupMixin(MediaFixtureMixin):
    def setUp(self):
        super().setUp()
        self.owner = make_superuser(username="owner")
        self.owner_client = api_client(self.owner)
        self.guest = api_client()
        self.life_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_dir = self.life_dir / "thumbs"

    def make_life_file(self, name: str, with_thumb: bool = True) -> str:
        """在生活配图目录直接放一张图（及对应缩略图），返回配图 URL"""
        target = self.life_dir / name
        if name.endswith(".gif"):
            Image.new("RGB", (100, 80), (10, 20, 30)).save(target, format="GIF")
        else:
            Image.new("RGB", (800, 600), (30, 60, 90)).save(target)
        if with_thumb and not name.endswith(".gif"):
            self.thumbs_dir.mkdir(parents=True, exist_ok=True)
            thumb = os.path.splitext(name)[0] + ".jpg"
            Image.new("RGB", (400, 300), (30, 60, 90)).save(self.thumbs_dir / thumb, format="JPEG")
        return f"/media/life/{quote(name)}"

    def thumb_path(self, name: str) -> Path:
        return self.thumbs_dir / f"{os.path.splitext(name)[0]}.jpg"

    def create_record(self, images: list[str], title: str = "清理测试") -> LifeRecord:
        return LifeRecord.objects.create(
            date="2026-12-15", title=title, content="正文", images=images
        )


class LifeRecordPurgeTests(LifeCleanupMixin, TestCase):
    def test_delete_record_removes_unreferenced_files_and_thumbs(self):
        url_a = self.make_life_file("a.png")
        url_gif = self.make_life_file("anim.gif")
        record = self.create_record([url_a, url_gif])

        resp = self.owner_client.delete(f"/api/life/{record.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse((self.life_dir / "a.png").exists())
        self.assertFalse(self.thumb_path("a.png").exists())
        self.assertFalse((self.life_dir / "anim.gif").exists())

    def test_delete_record_keeps_files_still_referenced_by_other_record(self):
        url_a = self.make_life_file("shared.jpg")
        first = self.create_record([url_a], title="第一条")
        second = self.create_record([url_a], title="第二条")

        self.assertEqual(self.owner_client.delete(f"/api/life/{first.pk}/").status_code, 200)
        self.assertTrue((self.life_dir / "shared.jpg").is_file())
        self.assertTrue(self.thumb_path("shared.jpg").is_file())

        self.assertEqual(self.owner_client.delete(f"/api/life/{second.pk}/").status_code, 200)
        self.assertFalse((self.life_dir / "shared.jpg").exists())
        self.assertFalse(self.thumb_path("shared.jpg").exists())

    def test_put_removing_image_deletes_unreferenced_files(self):
        url_a = self.make_life_file("keep-me-not.png")
        url_b = self.make_life_file("b.jpg")
        record = self.create_record([url_a, url_b])

        resp = self.owner_client.put(
            f"/api/life/{record.pk}/",
            {
                "date": "2026-12-15",
                "title": "清理测试",
                "content": "正文",
                "images": [url_b],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse((self.life_dir / "keep-me-not.png").exists())
        self.assertFalse(self.thumb_path("keep-me-not.png").exists())
        self.assertTrue((self.life_dir / "b.jpg").is_file())
        self.assertTrue(self.thumb_path("b.jpg").is_file())

        # 另一个记录仍引用时，PUT 移除本记录引用也不会删文件
        shared = self.make_life_file("shared.png")
        other = self.create_record([shared], title="另一条")
        resp = self.owner_client.put(
            f"/api/life/{record.pk}/",
            {
                "date": "2026-12-15",
                "title": "清理测试",
                "content": "正文",
                "images": [url_b, shared],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue((self.life_dir / "shared.png").is_file())

        resp = self.owner_client.put(
            f"/api/life/{record.pk}/",
            {
                "date": "2026-12-15",
                "title": "清理测试",
                "content": "正文",
                "images": [url_b],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue((self.life_dir / "shared.png").is_file())
        self.assertIsNotNone(other.pk)

        # 另一个记录删除后才真正删除
        self.assertEqual(self.owner_client.delete(f"/api/life/{other.pk}/").status_code, 200)
        self.assertFalse((self.life_dir / "shared.png").exists())

    def test_delete_record_never_touches_external_or_traversal_urls(self):
        # 生活目录之外 / 路径穿越 / 缩略图子目录 URL 均不得被清理
        art_dir = Path(self.media_dir) / "art"
        art_dir.mkdir(parents=True, exist_ok=True)
        wall = art_dir / "wall.jpg"
        Image.new("RGB", (100, 80), (1, 2, 3)).save(wall, format="JPEG")
        outside = Path(self.media_dir) / "evil.png"
        Image.new("RGB", (100, 80), (1, 2, 3)).save(outside)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        nested_thumb = self.thumbs_dir / "x.jpg"
        Image.new("RGB", (100, 80), (1, 2, 3)).save(nested_thumb, format="JPEG")

        record = self.create_record(
            [
                "/media/art/wall.jpg",
                "/images/art/cat.png",
                "/media/life/../evil.png",
                "/media/life/thumbs/x.jpg",
                "https://example.com/a.jpg",
            ]
        )
        resp = self.owner_client.delete(f"/api/life/{record.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(wall.is_file())
        self.assertTrue(outside.is_file())
        self.assertTrue(nested_thumb.is_file())

    def test_delete_record_keeps_shared_thumbnail_of_same_stem(self):
        # a.png 与 a.jpg 共用 thumbs/a.jpg：删 a.png 时保留仍存在的 a.jpg 的缩略图
        url_png = self.make_life_file("same.png", with_thumb=False)
        url_jpg = self.make_life_file("same.jpg", with_thumb=True)
        record_png = self.create_record([url_png], title="png")
        self.create_record([url_jpg], title="jpg")

        self.assertEqual(self.owner_client.delete(f"/api/life/{record_png.pk}/").status_code, 200)
        self.assertFalse((self.life_dir / "same.png").exists())
        self.assertTrue((self.life_dir / "same.jpg").is_file())
        self.assertTrue(self.thumb_path("same.jpg").is_file())


class LifeCleanupEndpointTests(LifeCleanupMixin, TestCase):
    def test_cleanup_deletes_unreferenced_uploaded_image_and_thumb(self):
        upload = self.owner_client.post(
            UPLOAD_URL, {"file": make_image_upload("photo.jpg", (1600, 1200))}, format="multipart"
        )
        self.assertEqual(upload.status_code, 201)
        image = upload.json()["image"]
        original = self.life_dir / image["file"]
        stem = os.path.splitext(image["file"])[0]
        thumb = self.thumbs_dir / f"{stem}.jpg"
        self.assertTrue(original.is_file())
        self.assertTrue(thumb.is_file())

        resp = self.owner_client.post(CLEANUP_URL, {"images": [image["url"]]}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])
        self.assertEqual(resp.json()["deleted"], [image["file"]])
        self.assertFalse(original.exists())
        self.assertFalse(thumb.exists())

        # 重复调用幂等
        again = self.owner_client.post(CLEANUP_URL, {"images": [image["url"]]}, format="json")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["deleted"], [])

    def test_cleanup_keeps_referenced_and_ignores_foreign_urls(self):
        url_used = self.make_life_file("used.png")
        self.create_record([url_used])
        outside = Path(self.media_dir) / "evil.png"
        Image.new("RGB", (100, 80), (1, 2, 3)).save(outside)

        resp = self.owner_client.post(
            CLEANUP_URL,
            {
                "images": [
                    url_used,
                    "/media/life/../evil.png",
                    "/media/art/wall.jpg",
                    "/images/art/cat.png",
                    "https://example.com/a.jpg",
                    123,
                    None,
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["deleted"], [])
        self.assertTrue((self.life_dir / "used.png").is_file())
        self.assertTrue(self.thumb_path("used.png").is_file())
        self.assertTrue(outside.is_file())

    def test_cleanup_gif_without_thumb(self):
        upload = self.owner_client.post(
            UPLOAD_URL, {"file": make_image_upload("anim.gif", (120, 80), fmt="GIF")}, format="multipart"
        )
        image = upload.json()["image"]
        resp = self.owner_client.post(CLEANUP_URL, {"images": [image["url"]]}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["deleted"], [image["file"]])
        self.assertFalse((self.life_dir / image["file"]).exists())

    def test_cleanup_permissions_and_validation(self):
        url = self.make_life_file("x.png")
        self.assertEqual(
            self.guest.post(CLEANUP_URL, {"images": [url]}, format="json").status_code, 401
        )
        reader = api_client(make_user(username="reader"))
        self.assertEqual(
            reader.post(CLEANUP_URL, {"images": [url]}, format="json").status_code, 403
        )
        bad = self.owner_client.post(CLEANUP_URL, {"images": "not-a-list"}, format="json")
        self.assertEqual(bad.status_code, 400)
        missing = self.owner_client.post(CLEANUP_URL, {}, format="json")
        self.assertEqual(missing.status_code, 400)
        self.assertTrue((self.life_dir / "x.png").is_file())


class CleanupOrphanCommandTests(LifeCleanupMixin, TestCase):
    def run_command(self, *args: str) -> str:
        out = StringIO()
        call_command("cleanup_orphan_life_images", *args, stdout=out, stderr=StringIO())
        return out.getvalue()

    def test_command_removes_old_orphans_and_keeps_recent_or_referenced(self):
        # 超宽限期的孤儿原图 + 缩略图 → 删除
        self.make_life_file("old.png")
        age_file(self.life_dir / "old.png")
        age_file(self.thumb_path("old.png"))
        # 宽限期内的孤儿（可能正在编辑中）→ 保留
        self.make_life_file("fresh.png")
        # 被记录引用的旧文件 → 保留
        url_used = self.make_life_file("used.png")
        age_file(self.life_dir / "used.png")
        age_file(self.thumb_path("used.png"))
        self.create_record([url_used])
        # 同 stem 共用缩略图：old-same.png 为旧孤儿，old-same.jpg 为宽限期内新文件 → 只删 png，保留缩略图
        self.make_life_file("old-same.png", with_thumb=False)
        age_file(self.life_dir / "old-same.png")
        self.make_life_file("old-same.jpg", with_thumb=True)
        # 原图已不存在的孤儿缩略图（含一个宽限期内的）
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        ghost = self.thumbs_dir / "ghost.jpg"
        Image.new("RGB", (100, 80), (1, 2, 3)).save(ghost, format="JPEG")
        age_file(ghost)
        same_thumb = self.thumbs_dir / "old-same.jpg"
        self.assertTrue(same_thumb.is_file())

        output = self.run_command()
        self.assertIn("已清理孤儿原图", output)
        self.assertFalse((self.life_dir / "old.png").exists())
        self.assertFalse(self.thumb_path("old.png").exists())
        self.assertTrue((self.life_dir / "fresh.png").is_file())
        self.assertTrue(self.thumb_path("fresh.png").is_file())
        self.assertTrue((self.life_dir / "used.png").is_file())
        self.assertTrue(self.thumb_path("used.png").is_file())
        self.assertFalse((self.life_dir / "old-same.png").exists())
        self.assertTrue((self.life_dir / "old-same.jpg").is_file())
        self.assertTrue(same_thumb.is_file())
        self.assertFalse(ghost.exists())

    def test_command_dry_run_keeps_files(self):
        self.make_life_file("old.png")
        age_file(self.life_dir / "old.png")
        output = self.run_command("--dry-run")
        self.assertIn("[原图] old.png", output)
        self.assertIn("dry-run", output)
        self.assertTrue((self.life_dir / "old.png").is_file())
        self.assertTrue(self.thumb_path("old.png").is_file())

    def test_command_hours_zero_cleans_fresh_orphan(self):
        self.make_life_file("fresh.png")
        self.run_command("--hours", "0")
        self.assertFalse((self.life_dir / "fresh.png").exists())
        self.assertFalse(self.thumb_path("fresh.png").exists())
