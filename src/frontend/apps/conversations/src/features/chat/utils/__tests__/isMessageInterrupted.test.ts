import { UIMessage } from 'ai';

import {
  isMessageInterrupted,
  markLastAnswerInterrupted,
} from '../isMessageInterrupted';

const QUESTION: UIMessage = {
  id: 'u1',
  role: 'user',
  parts: [{ type: 'text', text: 'A question' }],
};
const ANSWER: UIMessage = {
  id: 'a1',
  role: 'assistant',
  parts: [],
  metadata: { co2: 1 },
};

describe('markLastAnswerInterrupted', () => {
  it('flags the answer being written, keeping its metadata', () => {
    const [question, answer] = markLastAnswerInterrupted([QUESTION, ANSWER]);

    expect(question).toBe(QUESTION);
    expect(isMessageInterrupted(answer)).toBe(true);
    expect(answer.metadata).toEqual({ co2: 1, interrupted: true });
  });

  it('leaves a question with no answer yet alone', () => {
    const messages = [ANSWER, QUESTION];

    expect(markLastAnswerInterrupted(messages)).toBe(messages);
  });
});
