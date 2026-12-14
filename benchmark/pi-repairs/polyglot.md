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
