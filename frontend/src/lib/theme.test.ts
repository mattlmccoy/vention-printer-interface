import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const themePath = join(here, "..", "theme.css");
const stylesPath = join(here, "..", "styles.css");
const indexHtmlPath = join(here, "..", "..", "index.html");
const fontsDir = join(here, "..", "..", "public", "fonts");

const css = readFileSync(themePath, "utf8");

function extractRootBlock(source: string): string {
  const match = source.match(/:root\s*{([^}]*)}/s);
  assert.ok(match, ":root block not found in theme.css");
  return match![1];
}

function declaredTokens(block: string): string[] {
  return [...block.matchAll(/(--[a-z0-9-]+)\s*:/gi)].map((m) => m[1]);
}

const rootBlock = extractRootBlock(css);

// The FLIR token set, plus --err-btn (T&C), the four axis trace tokens that replace FLIR's
// --trace-3..6, and the redesign/ux-visual re-skin additions (--label, --faint, --violet).
// theme.css is the single token source; styles.css never hardcodes a color literal.
const REQUIRED_TOKENS = [
  "--bg", "--bg-deep", "--panel", "--line", "--line-strong", "--line-control",
  "--fg", "--fg-strong", "--muted", "--label", "--faint",
  "--accent", "--accent-ink", "--focus",
  "--live", "--live-glow", "--live-glow-dim", "--live-bg",
  "--warn", "--warn-bg",
  "--err", "--err-bg",
  "--err-btn", "--rec",
  "--trace-part", "--trace-feed", "--trace-ph", "--trace-rc", "--violet",
  "--plot-1", "--plot-2", "--plot-3", "--plot-4", "--plot-warn", "--plot-band",
  "--image-bg", "--slice-bg", "--scrim", "--shadow", "--danger-ink",
  "--font-ui", "--font-mono", "--font-read",
  "--fs", "--space", "--radius",
  "--strip-w", "--rail-w", "--dock-h", "--topbar-h", "--statusbar-h",
  // Console makeover (2026-12-09 spec): slicer panel shape + the semantic ok/hover/accent-weak set.
  "--accent-weak", "--hover", "--ok", "--ok-bg", "--radius-panel", "--shadow-panel",
];

test("theme.css :root defines exactly the spec's token set — nothing missing, nothing untracked", () => {
  const declared = declaredTokens(rootBlock);
  assert.deepEqual(
    [...declared].sort(),
    [...REQUIRED_TOKENS].sort(),
    "declared :root tokens must match REQUIRED_TOKENS exactly — update REQUIRED_TOKENS if theme.css intentionally changed",
  );
});

test("theme.css self-hosts IBM Plex via @font-face (no Google Fonts URLs)", () => {
  assert.match(css, /@font-face[^}]*IBM Plex Sans/);
  assert.match(css, /@font-face[^}]*IBM Plex Mono/);
  assert.doesNotMatch(css, /fonts\.googleapis\.com|fonts\.gstatic\.com/);
});

function themeBlock(selector: RegExp): string {
  const m = css.match(selector);
  assert.ok(m, `theme block ${selector} not found`);
  return m![1];
}

function tokenValue(block: string, name: string): string {
  const m = block.match(new RegExp(`${name}:\\s*(#[0-9a-f]{6})\\b`, "i"));
  assert.ok(m, `${name} is not a 6-digit hex in this block`);
  return m![1];
}

// WCAG 2 relative luminance / contrast ratio.
function luminance(hex: string): number {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

test("light (default) accent is Formlabs blue #085cff and dark accent is #5b8cff", () => {
  const darkBlock = themeBlock(/:root\[data-theme="dark"\]\s*{([^}]*)}/s);
  assert.match(rootBlock, /--accent:\s*#085cff/i);
  assert.match(darkBlock, /--accent:\s*#5b8cff/i);
});

test("body text meets WCAG AA 4.5:1 in both themes", () => {
  const darkBlock = themeBlock(/:root\[data-theme="dark"\]\s*{([^}]*)}/s);
  for (const [name, block] of [["light", rootBlock], ["dark", darkBlock]] as const) {
    const fg = tokenValue(block, "--fg"), muted = tokenValue(block, "--muted");
    for (const [label, surface] of [["--panel", tokenValue(block, "--panel")], ["--bg", tokenValue(block, "--bg")]]) {
      assert.ok(contrast(fg, surface) >= 4.5, `${name}: --fg on ${label} is ${contrast(fg, surface).toFixed(2)}:1`);
      assert.ok(contrast(muted, surface) >= 4.5, `${name}: --muted on ${label} is ${contrast(muted, surface).toFixed(2)}:1`);
    }
  }
});

test("every font url() referenced in theme.css exists under public/fonts as a real woff2 file", () => {
  const urls = [...css.matchAll(/url\("\/fonts\/([^"]+)"\)/g)].map((m) => m[1]);
  assert.ok(urls.length >= 6, "expected at least 6 self-hosted font file references in theme.css");
  for (const filename of urls) {
    const filePath = join(fontsDir, filename);
    assert.ok(existsSync(filePath), `${filename} is referenced in theme.css but missing from frontend/public/fonts`);
    const magic = readFileSync(filePath).subarray(0, 4).toString("ascii");
    assert.equal(magic, "wOF2", `${filename} does not start with the wOF2 magic bytes (got ${JSON.stringify(magic)})`);
  }
});

test("index.html sets the app title and links no external Google Fonts", () => {
  const html = readFileSync(indexHtmlPath, "utf8");
  assert.match(html, /<title>Vention Printer Interface<\/title>/);
  assert.doesNotMatch(html, /fonts\.googleapis\.com|fonts\.gstatic\.com/);
});

test("styles.css defines no :root block (theme.css is the only source of tokens)", () => {
  const styles = readFileSync(stylesPath, "utf8");
  assert.doesNotMatch(styles, /:root\s*{/, "styles.css must not re-declare :root — it would shadow theme.css's tokens");
});

test("styles.css carries no color literals — every color goes through a theme.css token", () => {
  const styles = readFileSync(stylesPath, "utf8");
  assert.doesNotMatch(styles, /#[0-9a-fA-F]{3,8}\b/, "found a hex color literal in styles.css — use a var(--token) instead");
  assert.doesNotMatch(styles, /\b(rgba?|hsla?)\(/i, "found an rgb()/rgba()/hsl()/hsla() literal in styles.css — use a var(--token) instead");
});

// Console makeover: sentence case everywhere; uppercase survives only on small group labels.
const UPPERCASE_ALLOWED = [
  ".tabgroup .tglabel", ".grp-label", ".ph-ro small", ".ph-next small",
  // small key/value and badge labels (group-label style, not headings)
  ".toggle .tg-state", ".h", ".timeline .tl-head", ".tl-now-lbl", ".anl-comp .k", ".lb-h", ".fstat > span", ".cmp-h", ".stage-badge", ".fields.adv .grp", ".est div .l", ".tune .lbl", ".splash .cap", ".module .mh", ".rp-card h4", ".dock-title", ".dock-chip .k", ".dock-mini .dm .k",
];

test("styles.css uses uppercase only on small group labels", () => {
  const styles = readFileSync(stylesPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const offenders: string[] = [];
  for (const m of styles.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    if (!/text-transform:\s*uppercase/.test(m[2])) continue;
    for (const sel of m[1].split(",").map((s) => s.trim())) if (!UPPERCASE_ALLOWED.includes(sel)) offenders.push(sel);
  }
  assert.deepEqual(offenders, [], `uppercase outside the allowlist: ${offenders.join(" | ")}`);
});

// Console makeover spacing rhythm: gaps, paddings and margins sit on the 4 px grid (2 px half-steps
// allowed up to 8 px for tight controls; 1 px hairlines allowed). Spec: "a 4 px spacing grid".
const SPACING_OK = new Set([0, 1, 2, 4, 6, 8, 12, 16, 20, 24, 28, 32, 40, 48, 56, 64]);

test("styles.css spacing is on the 4 px grid", () => {
  const styles = readFileSync(stylesPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const off: string[] = [];
  for (const m of styles.matchAll(/(?:^|[;{\s])((?:gap|row-gap|column-gap|padding|margin)(?:-[a-z]+)?)\s*:\s*([^;}]+)/g)) {
    for (const px of m[2].matchAll(/(-?\d+(?:\.\d+)?)px/g)) {
      if (!SPACING_OK.has(Math.abs(Number(px[1])))) off.push(`${m[1]}: ${m[2].trim()}`);
    }
  }
  assert.deepEqual(off, [], `off-grid spacing (${off.length}): ${off.slice(0, 12).join(" | ")}`);
});

test("inline React styles keep spacing on the 4 px grid too", async () => {
  const { readdirSync, statSync } = await import("node:fs");
  const files: string[] = [];
  const walk = (d: string) => { for (const f of readdirSync(d)) { const p = join(d, f); if (statSync(p).isDirectory()) walk(p); else if (p.endsWith(".tsx")) files.push(p); } };
  walk(join(here, "..", "components")); files.push(join(here, "..", "App.tsx"));
  const off: string[] = [];
  for (const f of files) {
    const src = readFileSync(f, "utf8");
    for (const m of src.matchAll(/\b(gap|rowGap|columnGap|padding\w*|margin\w*)\s*:\s*(-?\d+(?:\.\d+)?)\b(?!\s*[%a-z"'`])/g)) {
      if (!SPACING_OK.has(Math.abs(Number(m[2])))) off.push(`${f.split("/src/")[1]}: ${m[1]}: ${m[2]}`);
    }
    for (const m of src.matchAll(/\b(gap|rowGap|columnGap|padding\w*|margin\w*)\s*:\s*["'`]([^"'`]*\dpx[^"'`]*)["'`]/g)) {
      for (const px of m[2].matchAll(/(-?\d+(?:\.\d+)?)px/g)) if (!SPACING_OK.has(Math.abs(Number(px[1])))) off.push(`${f.split("/src/")[1]}: ${m[1]}: "${m[2]}"`);
    }
  }
  assert.deepEqual(off, [], `off-grid inline spacing (${off.length}): ${off.slice(0, 10).join(" | ")}`);
});

test("selected/active states use the accent tint, not the warning tint", () => {
  // The old accent was amber, so selection states paired --accent with --warn-bg. With a blue accent
  // that mix reads as a warning; selection must use --accent-weak.
  const styles = readFileSync(stylesPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const mixed = [...styles.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
    .filter((m) => m[2].includes("var(--accent)") && m[2].includes("var(--warn-bg)"))
    .map((m) => m[1].trim());
  assert.deepEqual(mixed, []);
});

test("E-STOP and the top-bar buttons never shrink (and keep their own styles)", () => {
  // Spec anti-goal: safety affordances must not become less prominent. The no-shrink rule keeps
  // E-STOP on screen at 1280 px; it must only set flex, never restyle E-STOP or the icon buttons.
  const styles = readFileSync(stylesPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const m = styles.match(/\.top > \.estop, \.top > \.iconbtn, \.top > \.pill\s*\{([^}]*)\}/);
  assert.ok(m, "no-shrink rule for E-STOP / icon buttons / pills is missing");
  assert.equal(m![1].trim().replace(/;$/, ""), "flex: none");
  const iconSvg = styles.match(/\.iconbtn svg\s*\{([^}]*)\}/);
  assert.ok(iconSvg && /width:\s*17px/.test(iconSvg[1]));
});

// Review fixes (PR 0): the old accent was amber and doubled as "warning"; with a blue accent the
// warning surfaces must use the warning tokens explicitly.
test("warning surfaces use the warning colour, not the accent", () => {
  const styles = readFileSync(stylesPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  for (const sel of [".upd-state.warn", ".setup-help", ".setup-title"]) {
    const m = styles.match(new RegExp(sel.replace(/\./g, "\\.") + "\\s*\\{([^}]*)\\}"));
    assert.ok(m, `${sel} rule missing`);
    assert.doesNotMatch(m![1], /var\(--accent\)/, `${sel} still uses the (now blue) accent`);
    assert.match(m![1], /var\(--warn/, `${sel} should use the warning tokens`);
  }
});

test("narrow windows hide the wordmark subtitle so the tabs fit", () => {
  const styles = readFileSync(stylesPath, "utf8");
  assert.match(styles, /@media \(max-width: \d+px\)\s*\{[^@]*\.wordmark \.sub\s*\{\s*display:\s*none/);
});

test("alert banners and pass badges take theme tokens, not dark-theme hex colours", () => {
  const comp = (f: string) => readFileSync(join(here, "..", "components", f), "utf8");
  assert.doesNotMatch(comp("PathsBanner.tsx"), /background:\s*"#[0-9a-f]{3,6}"/i, "PathsBanner hard-codes a dark background");
  assert.doesNotMatch(comp("ToleranceBand.tsx"), /color:\s*"#fff"/i, "ToleranceBand badge hard-codes white text (2:1 on the dark --ok)");
});

test("floating banners are opaque (a translucent tint over page content is unreadable in dark)", () => {
  const styles = readFileSync(stylesPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const m = styles.match(/\.update-banner\s*\{([^}]*)\}/);
  assert.ok(m, ".update-banner rule missing");
  assert.match(m![1], /background:[^;]*var\(--panel\)/, ".update-banner must paint an opaque --panel under its tint");
});
