# Coordinate shared resources

Record each reservation in the **Holds** or **Screen** section of the state file. Include the task, resource, and expected release. Give a worker a slot only after the previous holder releases it. Typical resources include a shared test environment, a device, a screen, or a merge queue.

Agents message each other with `scripts/tell.sh`. Plain `rex send --submit` lands inside whatever the operator is typing and submits it. Use `--urgent` only when the message cannot wait for the end of the coordinator's turn. If it reports that nothing was sent, try again later.

When a worker stalls, inspect that worker and identify any lock holder before relaunching. Follow the project rules for device access and any command that changes shared state. On macOS and Windows, `scripts/focuser.sh` can bring an explicitly named process forward during an approved screen reservation.
