# @garvit-821/opentrace (npm)

TypeScript SDK, `opentrace` CLI, core canonical utilities, and standalone deterministic evaluators for [OpenTrace](https://github.com/Garvit-821/OpenTrace) — self-hosted LLM evaluation and observability.

Zero external runtime dependencies. Requires Node.js `>= 22.12.0`.

## Installation & Updating

```bash
# Install into a project
npm install @garvit-821/opentrace

# Or install globally for the `opentrace` command
npm install -g @garvit-821/opentrace

# Or run the latest version on demand via npx (bypasses local npx cache)
npx @garvit-821/opentrace@latest --help
```

### Updating to the Latest Version

`npx @garvit-821/opentrace` may reuse a previously cached copy in `~/.npm/_npx` until you specify `@latest`. To update:

```bash
# 1. Check the latest version on npmjs.org vs your installed CLI
npm view @garvit-821/opentrace version
npx @garvit-821/opentrace@latest --version

# 2. If running the self-hosted local platform, stop it cleanly first
npx @garvit-821/opentrace stop

# 3. Update an existing project dependency or global CLI install
npm install @garvit-821/opentrace@latest        # project dependency (or: pnpm up @garvit-821/opentrace@latest)
npm install -g @garvit-821/opentrace@latest     # global `opentrace` binary

# 4. Restart with the new version (downloads/caches the new versioned runtime and runs DB migrations,
#    while keeping your existing ~/.opentrace/config.env secrets and PostgreSQL evaluation history intact)
npx @garvit-821/opentrace@latest start
```

If you installed from **GitHub Packages**, update using:

```bash
npm install -g @garvit-821/opentrace@latest --registry=https://npm.pkg.github.com
```

### Debugging, Troubleshooting & Clean Reset

```bash
# Check running platform URL, PID, and readiness
npx --yes @garvit-821/opentrace@latest status

# Print the active one-time bootstrap token expected by `/setup`
grep OPENTRACE_BOOTSTRAP_TOKEN ~/.opentrace/config.env

# Inspect dependencies, ports, and local Ollama models
npx --yes @garvit-821/opentrace@latest doctor

# Inspect recent backend server logs
tail -n 30 ~/.opentrace/logs/server.log

# Cleanly reset local platform state/database (keeps global/project repo files untouched)
npx --yes @garvit-821/opentrace@latest stop
pkill -f opentrace-server || true
rm -rf ~/.opentrace ~/.npm/_npx
npx --yes @garvit-821/opentrace@latest start
```

## Quickstart (Zero-Clone Self-Hosted Platform)

Run the interactive launcher — no git clone or manual Python setup required:

```bash
# Interactive welcome launcher (choose 01 Continue in CLI or 02 Open Web Dashboard)
npx @garvit-821/opentrace

# Direct CLI mode & local Ollama evaluations
npx @garvit-821/opentrace cli
npx @garvit-821/opentrace ollama list
npx @garvit-821/opentrace ollama eval --model qwen2.5:7b --prompt "Reply OK" --evaluator contains --config '{"substrings":["OK"]}'

# Direct web dashboard launch (PostgreSQL, Redis, migrations, API & bundled UI)
npx @garvit-821/opentrace start

# Check platform status & stop local services
npx @garvit-821/opentrace status
npx @garvit-821/opentrace stop

# Diagnose Node, Python/uv, PostgreSQL, Redis, Ollama & ports
npx @garvit-821/opentrace doctor
```

State, secrets (`0600`), PostgreSQL/Redis data directories, reports, and cached runtimes are stored under `~/.opentrace/` (override with `OPENTRACE_HOME`).

### 1. TypeScript / JavaScript API Client

```ts
import { OpenTrace, OpenTraceApiError } from "@garvit-821/opentrace";

const client = new OpenTrace({
  baseUrl: process.env.OPENTRACE_BASE_URL ?? "http://localhost:8000",
  apiKey: process.env.OPENTRACE_API_KEY,
});

const health = await client.health.ready();
console.log("Server:", health.status, health.checks);

const project = await client.projects.create({
  name: "Customer Support RAG",
  slug: "customer-support-rag",
  description: "Deterministic format & refusal checks.",
});

const page = await client.projects.list({ limit: 20 });
console.log(page.items.map((p) => `${p.slug} (${p.id})`));
```

Sub-clients included:

- `client.health` (`live()`, `ready()`)
- `client.auth` (`setupStatus()`, `setup()`, `login()`, `logout()`, `me()`)
- `client.projects` (`list()`, `get()`, `create()`, `update()`)
- `client.members` (`list()`, `create()`, `update()`)
- `client.apiKeys` (`list()`, `create()`, `revoke()`, `rotate()`)
- `client.artifacts` (`upload()`, `get()`, `download()`)

### 2. Standalone Deterministic Evaluators (No Server Needed)

```ts
import { getEvaluator, listEvaluators, type CanonicalCase } from "@garvit-821/opentrace/evaluators";

console.log(listEvaluators().map((e) => e.name));
// ['contains', 'exact', 'instruction_check', 'json_schema', 'json_valid', 'regex']

const testCase: CanonicalCase = {
  case_id: "case-001",
  input: {
    messages: [{ role: "user", content: "Return JSON with capital city." }],
    output_schema: {
      type: "object",
      properties: { answer: { type: "string" } },
      required: ["answer"],
      additionalProperties: false,
    },
  },
  expected_behavior: "should_answer",
  language: "en",
  category: "extraction",
  reference_output: { answer: "Paris" },
};

const resp = { status: "succeeded" as const, output_text: '{"answer":"Paris"}' };

console.log(getEvaluator("exact").evaluate(testCase, resp, {}));
console.log(getEvaluator("json_schema").evaluate(testCase, resp, { use_case_schema: true }));
console.log(getEvaluator("instruction_check").evaluate(testCase, resp, { must_be_json: true, min_words: 1 }));
```

### 3. Single-Pass Prompts & Canonical Hashing (`opentrace/core`)

```ts
import { canonicalJson, caseContentHash, renderMessages } from "@garvit-821/opentrace/core";

const messages = renderMessages(
  {
    messages: [{ role: "system", content: "Answer in {{language}}." }],
    variables: { language: "English" },
  },
  [{ role: "user", content: "Capital of France?" }],
  { language: "French" },
);

console.log(canonicalJson({ b: 2, a: 1 })); // '{"a":1,"b":2}'
```

### 4. Node CLI (`opentrace`)

```bash
# Write a local .env (0600 permissions) with fresh secrets
npx @garvit-821/opentrace init --path .env --base-url http://localhost:8000

# Run a deterministic check locally from the terminal
npx @garvit-821/opentrace eval --evaluator json_valid --output '{"answer":"Paris"}' --config '{"require_type":"object"}'

# Manage projects against an OpenTrace server
export OPENTRACE_BASE_URL="http://localhost:8000"
export OPENTRACE_API_KEY="otk_..."
npx @garvit-821/opentrace health --ready
npx @garvit-821/opentrace project list --json
npx @garvit-821/opentrace project create --name "Safety Bench" --slug safety-bench
```

## Releasing Updates to npmjs.org & GitHub Packages

Repository workflow [`.github/workflows/publish-npm.yml`](https://github.com/Garvit-821/OpenTrace/blob/main/.github/workflows/publish-npm.yml) publishes `@garvit-821/opentrace` automatically to **both** `registry.npmjs.org` and GitHub Packages (`npm.pkg.github.com`) whenever a release tag (`v*` or `npm-v*`) is pushed or the workflow is dispatched manually:

1. Ensure repository secret **`NPM_TOKEN`** is set in GitHub (**Settings → Secrets and variables → Actions**) using an npm Granular Access Token with **Bypass 2FA** + **Read and write** scoped to `@garvit-821/opentrace`. (`GITHUB_TOKEN` with `packages: write` is handled automatically by GitHub Actions.)
2. Run local gates (`make check`), then bump, commit, create an **annotated** `npm-v...` tag, and push from the repository root:

```bash
npm --prefix packages/js version patch --no-git-tag-version
VER="$(node -p "require('./packages/js/package.json').version")"
git add packages/js/package.json
git commit -m "chore(js): release @garvit-821/opentrace v${VER}"
git tag -a "npm-v${VER}" -m "Release @garvit-821/opentrace v${VER}"
git push origin main --follow-tags
```

Read the complete pre-release checklist, verification steps, and recovery instructions in [`docs/publishing-npm.md`](https://github.com/Garvit-821/OpenTrace/blob/main/docs/publishing-npm.md) before cutting a release.

To install from GitHub Packages instead of npmjs.org:

```bash
echo "@garvit-821:registry=https://npm.pkg.github.com" >> .npmrc
npm install @garvit-821/opentrace
```

## License

Apache License 2.0 ([`LICENSE`](LICENSE)).
