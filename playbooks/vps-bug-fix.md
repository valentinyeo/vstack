---
extends: bug-fix
when: Fixing a bug on a shared VPS where local builds and tests are banned (such as compiled web, desktop, or mobile apps).
---

# Bug fixes without local builds

Shared servers ban local builds, which tempted agents to skip reproduction and debug blindly through slow CI retries (VSTA-433).

- **After** "Reproduce it yourself on the matching surface via the driver skill (Non-negotiables), even when a debug or instrumentation protocol says to ask the user to reproduce." on a repo whose local build is banned on this server, reproduce on the live production surface or preview URL using the repo's verification skill instead of skipping step 1.
- **After** "Verify on the same surface. The original repro now passes." when verification runs on GitHub CI or a hosted verifier and fails, download and read the verifier's recorded plan, logs, and evidence artifacts before changing code or pushing a retry (never push blind retries on a red PR).
