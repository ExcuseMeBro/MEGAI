#!/usr/bin/env python3
"""pi-config export and restore helpers, on synthetic files only (megai#2591)."""
import json
import os
import shutil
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
            "[model_providers.p]\nenv_key = \"P_API_KEY\"\nbearer_token_env_var = \"P_TOKEN\"\n"
            "[mcp_servers.d.env]\nD_TOKEN = \"LOOKS_LIKE_A_NAME\"\nE_TOKEN = \"$1x-y\"\n")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn(FAKE, out)
        parsed = tomllib.loads(out)
        self.assertEqual(parsed["API_TOKEN"], "${API_TOKEN}")
        self.assertEqual(parsed["mcp_servers"]["a"]["env"], {"A_TOKEN": "${A_TOKEN}", "B.SECRET": "${B_SECRET}",
                                                             "SHORT_PASSWORD": "${SHORT_PASSWORD}", "KEPT_TOKEN": "${KEPT_TOKEN}"})
        self.assertEqual(parsed["mcp_servers"]["b"]["env"], {"C_API_KEY": "${C_API_KEY}", "MODE": "fast"})
        self.assertEqual(parsed["mcp_servers"]["c"]["http_headers"], {"Authorization": "${AUTHORIZATION}"})
        self.assertEqual(parsed["model_providers"]["p"], {"env_key": "P_API_KEY", "bearer_token_env_var": "P_TOKEN"})
        self.assertEqual(parsed["mcp_servers"]["d"]["env"], {"D_TOKEN": "${D_TOKEN}", "E_TOKEN": "${E_TOKEN}"})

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
        done = self.check()
        path.unlink()
        self.assertNotEqual(done.returncode, 0, name)
        self.assertIn(f"{name} ({reason}", done.stderr)
        self.assertNotIn(FAKE, done.stderr + done.stdout)

    def test_a_literal_key_in_a_config_file_is_refused_by_name(self):
        self.refuses("agent/models.json", {"providers": {"p": {"apiKey": FAKE}}}, "a literal value for apiKey")
        self.refuses("agent/models.json", {"providers": {"p": {"headers": {"Authorization": "Bearer " + FAKE}}}}, "a literal value for Authorization")
        self.refuses("extras/config/x/x.json", {"list": [{"client_secret": FAKE}]}, "a literal value for client_secret")
        self.refuses("codex/config.toml", f"[a]\nA_TOKEN = '{FAKE}'\n", "a literal value for A_TOKEN")
        self.refuses("agent/models.json", {"providers": {"p": {"apiKey": "k1"}}}, "a literal value for apiKey")
        self.refuses("agent/settings.json", {"api_key": "LOOKS_LIKE_A_NAME"}, "a literal value for api_key")
        self.write("snap/agent/models.json", {"providers": {"a": {"apiKey": "!pass show x"}, "b": {"apiKey": "$B_KEY"}, "c": {"apiKey": "C_API_KEY"}}})
        self.assertEqual(self.check().returncode, 0)

    def test_a_live_value_is_refused_in_any_file(self):
        self.write("agent/models.json", {"providers": {"p": {"apiKey": "models-" + FAKE}}})
        self.write("codex/config.toml", f"[a.env]\nA_TOKEN = 'codex-{FAKE}'\n")
        for value in ("auth-" + FAKE, "x-" + FAKE, "models-" + FAKE, "codex-" + FAKE, "device-0123456789"):
            self.refuses("agent/rules/note.md", f"see {value}\n", "a live credential value")


class ExportScriptTest(Base):
    """export.sh itself, on a synthetic home and a copy of the scripts."""

    def setUp(self):
        super().setUp()
        self.home, self.repo = self.tmp / "home", self.tmp / "repo"
        self.repo.mkdir()
        for name in ("export.sh", "export_filter.py"):
            shutil.copy(ROOT / "pi-config" / name, self.repo / name)
        agent = "home/.pi/agent/"
        for name in ("defaults", "extensions", "prompts", "rules", "skills", "local-packages"):
            self.write(f"{agent}{name}/x.md", "x\n")
        for name in ("AGENTS.md", "APPEND_SYSTEM.md"):
            self.write(agent + name, "rules\n")
        for name in ("npm/package.json", "npm/package-lock.json", "auth.json"):
            self.write(agent + name, {})
        self.write(agent + "install/current-version", "1.0.0\n")
        self.write(agent + "settings.json", {"defaultModel": "m"})
        self.write(agent + "mcp.json", {"mcpServers": {}})
        self.write(agent + "models.json", {"providers": {"p": {"apiKey": "P_API_KEY"}}})
        self.write("home/.pi-bolt/pi-bolt-darwin-arm64/pi-bolt.txt", "Pi-Bolt 1.0.0 x\n")
        self.write("home/.codex/config.toml", 'model = "m"\n')
        self.write("home/.codex/AGENTS.md", "rules\n")
        for name in (".local/bin/fleet", ".local/bin/worker", ".local/share/fleet/fleet.test.sh"):
            self.write(f"home/{name}", "#!/bin/sh\nexit 0\n")
        self.write("repo/versions.env", "BROKAN_REV=abc\n")
        self.write("repo/agent/extensions/megai-model-router/index.ts", "router\n")
        self.write("repo/agent/old.md", "old\n")

    def export(self):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "TMPDIR": str(self.tmp)}
        return subprocess.run(["bash", str(self.repo / "export.sh")], env=env, capture_output=True, text=True, check=False)

    def files(self):
        return {str(p.relative_to(self.repo)): p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}

    def test_a_clean_export_replaces_the_snapshot(self):
        done = self.export()
        self.assertEqual(done.returncode, 0, done.stderr)
        files = self.files()
        self.assertNotIn("agent/old.md", files)
        self.assertEqual(files["agent/extensions/megai-model-router/index.ts"], b"router\n")
        self.assertEqual(files["codex/config.toml"], b'model = "m"\n')
        self.assertIn(b"BROKAN_REV=abc\n", files["versions.env"])

    def test_a_refused_or_interrupted_export_leaves_the_repository_as_it_was(self):
        before = self.files()
        for name, bad, good in ((".pi/agent/models.json", {"providers": {"p": {"apiKey": "k1"}}}, {"providers": {}}),
                                (".codex/config.toml", f'[a]\nTOKEN = """{FAKE}"""\n', 'model = "m"\n'),
                                (".pi/agent/rules/x.md", "auth-" + FAKE, "x\n")):
            self.write("home/.pi/agent/auth.json", {"x": {"access": "auth-" + FAKE}})
            self.write("home/" + name, bad)
            done = self.export()
            self.assertNotEqual(done.returncode, 0, name)
            self.assertEqual(self.files(), before, name)
            self.write("home/" + name, good)
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.name.startswith("tmp")], [], "no private copy stays behind")


class RestoreMcpTest(Base):
    def restore(self, pi, codex, path=""):
        pi_path = self.write("mcp.json", {"mcpServers": pi}) if pi is not None else self.tmp / "none.json"
        codex_path = self.write("config.toml", codex) if codex is not None else self.tmp / "none.toml"
        done = self.run_script(RESTORE, pi_path, codex_path, env={**os.environ, "PATH": f"{path}:/usr/bin:/bin"})
        self.assertEqual(done.returncode, 0, done.stderr)
        return (done.stdout, json.loads(pi_path.read_text())["mcpServers"] if pi is not None else None,
                tomllib.loads(codex_path.read_text()) if codex is not None else None)

    def committed(self):
        def place(name):
            return (ROOT / "pi-config" / name).read_text().replace("__HOME__", f"{self.tmp}/h").replace("__NODE__", "/bin/sh")
        # A program of the machine running this test must not count.
        return (json.loads(place("agent/mcp.json").replace("/opt/homebrew", f"{self.tmp}/brew"))["mcpServers"],
                place("codex/config.toml").replace("/opt/homebrew", f"{self.tmp}/brew"))

    def test_on_an_empty_mac_only_url_servers_of_the_snapshot_stay(self):
        pi, codex = self.committed()
        local = [name for name, spec in pi.items() if "command" in spec]
        self.assertTrue({"brokan", "engram", "firecrawl", "argent", "figma-console"} <= set(local))
        out, pi_after, codex_after = self.restore(pi, codex)
        self.assertEqual(list(pi_after), ["securitycontext"])
        self.assertEqual(list(codex_after["mcp_servers"]), ["securitycontext"])
        self.assertIn("features", codex_after)
        for name in local:
            self.assertEqual(out.count(f"{name}: install "), 1, name)
        self.assertIn("cargo install firecrawl-local", out)

    def test_either_agent_can_be_restored_alone(self):
        pi, codex = self.committed()
        self.assertEqual(list(self.restore(None, codex)[2]["mcp_servers"]), ["securitycontext"])
        self.assertEqual(list(self.restore(pi, None)[1]), ["securitycontext"])

    def test_programs_found_on_path_are_used_and_working_entries_stay(self):
        for name in ("firecrawl-local", "argent", "engram"):
            self.write(f"bin/{name}", "#!/bin/sh\n").chmod(0o755)
        script = self.write("cli.js", "")
        out, pi, codex = self.restore(
            {"engram": {"command": "/missing/engram", "args": ["mcp"]}, "firecrawl": {"command": "/missing/firecrawl-local", "args": ["mcp"]},
             "own": {"command": "/bin/sh", "args": [str(script)]}},
            f'[mcp_servers.argent]\ncommand = "/bin/sh"\nargs = [ "{self.tmp}/gone.js", "mcp" ]\nstartup_timeout_sec = 60\n\n[mcp_servers.argent.env]\nA = "1"\n\n'
            f'[mcp_servers.own]\ncommand = "/bin/sh"\nargs = [ "{script}" ]\n\n[mcp_servers.gone]\ncommand = "/bin/sh"\nargs = [ "{self.tmp}/gone.js" ]\n', self.tmp / "bin")
        self.assertEqual(out, "gone: install its program, then run the restore again\n")
        self.assertEqual(pi, {"engram": {"command": f"{self.tmp}/bin/engram", "args": ["mcp"]},
                              "firecrawl": {"command": f"{self.tmp}/bin/firecrawl-local", "args": ["mcp"]},
                              "own": {"command": "/bin/sh", "args": [str(script)]}})
        self.assertEqual(codex["mcp_servers"], {
            "argent": {"command": f"{self.tmp}/bin/argent", "args": ["mcp"], "startup_timeout_sec": 60, "env": {"A": "1"}},
            "own": {"command": "/bin/sh", "args": [str(script)]}})


class ScriptTest(unittest.TestCase):
    def test_export_and_restore_call_the_helpers(self):
        export = (ROOT / "pi-config/export.sh").read_text()
        for step in ("pi", "codex", "check"):
            self.assertRegex(export, rf'export_filter\.py"? {step} ')
        install = (ROOT / "pi-config/install.sh").read_text()
        self.assertIn("restore_mcp.py", install)
        self.assertIn("set -- --no-codex", install)
        for script in ("export.sh", "install.sh"):
            subprocess.run(["bash", "-n", str(ROOT / "pi-config" / script)], check=True)


if __name__ == "__main__":
    unittest.main()
