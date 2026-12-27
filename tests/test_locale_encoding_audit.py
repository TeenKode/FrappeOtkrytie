import unittest
from collections import Counter
from string import Formatter

from scripts.locale_encoding_audit import (
    ROOT, assert_effective_catalogue, compile_po, expected_repairs, find_problems,
    reasons, repair_rows,
)


class EncodingAuditTests(unittest.TestCase):
    def test_recognizes_legacy_codecs_without_flagging_correct_russian(self):
        phrase = "проверка"
        for codec in ("cp1251", "latin1", "cp1252", "cp866", "koi8-r"):
            with self.subTest(codec=codec):
                damaged = phrase.encode("utf8").decode(codec)
                self.assertIn(codec, reasons(damaged))
        broken = "Значение".encode("utf8").decode("cp1251")
        self.assertIn("cp1251", reasons(broken.lower()))
        for text in ("строка {0}", "перед сохранением", "трём", "В\u00a0школе", "В»", "поле «Номер»", "ФИО",
                     "Электронная почта обучающегося", "Даты: 01.01.2027 – 31.12.2027",
                     "Email", "API ID", "Северная Корея"):
            self.assertEqual(reasons(text), (), text)
        self.assertTrue(reasons("Ошибка \ufffd"))
        self.assertTrue(reasons("Лишний\ufeffсимвол"))

    def test_repairs_are_utf8_compiled_and_preserve_placeholders(self):
        rows = repair_rows()
        self.assertEqual(Counter(r["previous_kind"] for r in rows), {"garbled": 23, "untranslated": 2})
        compiled = compile_po(ROOT / "otkrytie/locale/ru.po")
        self.assertFalse(find_problems(compiled))
        self.assertEqual(compiled["{0} is required."], "{0} — обязательное поле.")
        self.assertEqual(compiled["Nationality"], "Национальность")
        self.assertEqual(compiled["Email"], "Электронная почта")
        for r in rows:
            with self.subTest(source=r["source"]):
                self.assertEqual(compiled[r["source"]], r["russian"])
                fields = lambda text: Counter((f, spec, conv) for _, f, spec, conv in Formatter().parse(text)
                                               if f is not None)
                self.assertEqual(fields(r["source"]), fields(r["russian"]))
                if r["previous_kind"] == "garbled":
                    self.assertRegex(r["previous_sha256"], r"^[a-f0-9]{64}$")
        assert_effective_catalogue(compiled)

    def test_checks_all_effective_messages_not_just_manifest(self):
        clean = expected_repairs()
        assert_effective_catalogue(clean)
        with self.assertRaisesRegex(AssertionError, "unexpected key"):
            assert_effective_catalogue(clean | {"unexpected key": "требуется".encode().decode("cp1251")})
        with self.assertRaisesRegex(AssertionError, "Nationality"):
            assert_effective_catalogue(clean | {"Nationality": "Nationality"})
