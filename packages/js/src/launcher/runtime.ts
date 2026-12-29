/** Resolves bundled web/backend distributions or downloads pinned versioned GitHub Release assets. */

import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { ensurePlatformDirs, type PlatformPaths } from "./config.js";
import { defaultFindBinary } from "./doctor.js";

export const RELEASE_REPO = "Garvit-821/OpenTrace";

export interface RuntimeAssets {
  webDistDir: string | null;
  serverBin: string | null;
  venvDir: string;
  source: "bundled" | "runtime-cache" | "repo-dev" | "missing";
}

export interface AssetManifest {
  version: string;
  webDistSha256?: string;
  wheels?: Array<{ filename: string; sha256: string }>;
}

export function packageRootDir(): string {
  // From dist/launcher/runtime.js -> packages/js
  const here = dirname(fileURLToPath(import.meta.url));
  return resolve(here, "..", "..");
}

export function buildReleaseAssetUrl(version: string, filename: string): string {
  const tag = version.startsWith("v") ? version : `v${version}`;
  return `https://github.com/${RELEASE_REPO}/releases/download/${tag}/${filename}`;
}

export function sha256Bytes(data: Uint8Array): string {
  return createHash("sha256").update(data).digest("hex");
}

export function verifySha256(data: Uint8Array, expectedHex: string): boolean {
  const actual = sha256Bytes(data);
  return actual.toLowerCase() === expectedHex.trim().toLowerCase();
}

export function findBundledWebDist(pkgRoot = packageRootDir()): string | null {
  const candidate = join(pkgRoot, "assets", "web-dist");
  if (existsSync(join(candidate, "index.html"))) {
    return candidate;
  }
  return null;
}

export function findBundledWheelsDir(pkgRoot = packageRootDir()): string | null {
  const candidate = join(pkgRoot, "assets", "python");
  if (!existsSync(candidate)) {
    return null;
  }
  try {
    const whls = readdirSync(candidate).filter((f) => f.endsWith(".whl"));
    return whls.length > 0 ? candidate : null;
  } catch {
    return null;
  }
}

export function venvServerBin(venvDir: string): string {
  return process.platform === "win32"
    ? join(venvDir, "Scripts", "opentrace-server.exe")
    : join(venvDir, "bin", "opentrace-server");
}

function venvPythonBin(venvDir: string): string {
  return process.platform === "win32"
    ? join(venvDir, "Scripts", "python.exe")
    : join(venvDir, "bin", "python");
}

export function detectBundledAssets(paths: PlatformPaths, pkgRoot = packageRootDir()): RuntimeAssets {
  const venvDir = join(paths.runtimeDir, "venv");
  const cachedServer = venvServerBin(venvDir);
  const cachedWeb = join(paths.runtimeDir, "web-dist");
  const bundledWeb = findBundledWebDist(pkgRoot);

  // Check if running straight out of a monorepo checkout during development.
  const repoWeb = resolve(pkgRoot, "..", "..", "apps", "web", "dist");
  const repoVenvServer = venvServerBin(resolve(pkgRoot, "..", "..", ".venv"));

  if (bundledWeb && existsSync(cachedServer)) {
    return { webDistDir: bundledWeb, serverBin: cachedServer, venvDir, source: "bundled" };
  }
  if (existsSync(join(cachedWeb, "index.html")) && existsSync(cachedServer)) {
    return { webDistDir: cachedWeb, serverBin: cachedServer, venvDir, source: "runtime-cache" };
  }
  if (existsSync(join(repoWeb, "index.html")) && existsSync(repoVenvServer)) {
    return {
      webDistDir: repoWeb,
      serverBin: repoVenvServer,
      venvDir: resolve(pkgRoot, "..", "..", ".venv"),
      source: "repo-dev",
    };
  }
  return {
    webDistDir: bundledWeb ?? (existsSync(join(cachedWeb, "index.html")) ? cachedWeb : null),
    serverBin: existsSync(cachedServer) ? cachedServer : defaultFindBinary("opentrace-server"),
    venvDir,
    source: "missing",
  };
}

export function readAssetManifest(pkgRoot = packageRootDir()): AssetManifest | null {
  const manifestPath = join(pkgRoot, "assets", "manifest.json");
  if (!existsSync(manifestPath)) {
    return null;
  }
  try {
    return JSON.parse(readFileSync(manifestPath, "utf8")) as AssetManifest;
  } catch {
    return null;
  }
}

async function downloadFile(
  url: string,
  destPath: string,
  expectedSha256?: string,
  fetchFn: typeof globalThis.fetch = globalThis.fetch,
): Promise<void> {
  const resp = await fetchFn(url, { signal: AbortSignal.timeout(60_000) });
  if (!resp.ok) {
    throw new Error(`Failed to download ${url} (HTTP ${resp.status}).`);
  }
  const bytes = new Uint8Array(await resp.arrayBuffer());
  if (expectedSha256 && !verifySha256(bytes, expectedSha256)) {
    throw new Error(`SHA-256 verification failed for ${url}.`);
  }
  mkdirSync(dirname(destPath), { recursive: true });
  writeFileSync(destPath, bytes);
}

function installWheelsIntoVenv(wheelsDir: string, venvDir: string, log: (msg: string) => void): string {
  const uv = defaultFindBinary("uv");
  const python = defaultFindBinary("python3") ?? defaultFindBinary("python");
  const wheels = readdirSync(wheelsDir)
    .filter((f) => f.endsWith(".whl"))
    .sort()
    .map((f) => join(wheelsDir, f));
  if (wheels.length === 0) {
    throw new Error(`No Python wheels found in ${wheelsDir}.`);
  }

  if (uv) {
    log("Creating isolated Python runtime with uv…");
    if (!existsSync(venvDir)) {
      execFileSync(uv, ["venv", venvDir], { stdio: "inherit" });
    }
    execFileSync(uv, ["pip", "install", "--python", venvPythonBin(venvDir), ...wheels], {
      stdio: "inherit",
    });
  } else if (python) {
    log("Creating isolated Python runtime with python3 -m venv…");
    if (!existsSync(venvDir)) {
      execFileSync(python, ["-m", "venv", venvDir], { stdio: "inherit" });
    }
    execFileSync(venvPythonBin(venvDir), ["-m", "pip", "install", "--upgrade", "pip"], {
      stdio: "inherit",
    });
    execFileSync(venvPythonBin(venvDir), ["-m", "pip", "install", ...wheels], {
      stdio: "inherit",
    });
  } else {
    throw new Error(
      "Neither `uv` nor `python3` is installed. Install uv (https://docs.astral.sh/uv/) or Python 3.11+ and re-run.",
    );
  }

  const bin = venvServerBin(venvDir);
  if (!existsSync(bin)) {
    throw new Error(`Backend installation finished, but ${bin} was not created.`);
  }
  return bin;
}

export interface EnsureRuntimeOptions {
  paths: PlatformPaths;
  version: string;
  pkgRoot?: string;
  log?: (msg: string) => void;
  fetch?: typeof globalThis.fetch;
  allowDownload?: boolean;
}

export async function ensureRuntimeAssets(options: EnsureRuntimeOptions): Promise<RuntimeAssets> {
  const log = options.log ?? (() => {});
  const pkgRoot = options.pkgRoot ?? packageRootDir();
  ensurePlatformDirs(options.paths);

  const detected = detectBundledAssets(options.paths, pkgRoot);
  if (detected.webDistDir && detected.serverBin) {
    return detected;
  }

  let webDistDir = detected.webDistDir;
  let serverBin = detected.serverBin;
  const venvDir = join(options.paths.runtimeDir, "venv");
  const bundledWheels = findBundledWheelsDir(pkgRoot);

  if (!serverBin && bundledWheels) {
    serverBin = installWheelsIntoVenv(bundledWheels, venvDir, log);
  }

  if ((!serverBin || !webDistDir) && options.allowDownload !== false) {
    const bundleName = `opentrace-platform-v${options.version}.tar.gz`;
    const bundleUrl = buildReleaseAssetUrl(options.version, bundleName);
    const sumsUrl = buildReleaseAssetUrl(options.version, "SHA256SUMS.txt");
    const archivePath = join(options.paths.runtimeDir, bundleName);

    log(`Downloading OpenTrace v${options.version} runtime bundle from GitHub Releases…`);
    const fetchFn = options.fetch ?? globalThis.fetch;
    let expectedHash: string | undefined;
    try {
      const sumsResp = await fetchFn(sumsUrl, { signal: AbortSignal.timeout(15_000) });
      if (sumsResp.ok) {
        const text = await sumsResp.text();
        for (const line of text.split(/\r?\n/)) {
          const parts = line.trim().split(/\s+/);
          if (parts.length >= 2 && parts[1]?.replace(/^\*/, "") === bundleName) {
            expectedHash = parts[0];
          }
        }
      }
    } catch {
      // Checksum file is optional if absent on older releases.
    }

    await downloadFile(bundleUrl, archivePath, expectedHash, fetchFn);
    const extractDir = join(options.paths.runtimeDir, "bundle");
    mkdirSync(extractDir, { recursive: true });
    execFileSync("tar", ["-xzf", archivePath, "-C", extractDir], { stdio: "inherit" });

    const dlWeb = join(extractDir, "web-dist");
    if (!webDistDir && existsSync(join(dlWeb, "index.html"))) {
      const cachedWeb = join(options.paths.runtimeDir, "web-dist");
      cpSync(dlWeb, cachedWeb, { recursive: true });
      webDistDir = cachedWeb;
    }

    const dlWheels = join(extractDir, "python");
    if (!serverBin && existsSync(dlWheels)) {
      serverBin = installWheelsIntoVenv(dlWheels, venvDir, log);
    }
  }

  if (!webDistDir || !serverBin) {
    throw new Error(
      [
        `OpenTrace v${options.version} runtime assets are incomplete.`,
        !webDistDir ? "Missing built web dashboard (`assets/web-dist`)." : null,
        !serverBin ? "Missing backend server (`opentrace-server` or `assets/python/*.whl`)." : null,
        "Run `npx @garvit-821/opentrace doctor` for environment diagnostics.",
      ]
        .filter(Boolean)
        .join(" "),
    );
  }

  return { webDistDir, serverBin, venvDir, source: "runtime-cache" };
}
