package main

import (
	"net/http"

	"example.com/fx/lib"
)

// A dev tool: its route is not an entry point of any shipped binary.
func main() {
	http.HandleFunc("/debug/helper", func(w http.ResponseWriter, r *http.Request) { _, _ = w.Write([]byte(lib.Helper())) })
}
