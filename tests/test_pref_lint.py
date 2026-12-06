import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from fxcss import checklist, cli, install
from fxcss.lint import missing_semicolons


class PreferenceLintTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def lint(self, *files):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = cli.main(["lint", "--theme", str(self.root), *files])
        return result, out.getvalue(), err.getvalue()

    def test_file_link_and_caret_before_trailing_comment_without_edits(self):
        path = self.root / "my prefs.js"
        line = '\tuser_pref("a", true)'
        contents = ('# /*\r\n' + line + ' // enable it\r\n').encode("utf-8-sig")
        path.write_bytes(contents)
        status, out, err = self.lint(path.name)
        self.assertEqual((status, err), (1, ""))
        self.assertIn(f"{path}:2:{len(line) + 1}: missing semicolon", out)
        self.assertIn(path.absolute().as_uri(), out)
        source, pointer = out.splitlines()[-2:]
        self.assertEqual(source, "  2 | " + line.expandtabs(4) + " // enable it")
        self.assertEqual(pointer.index("^"), source.index(" // enable it"))
        self.assertEqual(path.read_bytes(), contents)

    def test_real_block_comments_and_string_examples_are_ignored_by_both_tools(self):
        path = self.root / "configuration" / "user.js"
        path.parent.mkdir()
        path.write_text(
            '# /* this is a single-line heading\n'
            'user_pref("show", "# /* text */ ; user_pref(\'example\', 1)");\n'
            '# */\n'
            '/* examples\n# a hash does not end this block\n'
            'user_pref("disabled", true)\n*/\n'
            '// user_pref("another.example", true)\n'
            'user_pref("second", - /* spacing */ 2) /* note */\n;\n',
            encoding="utf-8")
        self.assertEqual(install.theme_pref_names(self.root), ["show", "second"])
        self.assertEqual(checklist.pref_names_in(path), ["show", "second"])
        status, out, err = self.lint()
        self.assertEqual((status, err), (0, ""))
        self.assertIn("1 preference file", out)

    def test_multiline_and_same_line_calls_report_each_closing_parenthesis(self):
        lines = ['user_pref(', '  "x", "a) \\" b"', ' ) # trailing note',
                 'user_pref("a", false) user_pref("b", +1)']
        self.assertEqual(list(missing_semicolons("\n".join(lines))), [
            (3, 3, lines[2]), (4, lines[3].index(" user_pref") + 1, lines[3]),
            (4, len(lines[3]) + 1, lines[3])])

    def test_reports_read_errors_even_when_another_file_has_findings(self):
        (self.root / "user.js").write_text('user_pref("a", 1)', encoding="utf-8")
        status, out, err = self.lint("missing.js", "user.js")
        self.assertEqual(status, 2)
        self.assertIn("cannot read", err)
        self.assertIn("missing semicolon", out)

    def test_no_files_and_clean_explicit_file(self):
        path = self.root / "arbitrary-name.js"
        path.write_text('user_pref("a", true);', encoding="utf-8")
        self.assertIn("No preference files found", self.lint()[1])
        self.assertEqual(self.lint(str(path)), (0, "No missing semicolons in 1 preference file.\n", ""))
