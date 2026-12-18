"""生活记录配图缩略图测试：上传生成缩略图、列表 image_thumbs 派生与存量补生成、照片墙回归"""

import os
import shutil
import tempfile
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, unquote

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from blog.models import LifeRecord
from blog.tests.helpers import api_client, make_superuser, make_user
from blog.thumbnails import ensure_thumbnail

LIFE_URL = "/api/life/"
UPLOAD_URL = "/api/life/upload/"


def make_image_upload(
    name: str = "photo.jpg",
    size: tuple[int, int] = (2000, 1200),
    fmt: str = "JPEG",
    mode: str = "RGB",
) -> SimpleUploadedFile:
    """生成指定尺寸 / 格式的测试图片上传对象"""
    if mode == "RGB":
        im = Image.new("RGB", size, (120, 180, 220))
    elif mode == "RGBA":
        im = Image.new("RGBA", size, (0, 0, 0, 0))
        im.paste((220, 40, 40, 255), (size[0] // 4, size[1] // 4, size[0] * 3 // 4, size[1] * 3 // 4))
    else:
        raise ValueError(mode)
    buf = BytesIO()
    im.save(buf, format=fmt)
    content_type = f"image/{fmt.lower()}"
    return SimpleUploadedFile(name, buf.getvalue(), content_type=content_type)


class MediaFixtureMixin:
    """所有媒体测试统一落到临时 MEDIA_ROOT，结束后清理"""

    def setUp(self):
        super().setUp()
        self.media_dir = tempfile.mkdtemp(prefix="blog-life-test-")
        override = override_settings(
            MEDIA_ROOT=self.media_dir,
            MEDIA_URL="/media/",
            LIFE_DIR="life",
            ART_DIR="art",
        )
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(shutil.rmtree, self.media_dir, ignore_errors=True)

    @property
    def life_dir(self) -> Path:
        return Path(self.media_dir) / "life"


class LifeImageUploadTests(MediaFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.owner = make_superuser(username="owner")
        self.reader = make_user(username="reader")
        self.owner_client = api_client(self.owner)
        self.guest = api_client()

    def test_upload_returns_original_url_and_thumbnail(self):
        resp = self.owner_client.post(
            UPLOAD_URL, {"file": make_image_upload("photo.jpg", (2000, 1200))}, format="multipart"
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertTrue(data["ok"])
        image = data["image"]
        self.assertTrue(image["url"].startswith("/media/life/"))
        self.assertNotIn("/thumbs/", image["url"])

        original_name = unquote(image["url"].rsplit("/", 1)[-1])
        stem = os.path.splitext(original_name)[0]
        self.assertEqual(image["thumb"], f"/media/life/thumbs/{quote(stem + '.jpg')}")

        # 原图保持原分辨率不变（大图预览用）
        original_path = self.life_dir / original_name
        with Image.open(original_path) as original:
            self.assertEqual(original.size, (2000, 1200))

        # 缩略图为 JPEG，长边 ≤960 且保持比例
        thumb_path = self.life_dir / "thumbs" / f"{stem}.jpg"
        self.assertTrue(thumb_path.is_file())
        with Image.open(thumb_path) as thumb:
            self.assertEqual(thumb.format, "JPEG")
            self.assertEqual(thumb.mode, "RGB")
            self.assertEqual(thumb.size, (960, 576))

    def test_upload_rgba_png_thumbnail_flattened_on_white(self):
        resp = self.owner_client.post(
            UPLOAD_URL, {"file": make_image_upload("alpha.png", (1600, 800), fmt="PNG", mode="RGBA")},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 201)
        thumb_url = resp.json()["image"]["thumb"]
        self.assertTrue(thumb_url.endswith(".jpg"))
        thumb_path = self.life_dir / "thumbs" / unquote(thumb_url.rsplit("/", 1)[-1])
        with Image.open(thumb_path) as thumb:
            self.assertEqual(thumb.format, "JPEG")
            self.assertEqual(thumb.size, (960, 480))
            # 透明区域铺白底而非变黑
            corner = thumb.getpixel((0, 0))
            self.assertTrue(all(channel >= 245 for channel in corner), corner)

    def test_upload_gif_returns_empty_thumb_without_thumbnail_file(self):
        resp = self.owner_client.post(
            UPLOAD_URL, {"file": make_image_upload("anim.gif", (320, 200), fmt="GIF")}, format="multipart"
        )
        self.assertEqual(resp.status_code, 201)
        image = resp.json()["image"]
        self.assertEqual(image["thumb"], "")
        self.assertFalse((self.life_dir / "thumbs").exists())

    def test_upload_permissions(self):
        self.assertEqual(
            api_client(self.reader)
            .post(UPLOAD_URL, {"file": make_image_upload()}, format="multipart")
            .status_code,
            403,
        )
        self.assertEqual(
            self.guest.post(UPLOAD_URL, {"file": make_image_upload()}, format="multipart").status_code,
            401,
        )
        self.assertFalse((self.life_dir / "thumbs").exists())

    def test_upload_rejects_unsupported_extension(self):
        bad = SimpleUploadedFile("note.txt", b"hello", content_type="text/plain")
        resp = self.owner_client.post(UPLOAD_URL, {"file": bad}, format="multipart")
        self.assertEqual(resp.status_code, 400)


class LifeRecordThumbTests(MediaFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.owner = make_superuser(username="owner")
        self.owner_client = api_client(self.owner)
        self.guest = api_client()
        self.life_dir.mkdir(parents=True, exist_ok=True)
        # 存量配图：中文 + 空格文件名 PNG，以及英文 JPEG
        Image.new("RGB", (1500, 1000), (200, 120, 80)).save(self.life_dir / "存量 图.png")
        Image.new("RGB", (1200, 800), (80, 120, 200)).save(self.life_dir / "old.jpg", format="JPEG")

    def test_list_returns_image_thumbs_and_backfills_legacy_files(self):
        legacy_png = f"/media/life/{quote('存量 图.png')}"
        record = LifeRecord.objects.create(
            date="2026-12-10",
            title="存量记录",
            content="正文",
            images=[
                legacy_png,
                "/media/life/old.jpg",
                "/images/art/cat.png",
                "/media/life/missing.png",
                "/media/life/../evil.png",
            ],
        )
        resp = self.guest.get(LIFE_URL)
        self.assertEqual(resp.status_code, 200)
        item = next(row for row in resp.json() if row["id"] == record.pk)
        # images 原图地址保持原样不变
        self.assertEqual(
            item["images"],
            [
                legacy_png,
                "/media/life/old.jpg",
                "/images/art/cat.png",
                "/media/life/missing.png",
                "/media/life/../evil.png",
            ],
        )
        self.assertEqual(
            item["image_thumbs"],
            [
                f"/media/life/thumbs/{quote('存量 图.jpg')}",
                "/media/life/thumbs/old.jpg",
                "",
                "",
                "",
            ],
        )
        # 存量图首次列表时按需补生成缩略图，原图不变
        for name, expected in (("存量 图.jpg", (960, 640)), ("old.jpg", (960, 640))):
            thumb_path = self.life_dir / "thumbs" / name
            self.assertTrue(thumb_path.is_file())
            with Image.open(thumb_path) as thumb:
                self.assertEqual(thumb.format, "JPEG")
                self.assertEqual(thumb.size, expected)
        with Image.open(self.life_dir / "存量 图.png") as original:
            self.assertEqual(original.size, (1500, 1000))

    def test_put_ignores_client_image_thumbs(self):
        resp = self.owner_client.post(
            LIFE_URL,
            {
                "date": "2026-12-11",
                "title": "新记录",
                "content": "正文",
                "images": ["/media/life/old.jpg"],
                "image_thumbs": ["https://evil.example/fake.jpg"],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertEqual(data["image_thumbs"], ["/media/life/thumbs/old.jpg"])
        record = LifeRecord.objects.get(pk=data["id"])
        self.assertEqual(record.images, ["/media/life/old.jpg"])

        updated = self.owner_client.put(
            f"/api/life/{record.pk}/",
            {
                "date": "2026-12-11",
                "title": "新记录",
                "content": "正文",
                "images": ["/images/art/cat.png"],
                "image_thumbs": ["/media/life/thumbs/old.jpg"],
            },
            format="json",
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["image_thumbs"], [""])

    def test_record_without_images_and_gif_only(self):
        plain = LifeRecord.objects.create(date="2026-12-09", title="无图", content="正文")
        gif_record = LifeRecord.objects.create(
            date="2026-12-08", title="动图", content="正文", images=["/media/life/anim.gif"]
        )
        Image.new("RGB", (200, 200), (10, 20, 30)).save(self.life_dir / "anim.gif", format="GIF")

        rows = {row["id"]: row for row in self.guest.get(LIFE_URL).json()}
        self.assertEqual(rows[plain.pk]["image_thumbs"], [])
        self.assertEqual(rows[gif_record.pk]["image_thumbs"], [""])
        self.assertFalse((self.life_dir / "thumbs" / "anim.jpg").exists())


class ArtThumbRegressionTests(MediaFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.owner = make_superuser(username="owner")
        self.owner_client = api_client(self.owner)

    def test_art_upload_still_returns_thumb_after_extraction(self):
        resp = self.owner_client.post(
            "/api/art/upload/", {"file": make_image_upload("wall.jpg", (1920, 1080))}, format="multipart"
        )
        self.assertEqual(resp.status_code, 201)
        image = resp.json()["image"]
        stem = os.path.splitext(image["file"])[0]
        self.assertEqual(image["thumb"], f"/media/art/thumbs/{quote(stem + '.jpg')}")
        thumb_path = Path(self.media_dir) / "art" / "thumbs" / f"{stem}.jpg"
        self.assertTrue(thumb_path.is_file())
        with Image.open(thumb_path) as thumb:
            self.assertEqual(thumb.size, (960, 540))

        listed = api_client().get("/api/art/").json()
        item = next(row for row in listed if row["file"] == image["file"])
        self.assertEqual(item["url"], image["url"])
        self.assertEqual(item["thumb"], image["thumb"])


class ThumbnailHelperTests(MediaFixtureMixin, TestCase):
    def test_reuse_when_thumb_not_older_than_source(self):
        root = Path(self.media_dir) / "shared"
        root.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1280, 720), (10, 80, 160)).save(root / "a.png")
        self.assertTrue(ensure_thumbnail(root, "a.png"))
        dest = root / "thumbs" / "a.jpg"
        first_mtime = dest.stat().st_mtime_ns
        # 再次调用直接复用，不重写文件
        self.assertTrue(ensure_thumbnail(root, "a.png"))
        self.assertEqual(dest.stat().st_mtime_ns, first_mtime)

        # 原图更新后重新生成
        later = int((dest.stat().st_mtime + 5) * 1_000_000_000)
        os.utime(root / "a.png", ns=(later, later))
        self.assertTrue(ensure_thumbnail(root, "a.png"))
        self.assertGreater(dest.stat().st_mtime_ns, first_mtime)

    def test_missing_file_and_gif_return_false(self):
        root = Path(self.media_dir) / "shared"
        root.mkdir(parents=True, exist_ok=True)
        self.assertFalse(ensure_thumbnail(root, "missing.png"))
        Image.new("RGB", (100, 100), (1, 2, 3)).save(root / "b.gif", format="GIF")
        self.assertFalse(ensure_thumbnail(root, "b.gif"))
