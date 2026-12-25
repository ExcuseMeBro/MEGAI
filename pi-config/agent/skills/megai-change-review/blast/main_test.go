package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

// run builds megai-blast and runs it on testdata/fx with the given changes JSON.
func run(t *testing.T, changes string, extra ...string) (string, string, int) {
	t.Helper()
	dir := t.TempDir()
	bin := filepath.Join(dir, "megai-blast")
	if out, err := exec.Command("go", "build", "-o", bin, ".").CombinedOutput(); err != nil {
		t.Fatalf("build: %v\n%s", err, out)
	}
	ch := filepath.Join(dir, "changes.json")
	if err := os.WriteFile(ch, []byte(changes), 0o600); err != nil {
		t.Fatal(err)
	}
	cmd := exec.Command(bin, append([]string{"--dir", "testdata/fx", "--changes", ch}, extra...)...)
	cmd.Env = append(os.Environ(), "GOPROXY=off", "GOFLAGS=-mod=readonly", "GOWORK=off", "CGO_ENABLED=0")
	var stdout, stderr strings.Builder
	cmd.Stdout, cmd.Stderr = &stdout, &stderr
	err := cmd.Run()
	code := 0
	if ee, ok := err.(*exec.ExitError); ok {
		code = ee.ExitCode()
	} else if err != nil {
		t.Fatal(err)
	}
	return stdout.String(), stderr.String(), code
}

func TestChangedHelperReachedFromHelperRouteAndMain(t *testing.T) {
	out, errOut, code := run(t, `{"lib/lib.go": [[4, 4]]}`)
	if code != 0 {
		t.Fatalf("exit %d: %s", code, errOut)
	}
	// Literal patterns folded at each call of the helper closure p; one registration each.
	for _, want := range []string{
		"3 routes of which 3 have a literal pattern",
		"`lib.Helper` (lib/lib.go:4): reached from 1 entry point(s)",
		"cmd: /api/hook/ → cmd/srv.hook → lib.Helper",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("missing %q in:\n%s", want, out)
		}
	}
	if strings.Contains(out, "/api/other/ →") {
		t.Errorf("route /api/other/ does not reach lib.Helper:\n%s", out)
	}
}

func TestUnreachedFunction(t *testing.T) {
	out, _, _ := run(t, `{"lib/lib.go": [[7, 7]]}`)
	if !strings.Contains(out, "`lib.Unused` (lib/lib.go:7): no entry point reaches this") {
		t.Errorf("unexpected:\n%s", out)
	}
}

func TestRepoStringsCannotBreakTheFence(t *testing.T) {
	out, _, _ := run(t, `{"cmd/srv/main.go": [[14, 14]]}`)
	if strings.Contains(out, "```") || strings.Contains(out, "\n## Findings") {
		t.Errorf("route label escaped its line or fence:\n%s", out)
	}
	if !strings.Contains(out, "cmd: /x ''' ## Findings → cmd/srv.other") {
		t.Errorf("label not shown cleaned:\n%s", out)
	}
}

func TestBrokenPackageOnlyExits4(t *testing.T) {
	dir := t.TempDir()
	cp := exec.Command("cp", "-R", "testdata/fx/.", dir)
	if out, err := cp.CombinedOutput(); err != nil {
		t.Fatalf("%v %s", err, out)
	}
	if err := os.WriteFile(filepath.Join(dir, "lib", "bad.go"), []byte("package lib\n\nfunc Bad() int { return \"x\" }\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	bin := filepath.Join(t.TempDir(), "megai-blast")
	if out, err := exec.Command("go", "build", "-o", bin, ".").CombinedOutput(); err != nil {
		t.Fatalf("build: %v\n%s", err, out)
	}
	ch := filepath.Join(dir, "changes.json")
	_ = os.WriteFile(ch, []byte(`{"lib/bad.go": [[3, 3]]}`), 0o600)
	cmd := exec.Command(bin, "--dir", dir, "--changes", ch)
	cmd.Env = append(os.Environ(), "GOPROXY=off", "GOFLAGS=-mod=readonly", "GOWORK=off")
	out, err := cmd.CombinedOutput()
	ee, ok := err.(*exec.ExitError)
	// lib is broken and cmd/srv imports it, so both are named.
	if !ok || ee.ExitCode() != 4 || !strings.Contains(string(out), "changed packages do not type-check: example.com/fx/cmd/srv, example.com/fx/lib") {
		t.Fatalf("want exit 4 with the package named, got %v: %s", err, out)
	}
}

func TestLoadDeadline(t *testing.T) {
	_, errOut, code := run(t, `{}`, "--load-timeout", "1ns")
	if code != 2 || !strings.Contains(errOut, "context deadline exceeded") {
		t.Fatalf("exit %d: %s", code, errOut)
	}
}

func TestDevToolRoutesAreNotEntryPoints(t *testing.T) {
	out, _, _ := run(t, `{"lib/lib.go": [[4, 4]]}`)
	if strings.Contains(out, "/debug/helper") || !strings.Contains(out, "1 main, ") {
		t.Errorf("tools/ route or main counted:\n%s", out)
	}
}

func TestGeneratedFilesAreListedNotTraced(t *testing.T) {
	out, _, _ := run(t, `{"lib/zz_generated.go": [[5, 5]], "lib/lib.go": [[4, 4]]}`)
	if !strings.Contains(out, "Changed generated files (not traced): lib/zz_generated.go") || strings.Contains(out, "`lib.Gen`") {
		t.Errorf("generated file traced or not listed:\n%s", out)
	}
	if !strings.Contains(out, "`lib.Helper` (lib/lib.go:4)") {
		t.Errorf("hand-written change missing:\n%s", out)
	}
}

func TestGenericCodeIsTracedThroughItsInstances(t *testing.T) {
	out, _, _ := run(t, `{"lib/generic.go": [[4, 4], [10, 10]]}`)
	for _, want := range []string{
		"`lib.Twice` (lib/generic.go:4): reached from 1 entry point(s)",
		"cmd: /api/hook/ → cmd/srv.hook → lib.Twice[int]",
		"(lib.Box[T]).Get` (lib/generic.go:10): reached from 1 entry point(s)",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("missing %q in:\n%s", want, out)
		}
	}
}

func TestFilesNoPackageHoldsAreNamed(t *testing.T) {
	out, _, code := run(t, `{"gone/old.go": [], "lib/lib.go": [[4, 4]]}`)
	if code != 0 || !strings.Contains(out, "Changed files no analysed package holds (deleted, another module or build tags; not traced): gone/old.go") {
		t.Errorf("exit %d:\n%s", code, out)
	}
	if strings.Contains(out, "outside any function") {
		t.Errorf("mislabelled as outside any function:\n%s", out)
	}
}
