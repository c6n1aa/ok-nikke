import ast
import gettext
import re
import unittest
from pathlib import Path
from string import Formatter

import polib

ROOT = Path(__file__).resolve().parents[1]
LOCALES = ("zh_TW", "en_US", "ja_JP")


def gui_messages():
    for path in ROOT.glob("src/**/*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            if isinstance(node.func, ast.Name) and node.func.id == "tr":
                arg = node.args[0]
                values = (arg.body, arg.orelse) if isinstance(arg, ast.IfExp) else (arg,)
                for value in values:
                    if isinstance(value, ast.Constant) and isinstance(value.value, str):
                        yield value.value


class TestGuiI18n(unittest.TestCase):
    def test_glossary_matches_catalogs(self):
        glossary = (ROOT / "i18n/glossary.md").read_text(encoding="utf-8")
        rows = [line.strip("|").split(" | ") for line in glossary.splitlines()
                if line.startswith("| ") and not line.startswith("| 简体中文 / 键")]
        self.assertTrue(rows)
        for column, locale in enumerate(LOCALES, 1):
            catalog = gettext.translation("ok", ROOT / "i18n", languages=[locale])
            for row in rows:
                key = row[0].strip()
                with self.subTest(locale=locale, key=key):
                    self.assertEqual(4, len(row))
                    self.assertEqual(row[column].strip(), catalog.gettext(key))

    def test_messages_and_compiled_catalogs(self):
        expected = set(gui_messages())
        for locale in LOCALES:
            folder = ROOT / "i18n" / locale / "LC_MESSAGES"
            entries = polib.pofile(str(folder / "ok.po"))
            with (folder / "ok.mo").open("rb") as stream:
                compiled = gettext.GNUTranslations(stream)
            messages = {entry.msgid: entry.msgstr for entry in entries if not entry.obsolete}
            self.assertFalse(expected - messages.keys(), (locale, expected - messages.keys()))
            for key, text in messages.items():
                with self.subTest(locale=locale, key=key):
                    self.assertTrue(text.strip())
                    self.assertEqual(text, compiled.gettext(key))
                    self.assertCountEqual([field for _, field, _, _ in Formatter().parse(key) if field],
                                          [field for _, field, _, _ in Formatter().parse(text) if field])
                    self.assertEqual(re.findall(r"</?b>|<br/>", key), re.findall(r"</?b>|<br/>", text))
                    if locale == "en_US":
                        self.assertNotRegex(text, r"[\u4e00-\u9fff]")
