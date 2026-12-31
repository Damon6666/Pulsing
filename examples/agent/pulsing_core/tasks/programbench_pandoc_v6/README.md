# ProgramBench Pandoc task pack (example)

This directory holds dataset-specific data only. The former v6 customization
(S2 second-sample wording, `check_pandoc_v6.sh`, oracle hints) is represented as a
task manifest plus task files:

- `TASK.md` and `split.json` — task prompt and unit split (supply from the task dataset)
- `check.sh` in the repository — task gate commands
- `task.toml` — how the core maps `feedback_command`, `check_all_command`, protected
  paths, and prompt hooks to this task.

`pulsing_core` itself contains no `pandoc`, `.pbench`, `check.sh oracle`, or
ProgramBench-specific prompt text in its emergent path.
