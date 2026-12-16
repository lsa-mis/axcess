import type { Config } from "tailwindcss";

/**
 * University of Michigan brand tokens — WCAG 2.2 AAA target.
 *
 * **Hard rules.**
 * 1. Every text token clears 7:1 contrast (WCAG SC 1.4.6) on every
 *    surface it can land on. Verify with `python audits/contrast_helper.py`,
 *    which reads the colours from styles.css.
 * 2. UMich Blue (#00274C) and Maize (#FFCB05) are pinned brand colors.
 *    Maize on white is ~1.5:1, so it is never text or an icon there. It is
 *    an accent on navy, and in dark mode the fill of the main button
 *    (`action`, with navy words at 9.9:1).
 * 3. Color is never the only signal. Severity carries a text label;
 *    state carries an icon + label; the focus ring is a 3px outline,
 *    not just a color shift.
 *
 * **Severity colors were re-picked in Phase 2** to clear AAA on their
 * own tinted backgrounds. The previous `#B15A00` major / `#7A6700`
 * minor failed AA when placed on their bg tints (4.04:1 / 5.5:1). The
 * new dark-brown / dark-olive palette holds 8.9:1 / 9.3:1.
 *
 * **Focus ring** moved from translucent Maize to solid UMich Blue. The
 * old `rgba(255,203,5,0.55)` ring was ~1.7:1 against white — failed
 * SC 1.4.11. Solid Blue is 15:1 against white and the Maize fallback
 * (used on the dark sidebar) is 9.9:1 against UMich Blue.
 */
/** A colour token backed by a `--c-*` variable of space-separated RGB channels. */
const v = (name: string) => `rgb(var(--c-${name}) / <alpha-value>)`;

/** Letter spacing for large text, which the spacing settings can undo (styles.css). */
const tracking = (em: number) => `calc(${em}em * var(--tight) + var(--track))`;

const config: Config = {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      // Every colour is a CSS variable (RGB channels), defined per theme and
      // contrast level in styles.css, so Settings can switch them at runtime
      // and `/opacity` modifiers keep working. The light values there are
      // the pinned ones documented above; change them there, not here.
      colors: {
        umich: {
          blue: v("umich-blue"),
          "blue-600": v("umich-blue-600"),
          "blue-700": v("umich-blue-700"),
          "blue-soft": v("umich-blue-soft"),
          maize: v("umich-maize"),
          "maize-600": v("umich-maize-600"),
        },
        // The primary button, and nothing else: one loud colour a screen
        // (see --c-action in styles.css).
        action: {
          DEFAULT: v("action"),
          hover: v("action-hover"),
          fg: v("action-fg"),
          accent: v("action-accent"),
        },
        sev: {
          critical: v("sev-critical"),
          "critical-bg": v("sev-critical-bg"),
          major: v("sev-major"),
          "major-bg": v("sev-major-bg"),
          minor: v("sev-minor"),
          "minor-bg": v("sev-minor-bg"),
          info: v("sev-info"),
          "info-bg": v("sev-info-bg"),
        },
        ok: {
          DEFAULT: v("ok"),
          bg: v("ok-bg"),
        },
        surface: {
          DEFAULT: v("surface"),
          subtle: v("surface-subtle"),
          muted: v("surface-muted"),
          raised: v("surface-raised"),
          inverse: v("surface-inverse"),
          "inverse-fg": v("surface-inverse-fg"),
          "inverse-fg-subtle": v("surface-inverse-fg-subtle"),
        },
        border: {
          DEFAULT: v("border"),
          strong: v("border-strong"),
          focus: v("border-focus"),
        },
        // The outline of a card, button or chip: clear by default, drawn in
        // the More and High contrast settings and in Windows High Contrast
        // (see --edge in styles.css). Use `border border-edge` on anything
        // whose fill or shadow shows where it ends. A field keeps
        // `border-border-strong`; a divider is `border-border`.
        edge: { DEFAULT: "var(--edge)", clear: "var(--edge-clear)" },
        page: v("page"),
        // Behind a dialog: navy-black, not grey, so the page keeps its hue.
        scrim: "rgb(3 14 28 / 0.5)",
        fg: {
          DEFAULT: v("fg"),
          muted: v("fg-muted"),
          subtle: v("fg-subtle"),
          inverse: v("fg-inverse"),
          accent: v("fg-accent"),
        },
      },
      fontFamily: {
        // Atkinson Hyperlegible leads both stacks; see `src/fonts.css` for why
        // and for the offline constraint that makes it self-hosted. The system
        // stack stays behind it so the UI still renders if a font file 404s.
        // The stack itself is `--font-sans` in styles.css, so the Font
        // setting can swap it without touching a class.
        sans: ["var(--font-sans)"],
        // The "axcess" logo beside the brand mark, and nothing else (see
        // `src/fonts.css`). Not swapped by the Font setting: it is the logo.
        brand: ['"Comfortaa"', "var(--font-sans)"],
        mono: [
          '"Atkinson Hyperlegible Mono"',
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "Monaco",
          '"Cascadia Code"',
          "monospace",
        ],
      },
      boxShadow: {
        // Values live in styles.css (--shadow-*) so dark mode can redefine
        // them; see the dark-mode comment there.
        sm: "var(--shadow-sm)",
        card: "var(--shadow-card)",
        raised: "var(--shadow-raised)",
        lg: "var(--shadow-lg)",
        "2xl": "var(--shadow-2xl)",
        "nav-current": "var(--shadow-nav-current)",
        sidebar: "var(--shadow-sidebar)",
        topbar: "var(--shadow-topbar)",
        "card-hover": "var(--shadow-card-hover)",
        "sticky-footer": "var(--shadow-sticky-footer)",
        "switch-knob": "var(--shadow-switch-knob)",
        // Focus ring: solid UMich Blue (15:1 on white; SC 1.4.11 needs ≥3:1).
        // Use `shadow-focus-inverse` for elements on the dark sidebar.
        focus: "0 0 0 3px rgb(var(--c-umich-blue))",
        "focus-inverse": "0 0 0 3px rgb(var(--c-umich-maize))",
      },
      // The loading mark's crawl ring turns on its own axis. Spelled out here
      // rather than reusing Tailwind's `animate-spin` + an arbitrary
      // `[animation-duration:...]`, because `animate-spin` emits the
      // `animation` shorthand and would reset the duration depending on which
      // utility the sort happens to place last. 1.6s reads as patient rather
      // than urgent; the wait is usually a few seconds of backend boot.
      keyframes: {
        "spin-ring": {
          to: { transform: "rotate(360deg)" },
        },
        // The sort chip in a table header lands with a small pop when a
        // column is chosen, so the eye is drawn to what just changed. Used
        // behind `motion-safe:` only.
        "sort-pop": {
          from: { transform: "scale(0.7)", opacity: "0" },
          to: { transform: "scale(1)", opacity: "1" },
        },
      },
      animation: {
        "spin-ring": "spin-ring 1.6s linear infinite",
        "sort-pop": "sort-pop 180ms ease-out",
      },
      minHeight: {
        // WCAG 2.2 SC 2.5.5 AAA — every interactive target must be ≥44×44px.
        // Settings > Target size can raise `--target` to 52px.
        target: "var(--target, 44px)",
      },
      minWidth: {
        target: "var(--target, 44px)",
      },
      maxWidth: {
        // Running text no wider than about 75 characters a line: SC 1.4.8
        // Visual Presentation, Level AAA, asks for 80 or fewer. Put it on a
        // paragraph of help or explanation that would otherwise run the
        // width of a wide panel. Not on a whole area: a blanket cap on every
        // p, li and dd (the first fix) cut panels' coloured bands short and
        // squeezed values such as the Inspector's element locator. In em,
        // not ch: ch is the width of a zero, which is wide in Atkinson
        // Hyperlegible, so a 70ch cap still let lines reach 97 characters.
        // 32em, not 35em: 35em held average text to about 75 characters, but
        // text with many narrow letters (i, l, t) reached 84 on Settings, the
        // Rule checks page and the Inspector. 32em keeps those under 80.
        // Rejected: a narrower cap on just those paragraphs, because one
        // reading width everywhere is the point of the token (SC 3.2.4
        // Consistent Identification, Level AA, and the repo's reuse rule).
        measure: "32em",
      },
      // Round in steps, so the shape says what a thing is: a pill
      // (`rounded-full`) is a button, a tab or a chip; `xs` is a field or a
      // box inside a card; `2xl` is a card. Wise steps the same way (10px
      // fields, 24px cards, pill buttons). They were 5px and 8px for
      // everything until December 2026. `xl` is the inside of a card's 1px
      // border, for a part that fills its corner.
      borderRadius: {
        "2xs": "6px",
        xs: "12px",
        xl: "calc(var(--radius-card) - 1px)",
        "2xl": "var(--radius-card)",
      },
      // A 14px floor: no text in the app is smaller than `sm`. WCAG sets no
      // minimum size (SC 1.4.4 asks only that text survive 200% zoom), but
      // low-vision guidance converges on ~16px body text, and an
      // accessibility tool's readers are the people small text fails first.
      // `2xs` (was 11px, then 12px) and `xs` (was 12px, then 13px) held
      // about 240 uses of secondary text: hints, chips, captions, table
      // notes. Lifting the tokens raises every one at once rather than
      // editing each call site. The cost is that `2xs`, `xs` and `sm` are
      // now one size, so secondary text stands apart by colour and weight
      // (`text-fg-muted`, `font-semibold`), not by being smaller. Do not add
      // a smaller size back, and do not use an arbitrary one (text-[12px])
      // to get round the floor.
      //
      // Line height 1.5 (21px on 14px), not Tailwind's 1.25rem (1.43): SC
      // 1.4.8 Visual Presentation (Level AAA) asks for at least 1.5 within
      // paragraphs, and Siteimprove Alfa found 122 paragraphs of small text
      // below it (October 2026 AAA audit). Set on the tokens, so every hint,
      // caption and note gets it at once; the cost is one pixel per line.
      fontSize: {
        "2xs": ["0.875rem", { lineHeight: "1.3125rem" }], // 14px, was 12px
        xs: ["0.875rem", { lineHeight: "1.3125rem" }], // 14px, was 13px
        sm: ["0.875rem", { lineHeight: "1.3125rem" }], // 14px
        // Large text is set tighter as it grows, the way Wise (-0.014em at
        // 18px, -0.021em at 30px) and Cash App (-0.02em and -0.03em) do: a
        // font's gaps are drawn for reading sizes and look loose enlarged.
        // Text at 16px and under is left alone, because tight small text is
        // harder to read. `--tight` and `--track` (styles.css) undo it for a
        // reader who asks for more space (SC 1.4.12 Text Spacing, Level AA).
        // Line height stays at 1.1 or more from a title down, not Wise's
        // 0.85: a long title wraps here, and its lines must not touch.
        // `5xl` is for a number on one line only. `lg` keeps 1.5, because
        // paragraphs use it (SC 1.4.8, Level AAA).
        lg: ["1.125rem", { lineHeight: "1.5", letterSpacing: tracking(-0.012) }],
        xl: ["1.25rem", { lineHeight: "1.35", letterSpacing: tracking(-0.016) }],
        "2xl": ["1.5rem", { lineHeight: "1.25", letterSpacing: tracking(-0.022) }],
        "3xl": ["2rem", { lineHeight: "1.15", letterSpacing: tracking(-0.03) }],
        "4xl": ["2.5rem", { lineHeight: "1.1", letterSpacing: tracking(-0.035) }],
        "5xl": ["3.5rem", { lineHeight: "1", letterSpacing: tracking(-0.045) }],
      },
    },
  },
  plugins: [],
};

export default config;
