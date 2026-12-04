"""Tests for trust_ecc_codex_hooks.py: python3 -m unittest discover -s ecc -p 'test_*.py'"""
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
KEY = "ecc@ecc:hooks/codex-hooks.json:session_start:0:0"


def load(codex_home):
    with mock.patch.dict(os.environ, {"CODEX_HOME": str(codex_home)}):
        spec = importlib.util.spec_from_file_location("trust_ecc", HERE / "trust_ecc_codex_hooks.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod


def ecc_hook(home, **kw):
    h = {"key": KEY, "eventName": "sessionStart", "trustStatus": "untrusted",
         "sourcePath": f"{home}/plugins/cache/ecc/ecc/2.2.3/hooks/codex-hooks.json",
         "currentHash": "sha256:aaa/sha256:bbb"}
    h.update(kw)
    return h


def run(mod, hooks, *argv):
    out = io.StringIO()
    with mock.patch.object(mod, "hooks_list", return_value=hooks), \
            mock.patch.object(sys, "argv", ["trust", *argv]), redirect_stdout(out):
        try:
            mod.main()
            code = 0
        except SystemExit as e:
            code = e.code
    return code, out.getvalue()


class TrustTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.cfg = self.home / "config.toml"
        self.cfg.write_text('model = "x"\n')
        self.mod = load(self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def test_uses_codex_home_and_splits_plugin_hash(self):
        code, _ = run(self.mod, [ecc_hook(self.home)])
        self.assertEqual(code, 0)
        text = self.cfg.read_text()
        self.assertIn(f'[hooks.state."{KEY}"]\ntrusted_hash = "sha256:aaa"\ntrusted_content_hash = "sha256:bbb"\n', text)
        self.assertTrue(text.startswith('model = "x"\n'))
        self.assertEqual(oct(self.cfg.stat().st_mode & 0o777), "0o600")

    def test_replaces_existing_block_once(self):
        self.cfg.write_text(f'[hooks.state."{KEY}"]\ntrusted_hash = "old"\n\n[other]\na = 1\n')
        run(self.mod, [ecc_hook(self.home)])
        text = self.cfg.read_text()
        self.assertEqual(text.count(f'[hooks.state."{KEY}"]'), 1)
        self.assertNotIn('"old"', text)
        self.assertIn("[other]\na = 1\n", text)

    def test_replaces_single_quoted_and_crlf_tables(self):
        self.cfg.write_text(f"[hooks.state.'{KEY}']\r\ntrusted_hash = \"old\"\r\n\r\n[other]\r\na = 1\r\n")
        code, _ = run(self.mod, [ecc_hook(self.home)])
        self.assertEqual(code, 0)
        text = self.cfg.read_text()
        self.assertNotIn('"old"', text)
        self.assertEqual(text.count(KEY), 1)
        import tomllib
        self.assertEqual(tomllib.loads(text)["hooks"]["state"][KEY]["trusted_hash"], "sha256:aaa")

    def test_refuses_to_duplicate_unrecognised_table(self):
        self.cfg.write_text(f'[hooks.state]\n"{KEY}" = {{ trusted_hash = "old" }}\n')
        before = self.cfg.read_text()
        code, _ = run(self.mod, [ecc_hook(self.home)])
        self.assertIn("cannot edit", str(code))
        self.assertEqual(self.cfg.read_text(), before)

    def test_rejected_hook_stays_rejected(self):
        code, out = run(self.mod, [ecc_hook(self.home, trustStatus="rejected")])
        self.assertEqual(code, 0)
        self.assertEqual(self.cfg.read_text(), 'model = "x"\n')

    def test_check_writes_nothing(self):
        code, out = run(self.mod, [ecc_hook(self.home)], "--check")
        self.assertEqual(code, 0)
        self.assertIn("1 hook(s) to trust", out)
        self.assertEqual(self.cfg.read_text(), 'model = "x"\n')

    def test_missing_hash_fails_closed(self):
        code, out = run(self.mod, [ecc_hook(self.home, currentHash=None)], "--check")
        self.assertNotEqual(code, 0)
        self.assertIn("0 hook(s)", out)  # the install gate also needs the non-zero exit

    def test_ignores_non_ecc_hooks(self):
        other = ecc_hook(self.home, key="/x/hooks.json:stop:0:0", sourcePath="/x/hooks.json")
        code, _ = run(self.mod, [other, ecc_hook(self.home, trustStatus="trusted")])
        self.assertEqual(code, 0)
        self.assertEqual(self.cfg.read_text(), 'model = "x"\n')

    def test_missing_config_is_a_clear_error(self):
        self.cfg.unlink()
        code, _ = run(self.mod, [ecc_hook(self.home)])
        self.assertIn("not found", str(code))


if __name__ == "__main__":
    unittest.main()
