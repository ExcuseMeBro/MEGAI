"""Black-box tests of the installed command's isolated Python execution path."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import megai_context as context

CLI = Path(__file__).resolve().parents[1] / "scripts/megai_context.py"


class ContextTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "pkg/test.py"
        self.source.parent.mkdir()
        self.source.write_text("raise RuntimeError('private')\nclass C:\n    @staticmethod\n"
                               "    async def get(x):\n        return x + 1\n\ndef run(): return 2\n")

    def call(self, *args, ok=True):
        p = subprocess.run([sys.executable, "-IB", CLI, *args], cwd=self.root,
                           capture_output=True, text=True, timeout=5)
        if ok:
            self.assertEqual(0, p.returncode, p.stderr)
            self.assertEqual("", p.stderr)
        else:
            self.assertNotEqual(0, p.returncode)
            self.assertNotIn("private", p.stderr)
            self.assertEqual("", p.stdout)
        return p.stdout

    def test_repair_is_explicit_complete_and_never_imported(self):
        args = ["--repair", "pkg/test.py"]
        text = "# λ\nraise RuntimeError('private')\ninvalid syntax!"
        self.source.write_text(text)
        self.assertEqual('<file name="pkg/test.py">\n' + text + '\n</file>\n', self.call(*args))
        self.call("pkg/test.py", ok=False)
        self.call(*args, "run", ok=False)
        self.call(*args, "--known", "f" * 64, ok=False)
        self.source.write_bytes(b"#" * 2048)
        self.assertIn("#" * 2048, self.call(*args))
        for data in (b"#" * 2049, b"", b"\xff", b"x\0", b"</FILE>", b'<file name="x">',
                     b" \n\t", b"private\x1b", b"private\r\n", b"\xef\xbb\xbfs"):
            self.source.write_bytes(data)
            self.call(*args, ok=False)

    def test_literal_arguments_never_enable_full_source(self):
        self.call("--", "pkg/test.py", "--repair", ok=False)
        self.call("pkg/test.py", "--repair", ok=False)
        self.source.rename(self.root / "-target.py")
        self.assertIn("def run", self.call("--", "-target.py", "run"))

    def test_repair_path_is_local_and_unambiguous(self):
        (self.root / "link.py").symlink_to(self.source)
        (self.root / "alias").symlink_to("pkg")
        os.mkfifo(self.root / "fifo.py")
        for path in ("pkg/.private.py", 'pkg/a".py', "a&b.py", "file.py:foo.py"):
            (self.root / path).write_text("private")
            self.call("--repair", path, ok=False)
        for path in ("../test.py", str(self.source), "alias/test.py", "link.py", "fifo.py"):
            self.call("--repair", path, ok=False)

    def test_batch_overlap_and_exact_reuse(self):
        args = ["pkg/test.py", "run", "C.get", "C.get"]
        fresh = self.call(*args)
        self.assertIn("pkg/test.py:3-5", fresh)
        self.assertIn("    @staticmethod\n    async def get(x):\n        return x + 1\n", fresh)
        self.assertIn("pkg/test.py:7-7", fresh)
        self.assertNotIn("private", fresh)
        self.assertEqual(1, fresh.count("async def"))
        self.assertEqual(1, self.call("pkg/test.py", "C", "C.get").count("async def"))
        stamp = fresh.splitlines()[0].split()[-1]
        self.assertEqual("unchanged\n", self.call(*args, "--known", stamp))
        self.assertEqual("unchanged\n", self.call(args[0], "--known", stamp, *args[1:]))
        self.assertIn("def run", self.call("pkg/test.py", "run", "--known", stamp))
        old = self.source.stat()
        self.source.write_text(self.source.read_text().replace("+ 1", "+ 3"))
        os.utime(self.source, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertIn("+ 3", self.call(*args, "--known", stamp))
        self.call(*args, "--known", "invalid", ok=False)
        self.source.unlink()
        self.call(*args, "--known", stamp, ok=False)

    def test_atomic_directory_swap_during_read_rejects_previous_receipt(self):
        stamp = self.call("pkg/test.py", "run").split()[1]
        original = os.fstat
        def swap(fd):
            info = original(fd)
            if not (self.root / "previous").exists():
                self.source.parent.rename(self.root / "previous")
                self.source.parent.mkdir()
                self.source.write_text("def run(): return 3")
            return info
        cwd = os.getcwd()
        try:
            os.chdir(self.root)
            with patch.object(context.os, "fstat", swap), self.assertRaises(ValueError):
                context.packet("pkg/test.py", ["run"], stamp)
        finally:
            os.chdir(cwd)

    def test_parenthesized_decorator_and_no_unrelated_source_on_stderr(self):
        self.source.write_text("if 1 is 2: print('private')\n@(\n    deco\n)\ndef run(): pass\n")
        self.assertIn("pkg/test.py:2-5\n@(\n", self.call("pkg/test.py", "run"))

    def test_fail_closed_and_never_execute_source(self):
        (self.root / "alias").symlink_to("pkg")
        (self.root / "link.py").symlink_to(self.source)
        os.mkfifo(self.root / "fifo.py")
        for path in ["../test.py", str(self.source), "test.json", "alias/test.py", "link.py", "fifo.py"]:
            self.call(path, "run", ok=False)
        self.call("pkg/test.py", "run", "missing", ok=False)
        for text in ["def run(: private", "def run(): pass\ndef run(): pass",
                     "def run(): pass\n" + "#" * (1024 * 1024),
                     "def run():\n    return '" + "x" * 50000 + "'"]:
            self.source.write_text(text)
            self.call("pkg/test.py", "run", ok=False)
