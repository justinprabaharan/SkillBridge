---
name: plan-change
description: Plan a change before any code is written
disable-model-invocation: true
---
I want to make this change: ${input:what}

Do not edit files yet. Read the relevant code, then give me:
1. What you understood the goal to be (2 sentences).
2. The files you would touch and why.
3. The smallest design that works, and one simpler alternative you rejected.
4. The tests you would add.
5. Anything ambiguous, as questions.

Wait for my approval before changing anything.
