import coreWebVitals from "eslint-config-next/core-web-vitals";
import nextTypescript from "eslint-config-next/typescript";

const eslintConfig = [
  // Copied from node_modules by scripts/copy-maplibre-worker.mjs; not source.
  { ignores: ["public/maplibre-gl-worker.mjs"] },
  ...coreWebVitals,
  ...nextTypescript,
  {
    rules: {
      "@typescript-eslint/no-unused-vars": [
        "error",
        { varsIgnorePattern: "^_", argsIgnorePattern: "^_" },
      ],
      // react-hooks v7 (via eslint-config-next 16) added these rules.
      // set-state-in-effect: every site is mount-time hydration from
      // sessionStorage/localStorage (guarded so server and client render
      // match) or a deliberate prop-change reset; the sanctioned
      // useSyncExternalStore rewrite is deferred until after the demo.
      "react-hooks/set-state-in-effect": "off",
      // incompatible-library: TanStack Table's useReactTable intentionally
      // returns non-memoizable getters; the compiler skips the component,
      // and the search table is the only call site. refs and
      // static-components had no remaining sites, so their defaults apply.
      "react-hooks/incompatible-library": "off",
      // Explainers use <Hint>, <InfoTip> or the `hint` prop of TableHead
      // and SortHead (AGENTS.md). These two selectors catch the two shapes
      // a native-title explainer takes: a focusable element with a title,
      // and a header cell with a title. Chart grid cells keep their title:
      // it names the cell's value.
      "no-restricted-syntax": [
        "error",
        {
          selector:
            "JSXOpeningElement:has(JSXAttribute[name.name='tabIndex']):has(JSXAttribute[name.name='title']):not(:has(JSXAttribute[name.name='role'][value.value='gridcell']))",
          message: "Explainers use <Hint> or <InfoTip>, not a title on a focusable element.",
        },
        {
          selector:
            "JSXOpeningElement[name.name=/^(th|TableHead)$/]:has(JSXAttribute[name.name='title'])",
          message: "Header explainers use the `hint` prop of TableHead or SortHead, not title.",
        },
        {
          selector:
            "JSXOpeningElement[name.name='button']:has(JSXAttribute[name.name='title']):not(:has(JSXAttribute[name.name='aria-label']))",
          message: "Button explainers use <Hint> or <InfoTip>, not a native title.",
        },
        {
          selector:
            "JSXOpeningElement[name.name=/^(Badge|TableRow|tr|dt|label)$/]:has(JSXAttribute[name.name='title'])",
          message: "Explainers use <Hint> or <InfoTip>, not a native title on this element.",
        },
      ],
    },
  },
];

export default eslintConfig;
