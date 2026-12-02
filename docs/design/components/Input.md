# Input

A labelled single-line text field with optional hint and error text.

- Always pass `label`; placeholders are examples, not labels.
- Set `mono` for anything a machine reads: hostnames, IPs, ports, paths, commands.
- `hint` explains the expected value; `error` replaces it, turns the border `danger` and sets `aria-invalid`. Say how to fix it ("Port must be between 1 and 65535."), not just that it failed.
- Validate on the server too — the agent must never act on unvalidated input.

The consumer controls `value`/`onChange` (or `defaultValue`) and validation; all other input attributes are forwarded.
