# Security Model & Reporting

## Host Access & Approval-Gated Tools

MayaKeeps includes optional native tools (`read_file`, `list_dir`, `search_files`, `write_file`, `edit_file`, `run_command`) when using cloud tool-calling models:

- **Workspace confinement:** File tools are restricted to `MAYAKEEPS_TOOL_WORKSPACE` (default `~/mayakeeps-workspace`) and any explicitly configured `MAYAKEEPS_TOOL_ROOTS`, and refuse common credential files (`.env`, `.ssh`, `*.pem`, etc.).
- **Explicit approval:** `write_file`, `edit_file`, and `run_command` never run automatically. The server parks the exact validated arguments under a single-use expiring approval token and waits for an explicit **Approve** click in the UI.
- **`run_command` is NOT a sandbox:** Once approved, commands run with your local user account privileges (with secret environment variables stripped). Review every proposed command carefully before approving, or disable tools completely with `MAYAKEEPS_TOOLS_ENABLED=0`.

## Network Exposure & Auth

- By default, `mayakeeps-web` binds strictly to `127.0.0.1` and refuses to start on non-loopback interfaces unless `MAYAKEEPS_WEB_TOKEN` is set.
- Credential-saving and OAuth login endpoints require a loopback request.

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories rather than opening a public issue.
