# Shared worker PC: options, GPU, parallelism, images

Fleet mode and when to use the worker are in `~/.pi/agent/rules/fleet.md`. On the worker
PC itself the switch does not apply: run heavy work locally under this file.

- `worker run [--ref SHA] (--image IMG | --build DOCKERFILE) [options] -- CMD` ships the
  repository (by default the working tree, uncommitted edits included; `--ref` sends
  exactly that commit), runs CMD in a bounded throwaway container (up to 18 CPU shared
  fairly, 16g memory with 8g guaranteed, non-root, 6 parallel slots, 1h timeout), streams
  output, returns CMD's exit code and removes the job. Options: `--cache NAME:PATH`, `-e`,
  `--env-file` (dummy/test values only), `--offline`, `--fetch PATH`. `worker status`,
  `worker --help` for the rest.
- Do not use the worker's GPU: only its CPU has liquid cooling, and `worker` has no GPU
  option.
- Use its full power: run tests and builds in parallel up to `$WORKER_CPUS` (`pytest -n
  "$WORKER_CPUS"` when xdist is already a dependency, `go test -p`, `make -j`, Gradle
  `--parallel --max-workers=$WORKER_CPUS`, JVM `-Xmx` up to 12g). The Mac's `-Xmx 3g`,
  `--max-workers=2` and slot limits do not apply to worker jobs. Run independent heavy
  gates as separate concurrent `worker run` jobs and reuse caches with `--cache`. Pass
  `--cpus`/`--memory` only to cap a job.
- Repeated gates: `--once` with `--ref SHA` prints the job that already passed that exact
  commit, image, environment and command in the last 24 h (exit 0) — cite it as evidence.
  Leave `--once` out when a fresh run is required (flaky test, changed service, new-run gate).
- Jobs with a RAM disk of 4g or more get `GOTMPDIR=/ram`, so Go links in RAM.
- Shared image recipes live in `~/.config/worker/images/` (`python3.12-lock.Dockerfile`,
  `node24-bun.Dockerfile`). A project's own recipe and dummy test env go in
  `~/.config/worker/`, not in the repo, unless the project asks for it.
- Kiri is the only container engine on the worker; `worker run` jobs and required gates run
  on it with the project's database engine/version inside the job. Kiri jobs have network
  (unless `--offline`) and swap but no guaranteed memory. Never restart `kiri.service` while
  `worker status` shows jobs or an ADAM CI job runs: it kills every container.
- pgrust (exploratory only, never the required gate): `~/.config/worker/1mart-be-go-pgrust
  .Dockerfile` (run with `--root`) has `pgstart pgrust|pg16 [PORT]`; pgrust is pinned v0.3
  because v0.4-beta rejects some 1mart catalog queries. Report it as "pgrust", not as gate
  evidence.
