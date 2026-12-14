import { UIMessage } from 'ai';

type InterruptedMetadata = { interrupted?: boolean };

/**
 * True when the backend stored this answer as a checkpoint of a turn that never
 * finished (the connection dropped, or the user pressed stop). The text is
 * whatever had been streamed at that point, so it stops mid-thought.
 */
export const isMessageInterrupted = (message: UIMessage): boolean =>
  (message.metadata as InterruptedMetadata | undefined)?.interrupted === true;

/**
 * Flags the answer being written as the backend stores it once the user presses
 * stop, so the conversation says so at once, even before its first word.
 */
export const markLastAnswerInterrupted = (
  messages: UIMessage[],
): UIMessage[] => {
  const last = messages.at(-1);
  if (last?.role !== 'assistant') {
    return messages;
  }
  const metadata = last.metadata as InterruptedMetadata | undefined;
  return [
    ...messages.slice(0, -1),
    { ...last, metadata: { ...metadata, interrupted: true } },
  ];
};
