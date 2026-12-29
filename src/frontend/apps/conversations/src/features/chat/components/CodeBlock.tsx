import { Copy } from '@gouvfr-lasuite/ui-components/icons';
import { useRef } from 'react';
import type { CSSProperties, ComponentProps } from 'react';
import { useTranslation } from 'react-i18next';
import type { ExtraProps } from 'react-markdown';
import type { ThemedToken } from 'shiki/core';

import { Box, Icon, Text } from '@/components';
import { useCunninghamTheme } from '@/cunningham';
import { useCodeTokens } from '@/features/chat/hooks/useCodeTokens';
import { CODE_COLORS } from '@/features/chat/utils/codeColors';
import { useClipboard } from '@/hook';

interface CopyCodeButtonProps {
  onCopy: () => void;
}

const CopyCodeButton = ({ onCopy }: CopyCodeButtonProps) => {
  const { t } = useTranslation();

  return (
    <Box
      as="button"
      onClick={onCopy}
      $css={`
        position: absolute;
        top: 8px;
        right: 8px;
        padding: 6px 10px;
        background: var(--c--contextuals--background--surface--primary);
        border: 0px solid var(--c--contextuals--border--semantic--neutral--tertiary);
        border-radius: 4px;
        cursor: pointer;
        font-size: 12px;
        border: 1px solid var(--c--contextuals--border--semantic--neutral--tertiary);
        font-weight: 500;
        color: var(--c--contextuals--content--semantic--neutral--tertiary);
        display: flex;
        flex-direction: row;
        align-items: center;
        gap: 4px;
        z-index: 10;
        transition: all 0.2s;
        width: fit-content;
        &:hover {
          background: var(--c--contextuals--background--semantic--neutral--tertiary);
          border: 1px solid var(--c--contextuals--border--semantic--neutral--tertiary);
        }
      `}
    >
      <Icon icon={Copy} $size="14px" $theme="greyscale" $variation="200" />
      <Text $size="xs" $theme="greyscale" $variation="200">
        {t('Copy code')}
      </Text>
    </Box>
  );
};

// The text and language of the `code` element of a fenced code block.
const readCode = (node: ExtraProps['node']) => {
  const code = node?.children[0];
  if (code?.type !== 'element' || code.tagName !== 'code') {
    return { text: '', lang: undefined };
  }
  const className = code.properties.className;
  const lang = Array.isArray(className)
    ? className
        .map(String)
        .find((name) => name.startsWith('language-'))
        ?.slice('language-'.length)
        .toLowerCase()
    : undefined;
  const text = code.children
    .map((child) => (child.type === 'text' ? child.value : ''))
    .join('')
    .replace(/\n$/, '');
  return { text, lang };
};

// Shiki's font style flags: 1 italic, 2 bold, 4 underline.
const tokenStyle = ({ color, fontStyle = 0 }: ThemedToken): CSSProperties => ({
  color,
  fontStyle: fontStyle & 1 ? 'italic' : undefined,
  fontWeight: fontStyle & 2 ? 'bold' : undefined,
  textDecoration: fontStyle & 4 ? 'underline' : undefined,
});

export const CodeBlock = ({
  node,
  children,
  ...props
}: ComponentProps<'pre'> & ExtraProps) => {
  const preRef = useRef<HTMLPreElement>(null);
  const copyToClipboard = useClipboard();
  const { theme } = useCunninghamTheme();
  const isDark = theme.includes('dark');
  const { text, lang } = readCode(node);
  const lines = useCodeTokens(text, lang, isDark ? 'ayu-dark' : 'ayu-light');

  const handleCopy = () => {
    const code = preRef.current?.querySelector('code');
    copyToClipboard(code?.textContent || '');
  };

  return (
    <>
      <figure data-rehype-pretty-code-figure="">
        <CopyCodeButton onCopy={handleCopy} />
        <Box
          ref={preRef}
          $position="relative"
          as="pre"
          {...props}
          style={isDark ? CODE_COLORS.dark : CODE_COLORS.light}
        >
          {lines ? (
            <code>
              {lines.map((line, index) => (
                <span key={index}>
                  {line.map((token, tokenIndex) => (
                    <span key={tokenIndex} style={tokenStyle(token)}>
                      {token.content}
                    </span>
                  ))}
                  {index < lines.length - 1 && '\n'}
                </span>
              ))}
            </code>
          ) : (
            children
          )}
        </Box>
      </figure>
    </>
  );
};
