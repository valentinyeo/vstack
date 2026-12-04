# Hook wiring

Fast check: `python3 scripts/check-hook-paths --repo .`.
CI: `bash tests/install.sh` checks scratch-HOME migrations.
Retire registrations with hooks; preserve user wiring. Missing-script fail-open
is not PASS. Never install into real HOME.
