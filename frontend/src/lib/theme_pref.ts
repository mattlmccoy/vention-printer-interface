/** Theme preference. Light is the default; only an explicit toggle click is remembered, under a
 *  versioned key, because the old `vpi.theme` was written on every load (so "dark" there was
 *  never a real choice). `?theme=` still wins for testing. */
export type Theme = "light" | "dark";
export const THEME_KEY = "vpi.theme.v2";

const isTheme = (v: string | null): v is Theme => v === "light" || v === "dark";

export function resolveTheme(query: string | null, stored: string | null): Theme {
  if (isTheme(query)) return query;
  if (isTheme(stored)) return stored;
  return "light";
}
