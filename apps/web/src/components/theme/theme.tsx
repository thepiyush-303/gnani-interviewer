"use client";

import { Moon, Sun } from "lucide-react";
import { useLayoutEffect, useSyncExternalStore } from "react";

import { Button } from "@/components/ui/button";
import { applyTheme, chooseTheme, currentTheme, savedTheme, subscribeTheme, THEME_STORAGE_KEY, type Theme } from "@/lib/theme";
import { cn } from "@/lib/utils";

/** The theme on the page. The server always renders dark (the default), so that is its snapshot. */
export function useTheme(): Theme {
  return useSyncExternalStore(subscribeTheme, currentTheme, () => "dark");
}

/**
 * Keeps <html> on the saved theme. The <head> script does this on page load; this covers
 * development, where React's Strict Mode re-renders <html> and drops the class, and a
 * switch made in another tab of the same site.
 */
export function ThemeSync() {
  useLayoutEffect(() => {
    applyTheme(savedTheme());
    const onStorage = (event: StorageEvent) => {
      if (event.key === THEME_STORAGE_KEY) applyTheme(savedTheme());
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);
  return null;
}

/** Sun/moon button: switches between dark and light, and remembers the choice (D31). */
export function ThemeToggle({ className }: { className?: string }) {
  const theme = useTheme();
  const next: Theme = theme === "dark" ? "light" : "dark";
  const label = `Switch to ${next} theme`;
  return (
    <Button variant="ghost" size="icon-sm" aria-label={label} title={label} className={cn(className)} onClick={() => chooseTheme(next)}>
      {theme === "dark" ? <Sun /> : <Moon />}
    </Button>
  );
}
