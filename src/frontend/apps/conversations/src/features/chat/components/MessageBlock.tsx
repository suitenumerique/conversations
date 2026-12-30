// Memoized components for a single completed markdown blocks - only re-renders when content changes
import rehypeShikiFromHighlighter from '@shikijs/rehype/core';
import React, { createContext, use } from 'react';
import { useTranslation } from 'react-i18next';
import Markdown, { Components, ExtraProps } from 'react-markdown';
import rehypeKatex from 'rehype-katex';
import remarkBreaks from 'remark-breaks';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import remend from 'remend';

import { Text } from '@/components';
import { useCunninghamTheme } from '@/cunningham';
import { CodeBlock } from '@/features/chat/components/CodeBlock';
import { CODE_COLORS } from '@/features/chat/utils/codeColors';
import { rehypeFadeInWords } from '@/features/chat/utils/rehypeFadeInWords';
import { splitOneLineDisplayMath } from '@/features/chat/utils/splitOneLineDisplayMath';
import { trimUnfinishedMarkdown } from '@/features/chat/utils/trimUnfinishedMarkdown';

// Memoized markdown plugins - created once at module level
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const REMARK_PLUGINS: any[] = [remarkGfm, remarkMath, remarkBreaks];
// // eslint-disable-next-line @typescript-eslint/no-explicit-any

import { getHighlighter } from '../utils/shiki';

// Browsers with WebAssembly disabled (locked-down workstations) cannot load the
// highlighter: render code blocks unhighlighted rather than failing the message.
const highlighterPromise = getHighlighter().catch(() => null);

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const rehypePluginsDarkPromise: Promise<any[]> = highlighterPromise.then(
  (highlighter) =>
    highlighter
      ? [
          rehypeKatex,
          [
            rehypeShikiFromHighlighter,
            highlighter,
            {
              theme: 'ayu-dark',
              fallbackLanguage: 'plaintext',
            },
          ],
        ]
      : [rehypeKatex],
);

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const rehypePluginsLightPromise: Promise<any[]> = highlighterPromise.then(
  (highlighter) =>
    highlighter
      ? [
          rehypeKatex,
          [
            rehypeShikiFromHighlighter,
            highlighter,
            {
              theme: 'ayu-light',
              fallbackLanguage: 'plaintext',
            },
          ],
        ]
      : [rehypeKatex],
);

const InsideLinkContext = createContext(false);

const getWebHost = (url: string): string | null => {
  try {
    const { protocol, host } = new URL(url);
    return protocol === 'https:' || protocol === 'http:' ? host : null;
  } catch {
    return null;
  }
};

// Never an <img>: the browser would request its URL without a click, and a
// prompt injection can make the model put conversation data in that URL.
const ImageAsLink = ({ src, alt }: React.ComponentProps<'img'>) => {
  const { t } = useTranslation();
  const isInsideLink = use(InsideLinkContext);
  const url = typeof src === 'string' ? src : '';
  const host = getWebHost(url);
  if (isInsideLink) {
    // Not the image URL: the link around it opens another one.
    return alt || t('Image');
  }
  if (!host) {
    return alt || url;
  }
  return (
    <a target="_blank" rel="noreferrer" href={url}>
      {alt ? `${alt} (${host})` : url}
    </a>
  );
};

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
      <InsideLinkContext value={true}>{children}</InsideLinkContext>
    </a>
  ),
  img: ImageAsLink,
  // A table wider than the message scrolls inside its wrapper.
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  table: ({ node, ...props }) => (
    <div className="table-scroll">
      <table {...props} />
    </div>
  ),

  pre: ({
    // eslint-disable-next-line @typescript-eslint/no-unused-vars
    node,
    children,
    ...props
  }) => <CodeBlock {...props}>{children}</CodeBlock>,
};

export const CompletedMarkdownBlock = React.memo(
  ({ content }: { content: string }) => {
    const { theme } = useCunninghamTheme();
    const rehypePlugins = use(
      theme.includes('dark')
        ? rehypePluginsDarkPromise
        : rehypePluginsLightPromise,
    );
    return (
      <Markdown
        remarkPlugins={REMARK_PLUGINS}
        rehypePlugins={rehypePlugins}
        components={MARKDOWN_COMPONENTS}
      >
        {splitOneLineDisplayMath(content)}
      </Markdown>
    );
  },
  (prev, next) => prev.content === next.content,
);

CompletedMarkdownBlock.displayName = 'CompletedMarkdownBlock';

// The block still streaming skips the highlighter, too slow to run again on
// every word: its code keeps the theme colors until the block completes.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const STREAMING_REHYPE_PLUGINS: any[] = [rehypeFadeInWords, rehypeKatex];

const StreamingCodeBlock = ({
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  node,
  children,
  ...props
}: React.ComponentProps<'pre'> & ExtraProps) => {
  const { theme } = useCunninghamTheme();
  return (
    <CodeBlock
      {...props}
      style={theme.includes('dark') ? CODE_COLORS.dark : CODE_COLORS.light}
    >
      {children}
    </CodeBlock>
  );
};

const STREAMING_COMPONENTS: Components = {
  ...MARKDOWN_COMPONENTS,
  pre: StreamingCodeBlock,
};

// A link shows as text until its URL is complete.
const REMEND_OPTIONS = { linkMode: 'text-only' } as const;

export const StreamingMarkdownBlock = ({ content }: { content: string }) => (
  <Markdown
    remarkPlugins={REMARK_PLUGINS}
    rehypePlugins={STREAMING_REHYPE_PLUGINS}
    components={STREAMING_COMPONENTS}
  >
    {remend(
      splitOneLineDisplayMath(trimUnfinishedMarkdown(content)),
      REMEND_OPTIONS,
    )}
  </Markdown>
);
