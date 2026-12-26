# Development and validation

## Local checks

From the repository root:

```powershell
.\scripts\validate.ps1
.\scripts\Test-LocalFixtures.ps1
```

The validation script checks Bicep compilation, PowerShell syntax, Python compilation, and the standard-library unit tests. The fixture command evaluates four representative Cloud PCs across two passes so the provisioning and stale-device grace periods can activate, then prints the final report to stdout. It forces dry-run and notifications off, so it does not contact Azure, Graph, Teams, or Storage.

The validator runs `python -m tests.run_validation` from the repository root. It discovers `test_*.py` files and fails if a registered module runs no tests, or if any test fails, errors, skips or reports an expected failure. New suites run automatically. Add a required suite to `REQUIRED_MODULES` in `tests/run_validation.py` so its removal also fails validation.

The Function project declares its runtime dependencies in [requirements.txt](../src/cloud-pc-monitor/requirements.txt). To run the Function locally, create a local-only `local.settings.json` from the example and install those dependencies into a virtual environment. Never commit that file or a real webhook URL.

Run `python scripts/test_function_package.py` with Azure Developer CLI installed to inspect the source archive produced by `azd package monitor`. The test packages a disposable checkout with synthetic local files and checks that the archive keeps the Function entry point and its remote-build inputs while excluding local settings and prebuilt dependencies. Packaging the fixture requires no Azure sign-in.

On POSIX, the prepackage hook rejects runtime inputs without read permission for owner, group, and others because azd preserves their mode in the source ZIP submitted for remote build. If a checkout has restrictive modes, package from a readable source copy inside a private staging directory. The hook leaves source permissions intact.

## Fixture coverage

The fixtures cover:

- a provisioned Cloud PC with an old login;
- a failed Cloud PC with status detail;
- a provisioned Cloud PC with an old Intune sync;
- a healthy Cloud PC.

The rule tests run the same state through two observations so the provisioning and stale-device grace periods are exercised. The notification test verifies stable fingerprint deduplication.

## Live proof remains separate

`test_deployment_wrapper.py` executes the real PowerShell 7.6+ wrapper and
schema-validating report writer with subprocess CLI fixtures. It covers the
healthy read sequence, opt-in exact audit keys, context/dependency gates,
malformed/denied reads, unsafe endpoints and credential overrides, storage/RBAC
regressions, credential-environment isolation and absence of synthetic secrets
from stdout, stderr and reports. Fixture results do not prove Azure access.

Local tests prove parsing, rule behavior, retries, state transitions, and payload shape. They do not prove:

- tenant licensing or Microsoft Graph admin consent;
- the selected managed identity's application-role assignments;
- the current tenant's Graph response shape or throttling behavior;
- Teams workflow authorization or recipient-visible delivery;
- Azure RBAC propagation, Function deployment, or Blob/Table data-plane access.

Those require a deliberately scoped Azure environment and a human review of the selected tenant, subscription, resource group, identities, permissions, thresholds, and notification destination.

## Release source validation

Run the [Reference release-integrity validator](https://github.com/nathanmcnulty/azd-reference/blob/main/tooling/Test-AzdReleaseIntegrity.ps1) from a local Reference checkout against this repository before reviewing workflow changes.

```powershell
& '<azd-reference>/tooling/Test-AzdReleaseIntegrity.ps1' -RepositoryRoot (Get-Location).Path -AsJson
```

The [release attestation guide](release-attestation.md) covers platform eligibility, publishing, and verification of the finished bundle.
