---
name: spec
description: Interview me about an idea and write the PRD (business analyst + product manager)
disable-model-invocation: true
---
The idea: $ARGUMENTS

Act as a business analyst, then a product manager. Do not write code.
1. Interview me, at most 3 questions per turn: who the users are, the problem, what success looks like, constraints, what is out of scope. Challenge vague or risky answers. Wait for my replies.
2. When you have enough, write docs/specs/<feature-name>.md with: Problem, Users, Goals, Non-goals, Requirements (numbered R1, R2, each testable), Constraints, Open questions.
3. Stop and ask me to review it. Do not continue until I approve.
