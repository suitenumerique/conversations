/* eslint-disable testing-library/no-unnecessary-act, @typescript-eslint/require-await */
import { CunninghamProvider } from '@gouvfr-lasuite/ui-components';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ComponentProps, Suspense } from 'react';

import { ToastProvider } from '@/components/ToastProvider';
import { stampImagesSkippedOnLatestUserMessage } from '@/features/chat/api/useChat';

import {
  MessageItem,
  splitIntoBlocks,
  splitStreamingContent,
} from '../MessageItem';

const TEST_CO2_IMPACT_KG = 0.00002191613089507352;

// Mock react-markdown (ESM module)
vi.mock('react-markdown', () => ({
  default: ({ children }: { children: string }) => (
    <div data-testid="markdown-content">{children}</div>
  ),
}));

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

const mockConfig: { DOCS_BASE_URL?: string } = { DOCS_BASE_URL: undefined };
vi.mock('@/core/config', () => ({
  useConfig: () => ({ data: mockConfig }),
}));

vi.mock('../MoreActionsButton', () => ({
  MoreActionsButton: () => <div data-testid="more-actions-button" />,
}));

// Mock child components
vi.mock('../AttachmentList', () => ({
  AttachmentList: ({
    attachments,
  }: {
    attachments: { skipped?: unknown }[];
  }) => (
    <div
      data-testid="attachment-list"
      data-skipped={attachments.filter((one) => one.skipped).length}
    />
  ),
}));

vi.mock('../FeedbackButtons', () => ({
  FeedbackButtons: () => <div data-testid="feedback-buttons" />,
}));

vi.mock('../MessageEnergyIndicator', () => ({
  MessageEnergyIndicator: () => <div data-testid="message-energy-indicator" />,
}));

vi.mock('../SourceItemList', () => ({
  SourceItemList: () => <div data-testid="source-item-list" />,
}));

vi.mock('../ToolInvocationItem', () => ({
  ToolInvocationItem: () => <div data-testid="tool-invocation-item" />,
}));

vi.mock('../TruncatedResponseMessage', () => ({
  TruncatedResponseMessage: () => (
    <div data-testid="truncated-response-message" />
  ),
}));

describe('splitIntoBlocks', () => {
  describe('basic splitting', () => {
    it('returns empty array for empty content', () => {
      expect(splitIntoBlocks('')).toEqual([]);
    });

    it('returns empty array for null/undefined content', () => {
      expect(splitIntoBlocks(null as unknown as string)).toEqual([]);
      expect(splitIntoBlocks(undefined as unknown as string)).toEqual([]);
    });

    it('returns single block for content without double newlines', () => {
      expect(splitIntoBlocks('Hello world')).toEqual(['Hello world']);
    });

    it('splits content by double newlines', () => {
      expect(splitIntoBlocks('Block 1\n\nBlock 2')).toEqual([
        'Block 1',
        'Block 2',
      ]);
    });

    it('splits multiple blocks', () => {
      expect(splitIntoBlocks('Block 1\n\nBlock 2\n\nBlock 3')).toEqual([
        'Block 1',
        'Block 2',
        'Block 3',
      ]);
    });

    it('ignores single newlines', () => {
      expect(splitIntoBlocks('Line 1\nLine 2\n\nBlock 2')).toEqual([
        'Line 1\nLine 2',
        'Block 2',
      ]);
    });

    it('filters out empty blocks', () => {
      expect(splitIntoBlocks('Block 1\n\n\n\nBlock 2')).toEqual([
        'Block 1',
        'Block 2',
      ]);
    });

    it('filters out whitespace-only blocks', () => {
      expect(splitIntoBlocks('Block 1\n\n   \n\nBlock 2')).toEqual([
        'Block 1',
        'Block 2',
      ]);
    });
  });

  describe('code fence handling', () => {
    it('keeps code block with internal double newlines as single block', () => {
      const content = '```python\nline1\n\nline2\n```';
      expect(splitIntoBlocks(content)).toEqual([content]);
    });

    it('keeps code block intact when followed by other content', () => {
      const content = '```python\ncode\n```\n\nText after';
      expect(splitIntoBlocks(content)).toEqual([
        '```python\ncode\n```',
        'Text after',
      ]);
    });

    it('keeps code block intact when preceded by other content', () => {
      const content = 'Text before\n\n```python\ncode\n```';
      expect(splitIntoBlocks(content)).toEqual([
        'Text before',
        '```python\ncode\n```',
      ]);
    });

    it('handles multiple code blocks', () => {
      const content = '```js\ncode1\n```\n\nText\n\n```python\ncode2\n```';
      expect(splitIntoBlocks(content)).toEqual([
        '```js\ncode1\n```',
        'Text',
        '```python\ncode2\n```',
      ]);
    });

    it('handles code block with multiple double newlines inside', () => {
      const content = '```\nline1\n\nline2\n\nline3\n```';
      expect(splitIntoBlocks(content)).toEqual([content]);
    });

    it('handles nested backticks inside code block', () => {
      const content = '```markdown\nSome `inline` code\n\nMore text\n```';
      expect(splitIntoBlocks(content)).toEqual([content]);
    });

    it('handles unclosed code fence', () => {
      const content = 'Text\n\n```python\ncode without closing';
      const result = splitIntoBlocks(content);
      // The unclosed fence should be kept with the text before it
      expect(result).toEqual(['Text', '```python\ncode without closing']);
    });
  });

  describe('edge cases', () => {
    it('handles content ending with double newline', () => {
      expect(splitIntoBlocks('Block 1\n\nBlock 2\n\n')).toEqual([
        'Block 1',
        'Block 2',
      ]);
    });

    it('handles content starting with double newline', () => {
      expect(splitIntoBlocks('\n\nBlock 1\n\nBlock 2')).toEqual([
        'Block 1',
        'Block 2',
      ]);
    });

    it('handles markdown headers', () => {
      expect(splitIntoBlocks('# Header\n\nParagraph')).toEqual([
        '# Header',
        'Paragraph',
      ]);
    });

    it('handles markdown lists', () => {
      const content = '- Item 1\n- Item 2\n\nParagraph';
      expect(splitIntoBlocks(content)).toEqual([
        '- Item 1\n- Item 2',
        'Paragraph',
      ]);
    });
  });
});

describe('splitStreamingContent', () => {
  describe('basic splitting', () => {
    it('returns empty blocks and empty pending for empty content', () => {
      expect(splitStreamingContent('')).toEqual({
        completedBlocks: [],
        pending: '',
      });
    });

    it('returns all content as pending when no double newline', () => {
      expect(splitStreamingContent('Partial content')).toEqual({
        completedBlocks: [],
        pending: 'Partial content',
      });
    });

    it('splits completed and pending content', () => {
      expect(splitStreamingContent('Block 1\n\nPending')).toEqual({
        completedBlocks: ['Block 1'],
        pending: 'Pending',
      });
    });

    it('handles multiple completed blocks with pending', () => {
      expect(splitStreamingContent('Block 1\n\nBlock 2\n\nPending')).toEqual({
        completedBlocks: ['Block 1', 'Block 2'],
        pending: 'Pending',
      });
    });
  });

  describe('content ending with double newline (bug fix)', () => {
    it('keeps blocks when content ends with double newline', () => {
      // This was the bug: content ending with \n\n would return empty blocks
      const result = splitStreamingContent('Block 1\n\nBlock 2\n\n');
      expect(result.completedBlocks).toEqual(['Block 1', 'Block 2']);
      expect(result.pending).toBe('');
    });

    it('keeps single block when content ends with double newline', () => {
      const result = splitStreamingContent('Block 1\n\n');
      expect(result.completedBlocks).toEqual(['Block 1']);
      expect(result.pending).toBe('');
    });

    it('handles multiple trailing double newlines', () => {
      // 'Block 1\n\n\n\n' - lastIndexOf('\n\n') finds the last pair
      // completedContent = 'Block 1\n\n', pending = ''
      const result = splitStreamingContent('Block 1\n\n\n\n');
      expect(result.completedBlocks).toEqual(['Block 1']);
      expect(result.pending).toBe('');
    });
  });

  describe('code fence handling', () => {
    it('treats unclosed code fence as pending', () => {
      const result = splitStreamingContent('Text\n\n```python\ncode');
      expect(result.completedBlocks).toEqual(['Text']);
      expect(result.pending).toBe('\n\n```python\ncode');
    });

    it('handles closed code fence as completed', () => {
      const result = splitStreamingContent('```python\ncode\n```\n\nPending');
      expect(result.completedBlocks).toEqual(['```python\ncode\n```']);
      expect(result.pending).toBe('Pending');
    });

    it('handles unclosed fence with no content before', () => {
      const result = splitStreamingContent('```python\ncode');
      expect(result.completedBlocks).toEqual([]);
      expect(result.pending).toBe('```python\ncode');
    });

    it('handles unclosed fence with double newline inside', () => {
      const result = splitStreamingContent('Text\n\n```python\nline1\n\nline2');
      expect(result.completedBlocks).toEqual(['Text']);
      expect(result.pending).toContain('```python');
    });

    it('handles multiple code blocks', () => {
      const result = splitStreamingContent(
        '```js\ncode1\n```\n\n```python\ncode2\n```\n\nPending',
      );
      expect(result.completedBlocks).toEqual([
        '```js\ncode1\n```',
        '```python\ncode2\n```',
      ]);
      expect(result.pending).toBe('Pending');
    });

    it('keeps a just closed code block with a double newline inside whole', () => {
      const result = splitStreamingContent(
        'Text\n\n```ts\npush() {}\n\npop() {}\n```',
      );
      expect(result.completedBlocks).toEqual(['Text']);
      expect(result.pending).toBe('```ts\npush() {}\n\npop() {}\n```');
    });

    it('keeps a closed code block whole when the next one opens right after', () => {
      const result = splitStreamingContent(
        '```js\ncode1\n\ncode2\n```\n```python\ncode3',
      );
      expect(result.completedBlocks).toEqual([]);
      expect(result.pending).toBe(
        '```js\ncode1\n\ncode2\n```\n```python\ncode3',
      );
    });
  });

  describe('streaming simulation', () => {
    it('maintains block stability as content grows', () => {
      // Simulate streaming: content grows over time
      const stream1 = 'Hello';
      const stream2 = 'Hello world';
      const stream3 = 'Hello world\n\n';
      const stream4 = 'Hello world\n\nSecond';
      const stream5 = 'Hello world\n\nSecond block\n\n';
      const stream6 = 'Hello world\n\nSecond block\n\nThird';

      // Initially all pending
      expect(splitStreamingContent(stream1).completedBlocks).toEqual([]);
      expect(splitStreamingContent(stream2).completedBlocks).toEqual([]);

      // After first \n\n, first block is complete
      const result3 = splitStreamingContent(stream3);
      expect(result3.completedBlocks).toEqual(['Hello world']);
      expect(result3.pending).toBe('');

      // New content arrives
      const result4 = splitStreamingContent(stream4);
      expect(result4.completedBlocks).toEqual(['Hello world']);
      expect(result4.pending).toBe('Second');

      // Second block completes
      const result5 = splitStreamingContent(stream5);
      expect(result5.completedBlocks).toEqual(['Hello world', 'Second block']);
      expect(result5.pending).toBe('');

      // More content
      const result6 = splitStreamingContent(stream6);
      expect(result6.completedBlocks).toEqual(['Hello world', 'Second block']);
      expect(result6.pending).toBe('Third');
    });

    it('block content remains stable during streaming', () => {
      // The key test: first block content should not change as more content arrives
      const stream1 = 'First block\n\nSecond';
      const stream2 = 'First block\n\nSecond block\n\nThird';

      const result1 = splitStreamingContent(stream1);
      const result2 = splitStreamingContent(stream2);

      // First block should be identical
      expect(result1.completedBlocks[0]).toBe(result2.completedBlocks[0]);
      expect(result1.completedBlocks[0]).toBe('First block');
    });
  });

  describe('edge cases', () => {
    it('handles only whitespace', () => {
      expect(splitStreamingContent('   ')).toEqual({
        completedBlocks: [],
        pending: '   ',
      });
    });

    it('handles only newlines', () => {
      expect(splitStreamingContent('\n\n')).toEqual({
        completedBlocks: [],
        pending: '',
      });
    });

    it('handles special characters', () => {
      const result = splitStreamingContent('Special: < > & "\n\nMore');
      expect(result.completedBlocks).toEqual(['Special: < > & "']);
      expect(result.pending).toBe('More');
    });
  });
});

describe('MessageItem', () => {
  const defaultProps = {
    message: {
      id: 'msg-1',
      role: 'assistant' as const,
      parts: [{ type: 'text' as const, text: 'Hello world' }],
    },
    isLastMessage: false,
    isLastAssistantMessage: false,
    isFirstConversationMessage: false,
    streamingMessageHeight: null,
    status: 'ready' as const,
    conversationId: 'conv-1',
    isSourceOpen: null,
    isMobile: false,
    onCopyToClipboard: vi.fn(),
    onOpenSources: vi.fn(),
  };

  const withProviders = (ui: React.ReactNode) => (
    <CunninghamProvider>
      <ToastProvider>
        <Suspense fallback={null}>{ui}</Suspense>
      </ToastProvider>
    </CunninghamProvider>
  );

  const renderWithProviders = (ui: React.ReactNode) => {
    return render(withProviders(ui));
  };

  beforeEach(() => {
    vi.clearAllMocks();
    mockConfig.DOCS_BASE_URL = undefined;
  });

  describe('Edit in Docs button', () => {
    it('shows for a content-only message with no text parts when Docs is configured', async () => {
      mockConfig.DOCS_BASE_URL = 'https://docs.example.com/';

      await act(async () => {
        // defaultProps.message has `content` but no `parts` (hydrated case).
        renderWithProviders(<MessageItem {...defaultProps} />);
      });

      expect(screen.getByTestId('more-actions-button')).toBeInTheDocument();
    });

    it('is hidden when Docs is not configured', async () => {
      await act(async () => {
        renderWithProviders(<MessageItem {...defaultProps} />);
      });

      expect(
        screen.queryByTestId('more-actions-button'),
      ).not.toBeInTheDocument();
    });
  });

  describe('rendering', () => {
    it('renders assistant message content', async () => {
      await act(async () => {
        renderWithProviders(<MessageItem {...defaultProps} />);
      });

      expect(
        screen.getByTestId('assistant-message-content'),
      ).toBeInTheDocument();
    });

    it('renders user message content', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{ ...defaultProps.message, role: 'user' }}
          />,
        );
      });

      expect(screen.getByText('Hello world')).toBeInTheDocument();
    });

    it('renders message with data-message-id attribute', async () => {
      await act(async () => {
        renderWithProviders(<MessageItem {...defaultProps} />);
      });

      expect(screen.getByTestId('msg-1')).toBeInTheDocument();
    });

    it('renders copy button for non-streaming assistant messages', async () => {
      await act(async () => {
        renderWithProviders(<MessageItem {...defaultProps} />);
      });

      expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument();
    });

    it('does not render copy button while streaming', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            status="streaming"
            isLastAssistantMessage={true}
          />,
        );
      });

      expect(
        screen.queryByRole('button', { name: 'Copy' }),
      ).not.toBeInTheDocument();
    });

    it('does not render copy button while the turn runs without us', async () => {
      // After a reload mid-answer the client only polls, so its own status
      // reads "ready" while the backend is still producing the answer.
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            status="ready"
            isLastMessage={true}
            isLastAssistantMessage={true}
            isConversationStreaming={true}
          />,
        );
      });

      expect(
        screen.queryByRole('button', { name: 'Copy' }),
      ).not.toBeInTheDocument();
    });

    it('keeps the copy button on the previous answer while the turn runs without us', async () => {
      // Reloaded before the model wrote anything: the question is the last
      // message, and the last assistant message is the finished answer before it.
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            status="ready"
            isLastMessage={false}
            isLastAssistantMessage={true}
            isConversationStreaming={true}
          />,
        );
      });

      expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument();
    });

    it('does not render the action bar before the answer has content', async () => {
      // v5 creates the assistant message as soon as the response starts, with
      // no parts yet. The bar used to render on that empty bubble, putting the
      // rating controls on screen ahead of the answer.
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{ ...defaultProps.message, parts: [] }}
            status="submitted"
            isLastAssistantMessage={true}
          />,
        );
      });

      expect(
        screen.queryByRole('button', { name: 'Copy' }),
      ).not.toBeInTheDocument();
    });

    it('does not render the action bar for a text part that is still empty', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{
              ...defaultProps.message,
              parts: [{ type: 'text' as const, text: '' }],
            }}
            status="submitted"
            isLastAssistantMessage={true}
          />,
        );
      });

      expect(
        screen.queryByRole('button', { name: 'Copy' }),
      ).not.toBeInTheDocument();
    });

    it('renders the action bar once the answer has content', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            status="ready"
            isLastAssistantMessage={true}
          />,
        );
      });

      expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument();
    });

    it('renders a copy button for user messages', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{ ...defaultProps.message, role: 'user' }}
          />,
        );
      });

      expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument();
    });

    it('does not render a copy button for user messages without text', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{ ...defaultProps.message, role: 'user', parts: [] }}
          />,
        );
      });

      expect(
        screen.queryByRole('button', { name: 'Copy' }),
      ).not.toBeInTheDocument();
    });

    it('hides copy text on mobile', async () => {
      await act(async () => {
        renderWithProviders(<MessageItem {...defaultProps} isMobile={true} />);
      });

      expect(screen.queryByText('Copy')).not.toBeInTheDocument();
    });
  });

  describe('interactions', () => {
    it('calls onCopyToClipboard when copy button is clicked', async () => {
      const user = userEvent.setup();
      const onCopyToClipboard = vi.fn();

      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            onCopyToClipboard={onCopyToClipboard}
          />,
        );
      });

      await user.click(screen.getByRole('button', { name: 'Copy' }));

      expect(onCopyToClipboard).toHaveBeenCalledWith('Hello world');
    });

    it('calls onCopyToClipboard with the prompt text when the user copy button is clicked', async () => {
      const user = userEvent.setup();
      const onCopyToClipboard = vi.fn();

      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{ ...defaultProps.message, role: 'user' }}
            onCopyToClipboard={onCopyToClipboard}
          />,
        );
      });

      await user.click(screen.getByRole('button', { name: 'Copy' }));

      expect(onCopyToClipboard).toHaveBeenCalledWith('Hello world');
    });

    it('copies prompt HTML with line breaks and without the screen-reader label', async () => {
      const user = userEvent.setup();
      const writeMock = vi.fn().mockResolvedValue(undefined);
      const captured: Record<string, Blob> = {};
      const win = window as unknown as Record<string, unknown>;
      const clipboardDescriptor = Object.getOwnPropertyDescriptor(
        navigator,
        'clipboard',
      );

      Object.defineProperty(navigator, 'clipboard', {
        value: { write: writeMock },
        configurable: true,
      });
      win['ClipboardItem'] = class {
        constructor(data: Record<string, Blob>) {
          Object.assign(captured, data);
        }
      };

      try {
        await act(async () => {
          renderWithProviders(
            <MessageItem
              {...defaultProps}
              message={{
                ...defaultProps.message,
                role: 'user',
                parts: [{ type: 'text' as const, text: 'Hello\n\nworld' }],
              }}
              onCopyToClipboard={vi.fn()}
            />,
          );
        });

        await user.click(screen.getByRole('button', { name: 'Copy' }));

        expect(writeMock).toHaveBeenCalledTimes(1);
        expect(await captured['text/plain']?.text()).toBe('Hello\n\nworld');
        const html = await captured['text/html']?.text();
        expect(html).toContain('Hello<br><br>world');
        expect(html).not.toContain('You said');
      } finally {
        if (clipboardDescriptor) {
          Object.defineProperty(navigator, 'clipboard', clipboardDescriptor);
        } else {
          delete (navigator as unknown as Record<string, unknown>)['clipboard'];
        }
        delete win['ClipboardItem'];
      }
    });
  });

  describe('streaming state', () => {
    it('uses splitStreamingContent when streaming', async () => {
      // When streaming, content should be split into blocks + pending
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{
              ...defaultProps.message,
              parts: [
                { type: 'text' as const, text: 'Block 1\n\nPending content' },
              ],
            }}
            status="streaming"
            isLastAssistantMessage={true}
          />,
        );
      });

      // The markdown content should contain "Block 1" but not necessarily "Pending"
      // since pending is rendered as raw text
      expect(
        screen.getByTestId('assistant-message-content'),
      ).toBeInTheDocument();
    });

    it('renders the answer of a turn running without us as a streamed one', async () => {
      // After a reload mid-answer: the stored checkpoint stops mid-block.
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{
              ...defaultProps.message,
              parts: [
                { type: 'text' as const, text: 'Intro\n\nSome **bold te' },
              ],
            }}
            status="ready"
            isLastMessage={true}
            isLastAssistantMessage={true}
            isConversationStreaming={true}
          />,
        );
      });

      expect(screen.getByText('Some **bold te**')).toBeInTheDocument(); // codespell:ignore te
    });

    it('leaves an answer with nothing yet to the chat loader while submitted', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{ ...defaultProps.message, parts: [] }}
            isLastMessage={true}
            isLastAssistantMessage={true}
            status="submitted"
          />,
        );
      });

      expect(screen.queryByTestId('msg-1')).not.toBeInTheDocument();
    });
  });

  describe('thinking loader', () => {
    const FINISHED_SEARCH = {
      type: 'tool-web_search' as const,
      toolCallId: 'call-1',
      state: 'output-available' as const,
      input: {},
      output: {},
    };

    const renderStreaming = async (
      parts: unknown[],
      overrides: Partial<ComponentProps<typeof MessageItem>> = {},
    ) => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{
              ...defaultProps.message,
              parts: parts as typeof defaultProps.message.parts,
            }}
            status="streaming"
            isLastAssistantMessage={true}
            {...overrides}
          />,
        );
      });
    };

    it.each([
      ['no part yet', [{ type: 'step-start' }]],
      ['an empty text part', [{ type: 'text', text: '' }]],
      ['reasoning only', [{ type: 'reasoning', text: 'Let me think' }]],
      ['a finished tool, no text yet', [FINISHED_SEARCH]],
      [
        'text, then a finished tool',
        [
          { type: 'text', text: 'Let me search.' },
          FINISHED_SEARCH,
          { type: 'step-start' },
        ],
      ],
    ])('shows while streaming %s', async (_label, parts) => {
      await renderStreaming(parts);

      expect(screen.getByText('Thinking...')).toBeInTheDocument();
    });

    it('hides once text is the latest content', async () => {
      await renderStreaming([
        FINISHED_SEARCH,
        { type: 'text', text: 'Here is the answer' },
        { type: 'source-url', sourceId: 's1', url: 'https://example.org' },
      ]);

      expect(screen.queryByText('Thinking...')).not.toBeInTheDocument();
    });

    it('leaves a running tool to its own loader', async () => {
      await renderStreaming([
        { ...FINISHED_SEARCH, state: 'input-available', output: undefined },
      ]);

      expect(screen.queryByText('Thinking...')).not.toBeInTheDocument();
    });

    it('leaves the submitted phase to the conversation loader', async () => {
      await renderStreaming([], { status: 'submitted' });

      expect(screen.queryByText('Thinking...')).not.toBeInTheDocument();
    });

    it('does not show on an earlier answer', async () => {
      await renderStreaming([FINISHED_SEARCH], {
        isLastAssistantMessage: false,
      });

      expect(screen.queryByText('Thinking...')).not.toBeInTheDocument();
    });

    describe('when the text stops growing', () => {
      const streamingText = (
        text: string,
        status: 'streaming' | 'ready' = 'streaming',
      ) =>
        withProviders(
          <MessageItem
            {...defaultProps}
            message={{
              ...defaultProps.message,
              parts: [{ type: 'text' as const, text }],
            }}
            status={status}
            isLastAssistantMessage={true}
          />,
        );

      beforeEach(() => {
        vi.useFakeTimers();
      });

      afterEach(() => {
        vi.useRealTimers();
      });

      it('shows once the text has not changed for a while', () => {
        render(streamingText('The answer so far'));

        act(() => {
          vi.advanceTimersByTime(2999);
        });
        expect(screen.queryByText('Thinking...')).not.toBeInTheDocument();

        act(() => {
          vi.advanceTimersByTime(1);
        });
        expect(screen.getByText('Thinking...')).toBeInTheDocument();
      });

      it('hides as soon as a new token arrives, and waits again', () => {
        const { rerender } = render(streamingText('The answer so far'));
        act(() => {
          vi.advanceTimersByTime(3000);
        });
        expect(screen.getByText('Thinking...')).toBeInTheDocument();

        rerender(streamingText('The answer so far, and more'));
        expect(screen.queryByText('Thinking...')).not.toBeInTheDocument();

        act(() => {
          vi.advanceTimersByTime(3000);
        });
        expect(screen.getByText('Thinking...')).toBeInTheDocument();
      });

      it('does not show once the answer is complete', () => {
        const { rerender } = render(streamingText('The full answer'));
        rerender(streamingText('The full answer', 'ready'));

        act(() => {
          vi.advanceTimersByTime(3000);
        });
        expect(screen.queryByText('Thinking...')).not.toBeInTheDocument();
      });
    });
  });

  describe('attachments', () => {
    it('renders AttachmentList when message has attachments', async () => {
      const messageWithAttachments = {
        ...defaultProps.message,
        parts: [
          ...defaultProps.message.parts,
          {
            type: 'file' as const,
            url: 'https://example.com/file.pdf',
            filename: 'file.pdf',
            mediaType: 'application/pdf',
          },
        ],
      };

      await act(async () => {
        renderWithProviders(
          <MessageItem {...defaultProps} message={messageWithAttachments} />,
        );
      });

      expect(screen.getByTestId('attachment-list')).toBeInTheDocument();
    });

    it('re-renders when the backend marks an image as skipped', async () => {
      // The stamp mutates the part in place, leaving the file count unchanged:
      // the memo comparator has to look at the skip state itself.
      const message = {
        ...defaultProps.message,
        role: 'user' as const,
        parts: [
          { type: 'text' as const, text: 'Look at this' },
          {
            type: 'file' as const,
            url: 'https://example.com/photo.png',
            filename: 'photo.png',
            mediaType: 'image/png',
          },
        ],
      };

      const { rerender } = render(
        withProviders(<MessageItem {...defaultProps} message={message} />),
      );
      expect(screen.getByTestId('attachment-list')).toHaveAttribute(
        'data-skipped',
        '0',
      );

      const [stamped] = stampImagesSkippedOnLatestUserMessage([message]);
      await act(async () => {
        rerender(
          withProviders(<MessageItem {...defaultProps} message={stamped} />),
        );
      });

      expect(screen.getByTestId('attachment-list')).toHaveAttribute(
        'data-skipped',
        '1',
      );
    });

    it('does not render AttachmentList when no attachments', async () => {
      await act(async () => {
        renderWithProviders(<MessageItem {...defaultProps} />);
      });

      expect(screen.queryByTestId('attachment-list')).not.toBeInTheDocument();
    });
  });

  describe('energy indicator', () => {
    it('renders MessageEnergyIndicator when co2 metadata is present', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{
              ...defaultProps.message,
              metadata: { co2_impact: TEST_CO2_IMPACT_KG },
            }}
          />,
        );
      });

      expect(
        screen.getByTestId('message-energy-indicator'),
      ).toBeInTheDocument();
    });

    it('does not render MessageEnergyIndicator without co2 metadata', async () => {
      await act(async () => {
        renderWithProviders(<MessageItem {...defaultProps} />);
      });

      expect(
        screen.queryByTestId('message-energy-indicator'),
      ).not.toBeInTheDocument();
    });
  });

  describe('interrupted answers', () => {
    it('flags an answer the backend stored as interrupted', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{
              ...defaultProps.message,
              metadata: { interrupted: true },
            }}
          />,
        );
      });

      expect(screen.getByTestId('interrupted-answer')).toBeInTheDocument();
    });

    it('does not flag the answer a turn running without us is still writing', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{
              ...defaultProps.message,
              metadata: { interrupted: true },
            }}
            isLastMessage={true}
            isConversationStreaming={true}
          />,
        );
      });

      expect(
        screen.queryByTestId('interrupted-answer'),
      ).not.toBeInTheDocument();
    });

    it('keeps flagging an earlier answer while a turn runs without us', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{
              ...defaultProps.message,
              metadata: { interrupted: true },
            }}
            isLastMessage={false}
            isConversationStreaming={true}
          />,
        );
      });

      expect(screen.getByTestId('interrupted-answer')).toBeInTheDocument();
    });

    it('shows only the flag on an answer stopped before its first word', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{
              ...defaultProps.message,
              // What a stop during the conversation summary leaves.
              parts: [
                {
                  type: 'tool-summarize' as const,
                  toolCallId: 'summary',
                  state: 'input-available' as const,
                  input: { summary_scope: 'conversation' },
                },
              ],
              metadata: { interrupted: true },
            }}
          />,
        );
      });

      expect(screen.getByTestId('interrupted-answer')).toBeInTheDocument();
      expect(screen.queryByLabelText('Copy')).not.toBeInTheDocument();
    });

    it('leaves a completed answer unflagged', async () => {
      await act(async () => {
        renderWithProviders(<MessageItem {...defaultProps} />);
      });

      expect(
        screen.queryByTestId('interrupted-answer'),
      ).not.toBeInTheDocument();
    });
  });

  describe('feedback buttons', () => {
    it('renders FeedbackButtons for trace messages', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={{ ...defaultProps.message, id: 'trace-123' }}
          />,
        );
      });

      expect(screen.getByTestId('feedback-buttons')).toBeInTheDocument();
    });

    it('does not render FeedbackButtons for non-trace messages', async () => {
      await act(async () => {
        renderWithProviders(<MessageItem {...defaultProps} />);
      });

      expect(screen.queryByTestId('feedback-buttons')).not.toBeInTheDocument();
    });
  });

  describe('summarization progress', () => {
    afterEach(() => {
      vi.useRealTimers();
    });

    const conversationSummarizeMessage = {
      id: 'msg-sum',
      role: 'assistant' as const,
      parts: [
        {
          type: 'tool-summarize' as const,
          toolCallId: 'call-1',
          state: 'input-available' as const,
          input: { state: 'running', summary_scope: 'conversation' },
        },
      ],
    };

    it('renders the progress bar while conversation summarization runs', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={conversationSummarizeMessage}
            status="streaming"
            isLastAssistantMessage={true}
          />,
        );
      });

      expect(screen.getByTestId('summarization-progress')).toBeInTheDocument();
      // The generic spinner branch must not double-render for this tool
      // (exact-string queries: 'Summarizing...' does not match the progress
      // bar's 'Summarizing conversation...' label).
      expect(screen.queryByText('Summarizing...')).not.toBeInTheDocument();
      expect(screen.queryByText('Search...')).not.toBeInTheDocument();
    });

    it('keeps the generic spinner for document-scope summarize', async () => {
      const documentSummarizeMessage = {
        ...conversationSummarizeMessage,
        parts: [
          {
            type: 'tool-summarize' as const,
            toolCallId: 'call-2',
            state: 'input-available' as const,
            input: { state: 'running', summary_scope: 'document' },
          },
        ],
      };

      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={documentSummarizeMessage}
            status="streaming"
            isLastAssistantMessage={true}
          />,
        );
      });

      expect(screen.getByText('Summarizing...')).toBeInTheDocument();
      expect(
        screen.queryByTestId('summarization-progress'),
      ).not.toBeInTheDocument();
    });

    it('replaces the progress bar with the error and retry when summarization fails', async () => {
      const onRetry = vi.fn();
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={conversationSummarizeMessage}
            status="error"
            chatErrorType="summarization_failed"
            onRetry={onRetry}
            isLastAssistantMessage={true}
          />,
        );
      });

      expect(screen.getByTestId('summarization-error')).toBeInTheDocument();
      expect(
        screen.queryByTestId('summarization-progress'),
      ).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole('button', { name: /retry/i }));
      expect(onRetry).toHaveBeenCalledTimes(1);
    });

    it('takes over with a spinner once the progress bar has hidden itself', async () => {
      vi.useFakeTimers();
      const summarizedMessage = {
        ...conversationSummarizeMessage,
        parts: [
          {
            type: 'tool-summarize' as const,
            toolCallId: 'call-1',
            state: 'output-available' as const,
            input: { state: 'running', summary_scope: 'conversation' },
            output: { state: 'done' },
          },
        ],
      };

      const { rerender } = renderWithProviders(
        <MessageItem
          {...defaultProps}
          message={conversationSummarizeMessage}
          status="streaming"
          isLastAssistantMessage={true}
        />,
      );

      // The summary result landed: the bar completes but is still on screen.
      rerender(
        withProviders(
          <MessageItem
            {...defaultProps}
            message={summarizedMessage}
            status="streaming"
            isLastAssistantMessage={true}
          />,
        ),
      );
      expect(screen.getByTestId('summarization-progress')).toBeInTheDocument();
      expect(screen.queryByText('Thinking...')).not.toBeInTheDocument();

      // Once it hides, the spinner covers the wait for the first answer token.
      act(() => {
        vi.advanceTimersByTime(400);
      });
      expect(
        screen.queryByTestId('summarization-progress'),
      ).not.toBeInTheDocument();
      expect(screen.getByText('Thinking...')).toBeInTheDocument();
    });

    it('drops the spinner once the answer starts streaming', async () => {
      vi.useFakeTimers();
      const summarizedMessage = {
        ...conversationSummarizeMessage,
        parts: [
          {
            type: 'tool-summarize' as const,
            toolCallId: 'call-1',
            state: 'output-available' as const,
            input: { state: 'running', summary_scope: 'conversation' },
            output: { state: 'done' },
          },
        ],
      };

      const { rerender } = renderWithProviders(
        <MessageItem
          {...defaultProps}
          message={summarizedMessage}
          status="streaming"
          isLastAssistantMessage={true}
        />,
      );
      act(() => {
        vi.advanceTimersByTime(400);
      });
      expect(screen.getByText('Thinking...')).toBeInTheDocument();

      rerender(
        withProviders(
          <MessageItem
            {...defaultProps}
            message={{
              ...summarizedMessage,
              parts: [
                ...summarizedMessage.parts,
                { type: 'text' as const, text: 'Here is the answer' },
              ],
            }}
            status="streaming"
            isLastAssistantMessage={true}
          />,
        ),
      );
      expect(screen.queryByText('Thinking...')).not.toBeInTheDocument();
    });

    it('does not render the summarization error for other error types', async () => {
      await act(async () => {
        renderWithProviders(
          <MessageItem
            {...defaultProps}
            message={conversationSummarizeMessage}
            status="error"
            chatErrorType="generic"
            onRetry={vi.fn()}
            isLastAssistantMessage={true}
          />,
        );
      });

      expect(
        screen.queryByTestId('summarization-error'),
      ).not.toBeInTheDocument();
    });
  });
});

describe('truncated response metadata', () => {
  const baseProps = {
    isLastMessage: true,
    isLastAssistantMessage: true,
    isFirstConversationMessage: false,
    streamingMessageHeight: null,
    status: 'ready' as const,
    conversationId: 'conv-1',
    isSourceOpen: null,
    isMobile: false,
    onCopyToClipboard: vi.fn(),
    onOpenSources: vi.fn(),
    getMetadata: vi.fn(),
  };

  const renderMessage = (
    message: Parameters<typeof MessageItem>[0]['message'],
  ) =>
    render(
      <CunninghamProvider>
        <Suspense fallback={null}>
          <ToastProvider>
            <MessageItem message={message} {...baseProps} />
          </ToastProvider>
        </Suspense>
      </CunninghamProvider>,
    );

  it('renders TruncatedResponseMessage when metadata has truncated:true', () => {
    renderMessage({
      id: 'msg-1',
      role: 'assistant' as const,
      metadata: { truncated: true },
      parts: [],
    });

    expect(
      screen.getByTestId('truncated-response-message'),
    ).toBeInTheDocument();
  });

  it('does not render TruncatedResponseMessage when metadata is absent', () => {
    renderMessage({
      id: 'msg-1',
      role: 'assistant' as const,
      parts: [],
    });

    expect(
      screen.queryByTestId('truncated-response-message'),
    ).not.toBeInTheDocument();
  });

  it('does not render TruncatedResponseMessage when metadata lacks truncated:true', () => {
    renderMessage({
      id: 'msg-1',
      role: 'assistant' as const,
      metadata: { co2_impact: 0.001 },
      parts: [],
    });

    expect(
      screen.queryByTestId('truncated-response-message'),
    ).not.toBeInTheDocument();
  });
});
