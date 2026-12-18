"""OMML（Word 原生公式）→ LaTeX 转换与 document.xml 预处理测试"""

import io
import zipfile

from django.test import SimpleTestCase
from lxml import etree

from blog.docx_math import M_NS, omml_to_latex, prepare_docx_math

NS = f'xmlns:m="{M_NS}"'


def _latex(inner: str) -> str:
    xml = f"<m:oMath {NS}>{inner}</m:oMath>"
    return omml_to_latex(etree.fromstring(xml.encode("utf-8")))


def _zip_xml(document_xml: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", document_xml)
    return buf.getvalue()


def _read_document(xml_bytes: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(xml_bytes)) as zf:
        return zf.read("word/document.xml")


class OmmlToLatexTests(SimpleTestCase):
    def test_fraction_and_unicode_partial(self):
        latex = _latex(
            '<m:r><m:t xml:space="preserve">z = x + y, </m:t></m:r>'
            "<m:f><m:num><m:r><m:t>∂z</m:t></m:r></m:num>"
            "<m:den><m:r><m:t>∂x</m:t></m:r></m:den></m:f>"
            '<m:r><m:t xml:space="preserve"> = 1</m:t></m:r>'
        )
        self.assertEqual(latex, r"z = x + y, \frac{\partial z}{\partial x} = 1")

    def test_fraction_types(self):
        self.assertEqual(
            _latex(
                '<m:f><m:fPr><m:type m:val="lin"/></m:fPr>'
                "<m:num><m:r><m:t>a</m:t></m:r></m:num>"
                "<m:den><m:r><m:t>b</m:t></m:r></m:den></m:f>"
            ),
            "a/b",
        )
        self.assertEqual(
            _latex(
                '<m:f><m:fPr><m:type m:val="noBar"/></m:fPr>'
                "<m:num><m:r><m:t>n</m:t></m:r></m:num>"
                "<m:den><m:r><m:t>k</m:t></m:r></m:den></m:f>"
            ),
            r"\binom{n}{k}",
        )

    def test_scripts(self):
        self.assertEqual(
            _latex(
                "<m:sSup><m:e><m:r><m:t>x</m:t></m:r></m:e>"
                "<m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup>"
            ),
            "x^{2}",
        )
        self.assertEqual(
            _latex(
                "<m:sSub><m:e><m:r><m:t>a</m:t></m:r></m:e>"
                "<m:sub><m:r><m:t>i</m:t></m:r></m:sub></m:sSub>"
            ),
            "a_{i}",
        )
        self.assertEqual(
            _latex(
                "<m:sSubSup><m:e><m:r><m:t>x</m:t></m:r></m:e>"
                "<m:sub><m:r><m:t>i</m:t></m:r></m:sub>"
                "<m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSubSup>"
            ),
            "x_{i}^{2}",
        )
        self.assertEqual(
            _latex(
                "<m:sPre><m:sub><m:r><m:t>a</m:t></m:r></m:sub>"
                "<m:sup><m:r><m:t>b</m:t></m:r></m:sup>"
                "<m:e><m:r><m:t>X</m:t></m:r></m:e></m:sPre>"
            ),
            "{}_{a}^{b}X",
        )

    def test_radicals(self):
        self.assertEqual(
            _latex(
                '<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr><m:deg/>'
                "<m:e><m:r><m:t>x</m:t></m:r></m:e></m:rad>"
            ),
            r"\sqrt{x}",
        )
        self.assertEqual(
            _latex(
                "<m:rad><m:deg><m:r><m:t>3</m:t></m:r></m:deg>"
                "<m:e><m:r><m:t>y</m:t></m:r></m:e></m:rad>"
            ),
            r"\sqrt[3]{y}",
        )

    def test_delimiters(self):
        self.assertEqual(
            _latex(
                '<m:d><m:dPr><m:begChr m:val="["/><m:endChr m:val="]"/></m:dPr>'
                "<m:e><m:r><m:t>a</m:t></m:r></m:e>"
                "<m:e><m:r><m:t>b</m:t></m:r></m:e></m:d>"
            ),
            r"\left[ a | b \right]",
        )
        self.assertEqual(
            _latex(
                '<m:d><m:dPr><m:begChr m:val="{"/><m:endChr m:val="}"/>'
                '<m:sepChr m:val=","/></m:dPr>'
                "<m:e><m:r><m:t>x</m:t></m:r></m:e></m:d>"
            ),
            r"\left\{ x \right\}",
        )
        self.assertEqual(
            _latex(
                '<m:d><m:dPr><m:begChr m:val=""/><m:endChr m:val=""/></m:dPr>'
                "<m:e><m:r><m:t>x</m:t></m:r></m:e></m:d>"
            ),
            r"\left. x \right.",
        )

    def test_nary(self):
        self.assertEqual(
            _latex(
                '<m:nary><m:naryPr><m:chr m:val="∑"/><m:limLoc m:val="undOvr"/></m:naryPr>'
                "<m:sub><m:r><m:t>i=1</m:t></m:r></m:sub>"
                "<m:sup><m:r><m:t>n</m:t></m:r></m:sup>"
                "<m:e><m:r><m:t>x</m:t></m:r></m:e></m:nary>"
            ),
            r"\sum\limits_{i=1}^{n} x",
        )
        self.assertEqual(
            _latex(
                '<m:nary><m:naryPr><m:chr m:val="∫"/>'
                '<m:subHide m:val="1"/><m:supHide m:val="1"/></m:naryPr>'
                "<m:sub/><m:sup/><m:e><m:r><m:t>f</m:t></m:r></m:e></m:nary>"
            ),
            r"\int f",
        )

    def test_functions_and_limits(self):
        self.assertEqual(
            _latex(
                "<m:func><m:fName><m:r><m:t>sin</m:t></m:r></m:fName>"
                "<m:e><m:r><m:t>θ</m:t></m:r></m:e></m:func>"
            ),
            r"\sin \theta",
        )
        self.assertEqual(
            _latex(
                "<m:func><m:fName><m:r><m:t>softmax</m:t></m:r></m:fName>"
                "<m:e><m:r><m:t>z</m:t></m:r></m:e></m:func>"
            ),
            r"\operatorname{softmax} z",
        )
        self.assertEqual(
            _latex(
                "<m:limLow><m:e><m:r><m:t>lim</m:t></m:r></m:e>"
                "<m:lim><m:r><m:t>x→0</m:t></m:r></m:lim></m:limLow>"
            ),
            r"\lim_{x\to 0}",
        )

    def test_accents_and_bars(self):
        self.assertEqual(
            _latex(
                '<m:acc><m:accPr><m:chr m:val="\u0302"/></m:accPr>'
                "<m:e><m:r><m:t>a</m:t></m:r></m:e></m:acc>"
            ),
            r"\hat{a}",
        )
        self.assertEqual(
            _latex(
                "<m:bar><m:barPr><m:pos m:val=\"top\"/></m:barPr>"
                "<m:e><m:r><m:t>x</m:t></m:r></m:e></m:bar>"
            ),
            r"\overline{x}",
        )
        self.assertEqual(
            _latex(
                "<m:bar><m:barPr><m:pos m:val=\"bot\"/></m:barPr>"
                "<m:e><m:r><m:t>x</m:t></m:r></m:e></m:bar>"
            ),
            r"\underline{x}",
        )

    def test_matrix_and_equation_array(self):
        self.assertEqual(
            _latex(
                "<m:m>"
                "<m:mr><m:e><m:r><m:t>a</m:t></m:r></m:e>"
                "<m:e><m:r><m:t>b</m:t></m:r></m:e></m:mr>"
                "<m:mr><m:e><m:r><m:t>c</m:t></m:r></m:e>"
                "<m:e><m:r><m:t>d</m:t></m:r></m:e></m:mr>"
                "</m:m>"
            ),
            r"\begin{matrix} a & b \\ c & d \end{matrix}",
        )
        self.assertEqual(
            _latex(
                "<m:eqArr><m:e><m:r><m:t>x=1</m:t></m:r></m:e>"
                "<m:e><m:r><m:t>y=2</m:t></m:r></m:e></m:eqArr>"
            ),
            r"\begin{aligned} x=1 \\ y=2 \end{aligned}",
        )

    def test_text_mode_and_unicode_symbols(self):
        self.assertEqual(
            _latex("<m:r><m:rPr><m:nor/></m:rPr><m:t>当 x &gt; 0 时</m:t></m:r>"),
            r"\text{当 x > 0 时}",
        )
        self.assertEqual(
            _latex("<m:r><m:t>α≤β≠∞</m:t></m:r>"),
            r"\alpha \le \beta \ne \infty",
        )
        self.assertEqual(
            _latex(
                "<m:r><m:rPr><m:sty m:val=\"b\"/></m:rPr><m:t>x</m:t></m:r>"
                "<m:r><m:rPr><m:sty m:val=\"p\"/></m:rPr><m:t>d</m:t></m:r>"
            ),
            r"\mathbf{x}\mathrm{d}",
        )


class PrepareDocxMathTests(SimpleTestCase):
    def test_replaces_inline_and_display_math(self):
        document_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            f'xmlns:m="{M_NS}"><w:body><w:p>'
            "<w:r><w:t>公式</w:t></w:r>"
            "<m:oMath><m:sSup><m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "<m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup></m:oMath>"
            "</w:p>"
            "<w:p><m:oMathPara><m:oMath><m:f>"
            "<m:num><m:r><m:t>a</m:t></m:r></m:num>"
            "<m:den><m:r><m:t>b</m:t></m:r></m:den></m:f></m:oMath></m:oMathPara></w:p>"
            "</w:body></w:document>"
        )
        result = prepare_docx_math(_zip_xml(document_xml))
        self.assertEqual(result.formula_count, 2)
        self.assertEqual(result.warnings, [])
        new_xml = _read_document(result.data).decode("utf-8")
        self.assertIn("公式", new_xml)
        self.assertIn("$x^{2}$", new_xml)
        self.assertIn("$$\\frac{a}{b}$$", new_xml)
        self.assertNotIn("oMath", new_xml)

    def test_no_math_returns_original_bytes(self):
        document_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>普通正文</w:t></w:r></w:p></w:body></w:document>"
        )
        data = _zip_xml(document_xml)
        result = prepare_docx_math(data)
        self.assertEqual(result.data, data)
        self.assertEqual(result.formula_count, 0)
        self.assertEqual(result.warnings, [])

    def test_malformed_xml_returns_original_bytes(self):
        data = _zip_xml("<w:document><w:p>")
        result = prepare_docx_math(data)
        self.assertEqual(result.data, data)
        self.assertEqual(result.formula_count, 0)

    def test_alternate_content_prefers_choice_math(self):
        document_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            f'xmlns:m="{M_NS}" '
            'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"><w:body><w:p>'
            "<mc:AlternateContent><mc:Choice Requires=\"m\">"
            "<m:oMath><m:r><m:t>y</m:t></m:r></m:oMath>"
            "</mc:Choice><mc:Fallback><w:r><w:t>fallback</w:t></w:r></mc:Fallback>"
            "</mc:AlternateContent></w:p></w:body></w:document>"
        )
        result = prepare_docx_math(_zip_xml(document_xml))
        self.assertEqual(result.formula_count, 1)
        new_xml = _read_document(result.data).decode("utf-8")
        self.assertIn("$y$", new_xml)
        self.assertNotIn("fallback", new_xml)
        self.assertNotIn("AlternateContent", new_xml)
