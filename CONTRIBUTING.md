# Contributing & Repository Governance (`OWNd`)

`OWNd` is the pure-async OpenWebNet protocol engine powering [`OpenWebNet-HA/MyHOME`](https://github.com/OpenWebNet-HA/MyHOME). Because every change here ships directly to Home Assistant installations via PyPI, the repository enforces **compulsory four-eyes auditing by a non-author Organization Owner**.

---

## Compulsory Non-Author Owner Audit (`@OpenWebNet-HA/owners`)

1. **PR-Only Protected Branches (`bypass_actors: []`)**:
   - Direct pushes, force-pushes, and branch deletions are blocked for **everyone** (including Organization Owners) across `master`, `main`, `v2-*`, `release/*`, and `chore/release-*`.
2. **Non-Author & Non-Last-Pusher Approval**:
   - Every Pull Request requires at least **1 approving review** from a member of `@OpenWebNet-HA/owners` (`CODEOWNERS` + required reviewer rule) who is **neither the PR author nor the author of the most recent push** (`require_last_push_approval: true`).
   - Pushing any new commit automatically dismisses prior approvals (`dismiss_stale_reviews_on_push: true`), and all review comment threads must be resolved before merging (`required_review_thread_resolution: true`).
3. **Mandatory Passing CI & MyHOME Conformance**:
   - Every PR must pass `Tests & Coverage` (`Python 3.11–3.14` at **100.0% statement and 100.0% branch coverage**), `Static analysis` (`ruff`, `mypy`, `verify_library_standards.py`, `sync_documentation.py --check`), `Build package`, `workflow-lint` (`zizmor`, `actionlint`), and `MyHOME conformance` (`Golden corpus & smoke gates` + `MyHOME test suite`).
4. **Immutable Release Tags & Four-Eyes PyPI Publishing**:
   - All Git tags are protected against deletion and force-updates (`release-tags` ruleset).
   - `.github/workflows/release.yml` verifies in both `validate` and `publish` that `GITHUB_REF` is a `refs/tags/v*` release tag matching `OWNd.__version__` and an ancestor of `origin/master` (manual `workflow_dispatch` runs directly from the target `v*` tag ref via `Use workflow from: Tag vX.Y.Z` / `gh workflow run release.yml --ref vX.Y.Z`).
   - Publishing to PyPI is restricted to `v*` tags and requires approval in the `pypi` GitHub Environment from `@OpenWebNet-HA/owners` with **`prevent_self_review: true`** and **`can_admins_bypass: false`**, ensuring a second Organization Owner explicitly approves every PyPI release.
5. **AI Agent Guardrails**:
   - AI coding agents may push topic branches (`feat/*`, `fix/*`, `docs/*`, `test/*`), open/update Pull Requests, and post non-approving review comments (`COMMENT` / `REQUEST_CHANGES`), **never** self-approve, merge a co-owner's PR without explicit human instruction, create release tags, or alter repository rulesets.
