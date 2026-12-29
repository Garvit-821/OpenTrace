#!/usr/bin/env node
/**
 * Bundles the built web dashboard (`apps/web/dist`) and optional Python wheels (`dist/python`)
 * into `packages/js/assets/` with SHA-256 metadata for zero-clone `npx @garvit-821/opentrace`.
 */

import { createHash } from "node:crypto";
import {
  cpSync,
  existsSync,
  lstatSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const pkgRoot = resolve(here, "..");
const repoRoot = resolve(pkgRoot, "..", "..");
const assetsDir = join(pkgRoot, "assets");
const webSrc = join(repoRoot, "apps", "web", "dist");
const wheelsSrc = join(repoRoot, "dist", "python");

const pkgJson = JSON.parse(readFileSync(join(pkgRoot, "package.json"), "utf8"));

function sha256File(filePath) {
  return createHash("sha256").update(readFileSync(filePath)).digest("hex");
}

function assertNoSymlinks(dir) {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    const stat = lstatSync(full);
    if (stat.isSymbolicLink()) {
      throw new Error(`Refusing to bundle symlink: ${full}`);
    }
    if (stat.isDirectory()) {
      assertNoSymlinks(full);
    }
  }
}

rmSync(assetsDir, { recursive: true, force: true });
mkdirSync(assetsDir, { recursive: true });

const manifest = {
  version: String(pkgJson.version),
  created_at: new Date().toISOString(),
  web_dist: false,
  web_index_sha256: null,
  wheels: [],
};

if (existsSync(join(webSrc, "index.html"))) {
  assertNoSymlinks(webSrc);
  const webDest = join(assetsDir, "web-dist");
  cpSync(webSrc, webDest, { recursive: true });
  manifest.web_dist = true;
  manifest.web_index_sha256 = sha256File(join(webDest, "index.html"));
  console.log(`Bundled web dashboard from ${webSrc} -> ${webDest}`);
} else {
  console.log(`Note: ${webSrc}/index.html not found; skipping web bundle.`);
}

if (existsSync(wheelsSrc)) {
  const whls = readdirSync(wheelsSrc)
    .filter((f) => f.endsWith(".whl"))
    .sort();
  if (whls.length > 0) {
    const wheelsDest = join(assetsDir, "python");
    mkdirSync(wheelsDest, { recursive: true });
    for (const file of whls) {
      const src = join(wheelsSrc, file);
      if (lstatSync(src).isSymbolicLink()) {
        throw new Error(`Refusing to bundle symlink wheel: ${src}`);
      }
      const dest = join(wheelsDest, file);
      cpSync(src, dest);
      manifest.wheels.push({ filename: file, sha256: sha256File(dest) });
    }
    console.log(`Bundled ${whls.length} Python wheel(s) from ${wheelsSrc} -> ${wheelsDest}`);
  }
}

writeFileSync(join(assetsDir, "manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
console.log(`Wrote ${join(assetsDir, "manifest.json")}`);
