// Rules from .cursor/rules: small functions, no eval, no ignored errors, warnings are errors.
import js from "@eslint/js";
import globals from "globals";

export default [
  { ignores: ["ember/static/vendor/**"] },
  js.configs.recommended,
  {
    files: ["ember/static/*.js"],
    languageOptions: { ecmaVersion: 2022, sourceType: "script", globals: { ...globals.browser } },
    rules: {
      "max-lines-per-function": ["error", { max: 60, skipBlankLines: false, skipComments: false, IIFEs: false }],
      "no-empty": ["error", { allowEmptyCatch: false }],
      "no-eval": "error",
      "no-implied-eval": "error",
      "no-new-func": "error",
      "no-constant-condition": "error",
      "no-unused-vars": "error",
      "eqeqeq": "error",
      "no-implicit-globals": "error",
      "no-script-url": "error",
    },
  },
];
