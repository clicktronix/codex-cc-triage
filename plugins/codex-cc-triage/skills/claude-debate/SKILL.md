---
name: claude-debate
description: Compare competing technical positions with Claude on the user's request or when the owning workflow's review step requires it.
---

# Claude Debate

State the decision, constraints, alternatives and your initial position. Apply the [ownership and dispatch rules](../references/ownership.md). Use one distinct persistent task name and `claude-thread.sh dispatch plan "<thread>"` for the opening. Ask Claude for its strongest independent position and the evidence that would change it.

Challenge the material disagreement with `claude-thread.sh reply "<thread>"`. Count the opening and follow-ups against `--rounds N` (default 5, maximum 15), then write the synthesis yourself. Finish early when the evidence settles the decision or a call adds no useful evidence.

Return where the positions agree, the strongest remaining disagreement and a recommendation with its deciding evidence. Only a required review can approve a candidate.
