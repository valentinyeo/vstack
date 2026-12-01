# Using GitHub

One GitHub account serves every chat on this box: 5000 REST and 5000 GraphQL calls an hour,
shared by all of them. The wrapper at `/usr/bin/gh` sits in front of `/usr/bin/gh.real` and
answers repeated reads from disk, so a cache hit costs nothing.

1. Prefer `gh api` REST over `gh pr view`, `gh pr list`, `gh pr checks` and `gh pr status`.
   Those four are GraphQL and spend the shared pool.
2. Read a PR once, not every tick. A `pr` read is cached for 60 seconds, a REST GET for 5 minutes.
3. Never poll faster than once a minute. Never watch for more than 30 minutes.
4. Wait for CI with `~/.local/share/vstack/tools/gh-wrapper/wait-checks <repo> <pr>` as a tracked
   background command (Claude: Bash with `run_in_background`), never with `&` or `nohup`, so its
   end wakes the chat. It prints one line: exit 0 every check passed, 1 a check failed, 2 still
   pending after 30 minutes (run it again). A minute of waiting costs one cached call.
5. `gh pr checks --watch` is safe here: the wrapper runs that loop itself over the cache instead
   of passing `--watch` to `gh.real`. Prefer `wait-checks` in a chat, because its end is a wake.
6. Merge with `gh api -X PUT repos/O/R/pulls/N/merge -f merge_method=squash`.
7. Check your own use with `gh budget`: this session's count, the busiest sessions this hour,
   and live rate-limit headroom.
8. At 300 calls in an hour a warn line names you. At 600 a read is refused with exit 75 until
   the hour turns. Writes (merge, create, comment, edit, ready) are counted, never refused.
