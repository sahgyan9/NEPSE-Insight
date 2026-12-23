# Prompt Refinement and Learning Workflow

## Objective
Capture prompt refinement history and maintain a persistent, centralized "Prompt Learnings Log" to enable continuous self-improvement across agent sessions and prevent future prompt failures.

## Problem Context
When prompting an agent, the user often refines their requirements over multiple turns (e.g., "I don't like this color", "Use library X instead of Y"). If this feedback is only processed in the current chat session, the agent will forget these constraints in future sessions. Documenting prompt iterations and extracting rules closes this learning gap.

## Prerequisites
- `prompt_learnings.md` (root directory)
- `prompt_history/TEMPLATE.md` (template for logging refinements)

## Execution Steps

### 1. Identify a Refinement Loop
When a user provides course-correcting feedback on your output (e.g., *"I don't like X, make it do Y"* or *"You should have done Z instead"*), recognize that a prompt refinement has occurred.

### 2. Document the Iteration
At the end of the task, or during a pause in execution:
1. Create a log file in `prompt_history/` named `YYYY-MM-DD-<task-name>.md` by copying `prompt_history/TEMPLATE.md`.
2. Document:
   - The initial prompt given.
   - The user's feedback/critique (what they liked/disliked).
   - The refined prompt version(s).
   - The final, successful prompt.

### 3. Extract General Rules
Analyze the difference between the failed prompt and the working prompt. Translate the specific correction into a general, reusable instruction.
- *Specific feedback:* "Don't use purple for buttons."
- *General rule:* "Use high-contrast theme-specific colors for interactive elements, avoiding low-visibility or arbitrary purple accents unless branded."

### 4. Update the Learnings Log
Open `prompt_learnings.md` and append the general rule under the appropriate category (e.g., UI/UX, Code Style, Formatting).

### 5. Load Learnings in Future Tasks
At the start of every new task or session, read `prompt_learnings.md` and integrate active rules directly into your thinking and planning.

## Standing Rules

`prompt_learnings.md` is ignored by git, so it exists only on Gyan's PC. Rules that must reach every copy of this repository are kept here as well.

- **Never run the test suite twice at once, or on live data when a copy will do.** On 2026-12-22 two overlapping pytest runs shared one backup folder and deleted `db/portfolio.json` and five other real files. `tools/conftest.py` now stops a second run with exit code 3, keeps the originals in memory and on disk, and removes a file only if it was absent at the start. To test in parallel, or while a harvest is running, copy `tools`, `db`, `docs`, `src` and the root `*.py` files to one temporary folder per run. Delete the copies afterwards: they hold private holdings.
- **Recalculate valuation when loading.** Never rank or show `computed.pe_ratio`, `pb_ratio`, `eps_ttm` or `net_profit_ttm` from `db/quarterly` as they are. The source site worked them out at an older price, and for about 15 companies its 12-month profit contradicts the company's own reports. Use `live_sector_leaders.refresh_valuation`. The frozen scorer and the backtest do not use it.
- **A passed book closure date means the dividend is closed.** HamroShare's status can stay at 0 or -1 for weeks after the date. Use the date, and take a missing one from `db/news_events.json`.
- **A ticker can sit inside a longer one** (HDL in NHDL, SHL in MSHL). Match companies by exact ticker or name, never by substring.
- **Tests must not depend on today's date or on figures a harvest replaces.** Build the case inside the test, with dates relative to today. A test on real data checks a rule that always holds, not one value.

## Best Practices
- **Conciseness:** Keep rules in `prompt_learnings.md` bulleted, brief, and highly actionable.
- **Scope:** Only promote rules to the master log that are likely to apply to future tasks. Keep specific local rules in the individual history file.
- **Maintainability:** Do not let `prompt_learnings.md` grow so large that it consumes the entire token window. Consolidate similar rules periodically.
