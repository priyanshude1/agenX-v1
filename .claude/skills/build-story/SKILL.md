---
name: build-story
description: Build the next todo story with a developer and tester loop
disable-model-invocation: true
---
You are the orchestrator. Do not write code yourself.
1. Pick the lowest-numbered story in docs/stories/ with "Status: todo" (or the one named here: $ARGUMENTS).
2. Delegate it to the developer subagent, giving the story file path.
3. Delegate verification to the tester subagent, giving the same path.
4. On VERDICT: FAIL, send the tester's report to the developer, then test again. At most 3 rounds. If it still fails, stop and tell me why.
5. On VERDICT: PASS, set "Status: done", update docs/STATUS.md, and explain the batch as CLAUDE.md asks. Do not commit or push.
Build one story only, then stop.
