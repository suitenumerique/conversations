/* eslint-disable testing-library/no-unnecessary-act, @typescript-eslint/require-await, testing-library/no-node-access */
import { ReadableStream } from 'node:stream/web';
import { TextDecoder, TextEncoder } from 'node:util';
import { deserialize, serialize } from 'node:v8';

import { CunninghamProvider } from '@gouvfr-lasuite/ui-components';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Suspense } from 'react';
import type { ReactNode } from 'react';
import {
  MemoryRouter,
  Route,
  Routes,
  useLocation,
  useNavigate,
  useNavigationType,
  useParams,
} from 'react-router';
import type { Mock } from 'vitest';

import { APIError, fetchAPI } from '@/api';
import { ToastProvider } from '@/components/ToastProvider';
import { getConversation } from '@/features/chat/api/useConversation';
import { useChatPreferencesStore } from '@/features/chat/stores/useChatPreferencesStore';
import { usePendingChatStore } from '@/features/chat/stores/usePendingChatStore';

import { Chat, REMOTE_STREAM_POLL_MS } from '../Chat';

// jsdom implements no scrolling; the component scrolls to the latest message.
Element.prototype.scrollTo = () => {};

// jsdom ships none of the globals the SDK uses to read a streamed response.
Object.assign(globalThis, {
  ReadableStream,
  TextDecoder,
  TextEncoder,
  structuredClone: <T,>(value: T): T => deserialize(serialize(value)) as T,
});

vi.mock('@/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api')>()),
  fetchAPI: vi.fn(),
}));

vi.mock('@/features/chat/api/useConversation', () => ({
  getConversation: vi.fn(),
  KEY_CONVERSATION: 'conversation',
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

// The markdown stack is ESM-only and irrelevant here: the assertions are about
// which messages are on screen, not how their text is rendered.
vi.mock('react-markdown', () => ({
  default: ({ children }: { children: string }) => <div>{children}</div>,
}));
vi.mock('@shikijs/rehype/core', () => ({ default: () => {} }));
vi.mock('../../utils/shiki', () => ({
  getHighlighter: () => Promise.resolve({}),
}));
vi.mock('rehype-katex', () => ({ default: () => {} }));
vi.mock('remark-gfm', () => ({ default: () => {} }));
vi.mock('remark-math', () => ({ default: () => {} }));

vi.mock('@/core', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/core')>()),
  useConfig: () => ({ data: {} }),
  useFeatureEnabled: (key: string) => key === 'web-search',
}));
vi.mock('@/core/config', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/core/config')>()),
  useConfig: () => ({ data: {} }),
}));
vi.mock('@/features/chat/api/useAssistantHealth', () => ({
  useAssistantHealth: () => ({ data: undefined }),
}));
const llmConfiguration = vi.hoisted(() => ({
  data: { models: [] as object[] },
}));
vi.mock('@/features/chat/api/useLLMConfiguration', () => ({
  useLLMConfiguration: () => llmConfiguration,
}));
const createChatConversationMock = vi.hoisted(() => vi.fn());
vi.mock('@/features/chat/api/useCreateConversation', () => ({
  useCreateChatConversation: () => ({ mutate: createChatConversationMock }),
}));
const projectAttachments = vi.hoisted(() => ({
  data: undefined as { id: string; index_state: string }[] | undefined,
}));
vi.mock('@/features/attachments/api/useProjectAttachments', () => ({
  useProjectAttachments: () => projectAttachments,
}));
vi.mock('@/features/attachments/api/useReindexProjectAttachment', () => ({
  useReindexProjectAttachment: () => ({ mutate: vi.fn(), isPending: false }),
}));
const uploadFileMock = vi.hoisted(() => vi.fn());
vi.mock('@/features/attachments/hooks/useUploadFile', () => ({
  useUploadFile: () => ({
    uploadFile: uploadFileMock,
    isErrorAttachment: false,
    errorAttachment: undefined,
  }),
}));
vi.mock('@/features/sources-panel', () => ({
  useSourcePanelAnchor: () => null,
  SourcePanel: () => null,
}));

const ANSWER_STREAM = [
  'data: {"type":"start"}\n\n',
  'data: {"type":"text-start","id":"t1"}\n\n',
  'data: {"type":"text-delta","id":"t1","delta":"An answer."}\n\n',
  'data: {"type":"text-end","id":"t1"}\n\n',
  'data: {"type":"finish"}\n\n',
  'data: [DONE]\n\n',
].join('');

// Mirrors the wire shape emitted by `_report_forced_connector` in
// `pydantic_ai.py`: a `chat_notice`-kind `connector_unavailable` data part,
// kebab-cased to `data-connector-unavailable` on the wire, ahead of the
// answer text.
const CONNECTOR_UNAVAILABLE_STREAM = [
  'data: {"type":"start"}\n\n',
  'data: {"type":"data-connector-unavailable","data":{"type":"connector_unavailable","kind":"chat_notice","connector_id":"datagouv"},"transient":true}\n\n',
  'data: {"type":"text-start","id":"t1"}\n\n',
  'data: {"type":"text-delta","id":"t1","delta":"An answer without DataGouv."}\n\n',
  'data: {"type":"text-end","id":"t1"}\n\n',
  'data: {"type":"finish"}\n\n',
  'data: [DONE]\n\n',
].join('');

const streamOf = (payload: string) =>
  new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(payload));
      controller.close();
    },
  });

const HISTORY = [
  {
    id: 'server-u1',
    role: 'user' as const,
    parts: [{ type: 'text' as const, text: 'An older question' }],
  },
  {
    id: 'server-a1',
    role: 'assistant' as const,
    parts: [{ type: 'text' as const, text: 'An older answer' }],
  },
];

const withProviders = (children: ReactNode, initialEntries?: string[]) => (
  <MemoryRouter initialEntries={initialEntries}>
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <CunninghamProvider>
        <ToastProvider>
          <Suspense fallback={null}>{children}</Suspense>
        </ToastProvider>
      </CunninghamProvider>
    </QueryClientProvider>
  </MemoryRouter>
);

const chatTree = (conversationId: string | undefined) =>
  withProviders(<Chat initialConversationId={conversationId} />);

const renderChat = (conversationId: string | undefined = 'conv-1') =>
  render(chatTree(conversationId));

const chatPostCount = (mock: Mock) =>
  mock.mock.calls.filter((call) => String(call[0]).includes('/conversation/'))
    .length;

const messageTexts = () =>
  [...document.querySelectorAll('[data-message-id]')].map((el) =>
    el.textContent?.replace(/\s+/g, ' ').trim(),
  );

const ask = async (text: string) => {
  const box = screen.getByRole('textbox');
  await userEvent.type(box, text);
  await userEvent.keyboard('{Enter}');
};

const fetchAPIMock = vi.mocked(fetchAPI) as unknown as Mock;
const getConversationMock = vi.mocked(getConversation) as unknown as Mock;

// Answers the chat-cooldown query with no cooldown, and every other call with
// what `respond` returns.
const mockFetchAPI = (respond: (url: string, init?: RequestInit) => unknown) =>
  fetchAPIMock.mockImplementation((url: string, init?: RequestInit) =>
    Promise.resolve(
      url.startsWith('chat-cooldown')
        ? { ok: true, json: () => Promise.resolve({ cooldown_seconds: 0 }) }
        : respond(url, init),
    ),
  );

const TOO_LARGE = {
  ok: false,
  status: 413,
  text: () => Promise.resolve('<html>413</html>'),
};

const TOO_LONG_NOTICE =
  'Your message is too long to be sent. Please shorten it.';

const HISTORY_TEXTS = [
  'You said: An older question',
  'Assistant IA replied: An older answer',
];

const renderHistory = async () => {
  getConversationMock.mockResolvedValue({ messages: HISTORY });
  renderChat();
  await waitFor(() => expect(messageTexts()).toEqual(HISTORY_TEXTS));
};

// Sends `text` into a 413 and waits for the user to be told.
const askTooLarge = async (text: string) => {
  mockFetchAPI(() => TOO_LARGE);
  await act(async () => {
    await ask(text);
  });
  await screen.findByText(TOO_LONG_NOTICE);
};

// What jsdom lacks to attach a file in the composer.
const stubFileAPIs = () => {
  // jsdom has no DataTransfer, which the composer builds its FileList with.
  vi.stubGlobal(
    'DataTransfer',
    class {
      private list: File[] = [];
      items = { add: (file: File) => this.list.push(file) };
      get files() {
        return this.list;
      }
    },
  );
  // Nor object URLs, which the attachment preview asks for.
  const createObjectURL = vi
    .spyOn(URL, 'createObjectURL')
    .mockReturnValue('blob:notes');
  const revokeObjectURL = vi
    .spyOn(URL, 'revokeObjectURL')
    .mockImplementation(() => {});
  onTestFinished(() => {
    vi.unstubAllGlobals();
    createObjectURL.mockRestore();
    revokeObjectURL.mockRestore();
  });
};

describe('a turn that runs without us', () => {
  const QUESTION = {
    id: 'server-u1',
    role: 'user' as const,
    parts: [{ type: 'text' as const, text: 'A question' }],
  };
  const CHECKPOINT = {
    id: 'server-a1',
    role: 'assistant' as const,
    parts: [{ type: 'text' as const, text: 'Half an' }],
    metadata: { interrupted: true },
  };
  const FINAL_ANSWER = {
    id: 'server-a1',
    role: 'assistant' as const,
    parts: [{ type: 'text' as const, text: 'Half an answer, then the rest.' }],
  };

  beforeEach(() => {
    vi.clearAllMocks();
    usePendingChatStore.setState({ input: '', files: null });
    mockFetchAPI(() => ({ ok: true, body: streamOf(ANSWER_STREAM) }));
  });

  it('waits on a checkpoint the backend still reports as streaming', async () => {
    getConversationMock.mockResolvedValue({
      messages: [QUESTION, CHECKPOINT],
      is_streaming: true,
    });

    renderChat();

    expect(await screen.findByText('Thinking...')).toBeInTheDocument();
    // The same checkpoint would otherwise be called interrupted: it is only
    // the final word once the turn behind it is over.
    expect(screen.queryByTestId('interrupted-answer')).not.toBeInTheDocument();
  });

  it('shows the finished answer once the turn ends', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      getConversationMock
        .mockResolvedValueOnce({
          messages: [QUESTION, CHECKPOINT],
          is_streaming: true,
        })
        .mockResolvedValue({
          messages: [QUESTION, FINAL_ANSWER],
          is_streaming: false,
        });

      renderChat();

      expect(await screen.findByText('Thinking...')).toBeInTheDocument();

      await vi.advanceTimersByTimeAsync(REMOTE_STREAM_POLL_MS);

      await waitFor(() =>
        expect(screen.queryByText('Thinking...')).not.toBeInTheDocument(),
      );
      // The rest of the answer is revealed like a streamed one.
      await waitFor(() =>
        expect(messageTexts()).toEqual([
          'You said: A question',
          'Assistant IA replied: Half an answer, then the rest.',
        ]),
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it('offers to stop a turn running without us, not to send into it', async () => {
    getConversationMock.mockResolvedValue({
      messages: [QUESTION, CHECKPOINT],
      is_streaming: true,
    });

    renderChat();

    // Stop works on a turn this client is not streaming: it asks the backend
    // to stop, so showing it is not an empty promise.
    expect(await screen.findByLabelText('Stop')).toBeInTheDocument();
    expect(screen.queryByLabelText('Send')).not.toBeInTheDocument();
  });

  it('calls a checkpoint interrupted once nothing is streaming', async () => {
    getConversationMock.mockResolvedValue({
      messages: [QUESTION, CHECKPOINT],
      is_streaming: false,
    });

    renderChat();

    expect(await screen.findByTestId('interrupted-answer')).toBeInTheDocument();
    expect(screen.queryByText('Thinking...')).not.toBeInTheDocument();
  });
});

describe('stopping a turn', () => {
  // A turn that has started its answer but written nothing yet, until stopped.
  const startedStream = (signal?: AbortSignal | null) =>
    new ReadableStream({
      start(controller) {
        controller.enqueue(
          new TextEncoder().encode(
            'data: {"type":"start","messageId":"server-a2"}\n\n',
          ),
        );
        signal?.addEventListener('abort', () =>
          controller.error(new DOMException('Aborted', 'AbortError')),
        );
      },
    });

  beforeEach(() => {
    vi.clearAllMocks();
    usePendingChatStore.setState({ input: '', files: null });
    mockFetchAPI((_url, init) => ({
      ok: true,
      body: startedStream(init?.signal),
    }));
  });

  it('says the answer was interrupted when stopped before its first word', async () => {
    await renderHistory();

    await act(async () => {
      await ask('A question');
    });
    await act(async () => {
      await userEvent.click(await screen.findByLabelText('Stop'));
    });

    const answer = await screen.findByTestId('server-a2');
    expect(
      await within(answer).findByTestId('interrupted-answer'),
    ).toBeInTheDocument();
    expect(within(answer).queryByLabelText('Copy')).not.toBeInTheDocument();
  });
});

describe('Chat message ownership', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePendingChatStore.setState({ input: '', files: null });
    mockFetchAPI(() => ({ ok: true, body: streamOf(ANSWER_STREAM) }));
  });

  it('keeps the question on screen when a stale snapshot resolves mid-turn', async () => {
    // The real new-conversation handoff: the component auto-submits the carried
    // message, clears the pending input, and that re-runs the effect below.
    // Its snapshot was taken before the message was stored, and applying it
    // used to wipe the question until the next reload.
    usePendingChatStore.setState({ input: 'Carried question' });
    getConversationMock.mockResolvedValue({ messages: [] });

    renderChat();

    await waitFor(() => expect(getConversationMock).toHaveBeenCalled());
    await waitFor(() =>
      expect(messageTexts()).toEqual([
        'You said: Carried question',
        'Assistant IA replied: An answer.',
      ]),
    );
  });

  it('keeps the question on screen when the history request fails', async () => {
    // Same rule as a resolved snapshot: a failed refetch must not clear a
    // conversation the client has already sent into.
    usePendingChatStore.setState({ input: 'Carried question' });
    getConversationMock.mockRejectedValue(new Error('boom'));

    renderChat();

    await waitFor(() => expect(getConversationMock).toHaveBeenCalled());
    await waitFor(() =>
      expect(messageTexts()).toEqual([
        'You said: Carried question',
        'Assistant IA replied: An answer.',
      ]),
    );
  });

  it('sends once when submitted twice before the history resolves', async () => {
    // Submission waits for the in-flight history fetch, and until a send
    // actually starts the status stays `ready`, so the composer still accepts
    // Enter. Both submissions would otherwise resume on the same input.
    let resolveFetch: (value: { messages: [] }) => void = () => {};
    getConversationMock.mockReturnValue(
      new Promise((resolve) => {
        resolveFetch = resolve;
      }),
    );

    renderChat();

    const box = screen.getByRole('textbox');
    await userEvent.type(box, 'Double send');
    await userEvent.keyboard('{Enter}');
    await userEvent.keyboard('{Enter}');

    await act(async () => {
      resolveFetch({ messages: [] });
    });

    await waitFor(() =>
      expect(messageTexts()).toEqual([
        'You said: Double send',
        'Assistant IA replied: An answer.',
      ]),
    );
    expect(chatPostCount(fetchAPIMock)).toBe(1);
  });

  it('replaces only the failed turn when retrying', async () => {
    // Retry used to remove the last assistant message, which is the previous
    // successful answer whenever the attempt failed before producing one, and
    // it left the question on screen twice.
    await renderHistory();

    mockFetchAPI(() => ({ ok: false, status: 500 }));

    await act(async () => {
      await ask('Second question');
    });

    const retry = await screen.findByRole('button', { name: 'Retry' });

    mockFetchAPI(() => ({ ok: true, body: streamOf(ANSWER_STREAM) }));

    await act(async () => {
      await userEvent.click(retry);
    });

    await waitFor(() =>
      expect(messageTexts()).toEqual([
        ...HISTORY_TEXTS,
        'You said: Second question',
        'Assistant IA replied: An answer.',
      ]),
    );
  });

  it('gives a message too large to send back to the input', async () => {
    // Sending cleared the input; the user is asked to shorten the message, so
    // it has to be there to shorten. The sent bubble stays: removing it right
    // after it was added flashed it and scrolled the view back.
    await renderHistory();

    await askTooLarge('A very long question');

    expect(screen.getByRole('textbox')).toHaveValue('A very long question');
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled();
    expect(messageTexts()).toEqual([
      ...HISTORY_TEXTS,
      'You said: A very long question',
    ]);
    expect(
      screen.queryByRole('button', { name: 'Retry' }),
    ).not.toBeInTheDocument();
  });

  it('does not send a message refused as too large again', async () => {
    // Every request carries the whole list: left in it, the refused message
    // got the next one refused too, however short.
    await renderHistory();

    await askTooLarge('A very long question');

    const sentBodies: string[] = [];
    mockFetchAPI((_url, init) => {
      sentBodies.push(init?.body as string);
      return { ok: true, body: streamOf(ANSWER_STREAM) };
    });

    const box = screen.getByRole('textbox');
    await userEvent.clear(box);
    await userEvent.type(box, 'hello');
    await userEvent.keyboard('{Enter}');

    await waitFor(() =>
      expect(messageTexts()).toEqual([
        ...HISTORY_TEXTS,
        'You said: hello',
        'Assistant IA replied: An answer.',
      ]),
    );
    expect(sentBodies).toHaveLength(1);
    expect(sentBodies[0]).not.toContain('A very long question');
  });

  it('keeps the files of a message refused as too large', async () => {
    // The files are cleared shortly after a send; a refusal arriving first
    // gives them back, and that clearing used to take them away again.
    stubFileAPIs();
    await renderHistory();

    await userEvent.upload(
      screen.getByTestId('chat-file-input'),
      new File(['some notes'], 'notes.txt', { type: 'text/plain' }),
    );
    await screen.findByText('notes.txt');

    await askTooLarge('A very long question');

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 200));
    });
    const composer = screen.getByRole('textbox').closest('form')!;
    expect(within(composer).getByText('notes.txt')).toBeInTheDocument();
  });

  it('keeps a refusal in one conversation out of the next', async () => {
    // The chat component is reused across conversations: a refusal left
    // pending in the first one used to drop the second one's question.
    getConversationMock.mockResolvedValue({ messages: HISTORY });

    const { rerender } = render(chatTree('conv-1'));
    await waitFor(() => expect(messageTexts()).toHaveLength(2));
    await askTooLarge('A very long question');

    const sentBodies: string[] = [];
    mockFetchAPI((url, init) => {
      if (url.includes('/conversation/')) {
        sentBodies.push(init?.body as string);
      }
      return { ok: true, body: streamOf(ANSWER_STREAM) };
    });

    rerender(chatTree('conv-2'));
    await waitFor(() => expect(messageTexts()).toEqual(HISTORY_TEXTS));

    const box = screen.getByRole('textbox');
    await userEvent.clear(box);
    await act(async () => {
      await ask('hello');
    });

    // Only the new message is sent: the question goes to the second
    // conversation, and the refused one stays out of it.
    await waitFor(() => expect(sentBodies).toHaveLength(1));
    expect(JSON.parse(sentBodies[0])).toMatchObject({ id: 'conv-2' });
    expect(sentBodies[0]).toContain('hello');
    expect(sentBodies[0]).not.toContain('A very long question');
  });

  it('applies the fetched history even when a message is sent while it loads', async () => {
    // Switching conversations clears the messages and fetches the new history.
    // Sending inside that window used to leave the history unapplied, so the
    // conversation looked empty apart from the new exchange until a reload.
    let resolveFetch: (value: { messages: typeof HISTORY }) => void = () => {};
    getConversationMock.mockReturnValue(
      new Promise((resolve) => {
        resolveFetch = resolve;
      }),
    );

    renderChat();

    // The submission is fully initiated while the fetch is still in flight.
    await act(async () => {
      await ask('Sent while loading');
    });

    await act(async () => {
      resolveFetch({ messages: HISTORY });
    });

    await waitFor(() =>
      expect(messageTexts()).toEqual([
        ...HISTORY_TEXTS,
        'You said: Sent while loading',
        'Assistant IA replied: An answer.',
      ]),
    );
  });
});

describe('sending a message with files', () => {
  // An upload the test drives: how far it is, then how it ends.
  let progress: (percent: number) => void;
  let finishUpload: (url: string) => void;
  let failUpload: (error: Error) => void;

  const composer = () => screen.getByRole('textbox').closest('form')!;

  const askWithFile = async () => {
    await userEvent.upload(
      screen.getByTestId('chat-file-input'),
      new File(['some notes'], 'notes.txt', { type: 'text/plain' }),
    );
    await within(composer()).findByText('notes.txt');
    await ask('Sum this up');
    await waitFor(() => expect(uploadFileMock).toHaveBeenCalledTimes(1));
  };

  beforeEach(() => {
    vi.clearAllMocks();
    usePendingChatStore.setState({ input: '', files: null });
    mockFetchAPI(() => ({ ok: true, body: streamOf(ANSWER_STREAM) }));
    stubFileAPIs();
    uploadFileMock.mockImplementation(
      (_file: File, onProgress?: (percent: number) => void) => {
        progress = (percent) => onProgress?.(percent);
        return new Promise<string>((resolve, reject) => {
          finishUpload = resolve;
          failUpload = reject;
        });
      },
    );
  });

  afterEach(() => {
    uploadFileMock.mockReset();
  });

  it('shows the message and how far the upload is before it is sent', async () => {
    await renderHistory();
    const scrollTo = vi.spyOn(Element.prototype, 'scrollTo');
    onTestFinished(() => scrollTo.mockRestore());

    await askWithFile();

    expect(messageTexts()).toHaveLength(3);
    expect(messageTexts()[2]).toContain('notes.txt');
    expect(messageTexts()[2]).toContain('Sum this up');
    expect(screen.getByRole('textbox')).toHaveValue('');
    expect(within(composer()).queryByText('notes.txt')).toBeNull();
    // Brought into view now, not once the upload is over.
    await waitFor(() =>
      expect(scrollTo).toHaveBeenCalledWith(
        expect.objectContaining({ behavior: 'smooth' }),
      ),
    );
    expect(chatPostCount(fetchAPIMock)).toBe(0);

    act(() => progress(45));
    expect(screen.getByText('Uploading files... 45%')).toBeInTheDocument();
    act(() => progress(100));
    expect(screen.getByText('Checking files...')).toBeInTheDocument();
  });

  it('sends the message once uploaded, without showing it twice', async () => {
    await renderHistory();
    await askWithFile();
    const bubble = [...document.querySelectorAll('[data-message-id]')].at(-1);

    await act(async () => finishUpload('/media-key/notes.txt'));

    await waitFor(() => expect(messageTexts()).toHaveLength(4));
    await waitFor(() =>
      expect(messageTexts()[3]).toBe('Assistant IA replied: An answer.'),
    );
    // The same element all along: a remount would make it flash.
    expect(document.querySelectorAll('[data-message-id]')[2]).toBe(bubble);
    expect(chatPostCount(fetchAPIMock)).toBe(1);
    const post = fetchAPIMock.mock.calls.find((call) =>
      String(call[0]).includes('/conversation/'),
    )!;
    expect(
      (
        JSON.parse((post[1] as RequestInit).body as string) as {
          message: unknown;
        }
      ).message,
    ).toMatchObject({
      role: 'user',
      parts: [
        { type: 'file', url: '/media-key/notes.txt', filename: 'notes.txt' },
        { type: 'text', text: 'Sum this up' },
      ],
    });
  });

  it('gives the message and its files back when the upload fails', async () => {
    const consoleError = vi
      .spyOn(console, 'error')
      .mockImplementation(() => {});
    onTestFinished(() => consoleError.mockRestore());
    await renderHistory();
    await askWithFile();

    await act(async () => failUpload(new Error('boom')));

    await screen.findByText('Failed to upload files. Please try again.');
    expect(messageTexts()).toEqual(HISTORY_TEXTS);
    // Not by role: the error modal hides the page from the accessibility tree.
    const textarea = document.querySelector('textarea')!;
    expect(textarea).toHaveValue('Sum this up');
    expect(
      within(textarea.closest('form')!).getByText('notes.txt'),
    ).toBeInTheDocument();
    expect(chatPostCount(fetchAPIMock)).toBe(0);
  });

  it('ignores the progress of an upload left over from a failed send', async () => {
    const consoleError = vi
      .spyOn(console, 'error')
      .mockImplementation(() => {});
    onTestFinished(() => consoleError.mockRestore());
    await renderHistory();
    await askWithFile();
    // One file failing does not stop the others: they keep reporting.
    const leftoverProgress = progress;
    await act(async () => failUpload(new Error('boom')));
    await screen.findByText('Failed to upload files. Please try again.');

    await act(async () => {
      fireEvent.submit(document.querySelector('textarea')!.closest('form')!);
    });
    await waitFor(() => expect(uploadFileMock).toHaveBeenCalledTimes(2));
    act(() => progress(9));
    act(() => leftoverProgress(100));

    expect(screen.getByText('Uploading files... 9%')).toBeInTheDocument();
  });

  it('leaves the conversation opened during the upload alone', async () => {
    getConversationMock.mockResolvedValue({ messages: HISTORY });
    const { rerender } = render(chatTree('conv-1'));
    await waitFor(() => expect(messageTexts()).toEqual(HISTORY_TEXTS));
    await askWithFile();

    let resolveHistory: (value: { messages: typeof HISTORY }) => void;
    getConversationMock.mockReturnValue(
      new Promise((resolve) => {
        resolveHistory = resolve;
      }),
    );
    rerender(chatTree('conv-2'));
    await waitFor(() => expect(messageTexts()).toEqual([]));
    await userEvent.upload(
      screen.getByTestId('chat-file-input'),
      new File(['a draft'], 'draft.txt', { type: 'text/plain' }),
    );
    fireEvent.change(screen.getByRole('textbox'), {
      target: { value: 'A draft' },
    });

    await act(async () => finishUpload('/media-key/notes.txt'));
    // Long enough for anything the send would still clear afterwards.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 200));
    });

    const posts = fetchAPIMock.mock.calls
      .map((call) => String(call[0]))
      .filter((url) => url.includes('/conversation/'));
    expect(posts).toHaveLength(1);
    expect(posts[0]).toContain('chats/conv-1/');
    expect(screen.getByRole('textbox')).toHaveValue('A draft');
    expect(within(composer()).getByText('draft.txt')).toBeInTheDocument();

    await act(async () => resolveHistory({ messages: HISTORY }));
    await waitFor(() => expect(messageTexts()).toEqual(HISTORY_TEXTS));
  });
});

describe('Chat connector notices', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePendingChatStore.setState({ input: '', files: null });
    getConversationMock.mockResolvedValue({ messages: [] });
  });

  it('raises a toast, findable by its accessible name, when a forced connector was unreachable', async () => {
    // Drives the real stream-parsing path (DefaultChatTransport -> useChat's
    // onData -> Chat's onConnectorUnavailable -> showToast), the same one the
    // app uses, rather than calling the handler directly.
    mockFetchAPI(() => ({
      ok: true,
      body: streamOf(CONNECTOR_UNAVAILABLE_STREAM),
    }));

    renderChat();

    await act(async () => {
      await ask('Force datagouv');
    });

    // `react-i18next` is mocked to `t: (key) => key`, so the translation key
    // is exactly the rendered, screen-reader-announced text: the toast lives
    // in a `aria-live="polite"` region, and this asserts on what a user (or
    // assistive tech) actually perceives, not on an internal `showToast` call.
    expect(
      await screen.findByText('DataGouv could not be reached'),
    ).toBeInTheDocument();
  });

  it('raises no toast when the connector was reachable', async () => {
    mockFetchAPI(() => ({ ok: true, body: streamOf(ANSWER_STREAM) }));

    renderChat();

    await act(async () => {
      await ask('An ordinary question');
    });

    await waitFor(() =>
      expect(messageTexts()).toEqual([
        'You said: An ordinary question',
        'Assistant IA replied: An answer.',
      ]),
    );
    expect(
      screen.queryByText('DataGouv could not be reached'),
    ).not.toBeInTheDocument();
  });
});

describe('opening a conversation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePendingChatStore.setState({ input: '', files: null });
  });

  it('does not show the welcome screen while its messages load', async () => {
    getConversationMock.mockReturnValue(new Promise(() => {}));
    renderChat('conv-1');

    await screen.findByRole('textbox');
    expect(screen.queryByText('What is on your mind?')).not.toBeInTheDocument();
  });

  it('shows the welcome screen in a new chat', async () => {
    render(chatTree(undefined));

    expect(
      await screen.findByText('What is on your mind?'),
    ).toBeInTheDocument();
  });
});

describe('a conversation that no longer exists', () => {
  const getConversationMock = vi.mocked(getConversation) as unknown as Mock;

  const LocationProbe = () => {
    const location = useLocation();
    const navigationType = useNavigationType();
    return (
      <>
        <div data-testid="location">{location.pathname}</div>
        <div data-testid="navigation-type">{navigationType}</div>
      </>
    );
  };

  // Moves the page elsewhere, as a click in the left panel would.
  let goTo: (path: string) => void = () => {};
  const NavigateProbe = () => {
    const navigate = useNavigate();
    goTo = (path) => void navigate(path);
    return null;
  };

  // Like the conversation page: one Chat, fed the id from the URL.
  const ChatAtUrl = () => {
    const { id } = useParams();
    return <Chat initialConversationId={id} />;
  };

  const expectReplacedBy = async (pathname: RegExp | string) => {
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent(pathname),
    );
    // No history entry back to the conversation that is gone.
    expect(screen.getByTestId('navigation-type')).toHaveTextContent('REPLACE');
  };

  beforeEach(() => {
    vi.clearAllMocks();
    usePendingChatStore.setState({ input: '', files: null, autoSubmit: true });
  });

  const renderAtDeletedConversation = () =>
    render(
      withProviders(
        <>
          <Routes>
            <Route path="/chat/:id" element={<ChatAtUrl />} />
            {/* Keyed apart: the app renders the two routes through different
                pages, so moving between them remounts Chat. */}
            <Route
              path="/"
              element={<Chat key="new" initialConversationId={undefined} />}
            />
          </Routes>
          <LocationProbe />
          <NavigateProbe />
        </>,
        ['/chat/deleted-conv'],
      ),
    );

  it('drops the id from the URL to start a new conversation', async () => {
    getConversationMock.mockRejectedValue(
      new APIError('Failed to get the conversation', { status: 404 }),
    );

    renderAtDeletedConversation();

    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent(/^\/$/),
    );
    expect(screen.getByTestId('navigation-type')).toHaveTextContent('REPLACE');
  });

  it('hands what was typed meanwhile to the new conversation', async () => {
    let failLoading: () => void = () => {};
    getConversationMock.mockReturnValue(
      new Promise((_resolve, reject) => {
        failLoading = () =>
          reject(
            new APIError('Failed to get the conversation', { status: 404 }),
          );
      }),
    );

    renderAtDeletedConversation();
    await userEvent.type(screen.getByRole('textbox'), 'A draft');
    await act(async () => {
      failLoading();
    });

    await expectReplacedBy(/^\/$/);
    await waitFor(() =>
      expect(screen.getByRole('textbox')).toHaveValue('A draft'),
    );
    expect(createChatConversationMock).not.toHaveBeenCalled();
  });

  it('keeps the URL when loading fails for another reason', async () => {
    getConversationMock.mockRejectedValue(
      new APIError('Failed to get the conversation', { status: 500 }),
    );

    renderAtDeletedConversation();

    await waitFor(() => expect(getConversationMock).toHaveBeenCalled());
    // Let the rejected fetch settle before checking nothing navigated.
    await act(async () => {});
    expect(screen.getByTestId('location')).toHaveTextContent(
      '/chat/deleted-conv',
    );
  });

  const NOT_FOUND = {
    ok: false,
    status: 404,
    text: () => Promise.resolve('{"detail":"Not found."}'),
  };

  // Sends to the deleted conversation get their 404 only once the returned
  // function is called; sends elsewhere are answered.
  const holdNotFound = () => {
    let fail: () => void = () => {};
    const notFound = new Promise((resolve) => {
      fail = () => resolve(NOT_FOUND);
    });
    mockFetchAPI((url) =>
      url.startsWith('chats/deleted-conv/')
        ? notFound
        : { ok: true, body: streamOf(ANSWER_STREAM) },
    );
    return () => act(async () => fail());
  };

  // Deleted from another tab while this one stayed open: the history loads
  // fine, and only the send finds out.
  const openAndAsk = async (text: string) => {
    getConversationMock.mockResolvedValue({ messages: HISTORY });
    renderAtDeletedConversation();
    await waitFor(() => expect(messageTexts()).toEqual(HISTORY_TEXTS));
    await act(async () => {
      await ask(text);
    });
  };

  // What the new conversation's composer was handed.
  const handedBack = async () => {
    await expectReplacedBy(/^\/$/);
    const composer = screen.getByRole<HTMLTextAreaElement>('textbox');
    await waitFor(() => expect(composer).not.toHaveValue(''));
    // Handed back, not sent again: sending from the new page would start by
    // creating its conversation.
    expect(createChatConversationMock).not.toHaveBeenCalled();
    return composer.value;
  };

  it('moves an open page to a new conversation, message back in the composer', async () => {
    mockFetchAPI(() => NOT_FOUND);

    await openAndAsk('Hello');

    expect(
      await screen.findByText('This conversation no longer exists.'),
    ).toBeInTheDocument();
    expect(await handedBack()).toBe('Hello');
  });

  // The send fails late: the user has started a new message meanwhile.
  it('keeps both the rejected message and what was typed since', async () => {
    const failSend = holdNotFound();

    await openAndAsk('Hello');
    await userEvent.type(screen.getByRole('textbox'), 'A second thought');
    await failSend();

    expect(await handedBack()).toBe('Hello\n\nA second thought');
  });

  // The user went elsewhere, sent a message there, and came back before the
  // first send failed.
  it('hands back the message sent in this conversation, not a later one', async () => {
    const failSend = holdNotFound();

    await openAndAsk('Hello');
    act(() => goTo('/chat/other-conv'));
    await waitFor(() => expect(messageTexts()).toEqual(HISTORY_TEXTS));
    await act(async () => {
      await ask('Something else');
    });
    await waitFor(() =>
      expect(messageTexts()).toEqual([
        ...HISTORY_TEXTS,
        'You said: Something else',
        'Assistant IA replied: An answer.',
      ]),
    );
    act(() => goTo('/chat/deleted-conv'));
    await waitFor(() => expect(messageTexts()).toEqual(HISTORY_TEXTS));
    await failSend();

    expect(await handedBack()).toBe('Hello');
  });

  // A chat keeps the error handler it was created with: the failure of a send
  // made before switching conversations still reaches it.
  it('ignores a late failure from a conversation the user has left', async () => {
    const failSend = holdNotFound();

    await openAndAsk('Hello');
    act(() => goTo('/chat/other-conv'));
    await waitFor(() =>
      expect(getConversationMock).toHaveBeenCalledWith({ id: 'other-conv' }),
    );
    await failSend();

    // Give a wrong redirect the time to happen before checking it did not.
    await act(async () => {});
    expect(screen.getByTestId('location')).toHaveTextContent(
      '/chat/other-conv',
    );
    expect(
      screen.queryByText('This conversation no longer exists.'),
    ).not.toBeInTheDocument();
  });
});

describe('project files that failed to be indexed', () => {
  const NOTICE =
    '{{number}} project file(s) failed to index and are not searchable.';

  beforeEach(() => {
    vi.clearAllMocks();
    getConversationMock.mockResolvedValue({ messages: [] });
    projectAttachments.data = [{ id: 'att-1', index_state: 'failed' }];
    // A project beyond the first page of the list
    usePendingChatStore.setState({
      input: '',
      files: null,
      projectId: 'p-101',
    });
  });

  afterEach(() => {
    projectAttachments.data = undefined;
    usePendingChatStore.setState({ projectId: null });
  });

  it.each([
    ['an admin', true],
    ['a member', false],
  ])('can be retried by %s: %s', async (_, canManage) => {
    mockFetchAPI((url) => ({
      ok: true,
      json: () =>
        Promise.resolve(
          url === 'projects/p-101/'
            ? { id: 'p-101', abilities: { attachments_manage: canManage } }
            : { count: 0, results: [], next: null, previous: null },
        ),
    }));
    render(withProviders(<Chat initialConversationId={undefined} />));

    expect(await screen.findByText(NOTICE)).toBeInTheDocument();
    await waitFor(() =>
      expect(fetchAPIMock).toHaveBeenCalledWith('projects/p-101/'),
    );
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(screen.queryAllByRole('button', { name: 'Retry' })).toHaveLength(
      canManage ? 1 : 0,
    );
  });
});

// A conversation keeps the model it started with: the one selected in the
// composer says nothing about what it can do.
describe('web search in a conversation pinned to a model', () => {
  const webSearchButton = () =>
    screen.findByRole('button', { name: 'Research on the web' });

  beforeEach(() => {
    vi.clearAllMocks();
    usePendingChatStore.setState({ input: '', files: null });
    mockFetchAPI(() => ({ ok: true, body: streamOf(ANSWER_STREAM) }));
    llmConfiguration.data = {
      models: [
        { hrid: 'searching', supports_web_search: true },
        { hrid: 'plain', supports_web_search: false },
      ],
    };
  });

  afterEach(() => {
    llmConfiguration.data = { models: [] };
    useChatPreferencesStore.setState({ selectedModelHrid: null });
  });

  it.each([
    ['plain', true],
    ['searching', false],
  ])(
    'with %s selected, follows the conversation (%s)',
    async (selectedModelHrid, supportsWebSearch) => {
      useChatPreferencesStore.setState({ selectedModelHrid });
      getConversationMock.mockResolvedValue({
        messages: HISTORY,
        supports_web_search: supportsWebSearch,
      });
      renderChat();
      await waitFor(() => expect(messageTexts()).toEqual(HISTORY_TEXTS));

      const button = await webSearchButton();
      expect(button.getAttribute('aria-disabled')).toBe(
        supportsWebSearch ? null : 'true',
      );
    },
  );

  it('learns the model pinned by the first message once its turn is over', async () => {
    useChatPreferencesStore.setState({ selectedModelHrid: 'searching' });
    getConversationMock
      .mockResolvedValueOnce({ messages: [], supports_web_search: null })
      .mockResolvedValue({ messages: HISTORY, supports_web_search: false });
    renderChat();
    expect(await webSearchButton()).not.toHaveAttribute('aria-disabled');

    await act(async () => {
      await ask('A question');
    });

    await waitFor(async () =>
      expect(await webSearchButton()).toHaveAttribute('aria-disabled', 'true'),
    );
    // Only the model is read from that answer, not its messages.
    await waitFor(() =>
      expect(messageTexts()).toEqual([
        'You said: A question',
        'Assistant IA replied: An answer.',
      ]),
    );
  });
});
