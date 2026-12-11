---
name: call-cli
description: Run independent cross-CLI consultations and supervised tasks.
---

Use Orca orchestration for Orca write assignments and worktree coordination. Use call-cli for cross-CLI consultation and tasks initiated outside Orca.

Run `call-cli guide --me <member> --json` to see available members, capability tiers, and scenes. Use `doctor --live` for diagnostics and `models <member>` to discover model choices.

- Use `cast <scene> <cwd> <task|@file> --to <member> --json` for a short read-only consultation.
- Use `start <scene> <cwd> <task|@file> --to <member> --json` for supervised work. Pass an independent task statement for planning and omit your draft.
- Run `watch <task_id> --until milestone,question,churn,done --timeout 180 --json` for the next signal. Use `pulse` for current status.
- Use `steer` only for T1 hot control. Use `intervene` for T2 continuation and `answer --question-id <id>` for pending questions. Reuse the same `--command-id` when retrying a control. Look for `observed_delivered` in the receipt.
- Use `close <task_id> --json` to audit changes and receipts. Use `close --abandon` to request cancellation.

Verify findings against the repository and run the relevant checks before accepting or integrating the result.
