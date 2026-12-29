# Working on this fork

A fork of Helpmeeters/assist-learner (`upstream`, for comparison and updates only). Push to `origin`. Keep the license and attribution. `README.md` describes the behavior.

Home Assistant custom integration in Python 3.14, plus two plain JavaScript files without a build step in `custom_components/assist_learner/frontend`. No bundler and no Lovelace resource.

## Rules

- Never put an address, token, transcript, device list or Home Assistant config of a real home in this repository, its history, a commit message or a release note.
- Keep the domain, stored data and generated sentences compatible. Hand-edited blocks in `custom_sentences/<language>/assist_learner.yaml` stay as they are.
- `guard.py` protects real locks. Any change to it, `approval.py` or `sensitive.py` needs a test in `tests/test_guard.py`. When something can't be read or checked, refuse. It covers every Assist pipeline, but not apps on Home Assistant's MCP server (`platform` is `mcp_server`).
- Every action must go through an intent handler or an LLM tool, never straight to `hass.services`, or the guard doesn't see it.

- Never add, change or delete learned commands or other names in a real home, not even through a test. They come only from the user's own yes. Test saving with the fake agent in `tests/`. On a live instance, use only **Try a sentence**, which runs and saves nothing.
- What needs approval depends on the entity type (domain and device class), never on words in a name.

## Tests

```bash
uv run --group test python -m pytest -q
```

The harness pins an older Home Assistant than most people run, and conversation internals change between releases. Also run the suite on the newest release before shipping. `tests/test_card.py` opens a local port, so it fails in a sandbox without port access.

## Where things are

| File | Job |
|---|---|
| `conversation.py`, `dialogue.py` | The agent: open questions, local match, AI, offers |
| `guard.py`, `approval.py`, `sensitive.py` | Holds sensitive or guessed actions |
| `generalize.py`, `exporter.py`, `learner.py`, `store.py` | From one success to a checked sentence |
| `adjust.py`, `llm.py` | Relative light changes, also as an AI tool |
| `panel.py`, `frontend/assist-learner-panel.js` | Sidebar panel |
| `context_adapter.py` | Everything that touches Home Assistant internals |
| `capture.py`, `eligibility.py`, `repairs.py`, `websocket.py` | Upstream's passive learning and card |

## Release

Only when asked.

1. Run both test runs. Update `README.md` if behavior changed.
2. Bump `custom_components/assist_learner/manifest.json` and `pyproject.toml` together, commit as `Release vX.Y.Z`, push, then `gh release create vX.Y.Z`. No assets are needed.
3. In Home Assistant's Marketplace, refresh the repository, install the version and restart.
4. Check that the panel loads and that **Try a sentence** answers.
