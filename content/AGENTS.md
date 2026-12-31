# Living Reference Content Review Rules (`content/`)

## Code Review Rules

When reviewing changes under `content/`, judge whether the Korean clinical reference prose accurately reflects the verified records in `data/` and gives a practicing Korean ophthalmologist clear, decision-ready guidance rather than headline summaries.

### What to Flag (P0 / P1)

_(Extends root `AGENTS.md` review rules with `content/`-specific checks.)_

- **Prose–Data Contradiction (P0)**: Prose claiming different dates, amounts, or broader indications than the cited `{{assertion_id}}` records in `data/`, or discussing numeric coverage criteria (e.g., CRT cutoff, BCVA threshold, age/angle criteria) without surfacing linked denial precedents or `unverified_gap` warnings in the same clinical context.
- **Headline Slop Instead of Decision Delta (P1)**: Summarizing an update as generic news ("신약 허가", "수가 조정") without clearly distinguishing what actually changed for clinical decision-making across the 4 layers.

### Explicit Safe Paths (Do Not Flag)

- Concise, direct Korean clinical phrasing without promotional tone or exhaustive textbook background is intentional.
