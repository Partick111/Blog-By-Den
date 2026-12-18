"""Word .docx 导入接口测试：权限 / 文件校验 / 标题映射 / 图片落盘 / 跳过警告 / 上限"""

import io
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import unquote
from xml.sax.saxutils import escape

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from blog.docx_import import SKIPPED_IMAGE_PLACEHOLDER
from blog.tests.helpers import api_client, make_superuser, make_user

IMPORT_URL = "/api/blogs/import-docx/"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"

EXT_MIME = {
    "rels": "application/vnd.openxmlformats-package.relationships+xml",
    "xml": "application/xml",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "emf": "image/x-emf",
    "wmf": "image/x-wmf",
    "svg": "image/svg+xml",
    "bin": "application/octet-stream",
}


def _p(text: str, style: str | None = None) -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f'<w:p>{ppr}<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'


def _run(
    text: str,
    *,
    bold: bool = False,
    sz: int | None = None,
    font: str | None = None,
) -> str:
    """构造 run：可选加粗 / 字号（half-points）/ 字体"""
    parts = []
    if font:
        parts.append(f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}"/>')
    if bold:
        parts.append("<w:b/>")
    if sz:
        parts.append(f'<w:sz w:val="{sz}"/>')
    rpr = f"<w:rPr>{''.join(parts)}</w:rPr>" if parts else ""
    return f'<w:r>{rpr}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _para(
    content: str,
    *,
    style: str | None = None,
    num: tuple[str, int] | None = None,
    shading: str | None = None,
) -> str:
    """构造段落：可选样式 / 编号（numId, ilvl）/ 底纹填充色"""
    parts = []
    if style:
        parts.append(f'<w:pStyle w:val="{style}"/>')
    if num:
        parts.append(
            f'<w:numPr><w:ilvl w:val="{num[1]}"/><w:numId w:val="{num[0]}"/></w:numPr>'
        )
    if shading:
        parts.append(f'<w:shd w:val="clear" w:color="auto" w:fill="{shading}"/>')
    ppr = f"<w:pPr>{''.join(parts)}</w:pPr>" if parts else ""
    return f"<w:p>{ppr}{content}</w:p>"


def _lvl(ilvl: int, fmt: str, text: str, *, start: int = 1, p_style: str | None = None) -> str:
    pstyle = f'<w:pStyle w:val="{p_style}"/>' if p_style else ""
    return (
        f'<w:lvl w:ilvl="{ilvl}"><w:start w:val="{start}"/>'
        f'<w:numFmt w:val="{fmt}"/><w:lvlText w:val="{escape(text)}"/>{pstyle}</w:lvl>'
    )


def _numbering_xml(abstracts: dict[str, str], nums: dict[str, str]) -> str:
    abstract_xml = "".join(
        f'<w:abstractNum w:abstractNumId="{aid}">{levels}</w:abstractNum>'
        for aid, levels in abstracts.items()
    )
    nums_xml = "".join(
        f'<w:num w:numId="{nid}"><w:abstractNumId w:val="{aid}"/></w:num>'
        for nid, aid in nums.items()
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:numbering xmlns:w="{W_NS}">{abstract_xml}{nums_xml}</w:numbering>'
    )


# 编号定义：abstract 0 为 1 / 1.1 / 1.1.1 多级数字；abstract 1 为项目符号；
# abstract 2 为绑定 Heading1 / Heading2 样式的多级标题编号（numId=3）
NUMBERING_XML = _numbering_xml(
    {
        "0": (
            _lvl(0, "decimal", "%1")
            + _lvl(1, "decimal", "%1.%2")
            + _lvl(2, "decimal", "%1.%2.%3")
        ),
        "1": _lvl(0, "bullet", "•"),
        "2": (
            _lvl(0, "decimal", "%1", p_style="Heading1")
            + _lvl(1, "decimal", "%1.%2", p_style="Heading2")
        ),
    },
    {"1": "0", "2": "1", "3": "2"},
)


def _image_p(rid: str, doc_id: int = 1) -> str:
    return (
        "<w:p><w:r><w:drawing>"
        '<wp:inline><wp:extent cx="100" cy="100"/>'
        f'<wp:docPr id="{doc_id}" name="Picture {doc_id}"/>'
        f'<a:graphic><a:graphicData uri="{PIC_NS}">'
        "<pic:pic><pic:nvPicPr>"
        f'<pic:cNvPr id="0" name="image{doc_id}"/><pic:cNvPicPr/>'
        "</pic:nvPicPr><pic:blipFill>"
        f'<a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch>'
        "</pic:blipFill><pic:spPr><a:xfrm>"
        '<a:off x="0" y="0"/><a:ext cx="100" cy="100"/>'
        '</a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        "</pic:spPr></pic:pic>"
        "</a:graphicData></a:graphic></wp:inline>"
        "</w:drawing></w:r></w:p>"
    )


STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<w:styles xmlns:w="{W_NS}">'
    '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/></w:style>'
    + "".join(
        f'<w:style w:type="paragraph" w:styleId="Heading{level}">'
        f'<w:name w:val="heading {level}"/>'
        f'<w:pPr><w:outlineLvl w:val="{level - 1}"/></w:pPr>'
        "</w:style>"
        for level in range(1, 7)
    )
    + "</w:styles>"
)


def _make_docx(
    body: str,
    media: dict[str, tuple[str, bytes]] | None = None,
    styles_xml: str | None = None,
    numbering_xml: str | None = None,
) -> bytes:
    """构造最小 .docx（zip）：文字 / 图片 / 标题样式齐全，测试不依赖 python-docx"""
    media = media or {}
    media_xml = "".join(
        f'<Relationship Id="{rid}" '
        f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
        f'Target="{target}"/>'
        for rid, (target, _data) in media.items()
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        + media_xml
        + "</Relationships>"
    )
    ext_set = {"rels", "xml"}
    for target, _data in media.values():
        ext_set.add(target.rsplit(".", 1)[-1].lower())
    defaults = "".join(
        f'<Default Extension="{ext}" ContentType="{EXT_MIME.get(ext, "application/octet-stream")}"/>'
        for ext in sorted(ext_set)
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        + defaults
        + '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}" xmlns:wp="{WP_NS}" '
        f'xmlns:a="{A_NS}" xmlns:pic="{PIC_NS}" xmlns:m="{M_NS}">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("word/document.xml", document_xml)
        zf.writestr("word/_rels/document.xml.rels", rels_xml)
        zf.writestr("word/styles.xml", styles_xml or STYLES_XML)
        if numbering_xml:
            zf.writestr("word/numbering.xml", numbering_xml)
        for target, data in media.values():
            zf.writestr(f"word/{target}", data)
    return buf.getvalue()


def _image_bytes(fmt: str = "PNG", color=(200, 40, 40), size=(8, 8)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


class DocxImportTests(TestCase):
    def setUp(self):
        self.media_dir = tempfile.mkdtemp(prefix="blog-docx-test-")
        override = override_settings(
            MEDIA_ROOT=self.media_dir,
            MEDIA_URL="/media/",
            BLOGS_DIR="blogs",
            BLOGS_IMPORT_DOCX_MAX_MB=20,
            BLOGS_IMPORT_DOCX_MAX_IMAGES=50,
            BLOGS_IMPORT_DOCX_MAX_UNZIPPED_MB=150,
        )
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(shutil.rmtree, self.media_dir, ignore_errors=True)
        self.owner = make_superuser(username="owner")
        self.reader = make_user(username="reader")
        self.owner_client = api_client(self.owner)
        self.reader_client = api_client(self.reader)
        self.guest = api_client()

    @property
    def drafts_dir(self) -> Path:
        return Path(self.media_dir) / "blogs" / "_drafts"

    def _upload(self, data: bytes, name="doc.docx", content_type=DOCX_MIME, client=None):
        upload = SimpleUploadedFile(name, data, content_type=content_type)
        return (client or self.owner_client).post(
            IMPORT_URL, {"file": upload}, format="multipart"
        )

    def test_permissions(self):
        data = _make_docx(_p("hello"))
        upload = SimpleUploadedFile("a.docx", data, content_type=DOCX_MIME)
        self.assertEqual(
            self.guest.post(IMPORT_URL, {"file": upload}, format="multipart").status_code, 401
        )
        self.assertEqual(self._upload(data, client=self.reader_client).status_code, 403)
        self.assertFalse(self.drafts_dir.exists())

    def test_rejects_missing_file_and_bad_extension(self):
        resp = self.owner_client.post(IMPORT_URL, {}, format="multipart")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("缺少文件字段 file", resp.json()["detail"])

        resp = self._upload(b"anything", name="old.doc")
        self.assertEqual(resp.status_code, 400)
        self.assertIn(".docx", resp.json()["detail"])

        resp = self._upload(b"anything", name="note.txt", content_type="text/plain")
        self.assertEqual(resp.status_code, 400)

    def test_rejects_invalid_zip_and_bad_package(self):
        resp = self._upload(b"not a zip file", name="broken.docx")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("不是有效的 .docx", resp.json()["detail"])

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("foo.txt", "x")
        resp = self._upload(buf.getvalue(), name="not-word.docx")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("不是有效的 Word .docx", resp.json()["detail"])

    def test_size_and_unzipped_limits(self):
        with override_settings(BLOGS_IMPORT_DOCX_MAX_MB=1):
            resp = self._upload(b"0" * (1024 * 1024 + 1), name="big.docx")
        self.assertEqual(resp.status_code, 413)
        self.assertIn("上限 1MB", resp.json()["detail"])

        with override_settings(BLOGS_IMPORT_DOCX_MAX_UNZIPPED_MB=1):
            data = _make_docx(
                _p("x"),
                media={"rId9": ("media/blob.bin", b"\x00" * (2 * 1024 * 1024))},
            )
            resp = self._upload(data, name="bomb.docx")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("解压后体积过大", resp.json()["detail"])

    def test_headings_and_paragraphs_mapping(self):
        body = (
            _p("文档标题", "Title")
            + _p("一级标题", "Heading1")
            + _p("二级标题", "Heading2")
            + _p("三级标题", "Heading3")
            + _p("正文段落")
        )
        resp = self._upload(_make_docx(body), name="notes.docx")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["warnings"], [])
        html = data["html"]
        self.assertIn("<h1>文档标题</h1>", html)
        self.assertIn("<h2>一级标题</h2>", html)
        self.assertIn("<h3>二级标题</h3>", html)
        self.assertIn("<h4>三级标题</h4>", html)
        self.assertIn("<p>正文段落</p>", html)

    def test_imports_images_to_drafts(self):
        media = {
            "rId5": ("media/a.png", _image_bytes("PNG")),
            "rId6": ("media/b.jpg", _image_bytes("JPEG", color=(20, 90, 200))),
        }
        body = _p("图文混排") + _image_p("rId5", 1) + _image_p("rId6", 2)
        resp = self._upload(_make_docx(body, media), name="我的笔记.docx")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["warnings"], [])
        html = data["html"]
        self.assertNotIn("data:image", html)
        urls = re.findall(r'<img[^>]*\bsrc="([^"]+)"', html)
        self.assertEqual(len(urls), 2)
        formats = set()
        for url in urls:
            self.assertTrue(url.startswith("/media/blogs/_drafts/"), url)
            name = unquote(url.rsplit("/", 1)[-1])
            self.assertTrue(name.startswith("我的笔记-"), name)
            target = self.drafts_dir / name
            self.assertTrue(target.is_file(), name)
            with Image.open(target) as im:
                formats.add(im.format)
        self.assertEqual(formats, {"PNG", "JPEG"})
        self.assertEqual(len(list(self.drafts_dir.iterdir())), 2)

    def test_skips_unsupported_and_corrupt_images(self):
        media = {
            "rId5": ("media/a.svg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"),
            "rId6": ("media/b.png", b"not-a-png"),
        }
        body = _p("前") + _image_p("rId5", 1) + _image_p("rId6", 2) + _p("后")
        resp = self._upload(_make_docx(body, media), name="skip.docx")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        html = data["html"]
        self.assertNotIn("<img", html)
        self.assertEqual(html.count(SKIPPED_IMAGE_PLACEHOLDER), 2)
        self.assertEqual(len(data["warnings"]), 2)
        self.assertTrue(any("SVG" in w for w in data["warnings"]))
        self.assertTrue(any("无法识别" in w for w in data["warnings"]))
        self.assertFalse(self.drafts_dir.exists())

    def test_metafile_formula_image_converted_to_png(self):
        media = {"rId5": ("media/formula.emf", b"fake-emf-data")}
        body = _p("公式：") + _image_p("rId5", 1)
        with mock.patch(
            "blog.docx_import._rasterize_metafile",
            return_value=_image_bytes("PNG", color=(10, 10, 10)),
        ) as raster:
            resp = self._upload(_make_docx(body, media), name="formula-img.docx")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["warnings"], [])
        html = data["html"]
        self.assertIn("<img", html)
        urls = re.findall(r'<img[^>]*\bsrc="([^"]+)"', html)
        self.assertEqual(len(urls), 1)
        url = urls[0]
        self.assertTrue(url.startswith("/media/blogs/_drafts/"))
        self.assertTrue(url.endswith(".png"), url)
        name = unquote(url.rsplit("/", 1)[-1])
        target = self.drafts_dir / name
        self.assertTrue(target.is_file())
        with Image.open(target) as im:
            self.assertEqual(im.format, "PNG")
        raster.assert_called_once()

    def test_metafile_formula_image_failure_warns(self):
        media = {"rId5": ("media/formula.wmf", b"fake-wmf-data")}
        body = _p("前") + _image_p("rId5", 1) + _p("后")
        with mock.patch("blog.docx_import._rasterize_metafile", return_value=None):
            resp = self._upload(_make_docx(body, media), name="formula-bad.docx")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertNotIn("<img", data["html"])
        self.assertEqual(data["html"].count(SKIPPED_IMAGE_PLACEHOLDER), 1)
        self.assertEqual(len(data["warnings"]), 1)
        self.assertIn("EMF / WMF", data["warnings"][0])
        self.assertFalse(self.drafts_dir.exists())

    def test_image_limit(self):
        media = {
            f"rId{5 + i}": (f"media/img{i}.png", _image_bytes("PNG", color=(i * 30, 60, 90)))
            for i in range(3)
        }
        body = _p("多图") + "".join(_image_p(f"rId{5 + i}", i + 1) for i in range(3))
        with override_settings(BLOGS_IMPORT_DOCX_MAX_IMAGES=2):
            resp = self._upload(_make_docx(body, media), name="many.docx")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["html"].count("<img"), 2)
        self.assertEqual(data["html"].count(SKIPPED_IMAGE_PLACEHOLDER), 1)
        self.assertEqual(len(data["warnings"]), 1)
        self.assertIn("2 张上限", data["warnings"][0])
        self.assertIn("1 张", data["warnings"][0])
        self.assertEqual(len(list(self.drafts_dir.iterdir())), 2)

    def test_empty_document_rejected(self):
        resp = self._upload(_make_docx("<w:p/>"), name="empty.docx")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("文档内容为空", resp.json()["detail"])
        self.assertFalse(self.drafts_dir.exists())

    def test_malformed_document_xml_returns_400(self):
        resp = self._upload(_make_docx("<w:p><w:r>"), name="bad.docx")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("文档解析失败", resp.json()["detail"])

    def test_numbered_heading_styles_keep_labels(self):
        body = (
            _para(_run("反向传播算法"), style="Heading1")
            + _para(_run("计算图"), style="Heading2")
            + _para(_run("1.2 已手写编号"), style="Heading2")
            + _para(_run("正文段落", sz=24))
        )
        resp = self._upload(
            _make_docx(body, numbering_xml=NUMBERING_XML), name="chapter.docx"
        )
        self.assertEqual(resp.status_code, 200)
        html = resp.json()["html"]
        self.assertIn("<h2>1 反向传播算法</h2>", html)
        self.assertIn("<h3>1.1 计算图</h3>", html)
        self.assertIn("<h3>1.2 已手写编号</h3>", html)
        self.assertIn("<p>正文段落</p>", html)
        self.assertNotIn("<ol", html)

    def test_numbered_visual_headings(self):
        body = (
            _para(_run("正文段落", sz=24))
            + _para(_run("反向传播算法", bold=True, sz=36))
            + _para(_run("计算图", bold=True, sz=28), num=("1", 1))
            + _para(_run("第一小节正文", sz=24), num=("1", 1))
        )
        resp = self._upload(
            _make_docx(body, numbering_xml=NUMBERING_XML), name="visual.docx"
        )
        self.assertEqual(resp.status_code, 200)
        html = resp.json()["html"]
        self.assertIn("<h2>反向传播算法</h2>", html)
        self.assertIn("<h3>1.1 计算图</h3>", html)
        self.assertIn("<p>1.2 第一小节正文</p>", html)
        self.assertNotIn("<ol", html)

    def test_plain_multilevel_number_is_paragraph_not_list(self):
        body = (
            _para(_run("正文段落", sz=24))
            + _para(_run("第一小节内容", sz=24), num=("1", 1))
            + _para(_run("列表项一"), num=("1", 0))
            + _para(_run("项目符号项"), num=("2", 0))
        )
        resp = self._upload(
            _make_docx(body, numbering_xml=NUMBERING_XML), name="plain.docx"
        )
        self.assertEqual(resp.status_code, 200)
        html = resp.json()["html"]
        self.assertIn("<p>1.1 第一小节内容</p>", html)
        self.assertNotIn("第一小节内容</li>", html)
        self.assertIn("<ol>", html)
        self.assertIn("<li>列表项一</li>", html)
        self.assertIn("<ul>", html)
        self.assertIn("<li>项目符号项</li>", html)

    def test_code_block_becomes_pre(self):
        body = (
            _para(_run("import torch", font="Consolas", sz=20), shading="F2F2F2")
            + _p("")
            + _para(_run("# 输入 x", font="Consolas", sz=20), shading="F2F2F2")
            + _para(_run("if x < 10:", font="Consolas", sz=20), shading="F2F2F2")
            + _para(_run("    print(x)", font="Consolas", sz=20), shading="F2F2F2")
            + _para(_run("正文段落", sz=24))
        )
        resp = self._upload(_make_docx(body), name="code.docx")
        self.assertEqual(resp.status_code, 200)
        html = resp.json()["html"]
        self.assertIn(
            "<pre><code>import torch\n\n# 输入 x\nif x &lt; 10:\n    print(x)</code></pre>",
            html,
        )
        self.assertNotIn("<h2>#", html)
        self.assertIn("<p>正文段落</p>", html)

    def test_custom_heading_and_code_styles(self):
        styles_xml = STYLES_XML.replace(
            "</w:styles>",
            (
                '<w:style w:type="paragraph" w:styleId="CnTitle1">'
                '<w:name w:val="一级标题"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="SecStyle">'
                '<w:name w:val="章节"/><w:pPr><w:outlineLvl w:val="1"/></w:pPr></w:style>'
                '<w:style w:type="paragraph" w:styleId="Derived">'
                '<w:name w:val="自定义小节"/><w:basedOn w:val="Heading2"/></w:style>'
                '<w:style w:type="paragraph" w:styleId="CodeBlock">'
                '<w:name w:val="Code Block"/></w:style>'
                "</w:styles>"
            ),
        )
        body = (
            _para(_run("一级标题示例"), style="CnTitle1")
            + _para(_run("章节内容"), style="SecStyle")
            + _para(_run("继承标题"), style="Derived")
            + _para(_run("x = 1"), style="CodeBlock")
            + _para(_run("y = 2"), style="CodeBlock")
            + _para(_run("正文段落", sz=24))
        )
        resp = self._upload(_make_docx(body, styles_xml=styles_xml), name="styles.docx")
        self.assertEqual(resp.status_code, 200)
        html = resp.json()["html"]
        self.assertIn("<h2>一级标题示例</h2>", html)
        self.assertIn("<h3>章节内容</h3>", html)
        self.assertIn("<h3>继承标题</h3>", html)
        self.assertIn("<pre><code>x = 1\ny = 2</code></pre>", html)
        self.assertIn("<p>正文段落</p>", html)

    def test_inline_formula_becomes_latex(self):
        math = (
            "<m:oMath>"
            '<m:r><m:t xml:space="preserve">z = x + y, </m:t></m:r>'
            "<m:f><m:num><m:r><m:t>∂z</m:t></m:r></m:num>"
            "<m:den><m:r><m:t>∂x</m:t></m:r></m:den></m:f>"
            '<m:r><m:t xml:space="preserve"> = 1, </m:t></m:r>'
            "<m:f><m:num><m:r><m:t>∂z</m:t></m:r></m:num>"
            "<m:den><m:r><m:t>∂y</m:t></m:r></m:den></m:f>"
            '<m:r><m:t xml:space="preserve"> = 1</m:t></m:r>'
            "</m:oMath>"
        )
        body = _para(_run("设 ") + math + _run("，则偏导数为 1。")) + _p("后续正文")
        resp = self._upload(_make_docx(body), name="formula.docx")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["warnings"], [])
        html = data["html"]
        self.assertIn(
            r"<p>设 $z = x + y, \frac{\partial z}{\partial x} = 1, "
            r"\frac{\partial z}{\partial y} = 1$，则偏导数为 1。</p>",
            html,
        )
        self.assertIn("<p>后续正文</p>", html)

    def test_display_formula_and_formula_only_document(self):
        math = (
            "<m:oMathPara><m:oMath>"
            "<m:f><m:num><m:r><m:t>a</m:t></m:r></m:num>"
            "<m:den><m:r><m:t>b</m:t></m:r></m:den></m:f>"
            "</m:oMath></m:oMathPara>"
        )
        resp = self._upload(_make_docx(_para(math)), name="display.docx")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["warnings"], [])
        self.assertIn(r"<p>$$\frac{a}{b}$$</p>", data["html"])

    def test_formula_in_heading_keeps_structure(self):
        body = (
            _para(
                _run("第")
                + "<m:oMath><m:r><m:t>x</m:t></m:r></m:oMath>"
                + _run("章"),
                style="Heading1",
            )
            + _p("正文")
        )
        resp = self._upload(_make_docx(body), name="heading-formula.docx")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["warnings"], [])
        html = resp.json()["html"]
        self.assertIn("<h2>第$x$章</h2>", html)
        self.assertIn("<p>正文</p>", html)

    def test_visual_heading_is_conservative(self):
        body = (
            _para(_run("正文段落一", sz=24))
            + _para(_run("正文段落二", sz=24))
            + _para(_run("正文段落三", sz=24))
            + _para(_run("正文段落四", sz=24))
            + _para(_run("深度学习", bold=True, sz=36))
            + _para(_run("加粗同号正文", bold=True, sz=24))
            + _para(
                _run(
                    "这是一段很长很长很长的加粗说明文字超过了四十个字符所以它不应该被当成"
                    "标题使用因为它带有句末标点。",
                    bold=True,
                    sz=36,
                )
            )
            + _para(_run("只是字号大并未加粗", sz=36))
        )
        resp = self._upload(_make_docx(body), name="visual.docx")
        self.assertEqual(resp.status_code, 200)
        html = resp.json()["html"]
        self.assertEqual(html.count("<h2>"), 1)
        self.assertIn("<h2>深度学习</h2>", html)
        self.assertIn("<p><strong>加粗同号正文</strong></p>", html)
        self.assertNotIn("<h2>这是一段", html)
        self.assertNotIn("<h2>只是字号", html)
