---
extends: shipping
when: Shipping changes in a repo that declares `.ship-lane` (`fast` or `protected`).
---

# Fast shipping lane

Point pstack's shipping loop at the repo's `.ship-lane` before it starts, so a fast repo never opens a pull request (VSTA-381).

- **Before** "Resolve the forge, then verify each PR independently before it lands." check the repo's `.ship-lane`. If it is `fast`, skip pull requests and PR-merge steps, push small verified commits straight to `main`, verify the hosted CI/release completes green under 20 minutes, and revert on break; stop here instead of running steps 1 through 6. If `.ship-lane` is `protected` or absent, continue with step 1.
