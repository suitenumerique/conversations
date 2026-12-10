import { isWithinCodeBlock } from 'remend';

// The table rows ending the text, the last one possibly still arriving.
const TRAILING_TABLE_ROWS = /(?:^|\n)((?:[ \t]*\|.*(?:\n|$))+)$/;
// A header row followed by a complete delimiter row.
const COMPLETE_TABLE_HEAD = /^.*\n[ \t]*\|[ \t|:-]*-[ \t|:-]*\n/;
// A heading or list item ending the text with no text yet: it would render
// empty, then reflow.
const EMPTY_HEADING_OR_ITEM = /(^|\n)[ \t]*(?:#{1,6}|[-*+]|\d+[.)])[ \t]*$/;

// Where the last formula opened with `open` starts, if it is not closed yet.
const unclosedFrom = (text: string, open: string, close: string) => {
  const start = text.lastIndexOf(open);
  return start > text.lastIndexOf(close) ? start : -1;
};

// KaTeX cannot render half a formula.
const trimUnclosedMath = (text: string): string => {
  const starts = [
    // $$ both opens and closes a formula: an odd count leaves one open.
    text.split('$$').length % 2 === 0 ? text.lastIndexOf('$$') : -1,
    unclosedFrom(text, '\\[', '\\]'),
    unclosedFrom(text, '\\(', '\\)'),
  ].filter((start) => start !== -1 && !isWithinCodeBlock(text, start));
  return starts.length ? text.slice(0, Math.min(...starts)) : text;
};

// Until its delimiter row is complete, a table renders as raw pipes.
const trimTableHead = (text: string): string => {
  const match = TRAILING_TABLE_ROWS.exec(text);
  if (!match || COMPLETE_TABLE_HEAD.test(match[1])) {
    return text;
  }
  const start = match.index + match[0].length - match[1].length;
  return isWithinCodeBlock(text, start) ? text : text.slice(0, start);
};

/**
 * Cuts the end of a block still being streamed where it would show raw
 * Markdown, or render one way and then another. Covers what remend, which
 * closes inline markers afterwards, does not.
 */
export const trimUnfinishedMarkdown = (text: string): string =>
  trimTableHead(trimUnclosedMath(text)).replace(EMPTY_HEADING_OR_ITEM, '$1');
