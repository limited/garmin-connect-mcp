# Security policy

Garmin Open MCP handles health data and reusable Garmin session tokens.

## Reporting a vulnerability

Please report vulnerabilities privately to the repository maintainers rather than opening a public issue. Include reproduction steps and the affected version. Do not include real Garmin tokens, passwords, API keys, or health payloads.

## Supported versions

Security fixes are provided for the latest release on the main branch.

## Deployment guidance

- Use a unique API key of at least 32 random bytes.
- Serve remote instances only over HTTPS.
- Keep the generated data directory readable only by the service account.
- Keep custom GPTs containing a server API key private.
- Do not expose backups or token directories through the web server.
- Rotate the API key after suspected disclosure.
- Run one Garmin account per server instance.
