import { normalizeTheme } from 'shiki/core';
import themeDark from 'shiki/themes/ayu-dark.mjs';
import themeLight from 'shiki/themes/ayu-light.mjs';

const toColors = (theme: typeof themeDark) => {
  const { bg, fg } = normalizeTheme(theme);
  return { backgroundColor: bg, color: fg };
};

// The colors the highlighter gives a code block, for code shown before it is
// highlighted.
export const CODE_COLORS = {
  dark: toColors(themeDark),
  light: toColors(themeLight),
};
