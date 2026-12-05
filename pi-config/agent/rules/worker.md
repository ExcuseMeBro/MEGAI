# Shared worker PC: options, GPU, parallelism, images

- On the Mac: only in fleet mode `mac+worker` or `auto` (`fleet` shows it; default `mac`
  refuses `worker run`/`exec`/`agent start` with exit 3, and `auto` does the same while the
  worker does not answer; on exit 3 run the job on the Mac instead).
  On the worker PC itself the switch does not apply: do not read or change `fleet` there.

- `worker run [--ref SHA] (--image IMG | --build DOCKERFILE) [options] -- CMD`
  ships the repository (by default the working tree, uncommitted edits
  included; `--ref` sends exactly that commit). It then runs CMD in a bounded
  throwaway container (default up to 18 CPU shared fairly between running
  jobs, 16g memory with 8g guaranteed, non-root, 6 parallel slots, 1h
  timeout), streams output, returns CMD's exit code and removes the job.
  Options: `--cache NAME:PATH`, `-e`, `--env-file` (dummy/test values only),
  `--offline`, `--fetch PATH`. `worker status`, `worker --help` for the rest.
- Do not use the worker's GPU: only its CPU has liquid cooling. `worker` has no GPU option.
- Use the worker's full power: in a worker job, run tests and builds in
  parallel up to `$WORKER_CPUS` (for example `pytest -n "$WORKER_CPUS"` when
  xdist is already a project dependency, `go test -p`, `make -j`, Gradle
  `--parallel --max-workers=$WORKER_CPUS`, a JVM `-Xmx` up to 12g). The Mac's
  `-Xmx 3g`, `--max-workers=2` and heavy-job slot limits do not apply to worker
  jobs. Run independent heavy gates as separate concurrent
  `worker run` jobs rather than one after another, and reuse dependency
  caches with `--cache`. Pass `--cpus`/`--memory` only to cap a job.
- Repeated gates: pass `--once` with `--ref SHA` for a suite or gate. When that exact
  commit, image, environment and command already passed on the worker in the last 24 h, it
  prints that job's name and last lines and exits 0 instead of running again; cite that
  job as the evidence. Leave `--once` out when a fresh run is required (a flaky test, a
  changed service outside the image, a gate that demands a new run).
- Jobs with a RAM disk of 4g or more get `GOTMPDIR=/ram`, so Go links in RAM.
- Shared image recipes live in `~/.config/worker/images/`:
  `python3.12-lock.Dockerfile` (repo `requirements.lock`) and
  `node24-bun.Dockerfile`. Put a project's own recipe and dummy test env in
  `~/.config/worker/`, not in the repo, unless the project asks for it.
- Kiri is the only container engine on the worker; `worker run` jobs and required gates
  run on it, with the project's required database engine/version inside the job. `docker`
  on the worker is a client of Kiri. Kiri jobs have network (unless `--offline`) and swap,
  but no guaranteed memory (`--memory-reservation`). Never restart `kiri.service` while
  `worker status` shows jobs or an ADAM CI job runs: a restart kills every container.
- pgrust (exploratory tests only, never the required gate):
  `~/.config/worker/1mart-be-go-pgrust.Dockerfile` (run with `--root`) has
  `pgstart pgrust|pg16 [PORT]`; pgrust there is pinned v0.3, because v0.4-beta
  rejects some 1mart catalog queries. Report such a run as "pgrust", not as gate
  evidence; gates stay on the project's PostgreSQL version.
