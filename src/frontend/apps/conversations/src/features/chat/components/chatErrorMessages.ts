import { TFunction } from 'i18next';

import { ChatErrorType } from './ChatError';

export const getChatErrorMessage = (
  t: TFunction,
  errorType: ChatErrorType,
): string => {
  const messages: Record<ChatErrorType, string> = {
    generic: t('Sorry, an error occurred. Please try again.'),
    model_unavailable: t(
      'The AI model did not respond. Please try again later.',
    ),
    model_rate_limited: t(
      'The AI model did not respond. Please try again later.',
    ),
    model_connection_error: t(
      'The AI model did not respond. Please try again later.',
    ),
    model_not_found: t(
      'We encountered an internal error. Our team has been alerted. Please try again later.',
    ),
    model_wrong_type: t(
      'We encountered an internal error. Our team has been alerted. Please try again later.',
    ),
    model_busy: t('The AI model did not respond. Please try again later.'),
    summarization_failed: t('Summarization failed. Please try again later.'),
    request_too_large: t(
      'Your message is too long to be sent. Please shorten it.',
    ),
    model_too_many_images: t(
      'This message brings the conversation over the number of images the AI model accepts. Send it with fewer images or none, or start a new conversation.',
    ),
  };
  return messages[errorType];
};
