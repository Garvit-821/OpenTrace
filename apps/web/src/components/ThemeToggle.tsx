import { useEffect, useState } from "react";
import { t } from "../i18n";
import { MoonIcon, SunIcon } from "./Icons";

type Theme = "light" | "dark";

const STORAGE_KEY = "opentrace_theme";

function readInitialTheme(): Theme {
  if (typeof window === "undefined") return "light";
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved === "light" || saved === "dark") {
      return saved;
    }
  } catch {
    // Ignore storage restriction errors in sandboxed/private browsing contexts.
  }
  return "light";
}

export function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(readInitialTheme);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      window.localStorage.setItem(STORAGE_KEY, theme);
    } catch {
      // Safe no-op when storage is unavailable.
    }
  }, [theme]);

  return [theme, () => setTheme((prev) => (prev === "light" ? "dark" : "light"))];
}

export function ThemeToggle() {
  const [theme, toggleTheme] = useTheme();
  const isDark = theme === "dark";

  return (
    <button
      type="button"
      className="theme-toggle"
      aria-label={t("theme.toggle")}
      aria-pressed={isDark}
      title={isDark ? t("theme.dark") : t("theme.light")}
      onClick={toggleTheme}
    >
      <span className={`theme-toggle-item ${!isDark ? "is-active" : ""}`}>
        <SunIcon size={14} />
      </span>
      <span className={`theme-toggle-item ${isDark ? "is-active" : ""}`}>
        <MoonIcon size={14} />
      </span>
    </button>
  );
}
