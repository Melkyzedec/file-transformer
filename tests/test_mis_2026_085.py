# SPDX-FileCopyrightText: 2026 Melkyzedec
# SPDX-License-Identifier: AGPL-3.0-only

import base64
import gzip
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

import docx
from PIL import Image

from securite_outils import DocumentConverter, GREEN, _save_solid_png, _solid_png_data_uri, _TempCase
import app_api
from converters.image_converter import ImageConverter
import format_detector


class TestAuditMIS2026085(_TempCase):
    def test_01_conversion_stages_outside_destination(self):
        source = self.root / "CANARY_TEST_source.txt"
        source.write_text("CANARY_TEST_", encoding="utf-8")
        with mock.patch.object(DocumentConverter, "convert", wraps=DocumentConverter.convert) as convert:
            result = self.convert(source, "md")
        self.assertTrue(result["success"], result.get("error"))
        staged = Path(convert.call_args.args[1])
        self.assertFalse(staged.is_relative_to(self.out_dir))

    def test_01_destination_rejects_reparse_parent(self):
        source = self.root / "CANARY_TEST_source.txt"
        source.write_text("CANARY_TEST_", encoding="utf-8")
        with mock.patch.object(self.api, "_is_link", side_effect=lambda path: Path(path) == self.root):
            with mock.patch.object(DocumentConverter, "convert", wraps=DocumentConverter.convert) as convert:
                result = self.convert(source, "md")
        self.assertFalse(result["success"])
        convert.assert_not_called()
        self.assertEqual(list(self.out_dir.iterdir()), [])

    def test_01_publication_handles_a_concurrent_name_collision(self):
        source = self.root / "CANARY_TEST_source.txt"
        source.write_text("CANARY_TEST_new", encoding="utf-8")
        existing = self.out_dir / "CANARY_TEST_source_converted.md"

        def reserve(directory, name):
            if name == existing.name:
                existing.write_text("CANARY_TEST_existing", encoding="utf-8")
            return create(directory, name)

        create = app_api.create_output
        with mock.patch.object(app_api, "create_output", side_effect=reserve):
            result = self.convert(source, "md")
        self.assertTrue(result["success"], result.get("error"))
        self.assertEqual(existing.read_text(encoding="utf-8"), "CANARY_TEST_existing")
        self.assertEqual(result["output_name"], "CANARY_TEST_source_converted_2.md")

    def test_01_publication_removes_its_output_on_copy_failure(self):
        source = self.root / "CANARY_TEST_source.txt"
        source.write_text("CANARY_TEST_", encoding="utf-8")
        with mock.patch.object(app_api.shutil, "copyfileobj", side_effect=OSError("CANARY_TEST_")):
            result = self.convert(source, "md")
        self.assertFalse(result["success"])
        self.assertEqual(list(self.out_dir.iterdir()), [])

    def test_02_detector_rejects_postscript_signature_with_raster_extension(self):
        source = self.root / "CANARY_TEST_image.png"
        source.write_bytes(b"\xc5\xd0\xd3\xc6CANARY_TEST_")
        with mock.patch.object(Image, "open") as pillow_open:
            result = self.convert(source, "jpg")
        self.assertFalse(result["success"])
        self.assertIn("EPS", result["error"])
        pillow_open.assert_not_called()

    def test_02_pillow_only_opens_supported_codecs(self):
        source = _save_solid_png(self.root / "CANARY_TEST_image.png", GREEN)
        with mock.patch.object(Image, "open", wraps=Image.open) as pillow_open:
            result = self.convert(source, "jpg")
        self.assertTrue(result["success"], result.get("error"))
        formats = pillow_open.call_args.kwargs.get("formats")
        self.assertIsNotNone(formats)
        self.assertIn("PNG", formats)
        self.assertNotIn("EPS", formats)

    def test_02_pdf_refuses_invalid_inline_raster_before_pillow(self):
        # Inert bytes with a raster MIME type, with Pillow instrumented.
        data = base64.b64encode(b"CANARY_TEST_").decode("ascii")
        source = self.root / "CANARY_TEST_inline.html"
        source.write_text(f'<html><body>CANARY_TEST_<img src="data:image/png;base64,{data}">'
                          '</body></html>', encoding="utf-8")
        with mock.patch.object(Image, "open", wraps=Image.open) as pillow_open:
            result = self.convert(source, "pdf")
        self.assertTrue(result["success"], result.get("error"))
        pillow_open.assert_not_called()

    def test_03_svg_only_keeps_embedded_rasters_matching_the_mime(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><title>CANARY_TEST_</title></svg>'
        inputs = [
            ("image/svg+xml", svg),
            ("image/svg+xml", gzip.compress(svg)),
            ("image/png", gzip.compress(svg)),
        ]
        good = _solid_png_data_uri(GREEN)
        images = [f'<image href="data:{mime};base64,{base64.b64encode(data).decode()}"/>'
                  for mime, data in inputs]
        images.append(f'<image href="{good}"/>')
        outer = '<svg xmlns="http://www.w3.org/2000/svg">' + ''.join(images) + '</svg>'
        filtered = ElementTree.fromstring(ImageConverter._strip_external_svg_references(outer))
        self.assertEqual([image.get("href") for image in filtered], [None, None, None, good])

    def test_04_docx_counts_repeated_text_before_expanding_rows(self):
        source = self.root / "CANARY_TEST_table.docx"
        document = docx.Document()
        table = document.add_table(rows=2, cols=3)
        table.cell(0, 0).merge(table.cell(1, 2)).text = "CANARY_TEST_"
        document.save(source)
        with mock.patch.object(DocumentConverter, "MAX_DOCX_TEXT_CHARS", 60, create=True):
            result = self.convert(source, "txt")
        self.assertFalse(result["success"])
        self.assertIn("texte cumulé", result["error"])
        self.assertEqual(list(self.out_dir.iterdir()), [])
        self.assertTrue(self.convert(source, "txt")["success"])

    def test_05_detector_checks_zip_and_zip64_before_zipfile(self):
        for zip64 in (False, True):
            with self.subTest(zip64=zip64):
                source = self.root / f"CANARY_TEST_{zip64}.docx"
                with mock.patch.object(zipfile, "ZIP64_LIMIT", 1 if zip64 else zipfile.ZIP64_LIMIT):
                    with zipfile.ZipFile(source, "w") as archive:
                        archive.writestr("word/CANARY_TEST_1", "CANARY_TEST_")
                        archive.writestr("word/CANARY_TEST_2", "CANARY_TEST_")
                self.assertEqual(format_detector.detect(str(source))["format"], "docx")
                for limit, value in (("MAX_ZIP_ENTRIES", 1), ("MAX_ZIP_DIRECTORY_BYTES", 64)):
                    with mock.patch.object(format_detector, limit, value, create=True):
                        with mock.patch.object(zipfile, "ZipFile", wraps=zipfile.ZipFile) as reader:
                            result = format_detector.detect(str(source))
                    self.assertEqual(result["format"], "zip")
                    reader.assert_not_called()

    def test_06_markdown_html_exports_data_only_image_policy(self):
        source = self.root / "CANARY_TEST_image.md"
        source.write_text("# CANARY_TEST_\n\n"
                          "![CANARY_TEST_](https://image.example.test/CANARY_TEST_.png)",
                          encoding="utf-8")
        result = self.convert(source, "html")
        self.assertTrue(result["success"], result.get("error"))
        exported = Path(result["output_path"]).read_text(encoding="utf-8")
        self.assertIn('<meta http-equiv="Content-Security-Policy" content="img-src data:">', exported)


if __name__ == "__main__":
    unittest.main()
