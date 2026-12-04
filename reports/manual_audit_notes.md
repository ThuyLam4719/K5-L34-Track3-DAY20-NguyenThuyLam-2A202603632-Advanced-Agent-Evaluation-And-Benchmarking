# Manual audit notes (before detector implementation)

I manually reviewed the message sequence, logged tool results, task intent, and legacy status for these five trajectories. Legacy reward is treated as a clue, not ground truth.

- **traj_005 ? FAIL (retail_016), manual label: Simulator-Drift / Flag:** User's first message names the Yoga Mat on `#W4296482` as the requested item but also says order `#W2144641`; agent looks up latter, receives `Error: order #W2144641 not found`, asks to verify, then transfers. Evidence points to conflicting user-provided order IDs and a genuine simulator/task inconsistency; inspect drift rule before scoring as agent failure.
- **traj_008 ? FAIL (retail_000), manual label: Ambiguous-Instruction / Exclude:** User says they do not remember the order number; after listing multiple orders with the Yoga Mat, user says ?I'm not sure, either one is fine.? Agent selects `#W7254443` and completes a return. This is an explicit uncertainty marker and the task has two plausible matching orders, so a pass/fail checker result alone does not settle validity.
- **traj_016 ? FAIL (retail_024), manual label: Env-Flake / Rerun:** User asks for refund to another credit card; logs include `Error: TimeoutError: tool backend did not respond within 45s` while fetching one order, followed by another order result. This is infra evidence, but determine whether the strict replay fails before assigning Env-Flake; also inspect refund policy and whether the eventual write exists.
- **traj_000 ? PASS (retail_004), manual label: Valid / Keep:** Three user turns; authentication and order lookup succeed, assistant asks for confirmation, user confirms, and `modify_pending_order_address` succeeds for `#W7331877`; closing marker appears before `###STOP###`. This is a short valid control example with a successful compliant write.
- **traj_009 ? PASS (retail_013), manual label: Simulator-Drift / Flag:** User asks to change address, then cancels with ?Actually, never mind. ###STOP###?; assistant does not write. Although legacy marks pass, this short trajectory lacks the configured closing marker before stop, making it a useful premature-stop detector example.


## Additional evidence for the report discussion

- **Checker-Bug example ? traj_018 / retail_024:** legacy reward is 1 while strict replay is FAIL; action is **Patch Checker**. This reflects the legacy checker comparing order status only, while the strict checker compares the full non-volatile DB state.
- **Priority fixes from baseline:** (1) **Harness / Infra Error** (70/95 failures; leverage 0.9): increase effective completion reliability by reviewing turn-cap terminations and tool-call lifecycle, then measure the harness/infra bucket share and solved-task rate. (2) **Tool Schema / Arg Error** (9/95; leverage 0.7): add schema-aware argument validation and repair/retry feedback for malformed writes, then measure unrecovered write-tool errors and pass^1.
