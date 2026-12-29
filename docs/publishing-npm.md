# Publishing & Releasing `@garvit-821/opentrace`

This guide documents every step before, during, and after publishing updates to [`@garvit-821/opentrace`](../packages/js/package.json) across both **npmjs.org** (`https://registry.npmjs.org`) and **GitHub Packages** (`https://npm.pkg.github.com`) without breaking live installs, CI gates, or git history.

---

## 1. How the workflows fit together

| Workflow | Trigger | Publishes? | What it does |
|---|---|---|---|
| [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) | `push` (`main`), `pull_request`, `workflow_call` | No | Runs Python `3.11` & `3.12` (`ruff`, `mypy`, `pytest`, `eng.py validate`), Web + JS (`apps/web check`, `packages/js check`, `npm pack --dry-run`), dependency audits (`pip-audit`, `pnpm audit --prod`), and full-history `gitleaks` secret scan. |
| [`.github/workflows/publish-npm.yml`](../.github/workflows/publish-npm.yml) | Tag `npm-v*` or `v*`, or manual `workflow_dispatch` | Yes (npm + GitHub Packages) | Runs all `ci.yml` gates first, builds `apps/web/dist` & Python wheels, bundles assets into `packages/js/assets/`, verifies version matches tag, then idempotently publishes to `registry.npmjs.org` (`NPM_TOKEN`) and `npm.pkg.github.com` (`GITHUB_TOKEN`). |
| [`.github/workflows/release.yml`](../.github/workflows/release.yml) | Tag `v*` only | Creates GitHub Release | Runs `ci.yml`, builds `dist/python`, `dist/npm`, `opentrace-platform-<tag>.tar.gz`, and `SHA256SUMS.txt`, and publishes them to the GitHub Release for zero-clone runtime downloads. |

### Tag rules (important)

- **npm-only release (`npm-vX.Y.Z`, recommended):** Pushing `npm-v0.1.1` triggers **only** `publish-npm.yml` and leaves full-repo releases untouched.
- **Full-repo / GitHub release (`vX.Y.Z`):** Pushing `v0.1.0` or `v0.2.0` triggers **both** `release.yml` (builds Python, npm, and web artifacts) and `publish-npm.yml` (idempotently skips already-published npm versions, or publishes a new version). Never put a dot after `v` (`v.0.1.0` will fail `publish-npm.yml`'s `v*` version check).
- **Pre-release vs stable:** While the Python packages (`packages/*/pyproject.toml`, `apps/server/pyproject.toml`) are `0.1.0.dev0` and milestone tasks remain in progress, mark `v0.1.0` as a **Pre-release** on GitHub Releases (`gh release create ... --prerelease`) so it stays truthful alongside [`README.md`](../README.md).
- **Exact tag-to-version match required:** On any `npm-v*` or `v*` tag push, `publish-npm.yml` strips `npm-v` / `v` and **fails if it does not match `packages/js/package.json` `"version"` on that tagged commit**. Always commit the version bump **before** creating the tag.
- **Use annotated tags (`git tag -a`):** `git push origin main --follow-tags` only pushes **annotated** tags (`git tag -a`), silently skipping lightweight tags (`git tag <name>` without `-a`). Always use `git tag -a` (or push the tag explicitly).

---

## 2. Credentials, metadata, and package settings

Check these once (and whenever rotating tokens):

1. **Repository secret `NPM_TOKEN`:**
   - Stored in GitHub under **Settings → Secrets and variables → Actions → Repository secrets → `NPM_TOKEN`**.
   - Must be an npm **Granular Access Token** with **Read and write** scoped to `@garvit-821/opentrace` and **Bypass two-factor authentication (2FA)** enabled so CI can publish non-interactively.
   - Granular tokens expire on the date chosen at creation — renew `NPM_TOKEN` before expiry or if `publish-npm` reports `E401` / `E403` / `EOTP`.
2. **GitHub Packages token (`GITHUB_TOKEN`):**
   - Handled automatically by GitHub Actions because the `publish` job in [`.github/workflows/publish-npm.yml`](../.github/workflows/publish-npm.yml) grants `packages: write`.
   - Do **not** alter the lowercase `@garvit-821/` scope or remove `"repository": { "type": "git", "url": "git+https://github.com/Garvit-821/OpenTrace.git" }` in [`packages/js/package.json`](../packages/js/package.json), otherwise GitHub Packages rejects publishes with `403` / `404` / `422`.
3. **GitHub Packages visibility:**
   - Newly created user-scoped packages on GitHub Packages can default to private visibility. Check **https://github.com/Garvit-821?tab=packages** → `@garvit-821/opentrace` → **Package settings → Danger Zone → Change visibility** if external users need unauthenticated visibility.

---

## 3. Pre-release checklist (before bumping the version)

Run through these checks **before** creating the release commit or tag:

1. **Sync `main` and confirm a clean working tree:**

   ```bash
   git checkout main
   git pull --ff-only origin main
   git status -sb
   ```

   Everything you want in the release must already be committed or ready to commit, with no leftover untracked scratch files.

2. **Manage JS dependencies strictly with `pnpm` from the repo root:**
   - `packages/js` intentionally has **zero runtime dependencies** (`"dependencies"` is omitted). Avoid adding runtime dependencies unless truly required.
   - If you modified `packages/js/package.json` dependencies (`devDependencies`), run `COREPACK_ENABLE_DOWNLOAD_PROMPT=0 corepack pnpm install` at the repository root and commit `pnpm-lock.yaml`. CI runs `pnpm install --frozen-lockfile` and will fail if the lockfile is stale.
   - **Never** run `npm install` inside `packages/js/` (it generates a stray `packages/js/package-lock.json` that conflicts with `pnpm`).
   - If you added new entrypoints, subpaths, or CLI flags, update `"exports"` / `"bin"` in [`packages/js/package.json`](../packages/js/package.json), [`packages/js/tsconfig.build.json`](../packages/js/tsconfig.build.json), tests in `packages/js/tests/`, and [`packages/js/README.md`](../packages/js/README.md).

3. **Run all local verification gates (including tarball inspection):**

   ```bash
   python3 tools/devservices.py start
   OPENTRACE_REQUIRE_SERVICES=1 make check
   python3 tools/eng.py validate --evidence --strict
   ```

   Verify that `make js-check` (`npm pack --dry-run`) lists **only** `LICENSE`, `README.md`, `package.json`, and `dist/` files — never `.env`, local caches, or `tests/`.

4. **Check `.engineering` evidence if milestone files changed:**
   - If `python3 tools/eng.py validate --evidence --strict` reports any stale milestone (for example `M0-09` after editing [`README.md`](../README.md), or `M0-04` after changing JS workspace packaging), refresh it via `tools/eng.py` before tagging so CI's `python3 tools/eng.py validate` step passes.

5. **Secret scanner (`gitleaks`) hygiene:**
   - Tags and manual `workflow_dispatch` runs execute `gitleaks/gitleaks-action@v2` with full git history (`fetch-depth: 0`).
   - Never commit `.env` files, real tokens, or long high-entropy test lookalikes near words like `key`, `token`, `secret`, or `auth`.
   - If a test fixture requires a clearly synthetic secret and triggers CI `gitleaks`, only add the exact 40-char `<commit>:<file>:<rule-id>:<line>` fingerprint reported by CI to [`.gitleaksignore`](../.gitleaksignore) (with neutral comments that do not quote the flagged string).

---

## 4. Standard release steps (`0.1.1`, `0.2.0`, …)

Pick the semantic version bump:

- `patch` (`0.1.0` → `0.1.1`): bug fixes, tarball `README.md` doc updates, internal improvements.
- `minor` (`0.1.0` → `0.2.0`): backwards-compatible new evaluators, SDK methods, or CLI commands/flags.
- `major` (`0.x.y` → `1.0.0`): breaking API, export, or CLI changes.

Run these exact steps from the **repository root** (replace `patch` with `minor` or `major` when appropriate):

```bash
# 1. Bump version in packages/js/package.json only (no stray git tag or lockfile yet)
npm --prefix packages/js version patch --no-git-tag-version

# 2. Verify the version diff and rebuild/pack-check packages/js
VER="$(node -p "require('./packages/js/package.json').version")"
echo "Preparing release v${VER}"
git diff packages/js/package.json
make js-check

# 3. Commit the bumped package.json (or include packages/js changes cleanly)
git add packages/js/package.json
git commit -m "chore(js): release @garvit-821/opentrace v${VER}"

# 4. Create an ANNOTATED tag matching that exact version on the new commit
git tag -a "npm-v${VER}" -m "Release @garvit-821/opentrace v${VER}"

# 5. Sanity-check commit + tag alignment before pushing
git status -sb
git log -1 --oneline
git tag --points-at HEAD

# 6. Push main and the annotated tag together to trigger publish-npm.yml
git push origin main --follow-tags
```

> **Note:** If you prefer not to rely on `--follow-tags`, replace step 6 with explicit pushes: `git push origin main && git push origin "npm-v${VER}"`.

### Creating a GitHub Release (`v0.1.0`, `v0.2.0`, …)

When you also want a GitHub Release entry (and `release.yml` Python + npm + web artifact build):

```bash
# 1. Create an annotated v<VERSION> tag (note: v0.1.0, never v.0.1.0) matching packages/js/package.json
VER="$(node -p "require('./packages/js/package.json').version")"
git tag -a "v${VER}" -m "OpenTrace v${VER}"

# 2. Push main and the tag first so release.yml + publish-npm.yml verify it on GitHub
git push origin main --follow-tags
gh run watch --repo Garvit-821/OpenTrace

# 3. Create the GitHub Release from that verified tag (use --prerelease while Python packages are dev0)
gh release create "v${VER}" \
  --repo Garvit-821/OpenTrace \
  --verify-tag \
  --prerelease \
  --title "OpenTrace v${VER} (@garvit-821/opentrace)" \
  --generate-notes
```

---

## 5. Post-push verification

Do not treat a release as complete until both registries serve the new version:

1. **Watch the GitHub Actions run finish green:**

   ```bash
   gh run list --repo Garvit-821/OpenTrace --workflow publish-npm.yml --limit 5
   gh run watch --repo Garvit-821/OpenTrace
   ```

   Confirm every job passed (`gates / python (3.11)`, `gates / python (3.12)`, `gates / web`, `gates / audit`, and `publish`), including both `Publish to npmjs.org` and `Publish to GitHub Packages`.

2. **Verify `npmjs.org`:**

   ```bash
   npm view @garvit-821/opentrace version dist-tags --registry=https://registry.npmjs.org --json
   npx --yes @garvit-821/opentrace@latest --help
   ```

3. **Verify GitHub Packages:**
   - Open **https://github.com/Garvit-821?tab=packages** and the **Packages** section of **https://github.com/Garvit-821/OpenTrace**.
   - If testing from CLI with a GitHub PAT that has `read:packages`:

     ```bash
     npm view @garvit-821/opentrace version dist-tags --registry=https://npm.pkg.github.com --json
     ```

---

## 6. Recovery & troubleshooting (without breaking things)

### Rule #1: Never try to reuse or overwrite an already-published version

Once a version (`0.1.1`) has been accepted by either `npmjs.org` or GitHub Packages, treat that version number as immutable:

- **Do not** move `npm-v0.1.1` after publishing or try to `npm unpublish` to re-upload fixed code.
- **Instead, fix forward:** fix the bug on `main` and release **`0.1.2`**. Optionally warn existing users on npmjs.org:

  ```bash
  npm deprecate "@garvit-821/opentrace@0.1.1" "Broken release; upgrade to 0.1.2" --registry=https://registry.npmjs.org
  ```

### Case A: Workflow failed in `gates` or `NPM_TOKEN` auth *before* publishing

1. Inspect the exact failure:

   ```bash
   gh run view <RUN_ID> --repo Garvit-821/OpenTrace --log-failed
   ```

2. **If `NPM_TOKEN` is expired or rejected (`E401` / `E403` / `EOTP`):**
   - Generate a fresh Granular Access Token on npmjs.com (**Bypass 2FA** + **Read and write** scoped to `@garvit-821/opentrace`).
   - Update GitHub repository secret `NPM_TOKEN`.
   - Re-run only the failed jobs (no new commit or tag needed):

     ```bash
     gh run rerun <RUN_ID> --repo Garvit-821/OpenTrace --failed
     ```

3. **If `gates` failed on code/tests/gitleaks/tag-mismatch (and neither registry published `VER`):**
   - Fix and commit on `main`.
   - Delete the unpublished tag locally and remotely, recreate the annotated tag on the fixed commit, and push:

     ```bash
     git tag -d "npm-v${VER}"
     git push origin ":refs/tags/npm-v${VER}"
     git tag -a "npm-v${VER}" -m "Release @garvit-821/opentrace v${VER}"
     git push origin main --follow-tags
     ```

### Case B: Succeeded on one registry, failed on the other (partial publish)

Because `publish-npm.yml` checks `npm view "${PKG}" version` before running `npm publish` on each registry separately:

1. Fix the underlying secret, permission, or workflow bug on `main` (and push to `main`).
2. Trigger `publish-npm.yml` manually on `main` without creating a new tag:

   ```bash
   gh workflow run publish-npm.yml --repo Garvit-821/OpenTrace
   ```

3. The job skips whichever registry already has `packages/js/package.json`'s current version and publishes cleanly to the missing registry.

### Case C: Forgot `--no-git-tag-version` or pushed `main` without the tag

- Check `git tag --points-at HEAD` and `git ls-remote --tags origin`.
- If `main` has the version bump commit (`chore(js): release ... v0.1.1`) but the tag wasn't pushed (for example because a lightweight tag was used with `--follow-tags`), create/replace locally with an annotated tag on that commit and push the tag directly:

  ```bash
  git tag -fa "npm-v${VER}" -m "Release @garvit-821/opentrace v${VER}"
  git push origin "npm-v${VER}"
  ```
