---
extends: shipping
when: Shipping commits in a repository whose .ship-lane file is set to fast.
---

### Fast shipping

- **Before** "Resolve the forge, then verify each PR independently before it lands." Check `.ship-lane` in the repo root. If it is `fast`, skip pull-request steps, push small verified commits straight to `main`, wait for green GitHub-hosted CI and the auto-release under 20 minutes, revert on break, and stop here.
