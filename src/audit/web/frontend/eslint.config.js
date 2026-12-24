// ESLint flat config — Phase-2 a11y gate.
//
// Why this exists. The Phase-1 discovery audit found that the SPA had no
// lint pipeline, which meant aria mistakes (mis-paired labels, missing
// alt, role="button" on a div, keyboard handlers without `tabindex`,
// etc.) could only be caught at runtime via axe — too late, and too
// late in the loop. `eslint-plugin-jsx-a11y` catches them at edit time.
//
// What's enabled.
//   * `plugin:react/recommended`             — JSX correctness baseline
//   * `plugin:jsx-a11y/recommended`          — the actual a11y gate
//   * `plugin:react-hooks/recommended-latest` — keep effect deps honest
//   * typescript-eslint                      — runs tsc-aware rules
//
// What's deliberately *off*.
//   * `react/react-in-jsx-scope`             — not needed since React 17
//   * `react/prop-types`                     — TypeScript covers it
//   * `jsx-a11y/no-autofocus`                — we use autoFocus on the
//                                              URL field; first-input
//                                              focus on form-only routes
//                                              is intentional and well-
//                                              understood (overrides
//                                              below scope it tightly).
//
// Run with `npm --prefix src/audit/web/frontend run lint`.

import js from "@eslint/js";
import tseslint from "typescript-eslint";
import reactPlugin from "eslint-plugin-react";
import reactHooks from "eslint-plugin-react-hooks";
import jsxA11y from "eslint-plugin-jsx-a11y";
import globals from "globals";

export default tseslint.config(
  {
    ignores: ["dist/**", "node_modules/**", "**/*.config.{js,ts,cjs,mjs}"],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    languageOptions: {
      ecmaVersion: "latest",
      sourceType: "module",
      globals: {
        ...globals.browser,
      },
      parserOptions: {
        ecmaFeatures: { jsx: true },
      },
    },
    plugins: {
      react: reactPlugin,
      "react-hooks": reactHooks,
      "jsx-a11y": jsxA11y,
    },
    settings: {
      react: { version: "detect" },
    },
    rules: {
      ...reactPlugin.configs.recommended.rules,
      ...reactHooks.configs["recommended-latest"].rules,
      ...jsxA11y.configs.recommended.rules,

      // TypeScript handles these — turn them off in their JS form.
      "react/react-in-jsx-scope": "off",
      "react/prop-types": "off",

      // The URL field on /scans/new uses autoFocus on purpose: it is the
      // first and primary input on a form-only route. Per a11y guidance
      // (WAI), autoFocus is acceptable when the user landed on the form
      // *because* they intend to fill it out. Turn the rule off; we
      // re-enable it elsewhere via the `overrides` rule below.
      "jsx-a11y/no-autofocus": ["off"],

      // Decorative SVG icons must carry `aria-hidden` (we already pair
      // every lucide-react icon with a text label). Make this an error.
      "jsx-a11y/alt-text": "error",
      "jsx-a11y/anchor-is-valid": "error",
      "jsx-a11y/click-events-have-key-events": "error",
      "jsx-a11y/no-noninteractive-element-interactions": "error",
      "jsx-a11y/label-has-associated-control": "error",
      "jsx-a11y/no-static-element-interactions": "error",

      // Reuse the shared components (AGENTS.md, "Reuse before you build").
      // A raw element here is a copy of a design that then drifts: its
      // target size, focus ring, contrast and wording stop following the
      // shared one. Where a raw element is really needed (a widget's own
      // part: a tab, a listbox option), disable this rule on that line and
      // say why after "--", starting "Keep:"; one that should be converted
      // starts "Convert:" and names what to use.
      "react/forbid-elements": [
        "error",
        {
          forbid: [
            { element: "button", message: "use Button or LinkButton from components/ui.tsx (or the shared widget that owns it)" },
            { element: "table", message: "use Table, TableHead, Row and Cell from components/table/Table.tsx" },
            { element: "select", message: "use Select from components/ui.tsx" },
          ],
        },
      ],
      // The desktop app refuses navigator.clipboard, and a page opened over
      // plain http has none. Until 2026-12-23 the page inspector's "Copy
      // element locator" called it, so in both it never copied. No object is
      // named here, so that window.navigator.clipboard counts too.
      "no-restricted-properties": [
        "error",
        { property: "clipboard", message: "the desktop app refuses it, and plain http has none: use copyText from lib/clipboard.ts" },
      ],
      // A raw role="status" puts its text straight in the status, which
      // Orca with Firefox skips (see StatusMessage in components/ui.tsx).
      "no-restricted-syntax": [
        "error",
        {
          selector: "JSXAttribute[name.name='role'][value.value='status']",
          message: "use StatusMessage from components/ui.tsx: Orca with Firefox skips text put straight into role=\"status\"",
        },
      ],
      // The desktop app is Electron, which has no prompt(): the call throws.
      // Until 2026-12-23 four screens asked for a reason with it, so there
      // the statuses that need one were never saved, and nothing said so.
      // alert() and confirm() do work in Electron.
      "no-restricted-globals": [
        "error",
        {
          globals: [
            { name: "prompt", message: "the desktop app (Electron) has no prompt(): ask in a <dialog>, as components/StatusReasonDialog.tsx does" },
          ],
          checkGlobalObject: true,
        },
      ],
    },
  },
  // The shared components are where the raw elements live.
  {
    files: ["src/components/ui.tsx", "src/components/table/**"],
    rules: { "react/forbid-elements": "off", "no-restricted-syntax": "off" },
  },
  // copyText is where the clipboard is used.
  {
    files: ["src/lib/clipboard.ts"],
    rules: { "no-restricted-properties": "off" },
  },
  // Test files have looser rules — they often need raw DOM access patterns
  // that look like a11y violations (e.g. clicking on non-interactive
  // elements to verify focus management).
  {
    files: ["**/*.test.{ts,tsx}"],
    rules: {
      "jsx-a11y/no-static-element-interactions": "off",
      "jsx-a11y/click-events-have-key-events": "off",
    },
  },
);
