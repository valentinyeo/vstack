# Using GitHub

One GitHub account serves every chat on this box: 5000 REST and 5000 GraphQL calls an hour,
shared by all of them. The wrapper at `/usr/bin/gh` answers repeated reads from disk, so a
cache hit costs nothing. Hooks and `agent-loop` hard-enforce GitHub API conduct for every
session, including `PLAN_PICK_WORKER=1` workers.

1. Use cached `gh api` REST reads. GraphQL PR reads and raw `gh api graphql` are blocked.

   | Blocked command | Cached replacement |
   | --- | --- |
   | `gh pr list` | `gh api "repos/<owner>/<repo>/pulls?state=open&per_page=30"` |
   | `gh pr view <n>` | `gh api repos/<owner>/<repo>/pulls/<n>` |
   | `gh pr checks <n>` | `gh api repos/<owner>/<repo>/commits/<sha>/check-runs` or `wait-checks` below |
   | `gh pr status` | `gh api "repos/<owner>/<repo>/pulls?state=open"` |
   | `gh api graphql` | `gh api repos/<owner>/<repo>/...` |

   Any `gh api` call with `-f`, `-F`, `--field` or `--raw-field` must also pass an explicit
   `-X`/`--method`, because `/usr/bin/gh` reads a field flag with no method as a cached GET.
   Write with `-X POST` (`-X PUT` for a merge), read query params with `-X GET`. The hook
   enforces this: `gh api repos/O/R/pulls -f title=... -f head=... -f base=...` is refused,
   `gh api -X POST repos/O/R/pulls -f title=... -f head=... -f base=...` creates the PR.

2. Never bypass the shared cache with `gh.real`, `gh-release/gh`, `--no-cache`,
   `GH_WRAPPER_NO_CACHE=1`, `GH_WRAPPER_TTL=0` or direct HTTP calls to `api.github.com`.
   Use `gh api repos/<owner>/<repo>/...` instead. REST GETs are cached for 5 minutes.
3. Shell polling loops (`while`, `until`, `for`, `watch`) hitting GitHub are blocked;
   `gh budget` is exempt. GitHub checks in `agent-loop start` must use `--every 5m` or slower.
   Fast local-only checks still work. Each loop gets its own budget name unless one is set.
4. Wait for CI with `~/.local/share/vstack/tools/gh-wrapper/wait-checks <repo> <pr>` as a tracked
   background command (Claude: Bash with `run_in_background`), never with `&` or `nohup`, so its
   end wakes the chat. It prints one line: exit 0 every check passed, 1 a check failed, 2 still
   pending after 30 minutes (run it again). This helper uses the shared wrapper at most once
   a minute; do not run `gh pr checks --watch` yourself. It preserves `HT_SESSION_NAME`, or
   defaults it to `mb-<first 8 characters of MULTIBOT_SESSION_ID>` for a Multibot session.
5. Merge with `gh api -X PUT repos/O/R/pulls/N/merge -f merge_method=squash`.
   PR writes, diffs, checkouts, runs, releases and auth commands remain allowed.
   Download CI artifacts with `gh run download <run-id> -R <owner>/<repo> -D <dir>` and logs
   with `gh run view <run-id> --log` (or `--log-failed`), never binary `gh api
   .../actions/artifacts/<id>/zip`, `.../actions/runs/<id>/logs`, `.../zipball` or
   `.../tarball`. The hook blocks those because `/usr/bin/gh` crashes decoding the binary
   zip stream as UTF-8. Artifact JSON listings and metadata still pass through `gh api`.
6. Check your own use with `gh budget`: this session's count, the busiest sessions this hour,
   and live rate-limit headroom.
7. At 300 calls in an hour a warn line names you. At 600 a read is refused with exit 75 until
   the hour turns. Writes (merge, create, comment, edit, ready) are counted, never refused.
