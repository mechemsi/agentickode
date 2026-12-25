---
title: Release Checklist
---

# Release Checklist

## When to Use
When preparing and shipping a new version release.

## Steps

### 1. Run full quality checks
```bash
docker compose -f docker-compose.dev.yml exec backend ruff check backend/ tests/
docker compose -f docker-compose.dev.yml exec backend ruff format --check backend/ tests/
docker compose -f docker-compose.dev.yml exec backend pyright backend/
docker compose -f docker-compose.dev.yml exec backend pytest tests/ -v
make test-root   # on the host: what a worker user could do to root, skipped by the line above
docker compose -f docker-compose.dev.yml exec frontend npm run lint
docker compose -f docker-compose.dev.yml exec frontend npm test
```

### 2. Open the release PR
- Set the new version in `pyproject.toml`, `frontend/package.json` and the two version fields
  at the top of `frontend/package-lock.json`.
- Add a `## [X.Y.Z] - YYYY-MM-DD` section to `CHANGELOG.md`. Its text becomes the release notes.
  Sections right below it that start with "Never tagged or published on its own" are added to them.
- Add an entry to `docs/IMPLEMENTATION_LOG.md`.

The `Version Check` job in CI fails while these files disagree. To run it yourself:
```bash
docker run --rm -v "$PWD:/repo:ro" python:3.12-slim python /repo/scripts/check_versions.py --tag vX.Y.Z
```

### 3. Tag the merge commit
Once per repository: a tag ruleset (Settings, Rules, Rulesets) lets only release maintainers create,
move or delete `v*` tags. The workflow of a tag comes from the tagged commit, so its check that
the commit is on `main` is a safety net, not a lock.

Merge the PR and tag exactly the commit it became, also when `main` has moved on since:
```bash
sha=$(gh pr view PR_NUMBER --json mergeCommit --jq .mergeCommit.oid)
gh run list --workflow CI --commit "$sha"   # wait until it says "completed success"
git fetch origin main
git tag -a vX.Y.Z "$sha" -m vX.Y.Z
git push origin vX.Y.Z
```

### 4. Verify
The `Release` workflow checks the tag against the files and creates the GitHub Release
from the changelog section. It publishes no image or package.

## Common Issues

| Problem | Fix |
|---------|-----|
| `Release` says the versions differ | No release was created. Delete the tag (`git push origin :vX.Y.Z`, `git tag -d vX.Y.Z`), fix it in a PR, tag again |
| No `Release` run after pushing the tag | The tagged commit has no `release.yml`: it was an old or local commit. Delete the tag and tag the merge commit (step 3) |
| License header missing | Run CI check, add headers to flagged files |
