/* eslint-disable testing-library/no-container, testing-library/no-node-access, testing-library/no-unnecessary-act -- the highlighting is in the markup */
import { act, render, waitFor } from '@testing-library/react';
import { PropsWithChildren } from 'react';

import { ToastProvider } from '@/components';
import { AppWrapper } from '@/tests/utils';

import { CompletedMarkdownBlock } from '../MessageBlock';

// Kept apart from CodeBlock.test.tsx: the highlighter fails for the whole file,
// as it does offline or when a grammar cannot be downloaded.
const { loadLanguage } = vi.hoisted(() => ({
  loadLanguage: vi.fn(() => Promise.reject(new Error('Network error'))),
}));
vi.mock('../../utils/shiki', () => ({ loadLanguage }));

const Wrapper = ({ children }: PropsWithChildren) => (
  <AppWrapper>
    <ToastProvider>{children}</ToastProvider>
  </AppWrapper>
);

describe('CodeBlock without a highlighter', () => {
  it('still shows the code, unhighlighted', async () => {
    const { container } = render(
      <CompletedMarkdownBlock content={'```js\nconsole.log("hello")\n```'} />,
      { wrapper: Wrapper },
    );

    await waitFor(() => expect(loadLanguage).toHaveBeenCalledWith('js'));
    // Lets the failed load settle.
    await act(async () => {});

    expect(container.querySelector('code')?.textContent).toBe(
      'console.log("hello")\n',
    );
    expect(container.querySelectorAll('code span')).toHaveLength(0);
  });
});
