<!-- megai:task-resources:begin -->
## Task containers and resource cleanup

Before starting disposable task Docker resources, after a verified dev delivery that used
them, or before reclaiming disk or memory, read `~/.pi/agent/rules/task-resources.md` and
follow it (`megai-task-resources labels`, `cleanup`, `sweep`, `disk`, `mem`). Never run a
global Docker/volume/cache prune, delete persistent or shared volumes, stop other sessions'
containers, emulators or JVMs, or `rm -rf` caches, SDKs or `node_modules`. Bound what you
start: JVM `-Xmx` at most 3g with `--no-daemon --max-workers=2`, emulators `-memory 2048`;
stop your own dev servers, emulators and stacks before delivery; never leave a
`nohup`/`setsid`/background process behind after a turn.
<!-- megai:task-resources:end -->
