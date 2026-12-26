// Rules of CODING_STANDARDS.md §8 that no available plugin has. Loaded by .oxlintrc.jsonc.

const FUNCTIONS = new Set(["ArrowFunctionExpression", "FunctionDeclaration", "FunctionExpression"]);

/** Whether a function is inside another one; a class's own methods are not nested in this sense. */
function isNested(node) {
  if (node.parent.type === "MethodDefinition" || node.parent.type === "PropertyDefinition") {
    return false;
  }
  for (let outer = node.parent; outer; outer = outer.parent) {
    if (FUNCTIONS.has(outer.type)) {
      return true;
    }
  }
  return false;
}

/** nested-function-length: a function inside another one is short (option: the most lines, default 8). */
const nestedFunctionLength = {
  meta: {
    type: "suggestion",
    schema: [{ type: "integer", minimum: 1 }],
    messages: {
      long: "This nested function has {{lines}} lines (at most {{most}}): give it a name at module level, or make it a method.",
    },
  },
  create(context) {
    const most = context.options[0] ?? 8;
    function check(node) {
      const lines = node.loc.end.line - node.loc.start.line + 1;
      if (lines > most && isNested(node)) {
        context.report({ node, messageId: "long", data: { lines: String(lines), most: String(most) } });
      }
    }
    return { ArrowFunctionExpression: check, FunctionDeclaration: check, FunctionExpression: check };
  },
};

export default { meta: { name: "cadder" }, rules: { "nested-function-length": nestedFunctionLength } };
