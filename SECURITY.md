# Security

Use **Security → Report a vulnerability** on this repository (GitHub private vulnerability reporting). Include the diff version, operating system, affected provider and a minimal example using a disposable library. Crop private launch URLs, tokens, account details, chat text and personal paths from evidence. If the button is unavailable, ask the maintainer to enable private reports before sending details. [GitHub’s private reporting guide](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately)

diff serves its API on IPv4 loopback. A private launch URL grants access to the library for the lifetime of that server. Local chats, memory and session journals are readable by your user account. The test in `scripts/sandbox_test.py` checks observable effects of three requests against disposable files using your installed participants.
