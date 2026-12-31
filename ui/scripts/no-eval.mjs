/**
 * MuJoCo's JavaScript builds two small functions from text, which this site's security policy forbids for good reason.
 * This puts plain functions that do the same in their place while the app is built (what Emscripten does with
 * -sDYNAMIC_EXECUTION=0). If a new version of the engine looks different, the build stops here instead of failing for visitors.
 */
const SWAPS = [
  ['let[args,invokerFnBody]=createJsInvoker(argTypes,isClassMethodFunc,returns,isAsync);var invokerFn=new Function(...args,invokerFnBody)(...closureArgs);', `
    var retType = argTypes[0], classParam = argTypes[1], params = argTypes.slice(2);
    var invokerFn = function (...given) {
      checkArgCount(given.length, minArgs, expectedArgCount, humanName, throwBindingError);
      var destructors = needsDestructorStack ? [] : null;
      var wired = isClassMethodFunc ? [classParam.toWireType(destructors, this)] : [];
      try {
        for (var i = 0; i < params.length; ++i) wired.push(params[i].toWireType(destructors, given[i]));
        var rv = cppInvokerFunc(cppTargetFunc, ...wired);
      } catch (e) { // a robot model that does not compile. The original forgets its texts in memory here
        if (needsDestructorStack) runDestructors(destructors);
        throw e;
      }
      if (needsDestructorStack) runDestructors(destructors);
      else for (var k = isClassMethodFunc ? 1 : 2; k < argTypes.length; ++k) if (argTypes[k].destructorFunction !== null) argTypes[k].destructorFunction(wired[k - (isClassMethodFunc ? 1 : 2)]);
      if (returns) return retType.fromWireType(rv);
    };
    `],
  ['var invokerFunction=new Function(...params,functionBody)(...args);', `
    var invokerFunction = function (obj, func, destructorsRef, from) {
      var at = 0, read = [];
      for (var i = 0; i < argCount; ++i) { read.push(types[i].readValueFromPointer(from + at)); at += types[i].argPackAdvance; }
      var rv = kind === 1 ? Reflect.construct(func, read) : kind === 0 ? func.call(obj, ...read) : func.call(...read);
      if (!retType.isVoid) return emval_returnValue(retType, destructorsRef, rv);
    };
    `],
];

export function withoutEval(code) {
  let out = code;
  for (const [from, to] of SWAPS) {
    if (out.split(from).length !== 2) throw new Error('scripts/no-eval.mjs does not fit this version of @mujoco/mujoco. Check how it builds its functions.');
    out = out.replace(from, () => to);
  }
  if (/new Function\(|\beval\(/.test(out)) throw new Error('@mujoco/mujoco runs text as code in a place that scripts/no-eval.mjs does not know.');
  return out;
}

export const noEval = { name: 'no-eval', enforce: 'pre', transform: (code, id) => (/@mujoco\/mujoco\/mujoco\.js/.test(id) && !/[?&](url|raw)/.test(id) ? { code: withoutEval(code), map: null } : null) };
