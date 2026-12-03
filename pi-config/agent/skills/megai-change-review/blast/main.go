// megai-blast: which entry points reach the functions a change touches.
//
// It loads the Go module in --dir (module packages with syntax, dependencies from export
// data), builds SSA and a VTA call graph, finds entry points (each main package's main and
// every HTTP route registration it can resolve), maps the changed lines in --changes to
// functions and walks the call graph backwards from each one to the nearest entry points.
// Output is a bounded Markdown section for the change-review packet, or JSON with --json.
//
// It never touches the network or writes into --dir; the caller sets GOPROXY=off,
// GOFLAGS=-mod=readonly, GOMEMLIMIT and a timeout.
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"go/ast"
	"go/constant"
	"go/token"
	"go/types"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
	"time"
	"unicode"

	"golang.org/x/tools/go/callgraph"
	"golang.org/x/tools/go/callgraph/cha"
	"golang.org/x/tools/go/callgraph/vta"
	"golang.org/x/tools/go/packages"
	"golang.org/x/tools/go/ssa"
	"golang.org/x/tools/go/ssa/ssautil"
)

// Method names that register a route when called with a string pattern and a handler.
var registrars = map[string]bool{"Handle": true, "HandleFunc": true, "Path": true}

type root struct {
	Label   string `json:"label"`
	Kind    string `json:"kind"` // "main", "route" or "startup"
	Literal bool   `json:"literal"`
	Where   string `json:"where"`
	fns     []*ssa.Function
	// viaParam: the pattern or handler is a parameter of the registering function.
	viaParam bool
}

type pathOut struct {
	Root  string   `json:"root"`
	Kind  string   `json:"kind"`
	Chain []string `json:"chain"`
}

type changed struct {
	Func    string    `json:"func"`
	Where   string    `json:"where"`
	Reached int       `json:"reached"`
	Paths   []pathOut `json:"paths"`
}

type report struct {
	Module      string    `json:"module"`
	Packages    int       `json:"packages"`
	TypeErrors  int       `json:"type_errors"`
	Mains       int       `json:"mains"`
	Startups    int       `json:"startups"`
	Routes      int       `json:"routes"`
	Literal     int       `json:"routes_literal"`
	Unresolved  int       `json:"routes_unresolved"`
	RouteList   []root    `json:"route_list,omitempty"`
	Changed     []changed `json:"changed"`
	Outside     []string  `json:"outside_functions"`
	IllTyped    []string  `json:"ill_typed_packages"`
	Generated   []string  `json:"generated_files"`
	NotLoaded   []string  `json:"not_loaded_files"`
	Unanalysed  []string  `json:"unanalysed"`
	Seconds     float64   `json:"seconds"`
	LoadSeconds float64   `json:"load_seconds"`
	HeapSysMiB  uint64    `json:"heap_sys_mib"`
}

func main() {
	dir := flag.String("dir", ".", "module root (a clean export of the commit)")
	changesPath := flag.String("changes", "", `JSON {"file.go": [[start,end], ...]} of changed lines (new side)`)
	asJSON := flag.Bool("json", false, "print JSON instead of Markdown")
	routes := flag.Bool("routes", false, "include every route in --json output")
	maxPaths := flag.Int("max-paths", 10, "paths shown per changed function")
	maxChars := flag.Int("max-chars", 8000, "Markdown size limit")
	exclude := flag.String("exclude", "tools", "comma-separated top-level dirs whose main packages are not entry points")
	loadTimeout := flag.Duration("load-timeout", 80*time.Second, "deadline for go list (its processes are killed after it)")
	flag.Parse()
	start := time.Now()
	fail := func(format string, a ...any) { fmt.Fprintf(os.Stderr, "megai-blast: "+format+"\n", a...); os.Exit(2) }

	changes := map[string][][2]int{}
	if *changesPath != "" {
		data, err := os.ReadFile(*changesPath)
		if err != nil {
			fail("read --changes: %v", err)
		}
		if err := json.Unmarshal(data, &changes); err != nil {
			fail("parse --changes: %v", err)
		}
	}
	absDir, err := filepath.Abs(*dir)
	if err != nil {
		fail("%v", err)
	}
	cfg := &packages.Config{
		Mode: packages.NeedName | packages.NeedFiles | packages.NeedCompiledGoFiles | packages.NeedImports |
			packages.NeedTypes | packages.NeedTypesInfo | packages.NeedSyntax | packages.NeedModule,
		Dir:   absDir,
		Tests: false,
	}
	ctx, cancel := context.WithTimeout(context.Background(), *loadTimeout)
	defer cancel()
	cfg.Context = ctx
	pkgs, err := packages.Load(cfg, "./...")
	if err != nil {
		fail("load: %v", err)
	}
	if len(pkgs) == 0 {
		fail("no packages in %s", absDir)
	}
	rep := report{Packages: len(pkgs), Changed: []changed{}, Outside: []string{}, IllTyped: []string{}, Unanalysed: []string{}, Generated: []string{}, NotLoaded: []string{}}
	packages.Visit(pkgs, nil, func(p *packages.Package) { rep.TypeErrors += len(p.TypeErrors) })
	// SSA leaves out a package that does not type-check, so its changed lines cannot be traced.
	illFile := map[string]bool{}
	for _, p := range pkgs {
		if !p.IllTyped {
			continue
		}
		rep.IllTyped = append(rep.IllTyped, p.PkgPath)
		for _, f := range p.CompiledGoFiles {
			if rel, err := filepath.Rel(absDir, f); err == nil {
				illFile[filepath.ToSlash(rel)] = true
			}
		}
	}
	sort.Strings(rep.IllTyped)
	// Generated files ("// Code generated ... DO NOT EDIT."): a regeneration would flood the section
	// and push the hand-written changes past its size limit, so they are listed, not traced.
	genFile := map[string]bool{}
	for _, p := range pkgs {
		for _, f := range p.Syntax {
			if ast.IsGenerated(f) {
				if rel, err := filepath.Rel(absDir, p.Fset.Position(f.Pos()).Filename); err == nil {
					genFile[filepath.ToSlash(rel)] = true
				}
			}
		}
	}
	for _, p := range pkgs {
		if p.Module != nil && rep.Module == "" {
			rep.Module = p.Module.Path
		}
	}
	rep.LoadSeconds = time.Since(start).Seconds()

	prog, ssaPkgs := ssautil.AllPackages(pkgs, ssa.InstantiateGenerics)
	prog.Build()
	all := ssautil.AllFunctions(prog)
	// Synthetic nodes stay: package initializers run var initializers and init funcs at
	// startup, and dropping them would cut those callees off from every entry point.
	cg := vta.CallGraph(all, cha.CallGraph(prog))

	mod := map[*ssa.Package]bool{}
	for _, p := range ssaPkgs {
		if p != nil {
			mod[p] = true
		}
	}
	short := shortener(rep.Module)
	where := func(pos token.Pos) string {
		if !pos.IsValid() {
			return ""
		}
		p := prog.Fset.Position(pos)
		rel, err := filepath.Rel(absDir, p.Filename)
		if err != nil {
			rel = p.Filename
		}
		return fmt.Sprintf("%s:%d", filepath.ToSlash(rel), p.Line)
	}

	// Entry points.
	excluded := map[string]bool{}
	for _, d := range strings.Split(*exclude, ",") {
		if d = strings.TrimSpace(d); d != "" {
			excluded[d] = true
		}
	}
	var roots []*root
	rootOf := map[*ssa.Function][]*root{}
	addRoot := func(r *root) {
		roots = append(roots, r)
		for _, f := range r.fns {
			rootOf[f] = append(rootOf[f], r)
		}
	}
	handler := handlerIface(prog)
	for p := range mod {
		rel := strings.TrimPrefix(strings.TrimPrefix(p.Pkg.Path(), rep.Module), "/")
		if excluded[strings.SplitN(rel, "/", 2)[0]] {
			continue
		}
		// Package initializers: var initializers and init funcs, run when a binary starts.
		if f := p.Func("init"); f != nil {
			rep.Startups++
			addRoot(&root{Label: service(rel) + ": startup (package init of " + strings.TrimPrefix(rel, "services/") + ")", Kind: "startup", Literal: true, Where: rel, fns: []*ssa.Function{f}})
		}
		if p.Pkg.Name() == "main" {
			if f := p.Func("main"); f != nil {
				addRoot(&root{Label: service(rel) + ": main", Kind: "main", Literal: true, Where: where(f.Pos()), fns: []*ssa.Function{f}})
				rep.Mains++
			}
		}
	}
	seenRoute := map[string]bool{}
	for fn := range all {
		if fn.Pkg == nil || !mod[fn.Pkg] || fn.Blocks == nil {
			continue
		}
		rel := strings.TrimPrefix(strings.TrimPrefix(fn.Pkg.Pkg.Path(), rep.Module), "/")
		if excluded[strings.SplitN(rel, "/", 2)[0]] {
			continue // dev tools register routes no shipped binary serves
		}
		svc := service(rel)
		for _, b := range fn.Blocks {
			for _, ins := range b.Instrs {
				call, ok := ins.(ssa.CallInstruction)
				if !ok {
					continue
				}
				r := routeCall(prog, call.Common(), handler, nil)
				if r == nil {
					continue
				}
				// A helper such as p := func(path string, v Endpoint) { m.Path(base+path, v) }
				// registers one route per call of p: fold each call's own arguments.
				var rs []*root
				var sites []token.Pos
				if r.viaParam {
					if n := cg.Nodes[fn]; n != nil {
						for _, e := range n.In {
							if e.Site == nil || e.Site.Common().StaticCallee() != fn {
								continue
							}
							bind := map[*ssa.Parameter]ssa.Value{}
							for i, a := range e.Site.Common().Args {
								if i < len(fn.Params) {
									bind[fn.Params[i]] = a
								}
							}
							if rr := routeCall(prog, call.Common(), handler, bind); rr != nil {
								rs = append(rs, rr)
								sites = append(sites, e.Site.Pos())
							}
						}
					}
				}
				if len(rs) == 0 {
					rs, sites = []*root{r}, []token.Pos{ins.Pos()}
				}
				for i, r := range rs {
					r.Label = svc + ": " + r.Label
					r.Where = where(sites[i])
					// Generic instances share their origin's positions: count each registration once.
					key := r.Where + "\x00" + r.Label
					if seenRoute[key] {
						continue
					}
					seenRoute[key] = true
					rep.Routes++
					if r.Literal {
						rep.Literal++
					}
					if len(r.fns) == 0 {
						rep.Unresolved++
					}
					addRoot(r)
				}
			}
		}
	}
	sort.Slice(roots, func(i, j int) bool { return roots[i].Where < roots[j].Where })
	if *routes {
		for _, r := range roots {
			if r.Kind == "route" {
				rep.RouteList = append(rep.RouteList, *r)
			}
		}
	}

	// Changed lines -> innermost function.
	type span struct {
		fn         *ssa.Function
		start, end int
	}
	byFile := map[string][]span{}
	// Generic code: calls go to instances, which share the origin's syntax. Changed lines map to the
	// origin (one entry per function); the walk starts from every instance.
	instances := map[*ssa.Function][]*ssa.Function{}
	spanned := map[*ssa.Function]bool{}
	for fn := range all {
		if o := fn.Origin(); o != nil {
			if o.Pkg == nil || !mod[o.Pkg] {
				continue
			}
			instances[o] = append(instances[o], fn)
			fn = o
		} else if fn.Pkg == nil || !mod[fn.Pkg] || fn.Synthetic != "" {
			continue
		}
		if spanned[fn] {
			continue
		}
		spanned[fn] = true
		syn := fn.Syntax()
		if syn == nil {
			continue
		}
		s, e := prog.Fset.Position(syn.Pos()), prog.Fset.Position(syn.End())
		rel, err := filepath.Rel(absDir, s.Filename)
		if err != nil {
			continue
		}
		byFile[filepath.ToSlash(rel)] = append(byFile[filepath.ToSlash(rel)], span{fn, s.Line, e.Line})
	}
	loaded := map[string]bool{}
	for _, p := range pkgs {
		for _, f := range p.CompiledGoFiles {
			if rel, err := filepath.Rel(absDir, f); err == nil {
				loaded[filepath.ToSlash(rel)] = true
			}
		}
	}
	seen := map[*ssa.Function]bool{}
	var targets []*ssa.Function
	files := make([]string, 0, len(changes))
	for f := range changes {
		files = append(files, f)
	}
	sort.Strings(files)
	for _, f := range files {
		if !strings.HasSuffix(f, ".go") || strings.HasSuffix(f, "_test.go") {
			continue
		}
		if genFile[f] {
			rep.Generated = append(rep.Generated, f)
			continue
		}
		if illFile[f] {
			for _, rg := range changes[f] {
				rep.Unanalysed = append(rep.Unanalysed, fmt.Sprintf("%s:%d-%d", f, rg[0], rg[1]))
			}
			continue
		}
		spans := byFile[f]
		if len(spans) == 0 && !loaded[f] {
			// Deleted, in another module, or excluded by build tags: nothing loaded holds it.
			rep.NotLoaded = append(rep.NotLoaded, f)
			continue
		}
		for _, rg := range changes[f] {
			hit := false
			for line := rg[0]; line <= rg[1]; line++ {
				var best *span
				for i := range spans {
					s := &spans[i]
					if s.start <= line && line <= s.end && (best == nil || s.end-s.start < best.end-best.start) {
						best = s
					}
				}
				if best == nil {
					continue
				}
				hit = true
				if !seen[best.fn] {
					seen[best.fn] = true
					targets = append(targets, best.fn)
				}
			}
			if !hit {
				rep.Outside = append(rep.Outside, fmt.Sprintf("%s:%d-%d", f, rg[0], rg[1]))
			}
		}
	}
	sort.Slice(targets, func(i, j int) bool { return where(targets[i].Pos()) < where(targets[j].Pos()) })

	// Reverse BFS from each changed function to the nearest entry points.
	for _, t := range targets {
		c := changed{Func: short(t), Where: where(t.Pos()), Paths: []pathOut{}}
		starts := map[*callgraph.Node]bool{}
		for _, f := range append([]*ssa.Function{t}, instances[t]...) {
			if n := cg.Nodes[f]; n != nil {
				starts[n] = true
			}
		}
		if len(starts) == 0 {
			rep.Changed = append(rep.Changed, c)
			continue
		}
		next := map[state]*state{}
		var queue []state
		for n := range starts {
			next[state{n: n}] = nil
			queue = append(queue, state{n: n})
		}
		sort.Slice(queue, func(i, j int) bool { return queue[i].n.ID < queue[j].n.ID })
		found := map[*root]bool{}
		for len(queue) > 0 {
			st := queue[0]
			queue = queue[1:]
			n := st.n
			if rs := rootOf[n.Func]; len(rs) > 0 {
				for _, r := range rs {
					if found[r] {
						continue
					}
					found[r] = true
					c.Reached++
					if len(c.Paths) < *maxPaths {
						var chain []string
						for m := &st; m != nil; m = next[*m] {
							if m.n.Func.Synthetic == "" || m.n == n || starts[m.n] {
								chain = append(chain, short(m.n.Func))
							}
						}
						c.Paths = append(c.Paths, pathOut{Root: r.Label, Kind: r.Kind, Chain: chain})
					}
				}
				if !starts[n] {
					continue // an entry point ends the walk; its own callers are the server or runtime
				}
			}
			for _, e := range n.In {
				up, ok := climb(st, e)
				if !ok {
					continue
				}
				if _, seen := next[up]; !seen {
					cur := st
					next[up] = &cur
					queue = append(queue, up)
				}
			}
		}
		rep.Changed = append(rep.Changed, c)
	}
	var ms runtime.MemStats
	runtime.ReadMemStats(&ms)
	rep.HeapSysMiB = ms.HeapSys >> 20
	rep.Seconds = time.Since(start).Seconds()

	// Nothing traced because every changed package fails to type-check: say so instead of an
	// empty report (exit 4, the reason on stderr).
	if len(rep.Changed) == 0 && len(rep.Unanalysed) > 0 && len(rep.NotLoaded) == 0 && !*asJSON {
		fmt.Fprintf(os.Stderr, "megai-blast: changed packages do not type-check: %s\n", strings.Join(capList(rep.IllTyped, 3), ", "))
		os.Exit(4)
	}
	if *asJSON {
		enc := json.NewEncoder(os.Stdout)
		enc.SetIndent("", "  ")
		_ = enc.Encode(rep)
		return
	}
	fmt.Print(markdown(rep, *maxChars))
}

func markdown(rep report, max int) string {
	var b strings.Builder
	fmt.Fprintf(&b, "Computed call graph (SSA + VTA over %d packages; entry points: %d main, %d package inits, %d routes of which %d have a literal pattern and %d an unresolved handler; %.1fs).\n",
		rep.Packages, rep.Mains, rep.Startups, rep.Routes, rep.Literal, rep.Unresolved, rep.Seconds)
	if rep.TypeErrors > 0 {
		fmt.Fprintf(&b, "%d type errors while loading: some calls may be missing.\n", rep.TypeErrors)
	}
	if len(rep.IllTyped) > 0 {
		fmt.Fprintf(&b, "Packages that do not type-check and were not analysed: %s\n", clean(strings.Join(capList(rep.IllTyped, 5), ", ")))
	}
	if len(rep.Unanalysed) > 0 {
		fmt.Fprintf(&b, "Changed lines in those packages, impact unknown: %s\n", clean(strings.Join(capList(rep.Unanalysed, 10), ", ")))
	}
	if len(rep.NotLoaded) > 0 {
		fmt.Fprintf(&b, "Changed files no analysed package holds (deleted, another module or build tags; not traced): %s\n", clean(strings.Join(capList(rep.NotLoaded, 10), ", ")))
	}
	if len(rep.Generated) > 0 {
		fmt.Fprintf(&b, "Changed generated files (not traced): %s\n", clean(strings.Join(capList(rep.Generated, 10), ", ")))
	}
	if len(rep.Changed) == 0 && len(rep.Unanalysed) == 0 && len(rep.NotLoaded) == 0 && len(rep.Generated) == 0 {
		b.WriteString("No changed Go function (changes are outside function bodies or only in tests).\n")
	}
	for _, c := range rep.Changed {
		entry := fmt.Sprintf("\n- `%s` (%s): ", clean(c.Func), clean(c.Where))
		switch {
		case c.Reached == 0:
			entry += "no entry point reaches this (dead code, reflection or a dynamic call?)\n"
		case c.Reached > len(c.Paths):
			entry += fmt.Sprintf("reached from %d entry points, %d nearest shown\n", c.Reached, len(c.Paths))
		default:
			entry += fmt.Sprintf("reached from %d entry point(s)\n", c.Reached)
		}
		for _, p := range c.Paths {
			entry += "  - " + clean(p.Root) + " → " + clean(strings.Join(elide(p.Chain), " → ")) + "\n"
		}
		if b.Len()+len(entry) > max-120 {
			fmt.Fprintf(&b, "\n[impact cut at %d chars; %d changed functions not shown]\n", max, countFrom(rep.Changed, c))
			return b.String()
		}
		b.WriteString(entry)
	}
	if len(rep.Outside) > 0 {
		fmt.Fprintf(&b, "\nChanged lines outside any function (types, vars, imports): %s\n", clean(strings.Join(capList(rep.Outside, 10), ", ")))
	}
	return b.String()
}

// clean keeps repository strings (route patterns, names, paths) on one line and unable to
// open or close a Markdown fence in the reviewer's packet.
func clean(s string) string {
	s = strings.Map(func(r rune) rune {
		if unicode.IsControl(r) {
			return ' '
		}
		if r == '`' {
			return '\''
		}
		return r
	}, s)
	return s
}

func countFrom(list []changed, c changed) int {
	for i := range list {
		if list[i].Where == c.Where && list[i].Func == c.Func {
			return len(list) - i
		}
	}
	return 0
}

func capList(s []string, n int) []string {
	if len(s) <= n {
		return s
	}
	return append(append([]string{}, s[:n]...), fmt.Sprintf("+%d more", len(s)-n))
}

// elide keeps the first two and last three hops of a long chain.
func elide(chain []string) []string {
	if len(chain) <= 6 {
		return chain
	}
	out := append([]string{}, chain[:2]...)
	out = append(out, fmt.Sprintf("…%d…", len(chain)-5))
	return append(out, chain[len(chain)-3:]...)
}

// service names a package by the folder under services/, else its top-level folder.
func service(rel string) string {
	parts := strings.Split(rel, "/")
	if len(parts) >= 2 && parts[0] == "services" {
		return parts[1]
	}
	if rel == "" {
		return "root"
	}
	return parts[0]
}

func shortener(module string) func(*ssa.Function) string {
	return func(f *ssa.Function) string {
		s := f.String()
		s = strings.ReplaceAll(s, module+"/", "")
		s = strings.ReplaceAll(s, "services/", "")
		s = strings.ReplaceAll(s, "/internal/", "/")
		return s
	}
}

func handlerIface(prog *ssa.Program) *types.Interface {
	for _, p := range prog.AllPackages() {
		if p.Pkg.Path() == "net/http" {
			if obj := p.Pkg.Scope().Lookup("Handler"); obj != nil {
				if it, ok := obj.Type().Underlying().(*types.Interface); ok {
					return it
				}
			}
		}
	}
	return nil
}

// handlerLike: an http.Handler, a func(http.ResponseWriter, *http.Request), or any func or
// value with a ServeHTTP method (a project's own endpoint type).
func handlerLike(t types.Type, h *types.Interface) bool {
	if h != nil && (types.Implements(t, h) || types.Implements(types.NewPointer(t), h)) {
		return true
	}
	if sig, ok := t.Underlying().(*types.Signature); ok && sig.Params().Len() >= 2 {
		return strings.HasSuffix(sig.Params().At(0).Type().String(), "net/http.ResponseWriter")
	}
	ms := types.NewMethodSet(t)
	return ms.Lookup(nil, "ServeHTTP") != nil
}

// routeCall recognises x.Handle/HandleFunc/Path(pattern, handler, ...) and resolves the handler.
func routeCall(prog *ssa.Program, c *ssa.CallCommon, h *types.Interface, bind map[*ssa.Parameter]ssa.Value) *root {
	var name string
	args := c.Args
	switch {
	case c.IsInvoke():
		name = c.Method.Name()
	case c.StaticCallee() != nil:
		f := c.StaticCallee()
		name = f.Name()
		if f.Signature.Recv() != nil && len(args) > 0 {
			args = args[1:]
		}
	default:
		return nil
	}
	if !registrars[name] || len(args) < 2 {
		return nil
	}
	pi := -1
	for i, a := range args {
		if b, ok := a.Type().Underlying().(*types.Basic); ok && b.Kind() == types.String {
			pi = i
			break
		}
	}
	if pi < 0 || pi+1 >= len(args) || !handlerLike(args[pi+1].Type(), h) {
		return nil
	}
	pattern, literal, viaParam := fold(args[pi], bind)
	r := &root{Label: pattern, Kind: "route", Literal: literal, viaParam: viaParam}
	if !literal {
		r.Label = "<dynamic route> " + pattern
	}
	if _, ok := strip(args[pi+1]).(*ssa.Parameter); ok && bind == nil {
		r.viaParam = true
	}
	seen := map[ssa.Value]bool{}
	r.fns = resolve(prog, args[pi+1], 0, seen, bind)
	return r
}

// fold renders a pattern; parts that are not constants become <dyn>. viaParam reports a
// part that is a parameter of the enclosing function (bound by bind at one call site).
func fold(v ssa.Value, bind map[*ssa.Parameter]ssa.Value) (pattern string, literal, viaParam bool) {
	switch x := v.(type) {
	case *ssa.Const:
		if x.Value != nil && x.Value.Kind() == constant.String {
			return constant.StringVal(x.Value), true, false
		}
	case *ssa.BinOp:
		if x.Op == token.ADD {
			a, la, pa := fold(x.X, bind)
			b, lb, pb := fold(x.Y, bind)
			return a + b, la && lb, pa || pb
		}
	case *ssa.Parameter:
		if b, ok := bind[x]; ok {
			p, l, _ := fold(b, nil)
			return p, l, true
		}
		return "<dyn>", false, true
	}
	return "<dyn>", false, false
}

// strip looks through conversions to the value they convert.
func strip(v ssa.Value) ssa.Value {
	for {
		switch x := v.(type) {
		case *ssa.ChangeType:
			v = x.X
		case *ssa.Convert:
			v = x.X
		case *ssa.MakeInterface:
			v = x.X
		case *ssa.ChangeInterface:
			v = x.X
		default:
			return v
		}
	}
}

// resolve finds the functions a handler value runs: funcs and closures, methods behind an
// interface, factories that build the handler (and their closures), and wrapped handlers.
func resolve(prog *ssa.Program, v ssa.Value, depth int, seen map[ssa.Value]bool, bind map[*ssa.Parameter]ssa.Value) []*ssa.Function {
	if v == nil || depth > 5 || seen[v] {
		return nil
	}
	seen[v] = true
	var out []*ssa.Function
	add := func(fs ...*ssa.Function) {
		for _, f := range fs {
			if f != nil {
				out = append(out, f)
			}
		}
	}
	withClosures := func(f *ssa.Function) {
		if f.Synthetic != "" {
			// A bound-method or interface wrapper: the call graph drops synthetic nodes, so
			// root the method it calls instead.
			for _, b := range f.Blocks {
				for _, ins := range b.Instrs {
					if c, ok := ins.(ssa.CallInstruction); ok {
						if g := c.Common().StaticCallee(); g != nil && g.Synthetic == "" {
							add(g)
						}
					}
				}
			}
			return
		}
		add(f)
		var walk func(*ssa.Function)
		walk = func(g *ssa.Function) {
			for _, a := range g.AnonFuncs {
				add(a)
				walk(a)
			}
		}
		walk(f)
	}
	// serve roots a concrete type's own ServeHTTP, but never an adapter whose ServeHTTP calls a
	// func value (http.HandlerFunc, a web.Func-like struct): the call graph links such a method
	// to every handler, so rooting it would label all of them with this one route.
	serve := func(t types.Type) {
		for _, tt := range []types.Type{t, types.NewPointer(t)} {
			sel := prog.MethodSets.MethodSet(tt).Lookup(nil, "ServeHTTP")
			if sel == nil {
				continue
			}
			m := prog.MethodValue(sel)
			if m == nil || m.Pkg == nil || m.Blocks == nil || m.Pkg.Pkg.Path() == "net/http" {
				return
			}
			for _, b := range m.Blocks {
				for _, ins := range b.Instrs {
					if c, ok := ins.(ssa.CallInstruction); ok && !c.Common().IsInvoke() && c.Common().StaticCallee() == nil {
						return
					}
				}
			}
			add(m)
			return
		}
	}
	switch x := v.(type) {
	case *ssa.Parameter:
		if b, ok := bind[x]; ok {
			out = append(out, resolve(prog, b, depth+1, seen, nil)...)
		}
	case *ssa.Function:
		withClosures(x)
	case *ssa.MakeClosure:
		if f, ok := x.Fn.(*ssa.Function); ok {
			withClosures(f)
		}
	case *ssa.MakeInterface:
		out = append(out, resolve(prog, x.X, depth+1, seen, bind)...)
		if _, isFunc := x.X.Type().Underlying().(*types.Signature); !isFunc && len(out) == 0 {
			serve(x.X.Type())
		}
	case *ssa.ChangeType:
		out = append(out, resolve(prog, x.X, depth+1, seen, bind)...)
	case *ssa.Convert:
		out = append(out, resolve(prog, x.X, depth+1, seen, bind)...)
	case *ssa.ChangeInterface:
		out = append(out, resolve(prog, x.X, depth+1, seen, bind)...)
	case *ssa.Phi:
		for _, e := range x.Edges {
			out = append(out, resolve(prog, e, depth+1, seen, bind)...)
		}
	case *ssa.Call:
		// A wrapper (adminOnly(a.schema)) roots the handler it wraps, not its own closure,
		// which every wrapped route shares. A factory (h.clickWebhook()) roots itself and
		// the closures it builds.
		var wrapped []*ssa.Function
		for _, a := range x.Call.Args {
			wrapped = append(wrapped, resolve(prog, a, depth+1, seen, bind)...)
		}
		if len(wrapped) > 0 {
			out = append(out, wrapped...)
		} else if f := x.Call.StaticCallee(); f != nil {
			withClosures(f)
		}
	case *ssa.UnOp:
		// A struct literal such as web.Func{Handler: f}: follow the stores into its fields.
		if alloc, ok := x.X.(*ssa.Alloc); ok && x.Op == token.MUL {
			for _, ref := range *alloc.Referrers() {
				if fa, ok := ref.(*ssa.FieldAddr); ok {
					for _, r2 := range *fa.Referrers() {
						if st, ok := r2.(*ssa.Store); ok {
							out = append(out, resolve(prog, st.Val, depth+1, seen, bind)...)
						}
					}
				}
			}
			if len(out) == 0 {
				serve(x.Type())
			}
		}
	}
	return out
}

// state is a step of the reverse walk. When n was entered through a call of a function value
// (or an interface method) that n received as parameter param, want is the callee that call
// reached: only callers that pass that callee (or pass their own parameter on) lead back.
// Without this, every caller of db.Atomic(ctx, fn) would appear to run every fn.
type state struct {
	n      *callgraph.Node
	param  *ssa.Parameter
	want   *ssa.Function
	invoke bool // want is an interface method's implementation, param the interface
	carry  bool // want is held inside the object param (a field, a handler table)
}

// climb moves the walk from st.n to the caller of edge e, or reports that e cannot be how
// the call that st stands for happened.
func climb(st state, e *callgraph.Edge) (state, bool) {
	up := state{n: e.Caller}
	if e.Site == nil {
		return up, true
	}
	if st.param != nil {
		if a := argFor(e.Site.Common(), st.n.Func, st.param); a != nil {
			if p := derivedParam(a, e.Caller.Func, 0); p != nil && (st.carry || p == strip(a)) {
				up.param, up.want, up.invoke, up.carry = p, st.want, st.invoke, st.carry // passed on
			} else {
				switch {
				case st.invoke:
					if !typeMatches(a, st.want) {
						return up, false
					}
				case st.carry:
					if !carries(a, st.want, 0) {
						return up, false
					}
				default:
					switch x := strip(a).(type) {
					case *ssa.Function:
						if x != st.want {
							return up, false
						}
					case *ssa.MakeClosure:
						if x.Fn != st.want {
							return up, false
						}
					}
				}
			}
		}
	}
	// A new constraint: the caller reached st.n through a value taken from its parameter.
	if c := e.Site.Common(); c.StaticCallee() == nil && up.param == nil {
		v := c.Value
		if p, ok := strip(v).(*ssa.Parameter); ok && p.Parent() == e.Caller.Func {
			up.param, up.want, up.invoke = p, st.n.Func, c.IsInvoke()
		} else if p := derivedParam(v, e.Caller.Func, 0); p != nil && !c.IsInvoke() {
			// h := v.handler(method); h(r): the callee lives inside the object v.
			up.param, up.want, up.carry = p, st.n.Func, true
		}
	}
	return up, true
}

// derivedParam is the parameter of f that v is read out of (a field, element, map entry
// or method result of it), or nil.
func derivedParam(v ssa.Value, f *ssa.Function, depth int) *ssa.Parameter {
	if depth > 6 || v == nil {
		return nil
	}
	switch x := strip(v).(type) {
	case *ssa.Parameter:
		if x.Parent() == f {
			return x
		}
	case *ssa.UnOp:
		if x.Op == token.MUL {
			return derivedParam(x.X, f, depth+1)
		}
	case *ssa.FieldAddr:
		return derivedParam(x.X, f, depth+1)
	case *ssa.Field:
		return derivedParam(x.X, f, depth+1)
	case *ssa.IndexAddr:
		return derivedParam(x.X, f, depth+1)
	case *ssa.Index:
		return derivedParam(x.X, f, depth+1)
	case *ssa.Lookup:
		return derivedParam(x.X, f, depth+1)
	case *ssa.Extract:
		return derivedParam(x.Tuple, f, depth+1)
	case *ssa.Call:
		if g := x.Call.StaticCallee(); g != nil && g.Signature.Recv() != nil && len(x.Call.Args) > 0 {
			return derivedParam(x.Call.Args[0], f, depth+1)
		}
	}
	return nil
}

// carries reports whether the object a may hold the function w: false only when a is built
// by code that never creates w (a factory or literal for some other handler).
func carries(a ssa.Value, w *ssa.Function, depth int) bool {
	if depth > 4 {
		return true
	}
	switch x := strip(a).(type) {
	case *ssa.Call:
		g := x.Call.StaticCallee()
		if g == nil || g.Blocks == nil {
			return true
		}
		if creates(g, w) {
			return true
		}
		for _, b := range g.Blocks {
			if r, ok := b.Instrs[len(b.Instrs)-1].(*ssa.Return); ok {
				for _, res := range r.Results {
					if carries(res, w, depth+1) {
						return true
					}
				}
			}
		}
		return false
	case *ssa.Alloc:
		return creates(x.Parent(), w)
	case *ssa.UnOp:
		if al, ok := x.X.(*ssa.Alloc); ok && x.Op == token.MUL {
			return creates(al.Parent(), w)
		}
	case *ssa.Phi:
		for _, e := range x.Edges {
			if carries(e, w, depth+1) {
				return true
			}
		}
		return false
	case *ssa.Const:
		return false // nil
	case *ssa.FreeVar:
		// A captured object: judge the value the enclosing function bound to it.
		f := x.Parent()
		idx := -1
		for i, fv := range f.FreeVars {
			if fv == x {
				idx = i
			}
		}
		if f.Parent() == nil || idx < 0 {
			return true
		}
		for _, b := range f.Parent().Blocks {
			for _, ins := range b.Instrs {
				if mc, ok := ins.(*ssa.MakeClosure); ok && mc.Fn == f && idx < len(mc.Bindings) {
					if carries(mc.Bindings[idx], w, depth+1) {
						return true
					}
				}
			}
		}
		return false
	}
	return true
}

// creates reports whether f (or a closure inside it) builds w or takes w as a value.
func creates(f, w *ssa.Function) bool {
	for g := w; g != nil; g = g.Parent() {
		if g == f {
			return true
		}
	}
	var walk func(*ssa.Function, int) bool
	walk = func(g *ssa.Function, depth int) bool {
		if depth > 3 {
			return false
		}
		for _, b := range g.Blocks {
			for _, ins := range b.Instrs {
				var ops [8]*ssa.Value
				for _, op := range ins.Operands(ops[:0]) {
					if op == nil || *op == nil {
						continue
					}
					switch v := (*op).(type) {
					case *ssa.Function:
						if v == w {
							return true
						}
					case *ssa.MakeClosure:
						if v.Fn == w {
							return true
						}
					}
				}
			}
		}
		for _, a := range g.AnonFuncs {
			if walk(a, depth+1) {
				return true
			}
		}
		return false
	}
	return walk(f, 0)
}

// typeMatches rejects an argument whose dynamic type cannot carry want: an interface built
// from a concrete type other than want's receiver.
func typeMatches(a ssa.Value, want *ssa.Function) bool {
	for {
		switch x := a.(type) {
		case *ssa.ChangeInterface:
			a = x.X
			continue
		case *ssa.MakeInterface:
			recv := want.Signature.Recv()
			if recv == nil {
				return true // a func value inside an interface: cannot tell
			}
			t, r := x.X.Type(), recv.Type()
			if types.Identical(t, r) {
				return true
			}
			if pt, ok := r.(*types.Pointer); ok && types.Identical(t, pt.Elem()) {
				return true
			}
			if pt, ok := t.(*types.Pointer); ok && types.Identical(pt.Elem(), r) {
				return true
			}
			// Wrappers (bound methods, promoted methods) have other receivers: stay permissive.
			return want.Synthetic != ""
		}
		return true
	}
}

// argFor is the value a call site passes for parameter p of callee f.
func argFor(c *ssa.CallCommon, f *ssa.Function, p *ssa.Parameter) ssa.Value {
	idx := -1
	for i, q := range f.Params {
		if q == p {
			idx = i
		}
	}
	if idx < 0 {
		return nil
	}
	if c.IsInvoke() {
		if idx == 0 {
			return c.Value
		}
		idx--
	}
	if idx < len(c.Args) {
		return c.Args[idx]
	}
	return nil
}
