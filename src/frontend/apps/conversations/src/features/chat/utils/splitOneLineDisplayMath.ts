import { isWithinCodeBlock } from 'remend';

// A line holding a whole `\[ … \]` formula, and nothing else.
const ONE_LINE_DISPLAY_MATH = /^([ \t]*)\\\[((?:(?!\\\]).)+)\\\][ \t]*$/gm;

/**
 * Writes each `\[ … \]` formula standing alone on its line over three lines.
 * The math extension (micromark-extension-llm-math, unmaintained) mishandles
 * the one-line form right after a list or a quote: an empty formula followed
 * by a stray `]`, and an assertion that crashes the app in development. The
 * three-line form parses right everywhere.
 */
export const splitOneLineDisplayMath = (text: string): string =>
  text.replace(
    ONE_LINE_DISPLAY_MATH,
    (line, indent: string, formula: string, offset: number) =>
      isWithinCodeBlock(text, offset)
        ? line
        : `${indent}\\[\n${indent}${formula.trim()}\n${indent}\\]`,
  );
