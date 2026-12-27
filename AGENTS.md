# Working on rohanod/assist-learner

Read [the product brief](docs/product.md) and [implementation plan](docs/plan.md) first. These describe requested changes. README.md describes the inherited integration. No fork features implemented at handoff.

- Push only to origin (private rohanod/assist-learner). upstream is Helpmeeters/assist-learner for comparison and updates. Preserve license and attribution.
- Work in custom_components/assist_learner and tests. Keep the existing domain, storage and generated sentences compatible. The bundled frontend uses plain JavaScript.
- Python 3.14+. With uv, run `uv run --group test python -m pytest -q` from the repository root. Check .github/workflows/ci.yml for other checks.
- Add regression tests per milestone. Report simulated vs live results separately. Keep transcripts, credentials and HA configuration out of Git.
- Upstream deployment instructions and machine paths don't apply. No live changes, restarts or releases without a request. Use /usr/bin/trash for removals.
