// The part of a hast tree this plugin reads and writes.
interface HastNode {
  type: string;
  tagName?: string;
  value?: string;
  properties?: { className?: string[]; [key: string]: unknown };
  children?: HastNode[];
}

const WORD_CLASS = 'streaming-word';

const splitWords = (value: string): HastNode[] =>
  value
    .split(/(\s+)/)
    .filter(Boolean)
    .map((part) =>
      /^\s/.test(part)
        ? { type: 'text', value: part }
        : {
            type: 'element',
            tagName: 'span',
            properties: { className: [WORD_CLASS] },
            children: [{ type: 'text', value: part }],
          },
    );

const wrapWords = (node: HastNode) => {
  // Code blocks are left alone, and inline code fades in as a whole.
  if (node.tagName === 'code') {
    node.properties = {
      ...node.properties,
      className: [...(node.properties?.className ?? []), WORD_CLASS],
    };
    return;
  }
  if (!node.children || node.tagName === 'pre') {
    return;
  }
  node.children = node.children.flatMap((child) => {
    if (child.type === 'text') {
      return splitWords(child.value ?? '');
    }
    wrapWords(child);
    return [child];
  });
};

/**
 * Puts each word in its own span, styled to fade in. The spans keep their
 * keys as words are added, so only the new ones fade in.
 */
export const rehypeFadeInWords = () => wrapWords;
