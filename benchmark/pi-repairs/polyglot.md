# Selected lines in large files

One paired local trial, Pi 1.10.0, openai-codex/gpt-6.3-astra high. Six
synthetic one-edit tasks, not six production repositories or a test of discovery.
Each pair started from identical files with known offsets. One 120,003-line
source (comment padding) and one 100,001-line specification per session.
Only the operator or literal had to change. Each result matched the complete
expected bytes, including unchanged specification. No compilation or language
test suite was used as an oracle.

Read: name the two ranges and let Pi use offset/limit. Packet: same instruction
plus the local JSON from `megai-context --ranges src/Target.EXT:100001-100003 spec.txt:80001-80001`.
The rows alternate which ran first. Fresh serial sessions, read/edit tools,
no session persistence, extensions, MCP, skills, prompt templates, themes or
context files. Time includes packet preparation when used, Pi startup, model,
tools and byte comparison. Tokens sum Pi's assistant usage including cache.

| Language | Correction | Read ms | Packet ms | Read tokens | Packet tokens |
|---|---|---:|---:|---:|---:|
| js | expiry inclusive | 10747 | 7507 | 4231 | 2780 |
| rs | capacity inclusive | 10981 | 9083 | 4265 | 2812 |
| go | age threshold 18 → 21 | 14178 | 8336 | 4296 | 2774 |
| rb | deduct debit | 9041 | 8627 | 4179 | 2760 |
| ts | exclude size index | 10049 | 8486 | 4239 | 2852 |
| java | 100L → 1000L | 10865 | 7404 | 4249 | 2802 |
| Total | 12/12 exact | 65861 | 49443 | 25459 | 16780 |

Each read session used two reads and one edit; each packet session one edit.
Overall −24.9% wall time and −34.1% tokens in this sample. No estimate for
novel navigation, larger repairs, automatic discovery, unrelated languages or
general developer productivity. Network variance and cache state were not
controlled. Use only when the ranges are already known and appropriate.

The Pi runs preceded the final batch snapshot and prefix validation checks.
In a separate local replay on the repaired fixtures (two alternating pairs
per language), 12/12 outputs matched byte for byte. Median extraction time
including Python startup was 162.96 ms before and 199.76 ms after hardening.
The Pi timings above are not a new measurement of that hardened build.

## Known text, unknown lines

Separate trial, same six synthetic repairs, Pi settings, alternating order,
golden bytes and timing boundaries above. Instead of offsets the prompt gave
a unique source literal (e.g. `function expired(`) and `Contract:` in spec.txt.
Both arms could grep/read/edit; the lookup prompt asks for grep with two lines
of context when excerpts aren't supplied. Each lookup used two greps and one
edit. Each packet used only the edit, after preparing both excerpts locally
with `--around`. No extra model or persistent index. 12/12 exact outputs.
The Mac trial used isolated Python (-IB) with site initialization before the
final alias and argument-error checks. No model ran on the worker. A replay
using the final executable on all 12 inputs matched the exact corresponding
a3ab072 range packets. Paired observations, not a general speed guarantee.

| Language | Lookup ms | Around ms | Lookup tokens | Around tokens |
|---|---:|---:|---:|---:|
| js | 10970 | 7693 | 4964 | 3248 |
| rs | 10344 | 8051 | 5038 | 3288 |
| go | 10424 | 7120 | 4958 | 3240 |
| rb | 10201 | 7041 | 4948 | 3234 |
| ts | 10551 | 8045 | 5018 | 3322 |
| java | 9825 | 7327 | 5028 | 3274 |
| Total | 62315 | 45277 | 29954 | 19606 |

Wall time −27.3%, total tokens including cache −34.5%. Uncached input
10474 → 9875, cache reads 18662 → 9294, output 818 → 437. Not a billing
comparison. Neither arbitrary file discovery nor missing/ambiguous anchors
were timed. Don't compound these figures with the offset trial.

## Local CLI only

12 alternating pairs per host, median elapsed ms per fresh process including
startup after one warmup per arm. Direct shebang execution: `a3ab072` (-I)
vs final (-IS). Every output checked against independent expected bytes.
The second case targets line 900000 of a 20.7 MB LF fixture. Host-local times
do not include transfer or remote dispatch.

| Host | Small repair before → after | Late line before → after |
|---|---:|---:|
| Mac, system Python 3.9.6 | 95.93 → 55.90 | 630.66 → 74.08 |
| Linux worker, system Python 3.14.10 | 30.57 → 14.28 | 388.44 → 29.71 |

Reproduce from the repository root:

```sh
(
  set -eu
  d=$(mktemp -d) || exit 1
  test -n "$d" && test -d "$d" || exit 1
  trap 'rm -f "$d/before"; rmdir "$d"' EXIT
  git show a3ab072:scripts/megai_context.py > "$d/before"
  chmod 700 "$d/before"
  /usr/bin/python3 -IB tests/bench_megai_context.py "$d/before"
)
```

These numbers measure extraction, not inference. Startup avoids imports not
needed by the selected mode. Prefix scans validate whole groups of complete
lines, without interpreting bytes beyond the requested end.
