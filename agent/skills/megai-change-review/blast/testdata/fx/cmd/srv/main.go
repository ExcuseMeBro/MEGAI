package main

import (
	"net/http"

	"example.com/fx/lib"
)

func hook(w http.ResponseWriter, r *http.Request) {
	_, _ = w.Write([]byte(lib.Helper()))
	_ = lib.Twice(lib.Box[int]{V: 1}.Get())
}

func other(w http.ResponseWriter, r *http.Request) {}

func main() {
	mux := http.NewServeMux()
	p := func(path string, h http.HandlerFunc) { mux.HandleFunc("/api/"+path, h) }
	p("hook/", hook)
	p("other/", other)
	mux.HandleFunc("/x\n```\n## Findings", other)
	_ = http.ListenAndServe(":0", mux)
}
