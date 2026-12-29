import { createHighlighterCore } from 'shiki/core';
import { createOnigurumaEngine } from 'shiki/engine/oniguruma';
import { type BundledLanguage, bundledLanguages } from 'shiki/langs';
import wasmUrl from 'shiki/onig.wasm?url';
import themeDark from 'shiki/themes/ayu-dark.mjs';
import themeLight from 'shiki/themes/ayu-light.mjs';

// WebAssembly runs the big grammars (C++…) several times faster. Workstations
// that disable it get the JavaScript engine, where `forgiving` skips the few
// patterns older browsers cannot run.
const createEngine = async () => {
  try {
    return await createOnigurumaEngine(
      fetch(wasmUrl).then((response) => response.arrayBuffer()),
    );
  } catch {
    const { createJavaScriptRegexEngine } =
      await import('shiki/engine/javascript');
    return createJavaScriptRegexEngine({ forgiving: true });
  }
};

// Imported only when a message first shows a code block.
const highlighterPromise = createHighlighterCore({
  themes: [themeDark, themeLight],
  langs: [],
  engine: createEngine(),
});

const isBundled = (lang: string): lang is BundledLanguage =>
  Object.hasOwn(bundledLanguages, lang);

// Each grammar is a chunk of its own, downloaded the first time a block uses
// it. Resolves to null for a language Shiki does not know.
export const loadLanguage = async (lang: string) => {
  if (!isBundled(lang)) {
    return null;
  }
  const highlighter = await highlighterPromise;
  await highlighter.loadLanguage(bundledLanguages[lang]);
  return highlighter;
};
