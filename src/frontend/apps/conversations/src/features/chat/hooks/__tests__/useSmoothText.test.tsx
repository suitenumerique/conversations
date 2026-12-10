import { act, renderHook } from '@testing-library/react';

import { useSmoothText } from '../useSmoothText';

const ANSWER = 'The note raises three main issues for the service.';

describe('useSmoothText', () => {
  beforeEach(() => {
    vi.useFakeTimers({
      toFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'performance'],
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  const advance = (ms: number) =>
    act(() => {
      vi.advanceTimersByTime(ms);
    });

  it('shows a text already there at once', () => {
    const { result } = renderHook(() => useSmoothText(ANSWER, false));

    expect(result.current).toBe(ANSWER);
  });

  it('reveals a streamed text gradually, whole words at a time', () => {
    const { result, rerender } = renderHook(
      ({ text }) => useSmoothText(text, true),
      { initialProps: { text: '' } },
    );
    rerender({ text: ANSWER });

    // The first word shows at once.
    expect(result.current).toBe('The');

    advance(50);
    const partial = result.current;
    expect(partial.length).toBeGreaterThan(0);
    expect(partial.length).toBeLessThan(ANSWER.length);
    expect(ANSWER.startsWith(partial)).toBe(true);
    expect(ANSWER[partial.length]).toBe(' ');

    advance(1000);
    expect(result.current).toBe(ANSWER);
  });

  it('catches up once the stream is over', () => {
    const { result, rerender } = renderHook(
      ({ text, isStreaming }) => useSmoothText(text, isStreaming),
      { initialProps: { text: '', isStreaming: true } },
    );
    rerender({ text: ANSWER, isStreaming: true });
    advance(50);
    rerender({ text: ANSWER, isStreaming: false });

    expect(result.current).not.toBe(ANSWER);

    advance(1000);
    expect(result.current).toBe(ANSWER);
  });
});
