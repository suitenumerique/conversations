/* eslint-disable testing-library/no-unnecessary-act, @typescript-eslint/require-await */
import { CunninghamProvider } from '@gouvfr-lasuite/cunningham-react';
import { act, render, screen } from '@testing-library/react';
import { Suspense } from 'react';

import {
  CompletedMarkdownBlock,
  StreamingMarkdownBlock,
} from '../MessageBlock';

// Mock react-markdown (ESM module not compatible with Jest)
vi.mock('react-markdown', () => ({
  default: ({ children }: { children: string }) => {
    // Simple mock that renders markdown-like content
    // This tests the component integration, not the markdown parsing itself
    return <div data-testid="markdown-content">{children}</div>;
  },
}));

// Mock rehype/remark plugins
vi.mock('@shikijs/rehype/core', () => ({ default: () => {} }));
vi.mock('../../utils/shiki', () => ({
  getHighlighter: () => Promise.resolve({}),
}));
vi.mock('rehype-katex', () => ({ default: () => {} }));
vi.mock('remark-gfm', () => ({ default: () => {} }));
vi.mock('remark-math', () => ({ default: () => {} }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
  }),
}));

const renderWithProviders = (ui: React.ReactNode) => {
  return render(
    <CunninghamProvider>
      <Suspense fallback={null}>{ui}</Suspense>
    </CunninghamProvider>,
  );
};

describe('CompletedMarkdownBlock', () => {
  it('renders content through Markdown', async () => {
    await act(async () => {
      renderWithProviders(<CompletedMarkdownBlock content="Hello world" />);
    });

    expect(screen.getByText('Hello world')).toBeInTheDocument();
  });

  it('passes content to markdown renderer', async () => {
    const content = '# Header Some **bold** text';
    await act(async () => {
      renderWithProviders(<CompletedMarkdownBlock content={content} />);
    });

    expect(screen.getByTestId('markdown-content')).toHaveTextContent(content);
  });

  it('does not re-render when content is the same (memoization)', async () => {
    let rerender: ReturnType<typeof render>['rerender'];
    await act(async () => {
      ({ rerender } = renderWithProviders(
        <CompletedMarkdownBlock content="Same content" />,
      ));
    });

    const firstRender = screen.getByTestId('markdown-content');

    rerender!(
      <CunninghamProvider>
        <Suspense fallback={null}>
          <CompletedMarkdownBlock content="Same content" />
        </Suspense>
      </CunninghamProvider>,
    );

    const secondRender = screen.getByTestId('markdown-content');

    // The DOM element should be the same instance (not recreated)
    expect(firstRender).toBe(secondRender);
  });

  it('re-renders when content changes', async () => {
    let rerender: ReturnType<typeof render>['rerender'];
    await act(async () => {
      ({ rerender } = renderWithProviders(
        <CompletedMarkdownBlock content="Original content" />,
      ));
    });

    expect(screen.getByText('Original content')).toBeInTheDocument();

    rerender!(
      <CunninghamProvider>
        <Suspense fallback={null}>
          <CompletedMarkdownBlock content="New content" />
        </Suspense>
      </CunninghamProvider>,
    );

    expect(screen.queryByText('Original content')).not.toBeInTheDocument();
    expect(screen.getByText('New content')).toBeInTheDocument();
  });

  it('handles empty content', async () => {
    let container: HTMLElement;
    await act(async () => {
      ({ container } = renderWithProviders(
        <CompletedMarkdownBlock content="" />,
      ));
    });

    expect(container!).toBeInTheDocument();
    expect(screen.getByTestId('markdown-content')).toBeInTheDocument();
  });

  it('handles content with special characters', async () => {
    await act(async () => {
      renderWithProviders(
        <CompletedMarkdownBlock content={`Special chars: < > & " '`} />,
      );
    });

    expect(screen.getByText(/Special chars:/)).toBeInTheDocument();
  });
});

describe('StreamingMarkdownBlock', () => {
  it('closes the markers still open', () => {
    renderWithProviders(<StreamingMarkdownBlock content="Some **bold text" />);

    expect(screen.getByTestId('markdown-content')).toHaveTextContent(
      'Some **bold text**',
    );
  });

  it('shows a link as text until its URL is complete', () => {
    renderWithProviders(
      <StreamingMarkdownBlock content="See [the docs](https://exa" />,
    );

    expect(screen.getByTestId('markdown-content')).toHaveTextContent(
      /^See the docs$/,
    );
  });

  it('holds back a table until its delimiter row is complete', () => {
    renderWithProviders(
      <StreamingMarkdownBlock content={'Options:\n| A | B |\n|---|-'} />,
    );

    expect(screen.getByTestId('markdown-content')).toHaveTextContent(
      /^Options:$/,
    );
  });

  it('renders an unclosed code fence as it is', () => {
    const content = '```python\nsquares = [x**2 for x in range(10)]';
    renderWithProviders(<StreamingMarkdownBlock content={content} />);

    expect(screen.getByTestId('markdown-content').textContent).toBe(content);
  });
});
