/* eslint-disable testing-library/no-unnecessary-act, @typescript-eslint/require-await */
import { CunninghamProvider } from '@gouvfr-lasuite/ui-components';
import { act, render, screen } from '@testing-library/react';
import { Suspense } from 'react';

import {
  CompletedMarkdownBlock,
  StreamingMarkdownBlock,
} from '../MessageBlock';

// Kept apart from MessageBlock.test.tsx, which mocks react-markdown: these
// tests need the real one to see which elements an answer ends up with.

const IMAGE_URL = 'https://attacker.example/p.png?d=secret';

describe.each([
  ['completed', CompletedMarkdownBlock],
  ['streaming', StreamingMarkdownBlock],
])('Images in a %s markdown block', (_name, MarkdownBlock) => {
  const renderMarkdown = async (content: string) => {
    await act(async () => {
      render(
        <CunninghamProvider>
          <Suspense fallback={null}>
            <MarkdownBlock content={content} />
          </Suspense>
        </CunninghamProvider>,
      );
    });
    // The block is rendered, and nothing in it loads by itself.
    expect(await screen.findByText(/Before/)).toBeInTheDocument();
    expect(
      // eslint-disable-next-line testing-library/no-node-access
      document.querySelector('img, [src], [srcset]'),
    ).not.toBeInTheDocument();
  };

  it.each([
    ['inline', `Before ![A chart](${IMAGE_URL}) after`],
    ['reference', `Before ![A chart][ref] after\n\n[ref]: ${IMAGE_URL}`],
  ])('shows an image as a link with its host (%s)', async (_kind, content) => {
    await renderMarkdown(content);

    expect(
      screen.getByRole('link', { name: 'A chart (attacker.example)' }),
    ).toHaveAttribute('href', IMAGE_URL);
  });

  it('shows the URL of an image without alt text', async () => {
    await renderMarkdown(`Before ![](${IMAGE_URL}) after`);

    expect(screen.getByRole('link', { name: IMAGE_URL })).toHaveAttribute(
      'href',
      IMAGE_URL,
    );
  });

  it('does not nest a link in the link around an image', async () => {
    await renderMarkdown(
      `Before [![A chart](${IMAGE_URL})](https://site.example/) after`,
    );

    expect(screen.getAllByRole('link')).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'A chart' })).toHaveAttribute(
      'href',
      'https://site.example/',
    );
  });

  it('does not show the image URL as the text of another link', async () => {
    await renderMarkdown(
      `Before [![](${IMAGE_URL})](https://site.example/) after`,
    );

    expect(screen.getAllByRole('link')).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'Image' })).toHaveAttribute(
      'href',
      'https://site.example/',
    );
  });

  // No exception for our own origin: "//host/path" also starts with a slash.
  it.each([
    'data:image/png;base64,AAAA',
    '/media/p.png',
    '//attacker.example/p.png?d=secret',
  ])(
    'shows only the alt text of an image without a web URL (%s)',
    async (url) => {
      await renderMarkdown(`Before ![A chart](${url}) after`);

      expect(screen.getByText(/A chart/)).toBeInTheDocument();
      expect(screen.queryByRole('link')).not.toBeInTheDocument();
    },
  );

  it('does not render raw HTML images', async () => {
    await renderMarkdown(`Before <img src="${IMAGE_URL}"> after`);

    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });
});
