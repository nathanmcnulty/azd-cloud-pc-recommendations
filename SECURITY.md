# Security policy

## Reporting a vulnerability

Report suspected vulnerabilities privately through GitHub's private vulnerability
reporting or Security Advisories channel for this repository. Do not open a
public issue containing tokens, tenant identifiers, credentials, or other
sensitive data. Include the affected component, sanitized reproduction,
expected trust boundary, and suggested mitigation when available.

If private reporting is unavailable, contact the repository owner through the
public GitHub profile with only the minimum information needed to establish
contact. Do not include private contact details or sensitive tenant data in this
policy.

## Supported versions

No stable release or tag is currently published. Until a release is published,
the current default `main` branch is the only supported line for security fixes.
A release's notes will identify any supported release version; older versions
receive no guaranteed fixes.

## Response targets

The sole maintainer aims to acknowledge a private report within 7 calendar days
and provide an initial triage or next-steps decision within 14 calendar days.
These are targets, not a guarantee of emergency staffing or remediation time.

## Safe disclosure

Keep vulnerability details private until impact has been assessed and a fix,
mitigation, or coordinated disclosure decision is available. Do not publish
credentials, signing keys, tenant-specific values, webhook URLs, access tokens,
connection strings, tenant exports, or production configuration in issues,
pull requests, examples, or release bundles.
