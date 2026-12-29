/* eslint-disable testing-library/no-container, testing-library/no-node-access -- the highlighting is in the markup */
import { render, waitFor } from '@testing-library/react';
import { PropsWithChildren } from 'react';

import { ToastProvider } from '@/components';
import { AppWrapper } from '@/tests/utils';

import {
  CompletedMarkdownBlock,
  StreamingMarkdownBlock,
} from '../MessageBlock';

const Wrapper = ({ children }: PropsWithChildren) => (
  <AppWrapper>
    <ToastProvider>{children}</ToastProvider>
  </AppWrapper>
);

const CODE = 'const answer: number = 42;\nconsole.log(answer);';
const fenced = (lang: string, code: string) => `\`\`\`${lang}\n${code}\n\`\`\``;

// The highlighted tokens are the spans given a color.
const coloredSpans = (element: Element) =>
  element.querySelectorAll('code span[style*="color"]');

describe('CodeBlock', () => {
  it('shows the code at once, then highlights it', async () => {
    const { container } = render(
      <CompletedMarkdownBlock content={fenced('ts', CODE)} />,
      { wrapper: Wrapper },
    );

    expect(container.querySelector('code')?.textContent).toBe(`${CODE}\n`);
    expect(coloredSpans(container)).toHaveLength(0);

    await waitFor(() =>
      expect(coloredSpans(container).length).toBeGreaterThan(0),
    );
    expect(container.querySelector('code')?.textContent).toBe(CODE);
  });

  it('leaves the code of a language Shiki does not know unhighlighted', async () => {
    const { container } = render(
      <CompletedMarkdownBlock
        content={[
          fenced('klingon', 'unknown language'),
          fenced('ts', CODE),
        ].join('\n\n')}
      />,
      { wrapper: Wrapper },
    );
    const [unknown, highlighted] = container.querySelectorAll('pre');

    await waitFor(() =>
      expect(coloredSpans(highlighted).length).toBeGreaterThan(0),
    );
    expect(coloredSpans(unknown)).toHaveLength(0);
    expect(unknown.textContent).toContain('unknown language');
  });

  it('highlights a block while it streams as it does once complete', async () => {
    const streaming = (length: number) => (
      <StreamingMarkdownBlock content={`\`\`\`ts\n${CODE.slice(0, length)}`} />
    );
    const { container, rerender } = render(streaming(10), {
      wrapper: Wrapper,
    });
    await waitFor(() =>
      expect(coloredSpans(container).length).toBeGreaterThan(0),
    );
    for (let length = 11; length <= CODE.length; length++) {
      rerender(streaming(length));
    }

    // The language is loaded: the complete block is highlighted at once.
    const complete = render(
      <CompletedMarkdownBlock content={fenced('ts', CODE)} />,
      { wrapper: Wrapper },
    ).container;
    expect(complete.querySelector('code')?.innerHTML).toBe(
      container.querySelector('code')?.innerHTML,
    );
  });
});
