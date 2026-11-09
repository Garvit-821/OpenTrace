# Security policy

## Reporting a vulnerability

Please report vulnerabilities **privately** through GitHub: open the repository's **Security** tab and choose **Report a vulnerability**. Do not open a public issue for security problems.

Include the affected version or commit, what you did, what happened, and the impact you expect. We aim to acknowledge reports within 7 days.

## Supported versions

OpenTrace is pre-release. Only the latest commit on `main` receives fixes.

## Security model

OpenTrace is **self-hosted**. The operator controls the network, the hosts and who can reach the service.

The table below lists the **design commitments for v0.1**. OpenTrace is pre-alpha and several of them are not implemented yet; [`.engineering/progress.md`](.engineering/progress.md) shows what exists today.

| In scope | Notes |
|---|---|
| Authentication | First-run setup requires a one-time bootstrap token, and there are no default passwords. Sessions use HttpOnly SameSite cookies with CSRF protection. API keys are stored only as hashes. |
| Tenant isolation | Every query and relationship is scoped to the caller's workspace and project, enforced in the database as well. |
| Secrets | Provider credentials are stored only as `env:`/`file:` references, never returned by the API, and redacted from logs, errors and exports. |
| Untrusted content | Dataset rows, model outputs and provider errors are never executed or treated as instructions. Prompt templates use literal substitution, not a template engine. |
| Outbound requests | Remote model and judge endpoints are admin-only and pass through an egress policy that blocks cloud-metadata and link-local addresses. Datasets are never fetched from URLs. |
| Privacy | Runtime prompt and response content is not stored unless the project enables capture and the call opts in. Content stays out of logs. |

Out of scope:
- Weaknesses that require an already-compromised host or a malicious operator.
- Running the development services (`tools/devservices.py`, which uses trust authentication on loopback) as a deployment.
- The safety or alignment of models you evaluate. OpenTrace measures behaviour; it does not certify a model as safe.
