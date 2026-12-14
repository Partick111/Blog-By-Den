"""动态验证码（登录用）：4 位字母数字 PNG + 服务端一次性校验

流程：
1. GET /api/auth/captcha/ 生成验证码，返回 { id, image(data URL), expires_in }；
2. 答案存 Django cache（默认 LocMem，90 秒过期），key 带随机 id，服务端不出答案；
3. 登录时前端回传 captcha_id + captcha_text，校验后立即失效（无论对错），防止重放。

说明：
- 字符集去掉易混淆字符（0/O、1/I/L），降低看错概率；
- 图片用 Pillow 绘制（噪声线 + 噪点 + 逐字符旋转），不依赖系统字体文件；
- 单进程部署（daphne / runserver）下 LocMem cache 可用；多进程部署需配置共享 cache。
"""

import base64
import io
import random
import uuid

from django.core.cache import cache
from PIL import Image, ImageDraw, ImageFont

# 验证码有效期（秒）：与前端提示文案保持一致
CAPTCHA_TTL = 90
CAPTCHA_LENGTH = 4
# 去掉极易混淆的 0 O 1 I L
CAPTCHA_CHARS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CACHE_PREFIX = "blog:captcha:"

_BG_COLOR = (247, 249, 251)
_CHAR_COLORS = [
    (32, 56, 96),
    (16, 92, 88),
    (120, 62, 24),
    (92, 32, 80),
    (40, 76, 40),
]
_LINE_COLORS = [(176, 196, 216), (198, 214, 226), (168, 188, 210)]


def _load_font(size: int):
    """内置字体：Pillow >= 10.1 支持按尺寸加载，旧版回退默认位图字体"""
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _render_image(code: str) -> str:
    """把验证码绘制成 PNG，返回 data URL（前端 img src 直接使用）"""
    width, height = 132, 44
    image = Image.new("RGB", (width, height), _BG_COLOR)
    draw = ImageDraw.Draw(image)

    # 干扰线（浅色，不与字符抢对比度）
    for _ in range(4):
        x1, y1 = random.randint(0, width // 3), random.randint(0, height)
        x2, y2 = random.randint(width * 2 // 3, width), random.randint(0, height)
        draw.line((x1, y1, x2, y2), fill=random.choice(_LINE_COLORS), width=1)
    # 噪点
    for _ in range(140):
        draw.point((random.randint(0, width - 1), random.randint(0, height - 1)),
                   fill=random.choice(_LINE_COLORS))

    # 逐字符绘制到独立图层后随机旋转，再贴回主图
    font = _load_font(28)
    cell = width // (len(code) + 1)
    for index, char in enumerate(code):
        layer = Image.new("RGBA", (cell + 8, height), (0, 0, 0, 0))
        layer_draw = ImageDraw.Draw(layer)
        color = random.choice(_CHAR_COLORS) + (255,)
        layer_draw.text((6, 4), char, font=font, fill=color)
        layer = layer.rotate(random.uniform(-16, 16), resample=Image.BICUBIC)
        image.paste(layer, (6 + index * cell + random.randint(-2, 2), random.randint(0, 4)), layer)

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def issue_captcha() -> dict:
    """生成验证码：返回 { id, image, expires_in }，答案写入 cache"""
    code = "".join(random.choices(CAPTCHA_CHARS, k=CAPTCHA_LENGTH))
    captcha_id = uuid.uuid4().hex
    cache.set(f"{CACHE_PREFIX}{captcha_id}", code, CAPTCHA_TTL)
    return {"id": captcha_id, "image": _render_image(code), "expires_in": CAPTCHA_TTL}


def verify_captcha(captcha_id: str, text: str) -> bool:
    """校验验证码：忽略大小写与首尾空白；无论对错都使本次验证码立即失效"""
    if not captcha_id or not text:
        return False
    key = f"{CACHE_PREFIX}{captcha_id}"
    expected = cache.get(key)
    cache.delete(key)
    return bool(expected) and expected.upper() == text.strip().upper()
