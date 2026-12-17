import { render, screen } from '@testing-library/react';

import '@/i18n/initI18n';
import { AppWrapper } from '@/tests/utils';

import { ChatError } from '../ChatError';

let mockStatusPageUrl: string | undefined = 'https://status.example.com';

vi.mock('react-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-router')>()),
  useNavigate: () => vi.fn(),
}));

vi.mock('@/core', () => ({
  useConfig: () => ({
    data: { STATUS_PAGE_URL: mockStatusPageUrl },
  }),
}));

describe('ChatError', () => {
  beforeEach(() => {
    mockStatusPageUrl = 'https://status.example.com';
  });
  it('renders generic error with retry button when errorType is generic and has last submission', () => {
    render(
      <ChatError
        errorType="generic"
        hasLastSubmission={true}
        onRetry={vi.fn()}
      />,
      { wrapper: AppWrapper },
    );
    expect(
      screen.getByText('Sorry, an error occurred. Please try again.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('renders generic error with new conversation button when no last submission', () => {
    render(
      <ChatError
        errorType="generic"
        hasLastSubmission={false}
        onRetry={vi.fn()}
      />,
      { wrapper: AppWrapper },
    );
    expect(
      screen.getByText('Sorry, an error occurred. Please try again.'),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /start a new conversation/i }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('renders model_unavailable message and status page link', () => {
    render(
      <ChatError
        errorType="model_unavailable"
        hasLastSubmission={false}
        onRetry={vi.fn()}
      />,
      { wrapper: AppWrapper },
    );
    expect(
      screen.getByText('The AI model did not respond. Please try again later.'),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /retry/i }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('link')).toHaveAttribute('href', mockStatusPageUrl);
  });

  it('renders model_rate_limited message and status page link', () => {
    render(
      <ChatError
        errorType="model_rate_limited"
        hasLastSubmission={false}
        onRetry={vi.fn()}
      />,
      { wrapper: AppWrapper },
    );
    expect(
      screen.getByText('The AI model did not respond. Please try again later.'),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /retry/i }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('link')).toHaveAttribute('href', mockStatusPageUrl);
  });

  it('renders model_connection_error message and status page link', () => {
    render(
      <ChatError
        errorType="model_connection_error"
        hasLastSubmission={false}
        onRetry={vi.fn()}
      />,
      { wrapper: AppWrapper },
    );
    expect(
      screen.getByText('The AI model did not respond. Please try again later.'),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /retry/i }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('link')).toHaveAttribute('href', mockStatusPageUrl);
  });

  // Retrying would resend the same message: the user shortens it instead.
  it('renders request_too_large without retry', () => {
    render(
      <ChatError
        errorType="request_too_large"
        hasLastSubmission={true}
        onRetry={vi.fn()}
      />,
      { wrapper: AppWrapper },
    );
    expect(
      screen.getByText(
        'Your message is too long to be sent. Please shorten it.',
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /retry/i }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /start a new conversation/i }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  // Retrying would resend the same images: the user sends the message without them.
  it('renders model_too_many_images without retry', () => {
    render(
      <ChatError
        errorType="model_too_many_images"
        hasLastSubmission={true}
        onRetry={vi.fn()}
      />,
      { wrapper: AppWrapper },
    );
    expect(
      screen.getByText(
        'This message brings the conversation over the number of images the AI model accepts. Send it with fewer images or none, or start a new conversation.',
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /retry/i }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('renders provider error without status link when statusPageUrl is not configured', () => {
    mockStatusPageUrl = undefined;
    render(
      <ChatError
        errorType="model_unavailable"
        hasLastSubmission={false}
        onRetry={vi.fn()}
      />,
      { wrapper: AppWrapper },
    );
    expect(
      screen.getByText('The AI model did not respond. Please try again later.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });
});
