#!/usr/bin/env python3
"""pi-config export and restore helpers, on synthetic files only (megai#2591)."""
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILTER = ROOT / "pi-config/export_filter.py"
RESTORE = ROOT / "pi-config/restore_mcp.py"
FAKE = "synthetic-value-0123456789"  # not a credential


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pi-config-export-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write(self, name, data):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data))
        return path

    def run_script(self, script, *args, **kw):
        return subprocess.run([sys.executable, "-I", str(script), *map(str, args)], capture_output=True, text=True, check=False, **kw)


class CodexFilterTest(Base):
    def export(self, text):
        out = self.tmp / "out.toml"
        done = self.run_script(FILTER, "codex", self.write("config.toml", text), out, "/Users/someone")
        return done, out.read_text() if out.exists() else ""

    def test_literal_secrets_become_placeholders_in_every_spelling(self):
        done, out = self.export(
            f"model = \"m\"\nAPI_TOKEN = '{FAKE}'\n[mcp_servers.a.env]\nA_TOKEN = \"{FAKE}\" # note\n"
            f"\"B.SECRET\" = '{FAKE}'\nSHORT_PASSWORD = \"abc\"\nKEPT_TOKEN = \"${{KEPT_TOKEN}}\"\n"
            f"[mcp_servers.b]\nenv = {{ C_API_KEY = \"{FAKE}\", MODE = \"fast\" }}\n"
            f"[mcp_servers.c.http_headers]\nAuthorization = \"Bearer {FAKE}\"\n"
            "[model_providers.p]\nenv_key = \"P_API_KEY\"\n")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn(FAKE, out)
        parsed = tomllib.loads(out)
        self.assertEqual(parsed["API_TOKEN"], "${API_TOKEN}")
        self.assertEqual(parsed["mcp_servers"]["a"]["env"], {"A_TOKEN": "${A_TOKEN}", "B.SECRET": "${B_SECRET}",
                                                             "SHORT_PASSWORD": "${SHORT_PASSWORD}", "KEPT_TOKEN": "${KEPT_TOKEN}"})
        self.assertEqual(parsed["mcp_servers"]["b"]["env"], {"C_API_KEY": "${C_API_KEY}", "MODE": "fast"})
        self.assertEqual(parsed["mcp_servers"]["c"]["http_headers"], {"Authorization": "${AUTHORIZATION}"})
        self.assertEqual(parsed["model_providers"]["p"]["env_key"], "P_API_KEY")

    def test_machine_local_tables_are_dropped_however_they_are_written(self):
        done, out = self.export(
            'notify = [\n  "/Users/someone/x",\n  "y",\n]\nmodel_auto_compact_token_limit = 5\n'
            '  [projects."/Users/someone/work [1]"]\n  trust_level = "trusted"\n'
            '[ projects . "/b" ]\ntrust_level = "trusted"\n[hooks.state."x:Stop:0:0"]\ntrusted_hash = "sha256:1"\n'
            '[mcp_servers.node_repl.env]\nA = "1"\n[mcp_servers.kept]\ncommand = "/Users/someone/n/bin/node"\nargs = ["/Users/someone/a.js"]\n'
            '[desktop]\nx = 1\n[features]\ncode_mode = true\n')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(tomllib.loads(out), {
            "model_auto_compact_token_limit": 5, "features": {"code_mode": True},
            "mcp_servers": {"kept": {"command": "__NODE__", "args": ["__HOME__/a.js"]}}})

    def test_a_form_the_line_filter_cannot_handle_stops_the_export(self):
        for text in (f'[a]\nTOKEN = """{FAKE}"""\n', 'projects = { "/private" = { trust_level = "trusted" } }\n'):
            done, out = self.export(text)
            self.assertNotEqual(done.returncode, 0, text)
            self.assertNotIn(FAKE, done.stderr)
            self.assertEqual(out, "")


class LeakCheckTest(Base):
    def setUp(self):
        super().setUp()
        self.write("agent/settings.json", {"deviceId": "device-0123456789"})
        self.write("agent/mcp.json", {"mcpServers": {"x": {"command": "/n/bin/node", "env": {"X_TOKEN": "x-" + FAKE}}}})
        self.write("agent/models.json", {"providers": {"p": {"apiKey": "P_API_KEY", "compat": {"maxTokensField": "max_completion_tokens"}}}})
        self.write("agent/auth.json", {"openai": {"access": "auth-" + FAKE}})
        self.write("codex/config.toml", 'model = "m"\n')
        (self.tmp / "snap/agent").mkdir(parents=True)

    def check(self):
        return self.run_script(FILTER, "check", self.tmp / "agent", self.tmp / "snap", self.tmp / "codex")

    def test_exported_pi_files_pass(self):
        done = self.run_script(FILTER, "pi", self.tmp / "agent", self.tmp / "snap", self.tmp)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.write("snap/agent/models.json", (self.tmp / "agent/models.json").read_text())
        server = json.loads((self.tmp / "snap/agent/mcp.json").read_text())["mcpServers"]["x"]
        self.assertEqual(server, {"command": "__NODE__", "env": {"X_TOKEN": "${X_TOKEN}"}})
        self.assertNotIn("deviceId", (self.tmp / "snap/agent/settings.json").read_text())
        done = self.check()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("leak check ok", done.stdout)

    def refuses(self, name, data, reason):
        path = self.write("snap/" + name, data)
        kept = self.write("snap/agent/AGENTS.md", "rules\n")
        done = self.check()
        self.assertNotEqual(done.returncode, 0, name)
        self.assertIn(f"{name} ({reason}", done.stderr)
        self.assertNotIn(FAKE, done.stderr + done.stdout)
        self.assertFalse(path.exists(), "the offending file must not stay in the working tree")
        self.assertTrue(kept.exists())

    def test_a_literal_key_in_a_config_file_is_refused_by_name(self):
        self.refuses("agent/models.json", {"providers": {"p": {"apiKey": FAKE}}}, "a literal value for apiKey")
        self.refuses("agent/models.json", {"providers": {"p": {"headers": {"Authorization": "Bearer " + FAKE}}}}, "a literal value for Authorization")
        self.refuses("extras/config/x/x.json", {"list": [{"client_secret": FAKE}]}, "a literal value for client_secret")
        self.refuses("codex/config.toml", f"[a]\nA_TOKEN = '{FAKE}'\n", "a literal value for A_TOKEN")

    def test_a_live_value_is_refused_in_any_file(self):
        self.write("agent/models.json", {"providers": {"p": {"apiKey": "models-" + FAKE}}})
        self.write("codex/config.toml", f"[a.env]\nA_TOKEN = 'codex-{FAKE}'\n")
        for value in ("auth-" + FAKE, "x-" + FAKE, "models-" + FAKE, "codex-" + FAKE, "device-0123456789"):
            self.refuses("agent/rules/note.md", f"see {value}\n", "a live credential value")


class RestoreMcpTest(Base):
    def restore(self, path=""):
        pi = self.write("mcp.json", {"mcpServers": {
            "brokan": {"command": "/missing/brokan"},
            "firecrawl": {"command": "/missing/firecrawl-local", "args": ["mcp"]},
            "argent": {"command": "/missing/argent", "args": ["mcp"]}}})
        self.codex = self.write("config.toml",
            f'[mcp_servers.firecrawl]\ncommand = "/missing/firecrawl-local"\nargs = [ "mcp" ]\n\n[mcp_servers.firecrawl.env]\nA = "1"\n\n'
            f'[mcp_servers.argent]\ncommand = "/bin/sh"\nargs = [ "{self.tmp}/cli.js", "mcp" ]\n\n[features]\ncode_mode = true\n')
        done = self.run_script(RESTORE, pi, self.codex, env={**os.environ, "PATH": f"{path}:/usr/bin:/bin"})
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout, json.loads(pi.read_text())["mcpServers"], tomllib.loads(self.codex.read_text())

    def test_servers_without_a_program_are_left_out_and_named(self):
        out, pi, codex = self.restore()
        self.assertEqual(list(pi), ["brokan"])
        self.assertEqual(codex, {"features": {"code_mode": True}})
        self.assertIn("cargo install firecrawl-local", out)
        self.assertIn("npm install -g @swmansion/argent", out)

    def test_programs_found_on_path_are_used_and_working_entries_stay(self):
        for name in ("firecrawl-local", "argent"):
            self.write(f"bin/{name}", "#!/bin/sh\n").chmod(0o755)
        self.write("cli.js", "")
        out, pi, codex = self.restore(self.tmp / "bin")
        self.assertEqual(out, "")
        self.assertEqual(pi["firecrawl"], {"command": f"{self.tmp}/bin/firecrawl-local", "args": ["mcp"]})
        self.assertEqual(pi["argent"]["command"], f"{self.tmp}/bin/argent")
        self.assertEqual(list(codex["mcp_servers"]), ["argent"])

    def test_the_committed_snapshot_has_the_tables_the_helper_edits(self):
        config = tomllib.loads((ROOT / "pi-config/codex/config.toml").read_text())["mcp_servers"]
        servers = json.loads((ROOT / "pi-config/agent/mcp.json").read_text())["mcpServers"]
        for name in ("firecrawl", "argent"):
            self.assertIn(name, servers)
            self.assertIn(name, config)


class ScriptTest(unittest.TestCase):
    def test_export_and_restore_call_the_helpers(self):
        export = (ROOT / "pi-config/export.sh").read_text()
        for step in ("pi", "codex", "check"):
            self.assertIn(f"export_filter.py {step} ", export)
        install = (ROOT / "pi-config/install.sh").read_text()
        self.assertIn("restore_mcp.py", install)
        self.assertIn("set -- --no-codex", install)
        for script in ("export.sh", "install.sh"):
            subprocess.run(["bash", "-n", str(ROOT / "pi-config" / script)], check=True)


if __name__ == "__main__":
    unittest.main()
