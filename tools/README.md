# Tally script for this progress page

`collect.py` reads `accounts.json` and, using the per-repository GitHub APIs (not GitHub search), collects authored PRs, issues, formal reviews, conversation comments, and inline review comments for each listed login.

Repositories covered:

- Mbed-TLS org: `mbedtls`, `TF-PSA-Crypto`, `mbedtls-framework`, `mbedtls-test` (the main metrics)
- `Smellwood/mbedtls-integration-notes` (listed separately on the page)

To include another GitHub account on the next refresh, add a `login` (and a `since` timestamp) to `accounts.json`. No other code change is required for collection.

Requirements:

- Python 3
- Environment variable `SMELLWOOD_GITHUB_TOKEN` (a token that can read these public repositories). The script never prints the token and never writes it to git config.
- Optional: `COLLECT_OUT` (directory for JSON output; defaults to `./data` next to the script)

This script only collects data. The public site is still the static `index.html` at the repository root; there is no tracking or runtime script on the live page.
