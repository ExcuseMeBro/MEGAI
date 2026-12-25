"""Black-box tests of the installed command's isolated Python execution path."""
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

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

    def test_polyglot_and_extensionless_attachments(self):
        for path in ("main.rs", "Dockerfile", "test.tsx", "main.c++", "Makefile", "Foo.swift"):
            (self.root / path).write_text("λ = 42")
            self.assertEqual(f'<file name="{path}">\nλ = 42\n</file>\n',
                             self.call("--repair", path))
            self.call(path, "run", ok=False)

    def test_big_project_only_selected_ranges_once_in_source_order(self):
        path = "pkg/[id] Проба.ts"
        data = b"// unrelated\n" * 100000 + 'one\r\n\ttwo λ\r\nthree\nprivate\nlast'.encode()
        (self.root / path).write_bytes(data)
        out = self.call("--ranges", f"{path}:100005-100005", "pkg/test.py:7-7",
                        f"{path}:100002-100003", f"{path}:100001-100002", f"{path}:100002-100002")
        self.assertEqual([
            {"path": path, "start": 100001, "end": 100003, "text": "one\r\n\ttwo λ\r\nthree\n"},
            {"path": path, "start": 100005, "end": 100005, "text": "last"},
            {"path": "pkg/test.py", "start": 7, "end": 7, "text": "def run(): return 2\n"},
        ], json.loads(out))
        self.assertLess(len(out.encode()), 512)

    def test_around_unique_literal_only_returns_neighbors(self):
        data = b"private\n" * 80000 + "a\r\nβ\nmatch.*\r\nx\nlast".encode()
        (self.root / "lib.rs").write_bytes(data)
        self.assertEqual([
            dict(path="lib.rs", start=80001, end=80005, text="a\r\nβ\nmatch.*\r\nx\nlast"),
            dict(path="pkg/test.py", start=5, end=7, text="        return x + 1\n\ndef run(): return 2\n")
        ], json.loads(self.call("--around", "lib.rs", "match.*", "pkg/test.py", "def run(")))

    def test_around_rejects_file_aliases(self):
        os.link(self.source, self.root / "alias.py")
        self.call("--around", "pkg/test.py", "class C:", "alias.py", "def run(", ok=False)

    def test_around_rejects_same_path_even_if_replaced_between_opens(self):
        path = self.root / "target"
        path.write_text("first")
        replacement = self.root / "save"
        replacement.write_text("second")
        original = context.open_source
        calls = []
        def open_then_swap(name):
            calls.append(name)
            if len(calls) == 2:
                replacement.replace(path)
            return original(name)
        cwd = os.getcwd()
        try:
            os.chdir(self.root)
            with patch.object(context, "open_source", open_then_swap), self.assertRaises(ValueError):
                context.range_packet(["target", "first", "target", "second"], around=True)
        finally:
            os.chdir(cwd)

    def test_installed_interpreter_flags_and_repair_usage(self):
        def run(*args):
            return subprocess.run([CLI, *args], cwd=self.root, capture_output=True, timeout=5)
        for args in (["--repair", "pkg/test.py"], ["--ranges", "pkg/test.py:2-5"],
                     ["--around", "pkg/test.py", "class C:"], ["pkg/test.py", "run"]):
            result = run(*args)
            self.assertEqual((0, self.call(*args).encode(), b""),
                             (result.returncode, result.stdout, result.stderr))
        for args in ([], ["pkg/test.py", "extra"]):
            result = run("--repair", *args)
            self.assertEqual((2, b""), (result.returncode, result.stdout))
            self.assertEqual(b"usage: megai_context.py [-h]\n"
                             b"megai_context.py: error: --repair takes one file only\n", result.stderr)

    def test_around_whole_batch_fails_closed(self):
        args = ["--around", "pkg/test.py", "def run("]
        self.call("--around", ok=False)
        self.call("--", *args, ok=False)
        self.call(*args, "extra", ok=False)
        self.call(*args, *args[1:], ok=False)
        other = self.root / "other"
        other.write_bytes(b"private\n")
        (self.root / "link").symlink_to(other)
        (self.root / "prod.key").write_bytes(other.read_bytes())
        for path in ("link", "prod.key", "../other"):
            self.call(*args, path, "private", ok=False)
        for anchor in ("", " ", "a\nb", "x" * 257, "absent"):
            self.call(*args, "other", anchor, ok=False)
        for data in (b"aaaa", b"aaa\n" + b"x\n" * 90000 + b"aaa", b"x" * 32768 + b"aaa",
                     b"aaa\n1\n2\n3\n\xff", b"aaa\n1\n2\n3\n\0", b"aaa\n1\n2\n3\n\r"):
            other.write_bytes(data)
            self.call(*args, "other", "aaa", ok=False)

    def test_explicit_only_no_partial_packet_on_error(self):
        args = ["--ranges", "pkg/test.py:1-1"]
        self.call("--ranges", ok=False)
        self.call("--", *args, ok=False)
        self.call(*args, *(args[1:] * 32), ok=False)
        (self.root / "link").symlink_to("pkg")
        for spec in ("pkg/test.py:7-8", "pkg/test.py:0-1", "pkg/test.py:5-1", "pkg/test.py:1",
                     "pkg/test.py:1-1:1-2", "link/test.py:1-1", "../test.py:1-1", "--repair"):
            self.call(*args, spec, ok=False)
        for data in (b"x" * 32768, b"\xff", b"\x00", b"ab\rc", b"\x1b", b"\xe2\x80\xae"):
            (self.root / "lib.s").write_bytes(data)
            self.call(*args, "lib.s:1-1", ok=False)
        for prefix in (b"header\rpublic\n", b"\xff\n"):
            (self.root / "lib.s").write_bytes(prefix + b"private\n")
            self.call("--ranges", "lib.s:2-2", ok=False)
        for name in ("id_ed25519", "credentials.json", "prod.pem", ".env", "private.key"):
            (self.root / name).write_text("private")
            self.call("--repair", name, ok=False)
            self.call(*args, name + ":1-1", ok=False)

    def test_range_bounds_prefix_only_and_json_framing(self):
        path = self.root / 'a "file".kt'
        path.write_bytes(b'x\n</file>\t"hi"\n' + b'z' * (1024 * 1024) + b"\nok\n")
        args = ["--ranges", path.name + ":1-1", path.name + ":2-2"]
        self.assertEqual([dict(path=path.name, start=1, end=2, text='x\n</file>\t"hi"\n')],
                         json.loads(self.call(*args)))
        self.call("--ranges", path.name + ":4-4", ok=False)
        path.write_text("\t" * 17000)
        self.call("--ranges", path.name + ":1-1", ok=False)
        path.write_text("ok\n")
        cwd = os.getcwd()
        try:
            os.chdir(self.root)
            with patch.object(context, "MAX_LINES", 2), self.assertRaises(ValueError):
                context.range_packet([path.name + ":1-1", "pkg/test.py:2-2"])
            with patch.object(context, "MAX_SCAN", 4), self.assertRaises(ValueError):
                context.range_packet([path.name + ":1-1", "pkg/test.py:1-1"])
        finally:
            os.chdir(cwd)

    def test_block_limits_and_prefix_end_are_exact(self):
        with patch.object(context, "BLOCK", 8), patch.object(context, "MAX_SOURCE", 12):
            for raw in (b"x" * 11 + b"\n", b"x" * 12, b"x" * 7 + b"\r\n", "x" * 7 + "λ\n"):
                data = raw.encode() if isinstance(raw, str) else raw
                self.assertEqual([(data, 1)], list(context.blocks(BytesIO(data), len(data))))
                with self.assertRaises(ValueError):
                    list(context.blocks(BytesIO(data), len(data) - 1))
            for raw in (b"x" * 12 + b"\n", b"x" * 7 + b"\rx", b"x" * 7 + b"\xff\n"):
                with self.assertRaises(ValueError):
                    list(context.blocks(BytesIO(raw), 100))
            stream = BytesIO(b"\n" * 8 + b"x\xff\n")
            self.assertEqual([(b"\n" * 8, 8)], list(context.blocks(stream, 8, 8)))
            self.assertEqual(8, stream.tell())

    def test_around_every_window_position_including_across_blocks(self):
        lines = ["λ\r\n".encode(), b"\n", b"x" * 37 + b"\n", b"\t\n", b"last"]
        expected = [
            (1, 3, "hitλ\r\n\n".encode() + b"x" * 37 + b"\n"),
            (1, 4, "λ\r\nhit\n".encode() + b"x" * 37 + b"\n\t\n"),
            (1, 5, "λ\r\n\nhit".encode() + b"x" * 37 + b"\n\t\nlast"),
            (2, 5, b"\n" + b"x" * 37 + b"\nhit\t\nlast"),
            (3, 5, b"x" * 37 + b"\n\t\nhitlast"),
        ]
        for block in (8, 32, 128):
            for at in range(len(lines)):
                with patch.object(context, "BLOCK", block):
                    rows = lines.copy()
                    rows[at] = b"hit" + rows[at]
                    data = b"".join(rows)
                    self.assertEqual((len(rows), len(data), expected[at]),
                                     context.around_match(BytesIO(data), b"hit", len(data), len(rows)))
                    with self.assertRaises(ValueError):
                        context.around_match(BytesIO(data), b"hit", len(data), len(rows) - 1)

    def test_around_totals_include_all_files_and_trailing_lines(self):
        cwd = os.getcwd()
        try:
            os.chdir(self.root)
            Path("a").write_bytes(b"key\n\n\n\n")
            Path("b").write_bytes(b"y")
            args = ["a", "key", "b", "y"]
            with patch.object(context, "MAX_LINES", 4), self.assertRaises(ValueError):
                context.range_packet(args, around=True)
            with patch.object(context, "MAX_SCAN", 7), self.assertRaises(ValueError):
                context.range_packet(args, around=True)
            with patch.object(context, "MAX_SCAN", 8), patch.object(context, "MAX_LINES", 5):
                self.assertEqual(["key\n\n\n", "y"], [r["text"] for r in json.loads(
                    context.range_packet(args, around=True))])
        finally:
            os.chdir(cwd)

    def test_range_rejects_later_file_replaced_during_first_read(self):
        later = self.root / "last.rb"
        later.write_text("approved")
        replacement = self.root / "save"
        replacement.write_text("private")
        original = context.open_source
        def watch(path):
            stream = original(path)
            if path == "pkg/test.py":
                read = stream.readline
                def swap(*args):
                    replacement.replace(later)
                    return read(*args)
                stream.readline = Mock(side_effect=swap)
            return stream
        cwd = os.getcwd()
        try:
            os.chdir(self.root)
            with patch.object(context, "open_source", watch), self.assertRaises(ValueError):
                context.range_packet(["pkg/test.py:1-1", "last.rb:1-1"])
            self.assertFalse(replacement.exists())
        finally:
            os.chdir(cwd)

    def test_range_rechecks_earlier_file_after_collecting_last(self):
        (self.root / "last.rb").write_text("ok")
        original = context.open_source
        def swap(path):
            if path == "last.rb":
                self.source.write_text("changed")
            return original(path)
        cwd = os.getcwd()
        try:
            os.chdir(self.root)
            with patch.object(context, "open_source", swap), self.assertRaises(ValueError):
                context.range_packet(["pkg/test.py:1-1", "last.rb:1-1"])
        finally:
            os.chdir(cwd)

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
