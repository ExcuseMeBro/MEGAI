---
description: Interview the user about a plan or spec until it is unambiguous (run only when invoked)
argument-hint: "[plan, feature or system to pin down]"
---
The user explicitly invoked `/grill`. Pin down ${@:-the current plan} by interviewing the user, one question at a time, until nothing important is ambiguous.

- Before each question, look in the code, Brokan, Engram and the docs; ask only what they cannot answer.
- Walk the decision tree in dependency order: goal and who it is for, scope and what is out, constraints, data and edge cases, failure modes, how success is checked.
- With every question give your recommended answer and the main trade-off, so the user can reply "yes" or correct it.
- Stop when the remaining questions would not change the build. Then write the decisions and the acceptance as pass/fail lines (observable, per AGENTS.md Verification) into the Brokan task, or show them when there is no task.

This command authorizes questions and the task write only; it does not start the implementation.
