import { useEffect, useRef, useState } from 'react';

// How far behind the received text the display runs.
const LAG_MS = 100;
// So the end of an answer does not crawl.
const MIN_CHARS_PER_SECOND = 150;

// The end of the word a position falls in, so words appear whole.
const endOfWord = (text: string, position: number) => {
  const nextSpace = text.slice(position).search(/\s/);
  return nextSpace === -1 ? text.length : position + nextSpace;
};

/**
 * Reveals a text at an even pace, a little behind what was received, whole
 * words at a time: bursts of tokens no longer land at once. A text streaming
 * when the hook mounts is revealed from its start, any other shows at once.
 * Text added later is revealed too, until the reveal catches up.
 */
export const useSmoothText = (text: string, isStreaming: boolean): string => {
  // Fractional, so slow frames still add up to whole characters.
  const revealedRef = useRef(isStreaming ? 0 : text.length);
  const [shownLength, setShownLength] = useState(revealedRef.current);

  useEffect(() => {
    let frame = 0;
    let last = performance.now();
    const step = (now: number) => {
      const elapsed = Math.max(0, now - last);
      last = now;
      const backlog = text.length - revealedRef.current;
      const speed = Math.max(backlog / LAG_MS, MIN_CHARS_PER_SECOND / 1000);
      revealedRef.current = Math.min(
        text.length,
        revealedRef.current + speed * elapsed,
      );
      setShownLength(endOfWord(text, Math.floor(revealedRef.current)));
      if (revealedRef.current < text.length) {
        frame = requestAnimationFrame(step);
      }
    };
    if (revealedRef.current < text.length) {
      frame = requestAnimationFrame(step);
    }

    return () => cancelAnimationFrame(frame);
  }, [text]);

  // The first word shows as soon as it is in, not a frame after the loader
  // has gone.
  return text.slice(0, Math.max(shownLength, endOfWord(text, 0)));
};
