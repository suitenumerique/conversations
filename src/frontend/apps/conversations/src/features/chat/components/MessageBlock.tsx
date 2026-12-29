// Memoized components for a single completed markdown blocks - only re-renders when content changes
import React from 'react';
import Markdown, { Components } from 'react-markdown';
import rehypeKatex from 'rehype-katex';
import remarkBreaks from 'remark-breaks';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import remend from 'remend';

import { Text } from '@/components';
import { CodeBlock } from '@/features/chat/components/CodeBlock';
import { rehypeFadeInWords } from '@/features/chat/utils/rehypeFadeInWords';
import { splitOneLineDisplayMath } from '@/features/chat/utils/splitOneLineDisplayMath';
import { trimUnfinishedMarkdown } from '@/features/chat/utils/trimUnfinishedMarkdown';

// Memoized markdown plugins - created once at module level
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const REMARK_PLUGINS: any[] = [remarkGfm, remarkMath, remarkBreaks];
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const REHYPE_PLUGINS: any[] = [rehypeKatex];

// Memoized markdown components - created once at module level
const MARKDOWN_COMPONENTS: Components = {
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  p: ({ node, ...props }) => (
    <Text
      as="p"
      $css="display: block"
      $theme="greyscale"
      $variation="850"
      {...props}
    />
  ),
  a: ({ children, ...props }) => (
    <a target="_blank" {...props}>
      {children}
    </a>
  ),
  // A table wider than the message scrolls inside its wrapper.
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  table: ({ node, ...props }) => (
    <div className="table-scroll">
      <table {...props} />
    </div>
  ),

  pre: CodeBlock,
};

export const CompletedMarkdownBlock = React.memo(
  ({ content }: { content: string }) => (
    <Markdown
      remarkPlugins={REMARK_PLUGINS}
      rehypePlugins={REHYPE_PLUGINS}
      components={MARKDOWN_COMPONENTS}
    >
      {splitOneLineDisplayMath(content)}
    </Markdown>
  ),
  (prev, next) => prev.content === next.content,
);

CompletedMarkdownBlock.displayName = 'CompletedMarkdownBlock';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const STREAMING_REHYPE_PLUGINS: any[] = [rehypeFadeInWords, rehypeKatex];

// A link shows as text until its URL is complete.
const REMEND_OPTIONS = { linkMode: 'text-only' } as const;

export const StreamingMarkdownBlock = ({ content }: { content: string }) => (
  <Markdown
    remarkPlugins={REMARK_PLUGINS}
    rehypePlugins={STREAMING_REHYPE_PLUGINS}
    components={MARKDOWN_COMPONENTS}
  >
    {remend(
      splitOneLineDisplayMath(trimUnfinishedMarkdown(content)),
      REMEND_OPTIONS,
    )}
  </Markdown>
);
