# Security and data handling

This project calculates locally and has no broker or payment connection. It accepts trusted normalized inputs. Process unfamiliar files in an isolated environment. Keep source data, output directories and audit records outside the checkout. Treat outputs as sensitive whenever their inputs are sensitive.

For a vulnerability or an accidental disclosure, use GitHub’s private vulnerability reporting option in the repository Security tab if available. Otherwise contact a maintainer through a private channel listed on their profile or post a minimal request for a private contact channel. Do not include the sensitive detail in a public issue. Report only the affected version, broad category and an invented reproduction until a private channel is available.

If credentials may have leaked, revoke them through the issuer immediately. Deleting a file from the current revision does not remove prior copies. Coordinate containment and any necessary history cleanup before distributing new builds. Only the latest published release is in scope for routine fixes.
