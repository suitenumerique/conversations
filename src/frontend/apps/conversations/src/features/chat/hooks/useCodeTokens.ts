import { useEffect, useMemo, useState } from 'react';
import type { GrammarState, HighlighterCore, ThemedToken } from 'shiki/core';

// The highlighter of each language once loaded, null if it cannot be.
const highlighters = new Map<string, HighlighterCore | null>();
const loading = new Map<string, Promise<void>>();

const load = (lang: string) => {
  let promise = loading.get(lang);
  if (!promise) {
    promise = import('../utils/shiki')
      .then(({ loadLanguage }) => loadLanguage(lang))
      .catch(() => null)
      .then((highlighter) => {
        highlighters.set(lang, highlighter);
      });
    loading.set(lang, promise);
  }
  return promise;
};

// A block only grows while it streams: the lines already tokenized are kept,
// and the next ones start from the grammar state the last one ended in.
const createTokenizer = (
  highlighter: HighlighterCore,
  lang: string,
  theme: string,
) => {
  // The code tokenized so far, up to a line break.
  let done = '';
  let lines: ThemedToken[][] = [];
  let grammarState: GrammarState | undefined;
  const tokenize = (code: string) =>
    highlighter.codeToTokens(code, { lang, theme, grammarState });

  return (code: string) => {
    if (!code.startsWith(done)) {
      done = '';
      lines = [];
      grammarState = undefined;
    }
    const end = code.lastIndexOf('\n');
    if (end >= done.length) {
      const result = tokenize(code.slice(done.length, end));
      lines.push(...result.tokens);
      grammarState = result.grammarState;
      done = code.slice(0, end + 1);
    }
    return [...lines, ...tokenize(code.slice(done.length)).tokens];
  };
};

/**
 * The tokens of a code block, one array per line, or null until its language
 * is loaded and if it cannot be.
 */
export const useCodeTokens = (
  code: string,
  lang: string | undefined,
  theme: string,
) => {
  const [, setLoaded] = useState<string>();
  // While a block streams, its language is complete once its code starts.
  const blockLang = code ? lang : undefined;
  const highlighter = blockLang ? highlighters.get(blockLang) : null;

  useEffect(() => {
    if (blockLang && highlighter === undefined) {
      void load(blockLang).then(() => setLoaded(blockLang));
    }
  }, [blockLang, highlighter]);

  const tokenize = useMemo(
    () =>
      highlighter && blockLang
        ? createTokenizer(highlighter, blockLang, theme)
        : null,
    [highlighter, blockLang, theme],
  );

  try {
    return tokenize?.(code) ?? null;
  } catch {
    // Unhighlighted code rather than a broken message.
    return null;
  }
};
