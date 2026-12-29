/** Self-hosted OpenTrace platform home layout, config persistence, and secret generation. */

import { randomBytes } from "node:crypto";
import {
  chmodSync,
  closeSync,
  existsSync,
  fsyncSync,
  mkdirSync,
  openSync,
  readFileSync,
  renameSync,
  unlinkSync,
  writeSync,
} from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";

export const DEFAULT_API_HOST = "127.0.0.1";
export const DEFAULT_API_PORT = 8000;
export const DEFAULT_PG_PORT = 54339;
export const DEFAULT_REDIS_PORT = 63809;
export const DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434";

export interface PlatformPaths {
  homeDir: string;
  configPath: string;
  runtimeDir: string;
  dataDir: string;
  pgDataDir: string;
  redisDataDir: string;
  artifactsDir: string;
  reportsDir: string;
  logsDir: string;
  stateDir: string;
  statePath: string;
  serverLogPath: string;
  pgLogPath: string;
  redisLogPath: string;
}

export interface PlatformConfig {
  secretKey: string;
  bootstrapToken: string;
  databaseUrl: string;
  redisUrl: string;
  baseUrl: string;
  apiHost: string;
  apiPort: number;
  pgPort: number;
  redisPort: number;
  ollamaUrl: string;
  storagePath: string;
}

export interface PlatformState {
  version: string;
  url: string;
  apiHost: string;
  apiPort: number;
  pgPort: number;
  redisPort: number;
  apiPid: number | null;
  pgManaged: boolean;
  redisPid: number | null;
  dockerProject: string | null;
  startedAt: string;
}

export function resolveHomeDir(env: Record<string, string | undefined> = process.env): string {
  const custom = env.OPENTRACE_HOME?.trim();
  if (custom) {
    return resolve(custom);
  }
  return join(homedir(), ".opentrace");
}

export function getPlatformPaths(
  version: string,
  env: Record<string, string | undefined> = process.env,
): PlatformPaths {
  const homeDir = resolveHomeDir(env);
  const dataDir = join(homeDir, "data");
  const logsDir = join(homeDir, "logs");
  const stateDir = join(homeDir, "state");
  return {
    homeDir,
    configPath: join(homeDir, "config.env"),
    runtimeDir: join(homeDir, "runtime", version),
    dataDir,
    pgDataDir: join(dataDir, "postgres"),
    redisDataDir: join(dataDir, "redis"),
    artifactsDir: join(dataDir, "artifacts"),
    reportsDir: join(dataDir, "reports"),
    logsDir,
    stateDir,
    statePath: join(stateDir, "platform.json"),
    serverLogPath: join(logsDir, "server.log"),
    pgLogPath: join(logsDir, "postgres.log"),
    redisLogPath: join(logsDir, "redis.log"),
  };
}

export function ensurePlatformDirs(paths: PlatformPaths): void {
  for (const dir of [
    paths.homeDir,
    paths.runtimeDir,
    paths.dataDir,
    paths.artifactsDir,
    paths.reportsDir,
    paths.logsDir,
    paths.stateDir,
  ]) {
    mkdirSync(dir, { recursive: true, mode: 0o700 });
  }
}

export function writeFileAtomicPrivate(targetPath: string, content: string): void {
  const parent = dirname(targetPath);
  mkdirSync(parent, { recursive: true, mode: 0o700 });
  const tmpPath = join(parent, `.tmp-${randomBytes(8).toString("hex")}`);
  let fd: number | undefined;
  try {
    fd = openSync(tmpPath, "wx", 0o600);
    writeSync(fd, content, 0, "utf8");
    fsyncSync(fd);
    closeSync(fd);
    fd = undefined;
    chmodSync(tmpPath, 0o600);
    renameSync(tmpPath, targetPath);
  } catch (err) {
    if (fd !== undefined) {
      try {
        closeSync(fd);
      } catch {
        // ignore close failure
      }
    }
    try {
      unlinkSync(tmpPath);
    } catch {
      // ignore cleanup failure
    }
    throw err;
  }
}

export function parseEnvFile(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of text.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) {
      continue;
    }
    const idx = trimmed.indexOf("=");
    if (idx <= 0) {
      continue;
    }
    const key = trimmed.slice(0, idx).trim();
    const val = trimmed.slice(idx + 1).trim();
    out[key] = val;
  }
  return out;
}

export function renderPlatformConfig(cfg: PlatformConfig): string {
  return [
    "# Managed by `@garvit-821/opentrace` platform launcher. Keep private.",
    "OPENTRACE_ENV=production",
    `OPENTRACE_BASE_URL=${cfg.baseUrl}`,
    `OPENTRACE_SECRET_KEY=${cfg.secretKey}`,
    `OPENTRACE_BOOTSTRAP_TOKEN=${cfg.bootstrapToken}`,
    `DATABASE_URL=${cfg.databaseUrl}`,
    `REDIS_URL=${cfg.redisUrl}`,
    `OPENTRACE_STORAGE_BACKEND=local`,
    `OPENTRACE_STORAGE_PATH=${cfg.storagePath}`,
    `OPENTRACE_API_HOST=${cfg.apiHost}`,
    `OPENTRACE_API_PORT=${cfg.apiPort}`,
    `OPENTRACE_PG_PORT=${cfg.pgPort}`,
    `OPENTRACE_REDIS_PORT=${cfg.redisPort}`,
    `OLLAMA_BASE_URL=${cfg.ollamaUrl}`,
    "OPENTRACE_LOG_LEVEL=INFO",
    "",
  ].join("\n");
}

function parsePort(raw: string | undefined, fallback: number): number {
  const num = Number(raw);
  return Number.isInteger(num) && num >= 1 && num <= 65535 ? num : fallback;
}

export function loadOrCreatePlatformConfig(
  paths: PlatformPaths,
  overrides: Partial<Pick<PlatformConfig, "apiHost" | "apiPort" | "pgPort" | "redisPort" | "ollamaUrl">> = {},
): { config: PlatformConfig; created: boolean } {
  ensurePlatformDirs(paths);
  if (existsSync(paths.configPath)) {
    const parsed = parseEnvFile(readFileSync(paths.configPath, "utf8"));
    const apiHost = overrides.apiHost ?? parsed.OPENTRACE_API_HOST ?? DEFAULT_API_HOST;
    const apiPort = overrides.apiPort ?? parsePort(parsed.OPENTRACE_API_PORT, DEFAULT_API_PORT);
    const pgPort = overrides.pgPort ?? parsePort(parsed.OPENTRACE_PG_PORT, DEFAULT_PG_PORT);
    const redisPort = overrides.redisPort ?? parsePort(parsed.OPENTRACE_REDIS_PORT, DEFAULT_REDIS_PORT);
    const ollamaUrl = overrides.ollamaUrl ?? parsed.OLLAMA_BASE_URL ?? DEFAULT_OLLAMA_URL;
    const baseUrl = `http://${apiHost}:${apiPort}`;
    const config: PlatformConfig = {
      secretKey: parsed.OPENTRACE_SECRET_KEY || randomBytes(48).toString("base64url"),
      bootstrapToken: parsed.OPENTRACE_BOOTSTRAP_TOKEN || randomBytes(32).toString("base64url"),
      databaseUrl: parsed.DATABASE_URL || `postgresql+psycopg://opentrace@127.0.0.1:${pgPort}/opentrace`,
      redisUrl: parsed.REDIS_URL || `redis://127.0.0.1:${redisPort}/0`,
      baseUrl: parsed.OPENTRACE_BASE_URL || baseUrl,
      apiHost,
      apiPort,
      pgPort,
      redisPort,
      ollamaUrl,
      storagePath: parsed.OPENTRACE_STORAGE_PATH || paths.artifactsDir,
    };
    return { config, created: false };
  }

  const apiHost = overrides.apiHost ?? DEFAULT_API_HOST;
  const apiPort = overrides.apiPort ?? DEFAULT_API_PORT;
  const pgPort = overrides.pgPort ?? DEFAULT_PG_PORT;
  const redisPort = overrides.redisPort ?? DEFAULT_REDIS_PORT;
  const ollamaUrl = overrides.ollamaUrl ?? DEFAULT_OLLAMA_URL;
  const config: PlatformConfig = {
    secretKey: randomBytes(48).toString("base64url"),
    bootstrapToken: randomBytes(32).toString("base64url"),
    databaseUrl: `postgresql+psycopg://opentrace@127.0.0.1:${pgPort}/opentrace`,
    redisUrl: `redis://127.0.0.1:${redisPort}/0`,
    baseUrl: `http://${apiHost}:${apiPort}`,
    apiHost,
    apiPort,
    pgPort,
    redisPort,
    ollamaUrl,
    storagePath: paths.artifactsDir,
  };
  writeFileAtomicPrivate(paths.configPath, renderPlatformConfig(config));
  return { config, created: true };
}

export function readPlatformState(paths: PlatformPaths): PlatformState | null {
  if (!existsSync(paths.statePath)) {
    return null;
  }
  try {
    const raw = JSON.parse(readFileSync(paths.statePath, "utf8")) as PlatformState;
    if (!raw || typeof raw.url !== "string") {
      return null;
    }
    return raw;
  } catch {
    return null;
  }
}

export function writePlatformState(paths: PlatformPaths, state: PlatformState): void {
  writeFileAtomicPrivate(paths.statePath, `${JSON.stringify(state, null, 2)}\n`);
}

export function clearPlatformState(paths: PlatformPaths): void {
  if (existsSync(paths.statePath)) {
    try {
      unlinkSync(paths.statePath);
    } catch {
      // ignore missing file race
    }
  }
}
