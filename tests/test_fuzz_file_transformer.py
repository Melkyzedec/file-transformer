# SPDX-FileCopyrightText: 2026 Melkyzedec
# SPDX-License-Identifier: AGPL-3.0-only

"""Fuzzing déterministe des entrées des détecteurs et convertisseurs."""

import random
import string
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "src" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import format_detector  # noqa: E402
from converters.image_converter import (  # noqa: E402
    _extract_jxl_codestream,
    _parse_svg_safely,
    _svg_intrinsic_size,
)
from converters.options import parse_keep_aspect_ratio, parse_quality  # noqa: E402

try:
    from hypothesis import given, settings, strategies as st

    HAS_HYPOTHESIS = True
except ImportError:
    HAS_HYPOTHESIS = False


class DeterministicFuzzTests(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(20261129)  # noqa: S311

    def test_format_detector_hostile_paths_return_consistent_records(self):
        alphabet = string.ascii_letters + string.digits + " ._-/\\..é漢字"
        names = [
            "", ".", "..", "CANARY_TEST_file.tar.gz", "CANARY_TEST_file.",
            "CANARY_TEST_ CON ", "CANARY_TEST_NUL.txt", "CANARY_TEST_é漢字.svg",
            "CANARY_TEST_../../Windows/CON", "CANARY_TEST_image.PNG",
        ]
        names.extend(
            "CANARY_TEST_" + "".join(
                self.rng.choice(alphabet) for _ in range(self.rng.randrange(0, 48))
            )
            for _ in range(240)
        )
        required = {
            "format", "label", "ext", "mime", "category", "supported",
            "method", "declared_ext", "mismatch",
        }
        for name in names:
            with self.subTest(name=name):
                record = format_detector.detect(name)
                self.assertIsInstance(record, dict)
                self.assertTrue(required.issubset(record))
                self.assertTrue(record["format"] is None or isinstance(record["format"], str))
                self.assertIsInstance(record["label"], str)
                self.assertIsInstance(record["ext"], str)
                self.assertIsInstance(record["mime"], str)
                self.assertIn(record["category"], {"image", "document", "unknown"})
                self.assertIsInstance(record["supported"], bool)
                self.assertIn(record["method"], {"signature", "content", "extension", "unknown"})
                self.assertIsInstance(record["declared_ext"], str)
                self.assertIsInstance(record["mismatch"], bool)

    def test_conversion_options_reject_invalid_values_without_unexpected_errors(self):
        values = [
            None, "", "invalid", -1, 0, 1, 100, 101, 100000,
            float("nan"), float("inf"), float("-inf"), True, False,
            {}, {"nested": [None, -1, "CANARY_TEST_"]}, [],
        ]
        for _ in range(240):
            options = {
                "quality": self.rng.choice(values),
                "keep_aspect_ratio": self.rng.choice(values),
            }
            with self.subTest(options=options):
                try:
                    quality = parse_quality(options)
                except ValueError:
                    pass
                else:
                    self.assertIsInstance(quality, int)
                    self.assertFalse(isinstance(quality, bool))
                    self.assertGreaterEqual(quality, 1)
                    self.assertLessEqual(quality, 100)

                try:
                    keep_aspect = parse_keep_aspect_ratio(options)
                except ValueError:
                    pass
                else:
                    self.assertIsInstance(keep_aspect, bool)

    def test_svg_parser_handles_forbidden_and_malformed_inputs(self):
        forbidden = [
            "<!DOCTYPE svg [<!ENTITY x 'CANARY_TEST_'>]><svg>&x;</svg>",
            "<!ENTITY x SYSTEM 'file:///CANARY_TEST_'><svg/>",
            "<!   doctype svg><svg/>",
            "<!\tEnTiTy x 'CANARY_TEST_'><svg/>",
        ]
        for payload in forbidden:
            with self.subTest(payload=payload):
                with self.assertRaisesRegex(ValueError, "SVG non autorisé : DOCTYPE/ENTITY interdit"):
                    _parse_svg_safely(payload)

        alphabet = string.printable + "é漢字\x00\ud800"
        payloads = ["<svg", "<svg>", "\x00\xffCANARY_TEST_", "<svg>漢字</svg>"]
        payloads.extend(
            "".join(self.rng.choice(alphabet) for _ in range(self.rng.randrange(0, 128)))
            for _ in range(220)
        )
        payloads.extend([b"\x00\xffCANARY_TEST_", b"<svg>"])
        for payload in payloads:
            with self.subTest(payload=repr(payload[:80])):
                try:
                    _parse_svg_safely(payload)
                except (ValueError, ET.ParseError):
                    continue

    def test_jxl_codestream_parser_handles_random_and_malformed_buffers(self):
        buffers = [
            b"", b"\xff\x0a", b"\x00\x00\x00\x0cJXL \r\n\x87\n",
            b"\x00\x00\x00\x0cJXL \r\n\x87\n\x00\x00\x00\x08jxlc",
        ]
        buffers.extend(
            self.rng.randbytes(self.rng.randrange(0, 513))
            for _ in range(240)
        )
        signature = b"\x00\x00\x00\x0cJXL \r\n\x87\n"
        for _ in range(40):
            box_type = self.rng.choice([b"jxlc", b"jxlp", b"junk"])
            body = self.rng.randbytes(self.rng.randrange(0, 33))
            declared_size = self.rng.choice([0, 1, 7, 8 + len(body), 0xFFFFFFFF])
            buffers.append(signature + declared_size.to_bytes(4, "big") + box_type + body)

        for data in buffers:
            with self.subTest(size=len(data), prefix=data[:16]):
                try:
                    result = _extract_jxl_codestream(data)
                except ValueError:
                    continue
                self.assertIsInstance(result, bytes)


if HAS_HYPOTHESIS:
    class HypothesisInputTests(unittest.TestCase):
        @settings(max_examples=120, deadline=None, derandomize=True)
        @given(st.text())
        def test_svg_helpers_accept_only_valid_results_or_expected_parse_errors(self, text):
            try:
                _parse_svg_safely(text)
            except (ValueError, ET.ParseError):
                pass
            try:
                size = _svg_intrinsic_size(text)
            except (ValueError, ET.ParseError):
                return
            self.assertTrue(size is None or (
                isinstance(size, tuple)
                and len(size) == 2
                and all(isinstance(value, float) for value in size)
            ))

        @settings(max_examples=120, deadline=None, derandomize=True)
        @given(st.binary(max_size=512))
        def test_jxl_binary_parser_returns_bytes_or_value_error(self, data):
            try:
                result = _extract_jxl_codestream(data)
            except ValueError:
                return
            self.assertIsInstance(result, bytes)
