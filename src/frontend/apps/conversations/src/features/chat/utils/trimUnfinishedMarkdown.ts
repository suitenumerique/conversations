// The table rows ending the text, the last one possibly still arriving.
const TRAILING_TABLE_ROWS = /(?:^|\n)((?:[ \t]*\|.*(?:\n|$))+)$/;
// A header row followed by a complete delimiter row. The first class has no
// `-`, so a long unfinished row does not backtrack over itself.
const COMPLETE_TABLE_HEAD = /^.*\n[ \t]*\|[ \t|:]*-[ \t|:-]*\n/;
// A heading or list item ending the text with no text yet.
const EMPTY_HEADING_OR_ITEM = /(^|\n)[ \t]*(?:#{1,6}|[-*+]|\d+[.)])[ \t]*$/;
// Inline code, from a run of backticks to the next one or the end of the line.
const INLINE_CODE = /`+[^`]*(?:`+|$)/g;
// A fence line: its marker, three or more backticks or tildes, then the rest.
const FENCE = /^[ \t]*(`{3,}|~{3,})(.*)/;

const blank = (part: string) => ' '.repeat(part.length);

// The text with its code, fenced or inline, blanked out at the same length:
// positions found in it hold in the text, and no code is taken for Markdown.
const blankOutCode = (text: string): string => {
  // The marker that opened the code block the line is in, if any.
  let fence = '';
  return text
    .split('\n')
    .map((line) => {
      const [, marker = '', rest = ''] = FENCE.exec(line) ?? [];
      if (!fence) {
        fence = marker;
        return fence ? blank(line) : line.replace(INLINE_CODE, blank);
      }
      // Only the same character, as many times at least and alone on its
      // line, closes the code block.
      if (
        marker[0] === fence[0] &&
        marker.length >= fence.length &&
        !rest.trim()
      ) {
        fence = '';
      }
      return blank(line);
    })
    .join('\n');
};

// Each check below reads the text with its code blanked out, and returns
// where the text should end.

// Where the last formula opened with `open` starts, if it is not closed yet.
const unclosedFrom = (prose: string, open: string, close: string) => {
  const start = prose.lastIndexOf(open);
  return start > prose.lastIndexOf(close) ? start : -1;
};

// KaTeX cannot render half a formula.
const beforeUnclosedMath = (prose: string): number => {
  const starts = [
    // $$ both opens and closes a formula: an odd count leaves one open.
    prose.split('$$').length % 2 === 0 ? prose.lastIndexOf('$$') : -1,
    unclosedFrom(prose, '\\[', '\\]'),
    unclosedFrom(prose, '\\(', '\\)'),
  ].filter((start) => start !== -1);
  return starts.length ? Math.min(...starts) : prose.length;
};

// Until its delimiter row is complete, a table renders as raw pipes.
const beforeTableHead = (prose: string): number => {
  const match = TRAILING_TABLE_ROWS.exec(prose);
  return match && !COMPLETE_TABLE_HEAD.test(match[1])
    ? match.index + match[0].length - match[1].length
    : prose.length;
};

// A heading or list item with no text yet would render empty, then reflow.
const beforeEmptyHeadingOrItem = (prose: string): number => {
  const match = EMPTY_HEADING_OR_ITEM.exec(prose);
  return match ? match.index + match[1].length : prose.length;
};

/**
 * Cuts the end of a block still being streamed where it would show raw
 * Markdown, or render one way and then another. Covers what remend, which
 * closes inline markers afterwards, does not.
 */
export const trimUnfinishedMarkdown = (text: string): string => {
  const prose = blankOutCode(text);
  const end = [
    beforeUnclosedMath,
    beforeTableHead,
    beforeEmptyHeadingOrItem,
  ].reduce((end, before) => before(prose.slice(0, end)), text.length);
  return text.slice(0, end);
};
