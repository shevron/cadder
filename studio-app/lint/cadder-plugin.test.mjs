// The tests of our own lint rules: `npm test`.

import { describe, it } from "node:test";
import { RuleTester } from "oxlint/plugins-dev";
import plugin from "./cadder-plugin.mjs";

RuleTester.describe = describe;
RuleTester.it = it;

const body = "\n  work();".repeat(3); // a function around it has 5 lines
const tooLong = [{ messageId: "long", data: { lines: "5", most: "4" } }];

new RuleTester().run("nested-function-length", plugin.rules["nested-function-length"], {
  valid: [
    { name: "a long function at module level", code: `function f() {${body}\n}`, options: [4] },
    { name: "a short nested function", code: `function f() {\n  return () => {${body}\n  };\n}`, options: [5] },
    {
      name: "a method of a class in a function",
      code: `function f() {\n  return class {\n  m() {${body}\n}\n};\n}`,
      options: [4],
    },
    { name: "8 lines when no length is given", code: `function f() {\n  g(() => {${body}${body}\n  });\n}` },
  ],
  invalid: [
    { name: "an arrow function", code: `function f() {\n  g(() => {${body}\n  });\n}`, options: [4], errors: tooLong },
    { name: "a declaration", code: `function f() {\n  function g() {${body}\n  }\n}`, options: [4], errors: tooLong },
    {
      name: "a function in a method",
      code: `class A {\n  m() {\n  g(() => {${body}\n});\n}\n}`,
      options: [4],
      errors: tooLong,
    },
  ],
});
