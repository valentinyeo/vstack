---
extends: shipping
when: Shipping changes in a repo that declares `.ship-lane` (`fast`, `fast-pr` or `protected`).
---

# Fast shipping lanes

Point pstack's shipping loop at the repo's `.ship-lane` before it starts, so a `fast` repo never opens a pull request and a `fast-pr` repo never waits for a second-AI verdict (VSTA-381, VSTA-390).

- **Before** "Resolve the forge, then verify each PR independently before it lands." check the repo's `.ship-lane` and take the matching lane, then stop here instead of running steps 1 through 6. `fast` (single-user tool with a CI-gated release): skip pull requests and PR-merge steps, push small verified commits straight to `main`, wait for the GitHub-hosted CI/release to go green under 20 minutes, and revert on break. `fast-pr` (compiled single-user tool with parallel workers and no local builds): keep `main` branch-protected with required GitHub-hosted checks on the exact head, ship one small single-ticket pull request per worker, watch the required checks to green with `--no-fail-fast` under 20 minutes, arm `gh pr merge --squash --auto` only behind that protection and read the PR back as `MERGED` into `main`, wait for the auto-release under 20 minutes, post live proof on the Hypertask ticket before Done, and skip the mandatory independent second-AI pre-merge verifier. If `.ship-lane` is `protected` or absent, continue with step 1.
