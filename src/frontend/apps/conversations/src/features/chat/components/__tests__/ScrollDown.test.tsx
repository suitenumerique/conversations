import { act, render, screen, waitFor } from '@testing-library/react';
import { useRef } from 'react';

import { ScrollDown } from '../ScrollDown';

// jsdom lays nothing out: each element ends at its `data-bottom`.
beforeEach(() => {
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(
    function (this: HTMLElement) {
      return { bottom: Number(this.dataset.bottom ?? 0) } as DOMRect;
    },
  );
});

afterEach(() => {
  vi.restoreAllMocks();
});

// A chat ending at 500px, whose last message's content ends at `contentBottom`.
// The room kept under the answer and what follows the last message (the
// April fools text) end far below and must not count.
const ChatWithScrollDown = ({ contentBottom }: { contentBottom: number }) => {
  const containerRef = useRef<HTMLDivElement>(null);
  return (
    <>
      <div ref={containerRef} data-bottom={500}>
        <div>
          <div data-message-id="1">
            <div className="chatMessage">
              <p data-bottom={100}>Question</p>
            </div>
          </div>
          <div data-message-id="2">
            <div className="chatMessage" data-bottom={2000}>
              <p data-testid="last-content" data-bottom={contentBottom}>
                Answer
              </p>
            </div>
          </div>
          <div data-bottom={2000}>Not a message</div>
        </div>
      </div>
      <ScrollDown onClick={() => {}} containerRef={containerRef} />
    </>
  );
};

const nextFrame = () =>
  act(() => new Promise((resolve) => requestAnimationFrame(resolve)));

const button = () => screen.getByRole('button', { name: 'See more' });

describe('ScrollDown', () => {
  it('is hidden when the last message ends above the bottom', async () => {
    render(<ChatWithScrollDown contentBottom={480} />);
    await nextFrame();

    expect(button()).not.toBeVisible();
  });

  it('is hidden when the last message ends just below the bottom', async () => {
    render(<ChatWithScrollDown contentBottom={520} />);
    await nextFrame();

    expect(button()).not.toBeVisible();
  });

  it('is shown when the last message ends further below the bottom', async () => {
    render(<ChatWithScrollDown contentBottom={530} />);

    await waitFor(() => expect(button()).toBeVisible());
  });

  it('is updated when the last message changes', async () => {
    render(<ChatWithScrollDown contentBottom={480} />);
    await nextFrame();
    expect(button()).not.toBeVisible();

    const content = screen.getByTestId('last-content');
    content.dataset.bottom = '600';
    act(() => {
      content.textContent = 'A longer answer';
    });

    await waitFor(() => expect(button()).toBeVisible());
  });
});
