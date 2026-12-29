/** Branded interactive welcome launcher screen for `npx @garvit-821/opentrace`. */

import { emitKeypressEvents } from "node:readline";

export type LauncherChoice = "cli" | "dashboard" | "quit";

export interface WelcomeOptions {
  version: string;
  selected?: 0 | 1;
  color?: boolean;
}

function ansi(code: string, text: string, enabled: boolean): string {
  return enabled ? `\u001b[${code}m${text}\u001b[0m` : text;
}

export function renderWelcomeScreen(options: WelcomeOptions): string {
  const c = options.color ?? false;
  const sel = options.selected ?? 0;

  const title = ansi("1", "OpenTrace", c);
  const subtitle = ansi("2", "LLM Evaluation & Observability Platform", c);
  const badge = ansi("32", "● Ready", c);
  const heading = ansi("1", "Welcome to OpenTrace.", c);
  const tagline = ansi("36", "Evaluate. Observe. Understand.", c);

  const marker0 = sel === 0 ? ansi("36;1", "▸", c) : " ";
  const marker1 = sel === 1 ? ansi("36;1", "▸", c) : " ";
  const opt0Title = sel === 0 ? ansi("1;36", "01  Continue in CLI", c) : ansi("1", "01  Continue in CLI", c);
  const opt1Title =
    sel === 1 ? ansi("1;36", "02  Open Web Dashboard", c) : ansi("1", "02  Open Web Dashboard", c);

  const lines = [
    "",
    `  ${title}  ${ansi("2", `v${options.version}`, c)}`,
    `  ${subtitle}`,
    `  ${badge}`,
    "",
    `  ${heading}`,
    `  ${tagline}`,
    "",
    "  How would you like to continue?",
    "",
    `  ${marker0} ${opt0Title}`,
    `      ${ansi("2", "Run evaluations, manage datasets, inspect results and automate workflows directly from your terminal.", c)}`,
    "",
    `  ${marker1} ${opt1Title}`,
    `      ${ansi("2", "Launch your local workspace with projects, experiments, evaluators, analytics and detailed reports.", c)}`,
    "",
  ];
  return lines.join("\n");
}

export function renderNonInteractiveGuide(version: string): string {
  return [
    renderWelcomeScreen({ version, color: false }),
    "  Quick commands:",
    "    npx @garvit-821/opentrace cli       Direct CLI mode & local Ollama evaluations",
    "    npx @garvit-821/opentrace start     Launch API, DB, migrations & web dashboard",
    "    npx @garvit-821/opentrace stop      Stop local platform services",
    "    npx @garvit-821/opentrace doctor    Check runtime dependencies and Ollama",
    "",
  ].join("\n");
}

export interface KeyEvent {
  name?: string;
  ctrl?: boolean;
  sequence?: string;
}

export function reduceMenuKey(
  current: 0 | 1,
  key: KeyEvent,
): { index: 0 | 1; action: LauncherChoice | null } {
  if (key.ctrl && key.name === "c") {
    return { index: current, action: "quit" };
  }
  if (key.name === "q" || key.name === "escape") {
    return { index: current, action: "quit" };
  }
  if (key.name === "up" || key.name === "k") {
    return { index: 0, action: null };
  }
  if (key.name === "down" || key.name === "j") {
    return { index: 1, action: null };
  }
  if (key.sequence === "1") {
    return { index: 0, action: "cli" };
  }
  if (key.sequence === "2") {
    return { index: 1, action: "dashboard" };
  }
  if (key.name === "return" || key.name === "enter") {
    return { index: current, action: current === 0 ? "cli" : "dashboard" };
  }
  return { index: current, action: null };
}

export async function promptWelcomeChoice(version: string): Promise<LauncherChoice> {
  if (!process.stdin.isTTY || !process.stdout.isTTY) {
    process.stdout.write(`${renderNonInteractiveGuide(version)}\n`);
    return "quit";
  }

  let selected: 0 | 1 = 0;
  const color = !process.env.NO_COLOR;
  const render = (first: boolean) => {
    if (!first) {
      process.stdout.write("\u001b[2J\u001b[H");
    }
    process.stdout.write(renderWelcomeScreen({ version, selected, color }));
    process.stdout.write("  Use ↑/↓ + Enter, press 1 or 2, or press q to exit.\n");
  };

  render(true);
  emitKeypressEvents(process.stdin);
  const wasRaw = process.stdin.isRaw ?? false;
  process.stdin.setRawMode(true);
  process.stdin.resume();

  return await new Promise<LauncherChoice>((resolve) => {
    const cleanup = () => {
      process.stdin.off("keypress", onKey);
      process.stdin.setRawMode(wasRaw);
      process.stdin.pause();
    };
    const onKey = (_str: string, key: KeyEvent) => {
      const next = reduceMenuKey(selected, key ?? {});
      selected = next.index;
      if (next.action !== null) {
        cleanup();
        process.stdout.write("\n");
        resolve(next.action);
        return;
      }
      render(false);
    };
    process.stdin.on("keypress", onKey);
  });
}
