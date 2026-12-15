# Coordinate shared resources

Record each reservation in the **Holds** or **Screen** section of the state file. Include the task, resource, and expected release. Give a worker a slot only after the previous holder releases it. Typical resources include a shared test environment, a device, a screen, or a merge queue.

When a worker stalls, inspect that worker and identify any lock holder before relaunching. Follow the project rules for device access and any command that changes shared state. On macOS and Windows, `scripts/focuser.sh` can bring an explicitly named process forward during an approved screen reservation.
