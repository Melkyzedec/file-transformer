# SPDX-FileCopyrightText: 2026 Melkyzedec
# SPDX-License-Identifier: AGPL-3.0-only

"""Durcissement QA v12 : un test par correctif (V1 à V7, V9, V10, L1, L2, L4).

Données exclusivement fictives (CANARY_TEST_). Aucun appel réseau.
"""

import hashlib
import json
import re
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import docx
import imagecodecs
import numpy as np
import resvg_py
from docx.oxml.ns import qn
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))

from securite_outils import REPO_ROOT, _TempCase, _active_html_findings  # noqa: E402

import app_api  # noqa: E402
import format_detector  # noqa: E402
from converters.image_converter import ImageConverter  # noqa: E402

BAT = REPO_ROOT / "Lancer File Transformer.bat"


class TestV1BombeGridSpan(_TempCase):

    def _docx(self, span, rows=1) -> Path:
        document = docx.Document()
        table = document.add_table(rows=rows, cols=1)
        for row in table.rows:
            tc_pr = row.cells[0]._tc.get_or_add_tcPr()
            grid_span = tc_pr.makeelement(qn("w:gridSpan"), {qn("w:val"): str(span)})
            tc_pr.append(grid_span)
        path = self.root / "CANARY_TEST_grille.docx"
        document.save(path)
        return path

    def test_tableau_au_dela_du_plafond_refuse_sans_iterer_les_cellules(self):
        for label, span, rows in (("un seul span", 100_001, 1), ("somme des spans", 30_000, 4)):
            with self.subTest(label):
                path = self._docx(span, rows)
                with mock.patch("docx.table._Row.cells", new_callable=mock.PropertyMock,
                                return_value=()) as cells:
                    res = self.convert(path, "txt")
                self.assertFalse(res["success"], msg="Tableau hors plafond accepté")
                self.assertIn("tableau", res["error"])
                cells.assert_not_called()

    def test_fusion_ordinaire_toujours_convertie(self):
        res = self.convert(self._docx(3, 2), "txt")
        self.assertTrue(res["success"], msg=res.get("error"))


class TestV2JxlAnime(_TempCase):

    def _animation(self) -> Path:
        frames = np.zeros((3, 24, 32, 3), dtype=np.uint8)
        frames[0, :, :] = (0, 255, 0)
        frames[1:, :, :] = (255, 0, 0)
        path = self.root / "CANARY_TEST_anime.jxl"
        path.write_bytes(imagecodecs.jpegxl_encode(frames, photometric="rgb", lossless=True))
        return path

    def _assert_first_frame_only(self, extra=None):
        path = self._animation()
        with mock.patch("imagecodecs.jpegxl_decode", wraps=imagecodecs.jpegxl_decode) as spy:
            if extra:
                with extra:
                    res = self.convert(path, "png")
            else:
                res = self.convert(path, "png")
        self.assertTrue(res["success"], msg=res.get("error"))
        self.assertTrue(spy.call_args_list)
        for call in spy.call_args_list:
            self.assertEqual(call.kwargs.get("index"), 0, msg="Décodage de toutes les images")
        with Image.open(res["output_path"]) as img:
            self.assertEqual(img.size, (32, 24))
            self.assertEqual(img.convert("RGB").getpixel((5, 5)), (0, 255, 0))

    def test_seule_la_premiere_image_est_decodee(self):
        self._assert_first_frame_only()

    def test_seule_la_premiere_image_est_decodee_en_repli(self):
        real_open = Image.open

        def fail_on_jxl(fp, *args, **kwargs):
            if str(fp).endswith(".jxl"):
                raise OSError("CANARY_TEST_")
            return real_open(fp, *args, **kwargs)

        self._assert_first_frame_only(
            mock.patch("converters.image_converter.Image.open", side_effect=fail_on_jxl))

    def test_animation_hors_plafond_refusee_sans_decodage(self):
        path = self._animation()
        with mock.patch.object(Image, "MAX_IMAGE_PIXELS", 100), \
                mock.patch("imagecodecs.jpegxl_decode", wraps=imagecodecs.jpegxl_decode) as spy:
            res = self.convert(path, "png")
        self.assertFalse(res["success"])
        spy.assert_not_called()


class TestV3SvgDimensionsAvantRendu(_TempCase):

    def _svg(self, attributes, body="") -> Path:
        path = self.root / "CANARY_TEST_dessin.svg"
        path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" {attributes}>{body}</svg>',
                        encoding="utf-8")
        return path

    def test_dimensions_fois_zoom_refusees_avant_rendu(self):
        cases = {
            "pixels": ('width="100000" height="100000"', ""),
            "zoom": ('width="9000" height="9000"', ""),  # x 150/72
            "viewBox seul": ('viewBox="0 0 1e6 1e6"', ""),
            "pourcentage": ('width="100000%" height="100%" viewBox="0 0 100 100"', ""),
            "unités physiques": ('width="500in" height="500in"', ""),
            "em agrandi": ('width="100em" height="100em" font-size="5000"', ""),
            "sans dimensions": ("", '<rect width="100000" height="100000"/>'),
        }
        for label, (attributes, body) in cases.items():
            with self.subTest(label):
                path = self._svg(attributes, body)
                with mock.patch("converters.image_converter.resvg_py.svg_to_bytes") as render:
                    res = self.convert(path, "png")
                self.assertFalse(res["success"])
                render.assert_not_called()
                self.assertIn("SVG", res["error"])

    def test_dessins_ordinaires_toujours_rendus(self):
        for attributes in ('width="40" height="20"', 'width="40px" height="20px"', 'viewBox="0 0 40 20"',
                           'width="1em" height="1em" viewBox="0 0 40 40"',
                           'width="100%" height="100%" viewBox="0,0,40,20"'):
            with self.subTest(attributes):
                with mock.patch("converters.image_converter.resvg_py.svg_to_bytes",
                                wraps=resvg_py.svg_to_bytes) as render:
                    res = self.convert(self._svg(attributes, '<rect width="5" height="5"/>'), "png")
                self.assertTrue(res["success"], msg=res.get("error"))
                render.assert_called_once()
        # Unités physiques (mm) : calculées exactement avant resvg (qui les refuse sans DPI explicite).
        from converters.image_converter import _svg_intrinsic_size
        w_mm, h_mm = _svg_intrinsic_size('<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="5mm"/>')
        self.assertAlmostEqual(w_mm, 10 * 96 / 25.4, places=3)
        self.assertAlmostEqual(h_mm, 5 * 96 / 25.4, places=3)


class TestV4MarkdownSansAttrList(_TempCase):

    def test_bloc_d_attributs_ne_cree_aucun_onclick(self):
        source = (
            '# CANARY_TEST_ titre { .a onclick="alert(1)" }\n\n'
            'Paragraphe\n{ .a onclick="alert(1)" }\n\n'
            '[lien](https://example.test){ .a onclick="alert(1)" }\n\n'
            '``` { .python onclick="alert(1)" }\nx = 1\n```\n\n'
            '| a |\n|---|\n| b |\n\nterme\n:   définition\n'
        )
        path = self.root / "CANARY_TEST_attributs.md"
        path.write_text(source, encoding="utf-8")
        import markdown
        with mock.patch("converters.document_converter.markdown.markdown", wraps=markdown.markdown) as spy:
            res = self.convert(path, "html")
        self.assertTrue(res["success"], msg=res.get("error"))
        extensions = spy.call_args.kwargs["extensions"]
        self.assertNotIn("extra", extensions)
        self.assertNotIn("attr_list", extensions)
        output = Path(res["output_path"]).read_text(encoding="utf-8")
        csp_meta = '<meta http-equiv="Content-Security-Policy" content="img-src data:">'
        self.assertIn(csp_meta, output)
        output = output.replace(csp_meta, "", 1)
        self.assertEqual(_active_html_findings(output), [])
        self.assertNotIn('class="a"', output)
        self.assertIn("<table>", output)
        self.assertIn("<dl>", output)


class TestV5FichierCorrompuIsole(_TempCase):

    def _zip(self, name) -> Path:
        path = self.root / name
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("CANARY_TEST_é.txt", "CANARY_TEST_")
        return path

    def _good(self) -> Path:
        path = self.root / "CANARY_TEST_bon.txt"
        path.write_text("CANARY_TEST_ texte", encoding="utf-8")
        return path

    def test_zip_aux_noms_non_utf8(self):
        path = self._zip("CANARY_TEST_noms.zip")
        path.write_bytes(path.read_bytes().replace("é".encode("utf-8"), b"\xff\xfe"))
        self.assertEqual(format_detector.detect(str(path))["format"], "zip")

    def test_zip_de_version_non_prise_en_charge(self):
        path = self._zip("CANARY_TEST_version.zip")
        data = bytearray(path.read_bytes())
        central = data.index(b"PK\x01\x02")
        data[central + 6] = 99  # version requise pour extraire
        path.write_bytes(bytes(data))
        self.assertEqual(format_detector.detect(str(path))["format"], "zip")

    def test_json_trop_profond(self):
        path = self.root / "CANARY_TEST_profond.json"
        path.write_text("[" * 200_000 + "]" * 200_000, encoding="utf-8")
        self.assertIsNotNone(format_detector.detect(str(path))["format"])

    def test_un_fichier_en_erreur_ne_casse_pas_le_lot(self):
        good = self._good()
        bad = self.root / "CANARY_TEST_mauvais.txt"
        bad.write_text("CANARY_TEST_", encoding="utf-8")
        real_detect = format_detector.detect
        for error in (UnicodeDecodeError("utf-8", b"\xff", 0, 1, "CANARY_TEST_"),
                      NotImplementedError("CANARY_TEST_"), RecursionError("CANARY_TEST_")):
            with self.subTest(type(error).__name__):
                def detect(path, error=error):
                    if path == str(bad):
                        raise error
                    return real_detect(path)

                with mock.patch("app_api.format_detector.detect", side_effect=detect):
                    payload = self.api._analyze_paths([str(bad), str(good)])
                self.assertEqual([f["name"] for f in payload["files"]], [good.name])
                self.assertEqual(payload["ignored"], [{"name": bad.name, "reason": "invalid"}])


class TestV6V7OrientationEt16Bits(_TempCase):

    def test_orientation_exif_conservee(self):
        img = Image.new("RGB", (40, 20), (30, 160, 90))
        exif = Image.Exif()
        exif[0x0112] = 6  # rotation de 90°
        path = self.root / "CANARY_TEST_photo.jpg"
        img.save(path, format="JPEG", exif=exif)
        for target in ("png", "jpg", "webp"):
            with self.subTest(target):
                res = self.convert(path, target)
                self.assertTrue(res["success"], msg=res.get("error"))
                with Image.open(res["output_path"]) as out:
                    self.assertEqual(out.size, (20, 40))
                    self.assertIn(out.getexif().get(0x0112), (None, 1))

    def test_image_16_bits_ramenee_sur_8_bits(self):
        path = self.root / "CANARY_TEST_16bits.png"
        Image.fromarray(np.full((10, 12), 0x4000, dtype=np.uint16)).save(path)
        with Image.open(path) as img:
            self.assertTrue(img.mode.startswith("I;16"), msg=img.mode)
        for target in ("png", "jpg", "bmp"):
            with self.subTest(target):
                res = self.convert(path, target)
                self.assertTrue(res["success"], msg=res.get("error"))
                with Image.open(res["output_path"]) as out:
                    for channel in out.convert("RGB").getpixel((5, 5)):
                        self.assertAlmostEqual(channel, 0x40, delta=2)


class TestV10L2PublicationEtJonctions(_TempCase):

    def _source(self) -> Path:
        path = self.root / "CANARY_TEST_source.txt"
        path.write_text("CANARY_TEST_", encoding="utf-8")
        return path

    def test_nettoyage_temporaire_tolerant(self):
        with mock.patch("app_api.TemporaryDirectory", wraps=app_api.TemporaryDirectory) as spy:
            res = self.convert(self._source(), "md")
        self.assertTrue(res["success"], msg=res.get("error"))
        self.assertIs(spy.call_args.kwargs.get("ignore_cleanup_errors"), True)

    def test_renommage_reessaye_apres_permission_error(self):
        source = self._source()
        target = self.root / "CANARY_TEST_cible.txt"
        real_rename = Path.rename
        attempts = []

        def flaky(self_path, destination):
            attempts.append(destination)
            if len(attempts) < 3:
                raise PermissionError(13, "CANARY_TEST_ verrou antivirus")
            return real_rename(self_path, destination)

        with mock.patch.object(Path, "rename", flaky), mock.patch("app_api.time.sleep") as sleep:
            app_api.AppAPI._with_permission_retry(source.rename, target)
        self.assertEqual(len(attempts), 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertTrue(target.is_file())

    def test_renommage_abandonne_apres_un_nombre_borne_d_essais(self):
        error = PermissionError(13, "CANARY_TEST_")
        with mock.patch.object(Path, "rename", side_effect=error) as rename, \
                mock.patch("app_api.time.sleep"):
            with self.assertRaises(PermissionError):
                app_api.AppAPI._with_permission_retry(self._source().rename, self.root / "CANARY_TEST_x")
        self.assertGreater(rename.call_count, 1)
        self.assertLessEqual(rename.call_count, 10)

    def test_jonctions_refusees(self):
        source = self._source()

        def only(expected):
            return mock.patch("app_api.os.path.isjunction", create=True,
                              side_effect=lambda p: str(p) == str(expected))

        with only(source):
            self.assertEqual(self.api._analyze_paths([str(source)])["ignored"],
                             [{"name": source.name, "reason": "shortcut"}])
            self.assertIsNone(self.api.detect_format(str(source)))
            self.assertFalse(self.convert(source, "md")["success"])
        with only(self.out_dir):
            self.assertFalse(self.convert(source, "md")["success"])
        self.assertEqual(list(self.out_dir.iterdir()), [])


class TestV9L1Lanceur(_TempCase):

    def setUp(self):
        super().setUp()
        self.bat = BAT.read_text(encoding="utf-8")

    def test_dossier_courant_exclu_et_python_isole(self):
        self.assertIn('set "NoDefaultCurrentDirectoryInExePath=1"', self.bat)
        calls = [line for line in self.bat.splitlines() if re.search(r"\s-(c|m)\s", line)]
        self.assertGreaterEqual(len(calls), 6)
        for line in calls:
            self.assertRegex(line, r"\s-I\s+-(c|m)\s", msg=line)

    def test_empreinte_de_requirements_memorisee_et_comparee(self):
        snippets = re.findall(r'-I -c "([^"]*requirements\.sha256[^"]*)"', self.bat)
        check = [s for s in snippets if "SystemExit" in s]
        write = [s for s in snippets if "write_text" in s]
        self.assertTrue(check and write, msg="Contrôle ou mémorisation de l'empreinte absent")

        def run(code):
            return subprocess.run([sys.executable, "-I", "-c", code], cwd=self.root,
                                  capture_output=True, timeout=60).returncode

        (self.root / ".venv").mkdir()
        requirements = self.root / "requirements.txt"
        requirements.write_bytes(b"CANARY_TEST_==1\n")
        self.assertNotEqual(run(check[0]), 0, msg="Sans empreinte, il faut installer")
        self.assertEqual(run(write[0]), 0)
        self.assertEqual((self.root / ".venv" / "requirements.sha256").read_text().strip(),
                         hashlib.sha256(requirements.read_bytes()).hexdigest())
        self.assertEqual(run(check[0]), 0)
        requirements.write_bytes(b"CANARY_TEST_==2\n")
        self.assertNotEqual(run(check[0]), 0, msg="requirements.txt modifié non détecté")
        # L'empreinte n'est écrite qu'après une installation réussie.
        self.assertLess(self.bat.index("--require-hashes"), self.bat.index(write[0]))


class TestL4FichiersGit(unittest.TestCase):

    def test_gitattributes_et_gitignore(self):
        attributes = (REPO_ROOT / ".gitattributes")
        self.assertTrue(attributes.is_file())
        lines = attributes.read_text(encoding="utf-8").splitlines()
        self.assertIn("* text=auto eol=lf", lines)
        self.assertIn("*.bat text eol=crlf", lines)
        ignored = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn(".runtime/", ignored)
        self.assertIn(".venv-ancienne/", ignored)


if __name__ == "__main__":
    unittest.main()
