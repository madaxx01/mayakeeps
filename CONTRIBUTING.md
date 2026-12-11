# Contributing to MayaKeeps

Thanks for your interest in contributing to **MayaKeeps**!

## Development Setup

```bash
git clone https://github.com/madaxx01/mayakeeps.git
cd mayakeeps
uv venv && uv pip install -e ".[dev]"
pytest -v
```

## Guidelines

1. **Keep the default setup zero-friction:** New integrations or local providers should stay optional and never block startup for OpenAI / ChatGPT users.
2. **Respect CiteMem invariants:** Never fabricate evidence quotes or bypass CiteMem's revision/verification contracts in `src/mayakeeps/citemem_store.py`.
3. **Preserve security boundaries:** Any tool that writes files or executes commands must remain approval-gated via `approvals.py`, and non-loopback binding must require `MAYAKEEPS_WEB_TOKEN`.
4. **Add tests:** Include deterministic `pytest` tests (no live network calls required in CI) for any new feature or bug fix.

## Pull Requests

- Keep PRs focused and well-scoped.
- Run `pytest -v` before opening your PR.
- Describe *what* changed, *why*, and how you verified it.
