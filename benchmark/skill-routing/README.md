# Skill-routing eval

Which skills does a real agent load for a request? Run it before and after changing a skill's
`description`, the enabled skill list (`~/.pi/agent/settings.json`) or routing rules, on the same
model, and compare. It makes real model calls, uses the user's real instructions and skills, and
changes nothing.

```sh
python3 benchmark/skill-routing/run.py run --agent claude --model haiku --repeat 2 --out before.json
python3 benchmark/skill-routing/run.py run --agent pi --model opencode-go/deepseek-v4.1-flash --repeat 2 --out before-pi.json
python3 benchmark/skill-routing/run.py compare before.json after.json
python3 -m unittest tests.skill_routing_eval   # offline scorer tests
```

`cases.json`: each case has `all` (groups of alternatives; every group needs one loaded skill) and
`never` (globs that must not load). Keep both kinds: a skill list that loads everything passes every
`all`. Cases tagged `expo` are reported apart, so removing Expo skills on purpose is visible and does
not hide a regression elsewhere.

How to read a result:

- Skills are counted from tool calls only. A run that fails (quota, timeout, no final event) is an
  error, not a pass or a miss.
- The agent is told to load what it needs and stop, in an empty directory with only file reading and
  the skill loader. This measures routing, not whether the task is done well, and it may load skills
  more readily than a session that is busy with the work.
- Two or three repeats per case find a broken trigger, not a difference of a few percent. A changed
  case is worth rerunning alone (`--case ID --repeat 5`) before drawing a conclusion.
- Add a case when an agent loads the wrong skill in real work; never change a case to make a run pass
  without saying so.
