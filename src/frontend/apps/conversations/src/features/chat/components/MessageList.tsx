import { UIMessage } from 'ai';
import React from 'react';

import { Box, Text } from '@/components';
import {
  MessageItem,
  MessageItemProps,
} from '@/features/chat/components/MessageItem';

type MessageListProps = Omit<
  MessageItemProps,
  | 'message'
  | 'isLastMessage'
  | 'isLastAssistantMessage'
  | 'isFirstConversationMessage'
> & {
  messages: UIMessage[];
  isAprilFoolsActive: boolean;
  aprilFoolsText: string;
};

const MessageListComponent = ({
  messages,
  isAprilFoolsActive,
  aprilFoolsText,
  status,
  chatErrorType,
  isConversationStreaming,
  streamingMessageHeight,
  ...itemProps
}: MessageListProps) => {
  const lastAssistantMessageIndex = messages.findLastIndex(
    (msg) => msg.role === 'assistant',
  );
  const isFirstConversationMessage = messages.length <= 2;

  return (
    <Box>
      {messages.map((message, index) => {
        const hideAssistant =
          isAprilFoolsActive &&
          message.role === 'assistant' &&
          index === messages.length - 1;
        const isLastMessage = index === messages.length - 1;
        const isLastAssistantMessage =
          message.role === 'assistant' && index === lastAssistantMessageIndex;
        // Only these two show the turn in progress: the others would all
        // re-render each time it starts or ends.
        const showsTurn = isLastMessage || isLastAssistantMessage;

        return (
          <React.Fragment key={message.id}>
            {hideAssistant ? null : (
              <MessageItem
                {...itemProps}
                message={message}
                isLastMessage={isLastMessage}
                isLastAssistantMessage={isLastAssistantMessage}
                isFirstConversationMessage={isFirstConversationMessage}
                status={showsTurn ? status : 'ready'}
                chatErrorType={showsTurn ? chatErrorType : undefined}
                isConversationStreaming={showsTurn && isConversationStreaming}
                streamingMessageHeight={
                  showsTurn ? streamingMessageHeight : null
                }
              />
            )}
            {isAprilFoolsActive &&
              message.role === 'user' &&
              (index === messages.length - 1 ||
                index === messages.length - 2) && (
                <Box
                  $direction="column"
                  $width="100%"
                  $maxWidth="var(--chat-content-max-width, 750px)"
                  $margin={{ all: 'auto', top: 'base', bottom: '0' }}
                  $padding={{ left: '13px', bottom: 'md' }}
                >
                  <Text
                    $variation="600"
                    $size="md"
                    $css="white-space: pre-wrap;"
                  >
                    {aprilFoolsText}
                  </Text>
                </Box>
              )}
          </React.Fragment>
        );
      })}
    </Box>
  );
};

export const MessageList = React.memo(MessageListComponent);
