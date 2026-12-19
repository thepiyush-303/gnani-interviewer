/**
 * Light or dark theme (decisions.md D31–D34). Dark is the default; a choice is kept in
 * this browser's localStorage only. The `dark` class on <html> switches every colour
 * (globals.css), so the class is the single source of truth on the page.
 */
export type Theme = "light" | "dark";

export const THEME_STORAGE_KEY = "theme";

/**
 * Runs in <head> while the page is parsed, before anything is drawn, so a saved light
 * choice never flashes dark first (Next.js guide "Preventing flash before hydration").
 */
export const THEME_SCRIPT = `(function(){try{if(localStorage.getItem("${THEME_STORAGE_KEY}")==="light")document.documentElement.classList.remove("dark")}catch(e){}})()`;

export function savedTheme(): Theme {
  try {
    return localStorage.getItem(THEME_STORAGE_KEY) === "light" ? "light" : "dark";
  } catch {
    return "dark"; // storage blocked: stay on the default
  }
}

export function currentTheme(): Theme {
  return document.documentElement.classList.contains("dark") ? "dark" : "light";
}

export function applyTheme(theme: Theme): void {
  document.documentElement.classList.toggle("dark", theme === "dark");
}

export function chooseTheme(theme: Theme): void {
  applyTheme(theme);
  try {
    localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Storage blocked: the switch still works until the page is reloaded.
  }
}

/** Calls `onChange` whenever the theme class on <html> changes, whoever changed it. */
export function subscribeTheme(onChange: () => void): () => void {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
  return () => observer.disconnect();
}
