import en from "./en.json";

type Dict = typeof en;
type PluralSuffix = "zero" | "one" | "two" | "few" | "many" | "other";
type PluralBaseKey = keyof Dict extends infer K
  ? K extends `${infer Base}_${PluralSuffix}`
    ? Base
    : never
  : never;
export type MessageKey = keyof Dict | PluralBaseKey;

const pluralRules = new Intl.PluralRules("en");
const dict: Record<string, string> = en;

export function t(key: MessageKey, vars?: Record<string, string | number>): string {
  let resolvedKey: string = key;
  if (vars && typeof vars.count === "number") {
    const form = pluralRules.select(vars.count);
    const candidate = `${key}_${form}`;
    if (candidate in dict) {
      resolvedKey = candidate;
    } else if (`${key}_other` in dict) {
      resolvedKey = `${key}_other`;
    }
  }
  const template = dict[resolvedKey] ?? key;
  if (!vars) {
    return template;
  }
  return template.replace(/\{(\w+)\}/g, (_match, name: string) => {
    if (!(name in vars)) return `{${name}}`;
    const value = vars[name];
    return typeof value === "number" ? formatNumber(value) : String(value);
  });
}

export function formatDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(date);
}

export function formatNumber(value: number): string {
  return new Intl.NumberFormat().format(value);
}
