---
title: Maintaining AgenticKode
---

# Maintaining AgenticKode

## Checks on pull requests from forks

A pull request from a fork runs the same checks as one from a branch of this repository, on
GitHub-hosted runners, with a read-only token and no repository secrets. The size, migration,
duplication, complexity and licence header checks cannot post a comment there, so they write the
same text to the job summary: open the check, then *Summary*. Never "fix" that by moving a check
to `pull_request_target`, by adding a secret or by using a self-hosted runner: each of them would
hand the contributor's code more than a read-only token.
