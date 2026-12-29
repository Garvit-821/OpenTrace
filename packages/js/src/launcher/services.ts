/** Manages local PostgreSQL, Redis, migrations, FastAPI server, and browser launch. */

import { execFileSync, spawn } from "node:child_process";
import { existsSync, mkdirSync, openSync } from "node:fs";
import { Socket } from "node:net";
import { join } from "node:path";
import {
  clearPlatformState,
  ensurePlatformDirs,
  loadOrCreatePlatformConfig,
  type PlatformConfig,
  type PlatformPaths,
  type PlatformState,
  readPlatformState,
  writePlatformState,
} from "./config.js";
import { defaultFindBinary } from "./doctor.js";
import { ensureRuntimeAssets } from "./runtime.js";

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export function isTcpReachable(port: number, host = "127.0.0.1", timeoutMs = 400): Promise<boolean> {
  return new Promise((resolve) => {
    const socket = new Socket();
    let settled = false;
    const finish = (ok: boolean) => {
      if (settled) return;
      settled = true;
      socket.destroy();
      resolve(ok);
    };
    socket.setTimeout(timeoutMs);
    socket.once("connect", () => finish(true));
    socket.once("error", () => finish(false));
    socket.once("timeout", () => finish(false));
    socket.connect(port, host);
  });
}

export function isPidAlive(pid: number | null | undefined): boolean {
  if (!pid || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

export async function stopPidGracefully(pid: number | null | undefined, waitMs = 3000): Promise<void> {
  if (!pid || !isPidAlive(pid)) {
    return;
  }
  try {
    process.kill(pid, "SIGTERM");
  } catch {
    return;
  }
  const deadline = Date.now() + waitMs;
  while (Date.now() < deadline && isPidAlive(pid)) {
    await sleep(100);
  }
  if (isPidAlive(pid)) {
    try {
      process.kill(pid, "SIGKILL");
    } catch {
      // ignore race
    }
  }
}

function buildServiceEnv(config: PlatformConfig, webDistDir: string): NodeJS.ProcessEnv {
  return {
    ...process.env,
    OPENTRACE_ENV: "production",
    OPENTRACE_BASE_URL: config.baseUrl,
    OPENTRACE_SECRET_KEY: config.secretKey,
    OPENTRACE_BOOTSTRAP_TOKEN: config.bootstrapToken,
    DATABASE_URL: config.databaseUrl,
    REDIS_URL: config.redisUrl,
    OPENTRACE_STORAGE_BACKEND: "local",
    OPENTRACE_STORAGE_PATH: config.storagePath,
    OPENTRACE_WEB_DIST: webDistDir,
    OLLAMA_BASE_URL: config.ollamaUrl,
    OPENTRACE_LOG_LEVEL: "INFO",
  };
}

async function ensurePostgresRunning(
  paths: PlatformPaths,
  config: PlatformConfig,
  log: (msg: string) => void,
): Promise<boolean> {
  if (await isTcpReachable(config.pgPort, "127.0.0.1")) {
    return false;
  }
  const initdb = defaultFindBinary("initdb");
  const pgCtl = defaultFindBinary("pg_ctl");
  const createdb = defaultFindBinary("createdb");
  if (!initdb || !pgCtl) {
    throw new Error(
      `PostgreSQL is not reachable on port ${config.pgPort}, and host pg_ctl/initdb binaries were not found. Install PostgreSQL 16+ or start your own database and configure DATABASE_URL in ${paths.configPath}.`,
    );
  }
  if (!existsSync(join(paths.pgDataDir, "PG_VERSION"))) {
    log("Initializing local PostgreSQL data directory…");
    mkdirSync(paths.pgDataDir, { recursive: true, mode: 0o700 });
    execFileSync(
      initdb,
      ["-D", paths.pgDataDir, "-U", "opentrace", "--auth=trust", "--encoding=UTF8", "--no-locale"],
      { stdio: "ignore" },
    );
  }
  log(`Starting local PostgreSQL on 127.0.0.1:${config.pgPort}…`);
  execFileSync(
    pgCtl,
    [
      "-D",
      paths.pgDataDir,
      "-l",
      paths.pgLogPath,
      "-o",
      `-h 127.0.0.1 -p ${config.pgPort} -k ${paths.pgDataDir}`,
      "start",
    ],
    { stdio: "ignore" },
  );
  const deadline = Date.now() + 15_000;
  while (Date.now() < deadline && !(await isTcpReachable(config.pgPort, "127.0.0.1"))) {
    await sleep(200);
  }
  if (!(await isTcpReachable(config.pgPort, "127.0.0.1"))) {
    throw new Error(`PostgreSQL failed to start on port ${config.pgPort}. Check ${paths.pgLogPath}.`);
  }
  if (createdb) {
    try {
      execFileSync(
        createdb,
        ["-h", "127.0.0.1", "-p", String(config.pgPort), "-U", "opentrace", "opentrace"],
        {
          stdio: "ignore",
        },
      );
    } catch {
      // Database already exists.
    }
  }
  return true;
}

async function ensureRedisRunning(
  paths: PlatformPaths,
  config: PlatformConfig,
  log: (msg: string) => void,
): Promise<number | null> {
  if (await isTcpReachable(config.redisPort, "127.0.0.1")) {
    return null;
  }
  const redisServer = defaultFindBinary("redis-server");
  if (!redisServer) {
    throw new Error(
      `Redis is not reachable on port ${config.redisPort}, and redis-server was not found. Install Redis or configure REDIS_URL in ${paths.configPath}.`,
    );
  }
  mkdirSync(paths.redisDataDir, { recursive: true, mode: 0o700 });
  log(`Starting local Redis on 127.0.0.1:${config.redisPort}…`);
  const logFd = openSync(paths.redisLogPath, "a");
  const child = spawn(
    redisServer,
    [
      "--bind",
      "127.0.0.1",
      "--port",
      String(config.redisPort),
      "--dir",
      paths.redisDataDir,
      "--appendonly",
      "no",
      "--save",
      "",
    ],
    {
      detached: true,
      stdio: ["ignore", logFd, logFd],
    },
  );
  child.unref();
  const deadline = Date.now() + 10_000;
  while (Date.now() < deadline && !(await isTcpReachable(config.redisPort, "127.0.0.1"))) {
    await sleep(150);
  }
  if (!(await isTcpReachable(config.redisPort, "127.0.0.1"))) {
    throw new Error(`Redis failed to start on port ${config.redisPort}. Check ${paths.redisLogPath}.`);
  }
  return child.pid ?? null;
}

export function openBrowser(url: string): boolean {
  try {
    const cmd = process.platform === "darwin" ? "open" : process.platform === "win32" ? "cmd" : "xdg-open";
    const args = process.platform === "win32" ? ["/c", "start", "", url] : [url];
    const child = spawn(cmd, args, { detached: true, stdio: "ignore" });
    child.unref();
    return true;
  } catch {
    return false;
  }
}

export interface StartPlatformOptions {
  paths: PlatformPaths;
  version: string;
  host?: string;
  port?: number;
  open?: boolean;
  skipServices?: boolean;
  log?: (msg: string) => void;
}

export interface StartPlatformResult {
  url: string;
  alreadyRunning: boolean;
  configCreated: boolean;
  bootstrapToken: string;
  configPath: string;
  state: PlatformState;
}

export async function startPlatform(options: StartPlatformOptions): Promise<StartPlatformResult> {
  const log = options.log ?? (() => {});
  ensurePlatformDirs(options.paths);
  const { config, created } = loadOrCreatePlatformConfig(options.paths, {
    ...(options.host ? { apiHost: options.host } : {}),
    ...(options.port ? { apiPort: options.port } : {}),
  });
  const url = `http://${config.apiHost}:${config.apiPort}`;

  const existing = readPlatformState(options.paths);
  if (existing && isPidAlive(existing.apiPid)) {
    try {
      const resp = await fetch(`${existing.url}/api/v1/health/ready`, { signal: AbortSignal.timeout(2000) });
      if (resp.ok) {
        if (options.open !== false) {
          openBrowser(existing.url);
        }
        return {
          url: existing.url,
          alreadyRunning: true,
          configCreated: false,
          bootstrapToken: config.bootstrapToken,
          configPath: options.paths.configPath,
          state: existing,
        };
      }
    } catch {
      // Stale or unhealthy; proceed to restart cleanly.
    }
  }

  const runtime = await ensureRuntimeAssets({
    paths: options.paths,
    version: options.version,
    log,
  });
  if (!runtime.serverBin || !runtime.webDistDir) {
    throw new Error("Could not resolve OpenTrace server binary or built web dashboard assets.");
  }

  let pgManaged = false;
  let redisPid: number | null = null;
  if (!options.skipServices) {
    pgManaged = await ensurePostgresRunning(options.paths, config, log);
    redisPid = await ensureRedisRunning(options.paths, config, log);
  }

  const env = buildServiceEnv(config, runtime.webDistDir);
  log("Running database migrations…");
  execFileSync(runtime.serverBin, ["migrate", "upgrade", "head"], {
    env,
    stdio: "inherit",
  });

  log(`Starting OpenTrace API and dashboard at ${url}…`);
  const serverLogFd = openSync(options.paths.serverLogPath, "a");
  const serverChild = spawn(
    runtime.serverBin,
    ["api", "--host", config.apiHost, "--port", String(config.apiPort)],
    {
      env,
      detached: true,
      stdio: ["ignore", serverLogFd, serverLogFd],
    },
  );
  serverChild.unref();

  const state: PlatformState = {
    version: options.version,
    url,
    apiHost: config.apiHost,
    apiPort: config.apiPort,
    pgPort: config.pgPort,
    redisPort: config.redisPort,
    apiPid: serverChild.pid ?? null,
    pgManaged,
    redisPid,
    dockerProject: null,
    startedAt: new Date().toISOString(),
  };
  writePlatformState(options.paths, state);

  const deadline = Date.now() + 20_000;
  let ready = false;
  while (Date.now() < deadline) {
    try {
      const resp = await fetch(`${url}/api/v1/health/ready`, { signal: AbortSignal.timeout(1500) });
      if (resp.ok) {
        ready = true;
        break;
      }
    } catch {
      // Wait for server boot.
    }
    if (!isPidAlive(serverChild.pid)) {
      break;
    }
    await sleep(250);
  }

  if (!ready) {
    await stopPlatform({ paths: options.paths });
    throw new Error(
      `OpenTrace did not become ready at ${url}. Inspect ${options.paths.serverLogPath} for details.`,
    );
  }

  if (options.open !== false) {
    openBrowser(url);
  }

  return {
    url,
    alreadyRunning: false,
    configCreated: created,
    bootstrapToken: config.bootstrapToken,
    configPath: options.paths.configPath,
    state,
  };
}

export interface StopPlatformResult {
  stopped: boolean;
  actions: string[];
}

export async function stopPlatform(options: { paths: PlatformPaths }): Promise<StopPlatformResult> {
  const state = readPlatformState(options.paths);
  const actions: string[] = [];
  if (!state) {
    return { stopped: false, actions: ["No running OpenTrace platform state found."] };
  }

  if (isPidAlive(state.apiPid)) {
    await stopPidGracefully(state.apiPid);
    actions.push(`Stopped OpenTrace server (pid ${state.apiPid}).`);
  }

  if (isPidAlive(state.redisPid)) {
    await stopPidGracefully(state.redisPid);
    actions.push(`Stopped managed Redis (pid ${state.redisPid}).`);
  }

  if (state.pgManaged && existsSync(join(options.paths.pgDataDir, "PG_VERSION"))) {
    const pgCtl = defaultFindBinary("pg_ctl");
    if (pgCtl) {
      try {
        execFileSync(pgCtl, ["-D", options.paths.pgDataDir, "stop", "-m", "fast"], { stdio: "ignore" });
        actions.push("Stopped managed PostgreSQL.");
      } catch {
        actions.push("PostgreSQL stop skipped (already stopped).");
      }
    }
  }

  clearPlatformState(options.paths);
  return { stopped: true, actions: actions.length > 0 ? actions : ["Cleaned stale platform state."] };
}
