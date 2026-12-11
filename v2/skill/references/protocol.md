# Coordination protocol

`start` reserves a task and launches its runner. A queued reservation is visible to `watch`. A running task reports the tier negotiated with the native CLI.

`watch` prints one JSON frame including the signal, work shape, runtime context when reported, completed tool counts, recent distinct workspace paths, and any pending question IDs. An elapsed window returns `timeout`. Use `watch --until done` to wait for the runner's terminal status.

Send a unique `--command-id` for each new steer, intervention, or answer. Retry with the same ID and payload to read the same receipt. An accepted or dispatched command may be pending. The receipt moves to `observed_delivered` when a matching native `user_message` enters the ledger. Callers still verify the execution effect separately.

`close` records a Git and workspace audit and releases the writer reservation. Review the reported read-only violations before using a consultation. `close --abandon` requests runner shutdown. If a writer's process identity is lost, the first abandon fences the turn. Verify that native work stopped before repeating abandon to release.
