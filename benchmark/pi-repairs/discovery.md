# Pi live discovery: megai#2280

Baseline `fbfb427`. Both versions run the same tgrep 1.3.0 on the Mac, without
indexing. The new tool spawns argv directly and abbreviates the cwd prefix in
the display, not in the scan. Use the usual line mode for source hits.

## Local tool

20 alternating pairs after two warm pairs per scope; Node 26 loaded both
extension factories once using the same minimal Pi stubs as
`tests/pi-tgrep-extension.test.mjs`. Time the awaited `execute` call including
each fresh process. Assert the same sorted hits after expanding `./`, and check
the opt-in paths against distinct matching files. All cases fit both display
limits. Linux uses a temporary copy of the same tracked scripts; no remote
transfer time in the medians.

| Query | Rows | Mac ms, old → new | Worker ms, old → new |
| --- | ---: | ---: | ---: |
| `def ` in scripts/megai_context.py | 5 | 9.143 → 5.200 | 3.835 → 2.706 |
| `import ` in scripts | 72 | 11.076 → 8.340 | 6.091 → 5.169 |
| `*.py` file glob in scripts | 12 | 10.831 → 7.778 | 5.908 → 4.787 |

Mac import query: 6,111 → 4,167 bytes in line mode, 571 when only paths
were requested. Savings depend on working directory length and hit density.

## Paired Pi coding trial

Mac Pi 1.10.0, openai-codex/gpt-6.3-astra high, fresh no-session runs,
only explicit tgrep extension + read/edit. Six synthetic 42-file trees, one
matching core implementation among 36 matching plugin files, five nonmatches.
Same prompt per pair: one literal search scoped to src/modules, request
paths_only if available, read the core file and fix one operator or number.
Alternating order starting with old. One interrupted Rust baseline was
restarted from untouched fixtures; no partial time included. Wall includes
startup and checking the full tree byte-for-byte, not compiling the languages.

| Case | Old ms | New ms | Old tokens | New tokens |
| --- | ---: | ---: | ---: | ---: |
| js | 13126 | 13967 | 12046 | 8622 |
| rs | 13508 | 13658 | 12064 | 8640 |
| go | 14725 | 13883 | 11915 | 8602 |
| rb | 13657 | 14657 | 11927 | 8614 |
| ts | 13842 | 13415 | 12096 | 8666 |
| java | 15911 | 12903 | 12082 | 8658 |
| Total | 84769 | 82483 | 72130 | 51802 |

All 12 completed trees exact; all searches showed 37 matching paths. Same
four turns in both arms. Input excluding cache 20,839 → 14,004; total including
cache −28.2%. Only 3/6 new runs faster: **no reliable end-to-end speed claim**.
Not additive with other trials or representative of all work. Subsequent timeout,
readiness, diagnostic and NUL-framing fixes preserve the displayed paths for
these ordinary names. The tool medians above include those fixes; the paired
model trial predates them.
