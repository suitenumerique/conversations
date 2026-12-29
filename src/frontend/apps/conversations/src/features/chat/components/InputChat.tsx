import { Button } from '@gouvfr-lasuite/ui-components';
import {
  ArrowSquarepath,
  FileDelete,
} from '@gouvfr-lasuite/ui-components/icons';
import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';

import WarningFilledIcon from '@/assets/icons/uikit-custom/warning-filled.svg?react';
import { Box, Loader, Text } from '@/components';
import { useToast } from '@/components/ToastProvider';
import { useConfig, useFeatureEnabled } from '@/core';
import {
  isFileAccepted as isFileTypeAccepted,
  withMarkdownExtensions,
} from '@/features/attachments/utils/fileTypes';
import { useAuthQuery } from '@/features/auth/api';
import { useAssistantHealth } from '@/features/chat/api/useAssistantHealth';
import { LLMModel } from '@/features/chat/api/useLLMConfiguration';
import { ChatErrorType } from '@/features/chat/components/ChatError';
import { InputChatActions } from '@/features/chat/components/InputChatAction';
import { InputChatBanner } from '@/features/chat/components/InputChatBanner';
import { ProjectWelcomeMessage } from '@/features/chat/components/ProjectWelcomeMessage';
import { SuggestionCarousel } from '@/features/chat/components/SuggestionCarousel';
import { VoicePromptBar } from '@/features/chat/components/VoicePromptBar';
import { VoicePromptButton } from '@/features/chat/components/VoicePromptButton';
import { WelcomeMessage } from '@/features/chat/components/WelcomeMessage';
import { useFileDragDrop } from '@/features/chat/hooks/useFileDragDrop';
import { useFileUrls } from '@/features/chat/hooks/useFileUrls';
import { useIsWebSearchAvailable } from '@/features/chat/hooks/useIsWebSearchAvailable';
import {
  VoicePromptError,
  useVoicePrompt,
} from '@/features/chat/hooks/useVoicePrompt';
import { useResponsiveStore } from '@/stores';

import FilesIcon from '../assets/files.svg?react';

import { AttachmentList } from './AttachmentList';
import { ScrollDown } from './ScrollDown';
import { getChatErrorMessage } from './chatErrorMessages';

const INPUT_ENABLED_STATUSES = [
  'ready',
  'streaming',
  'submitted',
  'error',
] as const;

interface InputChatProps {
  messagesLength: number;
  // No conversation open: the input sits under the welcome message.
  isNewChat: boolean;
  input: string | null;
  handleInputChange: (e: React.ChangeEvent<HTMLTextAreaElement>) => void;
  setInput: React.Dispatch<React.SetStateAction<string>>;
  handleSubmit: (e: React.FormEvent<HTMLFormElement>) => void;
  status: string | null;
  files: FileList | null;
  setFiles: React.Dispatch<React.SetStateAction<FileList | null>>;
  onScrollToBottom?: () => void;
  containerRef?: React.RefObject<HTMLDivElement | null>;
  forceWebSearch?: boolean;
  onToggleWebSearch?: () => void;
  forceDatagouv?: boolean;
  onToggleDatagouv?: () => void;
  onStop?: () => void;
  // Of the model the conversation is pinned to; null while there is none.
  conversationSupportsWebSearch?: boolean | null;
  selectedModel?: LLMModel | null;
  onModelSelect?: (model: LLMModel) => void;
  isUploadingFiles?: boolean;
  isIndexingFiles?: boolean;
  failedIndexingCount?: number;
  onRetryFailedIndexing?: () => void;
  isRetryingIndexing?: boolean;
  errorType?: ChatErrorType;
  cooldownUntil?: number | null;
  conversationId?: string;
}

const STYLES = {
  form: { width: '100%' },
  formPadding: { bottom: 'sm' },
  formPaddingMobile: { bottom: '' },
  attachmentMargin: { horizontal: '0', bottom: 'sm', top: 'xs' },
  attachmentPadding: { horizontal: 'base' },
  horizontalPadding: { horizontal: 'base' },
} as const;

const CONTAINER_CSS = `
  display: block;
  position: relative;
  margin: auto;
  width: 100%;
  max-width: var(--chat-content-max-width, 750px);
`;

const INPUT_BOX_CSS = `
  box-shadow: 0 4px 16px 0 rgba(0, 0, 0, 0.08);
  border-radius: 12px;
  border: 1px solid var(--c--contextuals--border--surface--primary);
  position: relative;
  background: var(--c--contextuals--background--surface--primary);
  transition: all 0.2s ease;
  `;

const FILE_DROP_CSS = `
                top: -1px; left: -1px;
                border-radius: 12px;
                z-index: 1001;
                background-color: var(--c--contextuals--background--semantic--brand--tertiary);
                width: 100%;
                height: 100%;
                outline: 2px solid var(--c--contextuals--border--semantic--brand--secondary);
                box-shadow: 0 0 64px 0 rgba(62, 93, 231, 0.25);
                `;
const DRAG_FADE_CSS = `
            top: 0;
            left: 0;
            width: 100vw;
            height: 100vh;
            animation: fadeIn 0.3s;
            z-index: 999;
            background-color: rgba(255, 255, 255, 0.1);
            pointer-events: all;
          `;

// The ui-kit ArrowSquarepath draws vertical arrows; the design wants them
// horizontal (top arrow pointing right, bottom arrow pointing left).
const ROTATE_90_STYLE: React.CSSProperties = { transform: 'rotate(90deg)' };

const TEXTAREA_STYLE: React.CSSProperties = {
  padding: '1rem 1.5rem 0.25rem 1.5rem',
  background: 'transparent',
  outline: 'none',
  fontSize: '1rem',
  border: 'none',
  resize: 'none',
  fontFamily: 'inherit',
  minHeight: '52px',
  maxHeight: '200px',
  overflowY: 'auto',
  transition: 'all 0.2s ease',
  borderRadius: '12px',
  color: 'var(--c--theme--colors--greyscale-800)',
  lineHeight: '1.5',
};
const SCROLL_DOWN_WRAPPER_CSS = `
  position: relative;
  height: 0;
  width: 100%;
  margin: auto;
  max-width: var(--chat-content-max-width, 750px);
`;

const DEFAULT_VOICE_PROMPT_MAX_DURATION = 300;

// The Transcript goes after whatever the user already typed, never over it.
const appendTranscript = (current: string, transcript: string) =>
  current.trim() ? `${current.trimEnd()} ${transcript}` : transcript;

const InputChatComponent = ({
  messagesLength,
  isNewChat,
  input,
  handleInputChange,
  setInput,
  handleSubmit,
  status,
  files,
  setFiles,
  onScrollToBottom,
  containerRef,
  forceWebSearch = false,
  onToggleWebSearch,
  forceDatagouv = false,
  onToggleDatagouv,
  onStop,
  conversationSupportsWebSearch = null,
  selectedModel,
  onModelSelect,
  isUploadingFiles = false,
  isIndexingFiles = false,
  failedIndexingCount = 0,
  onRetryFailedIndexing,
  isRetryingIndexing = false,
  errorType,
  cooldownUntil = null,
  conversationId,
}: InputChatProps) => {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const { isDesktop, isMobile } = useResponsiveStore();

  const { data: conf } = useConfig();
  const fileUploadEnabled = useFeatureEnabled('document-upload');
  const webSearchFeatureEnabled = useFeatureEnabled('web-search');
  const isWebSearchAvailable = useIsWebSearchAvailable();
  const supportsWebSearch =
    conversationSupportsWebSearch ?? selectedModel?.supports_web_search;
  // Still shown when only another model can search, greyed out with the reason,
  // and while the models are unknown: a forced search is sent all the same, so
  // the user must be able to see it and turn it off.
  const webSearchEnabled =
    webSearchFeatureEnabled &&
    (supportsWebSearch === true || isWebSearchAvailable !== false);
  let webSearchUnsupportedReason: string | undefined;
  if (conversationSupportsWebSearch === false) {
    webSearchUnsupportedReason = t(
      'Web search is not available with the model of this conversation.',
    );
  } else if (supportsWebSearch === false) {
    webSearchUnsupportedReason = t(
      'Web search is not available with this model.',
    );
  }
  const datagouvEnabled = useFeatureEnabled('datagouv-connector');

  const { data: user } = useAuthQuery();
  const { data: assistantHealth } = useAssistantHealth();

  const isFileAccepted = useCallback(
    (file: File): boolean => {
      return isFileTypeAccepted(file, conf?.chat_upload_accept);
    },
    [conf?.chat_upload_accept],
  );

  const showToastError = useCallback(() => {
    showToast(
      'error',
      `${t('File type not supported')}`,
      undefined,
      undefined,
      {
        actionLabel: t('Know more'),
        actionHref:
          'https://docs.numerique.gouv.fr/docs/060b7b70-15aa-4d9a-86f5-2d31c3d693d5/',
      },
    );
  }, [showToast, t]);

  useEffect(() => {
    if (textareaRef.current && messagesLength === 0 && status === 'ready') {
      textareaRef.current.focus();
    }
  }, [messagesLength, status]);

  useEffect(() => {
    if (textareaRef.current && status === 'ready' && !input) {
      textareaRef.current.focus();
    }
  }, [status, input]);

  // The textarea fits its text, however the text changed: typed, cleared on
  // send, or a draft restored after a failed send.
  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) {
      return;
    }
    textarea.style.height = 'auto';
    textarea.style.height = `${Math.min(textarea.scrollHeight, 200)}px`;
  }, [input]);

  const validateAndAddFiles = useCallback(
    (filesToAdd: File[]) => {
      const acceptedFiles: File[] = [];
      const rejectedFiles: File[] = [];

      filesToAdd.forEach((file) => {
        if (isFileAccepted(file)) {
          acceptedFiles.push(file);
        } else {
          rejectedFiles.push(file);
        }
      });

      if (rejectedFiles.length > 0) {
        showToastError();
      }

      if (acceptedFiles.length > 0) {
        setFiles((prev) => {
          const dt = new DataTransfer();

          // Keep existing files
          if (prev) {
            Array.from(prev).forEach((f) => dt.items.add(f));
          }

          // Add new files (avoiding duplicates)
          acceptedFiles.forEach((f) => {
            const isDuplicate = Array.from(prev || []).some(
              (pf) =>
                pf.name === f.name &&
                pf.size === f.size &&
                pf.lastModified === f.lastModified,
            );
            if (!isDuplicate) {
              dt.items.add(f);
            }
          });

          return dt.files;
        });
      }
    },
    [isFileAccepted, showToastError, setFiles],
  );

  const { isDragActive } = useFileDragDrop({
    enabled: fileUploadEnabled,
    isFileAccepted,
    onFilesAccepted: validateAndAddFiles,
    onFilesRejected: () => showToastError(),
  });

  const isAssistantBlocked = assistantHealth?.blocked ?? false;

  // Inference-load cooldown: count down to the time the user may send again.
  const [cooldownRemaining, setCooldownRemaining] = useState(0);
  useEffect(() => {
    if (!cooldownUntil) {
      setCooldownRemaining(0);
      return;
    }
    const tick = () =>
      Math.max(0, Math.ceil((cooldownUntil - Date.now()) / 1000));
    setCooldownRemaining(tick());
    const interval = setInterval(() => {
      const remaining = tick();
      setCooldownRemaining(remaining);
      if (remaining <= 0) {
        clearInterval(interval);
      }
    }, 1000);
    return () => clearInterval(interval);
  }, [cooldownUntil]);

  // A message too long to send is the user's to shorten: the input stays open.
  const isInputBlockingError =
    !!errorType && errorType !== 'generic' && errorType !== 'request_too_large';

  // The instance needs a speech model, and the flag picks who may dictate.
  const voicePromptFlagEnabled = useFeatureEnabled('voice-prompt');
  const voicePromptEnabled =
    Boolean(conf?.voice_prompt_enabled) && voicePromptFlagEnabled;
  const voicePromptMaxDuration =
    conf?.voice_prompt_max_duration ?? DEFAULT_VOICE_PROMPT_MAX_DURATION;

  // Send was clicked while recording: the message goes once transcribed.
  const sendTranscriptRef = useRef(false);
  const isTranscriptToSendRef = useRef(false);

  const handleTranscript = useCallback(
    (transcript: string) => {
      isTranscriptToSendRef.current = sendTranscriptRef.current;
      // Functional update: the user may have kept typing while transcribing.
      setInput((current) => appendTranscript(current, transcript));
      requestAnimationFrame(() => {
        const textarea = textareaRef.current;
        if (!textarea) {
          return;
        }
        textarea.focus();
        textarea.setSelectionRange(
          textarea.value.length,
          textarea.value.length,
        );
      });
    },
    [setInput],
  );

  const handleVoicePromptError = useCallback(
    (error: VoicePromptError) => {
      const messages: Record<VoicePromptError, string> = {
        permission: t('Microphone access is needed to dictate your message.'),
        microphone: t(
          'Your microphone could not be used. Check that it is connected and not used by another application.',
        ),
        empty: t('No speech was recognized in your recording.'),
        'too-large': t('Your recording is too large to be transcribed.'),
        throttled: t(
          'You have dictated too many messages. Please try again later.',
        ),
        failed: t(
          'Your recording could not be transcribed. Please try again or type your message.',
        ),
      };
      showToast('error', messages[error]);
    },
    [showToast, t],
  );

  const voicePrompt = useVoicePrompt({
    maxDurationSeconds: voicePromptMaxDuration,
    onTranscript: handleTranscript,
    onError: handleVoicePromptError,
  });
  // Chat stays mounted from one conversation to the next: a dictation must not
  // follow the user into another conversation.
  useEffect(() => voicePrompt.cancel, [conversationId, voicePrompt.cancel]);
  // Sending mid-dictation would lose the Transcript on its way.
  const { state: voicePromptState, stop: stopVoicePrompt } = voicePrompt;
  const isVoicePromptBusy = voicePromptState !== 'idle';

  // During a cooldown the textarea stays enabled so the user can still draft a
  // message; only sending is blocked (see handleTextareaKeyDown + the send
  // button below). Indexing no longer blocks sending: the banner warns that
  // still-indexing files are ignored, and the user decides whether to wait.
  const isInputDisabled =
    !INPUT_ENABLED_STATUSES.includes(
      status as (typeof INPUT_ENABLED_STATUSES)[number],
    ) ||
    isUploadingFiles ||
    isAssistantBlocked ||
    isInputBlockingError;

  const canSend =
    !isInputDisabled &&
    status !== 'streaming' &&
    status !== 'submitted' &&
    (status !== 'error' || errorType === 'request_too_large') &&
    cooldownRemaining <= 0;

  // Runs once the input holds the transcript, so that it is part of what is
  // sent. If sending got blocked meanwhile, the text stays in the input.
  useEffect(() => {
    if (!isTranscriptToSendRef.current || isVoicePromptBusy) {
      return;
    }
    isTranscriptToSendRef.current = false;
    if (canSend) {
      textareaRef.current?.form?.requestSubmit();
    }
  }, [input, isVoicePromptBusy, canSend]);

  let textareaPlaceholder: string | undefined;
  if (isInputBlockingError) {
    textareaPlaceholder = getChatErrorMessage(t, errorType);
  } else if (voicePrompt.state === 'recording') {
    textareaPlaceholder = t('Listening…');
  }

  const containerCss = useMemo(
    () => `
  ${CONTAINER_CSS}
  padding: ${isDesktop ? '0' : '0 10px'};
`,
    [isDesktop],
  );

  const textareaStyle = {
    ...TEXTAREA_STYLE,
    opacity: '1',
  };

  const formPadding = isDesktop ? STYLES.formPadding : STYLES.formPaddingMobile;

  // handlers
  const handleTextareaChange = useCallback(
    (e: React.ChangeEvent<HTMLTextAreaElement>) => {
      handleInputChange(e);
    },
    [handleInputChange],
  );

  const handleTextareaKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key === 'Enter' && !e.ctrlKey && !e.shiftKey) {
        e.preventDefault();
        if (isInputDisabled) return;
        if (status === 'streaming' || status === 'submitted') return;
        if (cooldownRemaining > 0) return;
        if (isVoicePromptBusy) return;
        e.currentTarget.form?.requestSubmit?.();
      }
    },
    [isInputDisabled, status, cooldownRemaining, isVoicePromptBusy],
  );

  const handleFormSubmit = useCallback(
    (e: React.FormEvent<HTMLFormElement>) => {
      if (isAssistantBlocked) {
        e.preventDefault();
        return;
      }
      if (voicePromptState !== 'idle') {
        e.preventDefault();
        if (voicePromptState === 'recording') {
          sendTranscriptRef.current = true;
          stopVoicePrompt();
        }
        return;
      }
      handleSubmit(e);
    },
    [handleSubmit, isAssistantBlocked, voicePromptState, stopVoicePrompt],
  );

  const handlePaste = useCallback(
    (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
      if (!fileUploadEnabled) {
        return;
      }

      const clipboardData = e.clipboardData;
      if (!clipboardData) {
        return;
      }

      // Due to browser limitations, only one file can be pasted at a time
      // Check files first (for files from file system)
      let file: File | null = null;

      if (clipboardData.files && clipboardData.files.length > 0) {
        file = clipboardData.files[0];
      } else if (clipboardData.items) {
        for (let i = 0; i < clipboardData.items.length; i++) {
          const item = clipboardData.items[i];
          if (item.kind === 'file') {
            file = item.getAsFile();
            break;
          }
        }
      }

      if (file) {
        e.preventDefault();
        validateAndAddFiles([file]);
      }
    },
    [fileUploadEnabled, validateAndAddFiles],
  );

  const handleAttachClick = useCallback(() => {
    fileInputRef.current?.click();
  }, []);

  const handleWebSearchToggle = useCallback(() => {
    if (webSearchUnsupportedReason) {
      // The button's tooltip does not exist on touch screens.
      showToast('info', webSearchUnsupportedReason, undefined, 3000);
    } else {
      onToggleWebSearch?.();
    }
    textareaRef.current?.focus();
  }, [onToggleWebSearch, showToast, webSearchUnsupportedReason]);

  const handleDatagouvToggle = useCallback(() => {
    onToggleDatagouv?.();
    textareaRef.current?.focus();
  }, [onToggleDatagouv]);

  const handleFileChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const fileList = e.target.files;
      if (!fileList) {
        return;
      }

      validateAndAddFiles(Array.from(fileList));
      e.target.value = '';
    },
    [validateAndAddFiles],
  );

  const handleAttachmentRemove = useCallback(
    (index: number) => {
      if (!files) {
        return;
      }

      const dt = new DataTransfer();
      Array.from(files).forEach((f, i) => {
        if (i !== index) {
          dt.items.add(f);
        }
      });
      setFiles(dt.files.length > 0 ? dt.files : null);
    },
    [files, setFiles],
  );

  const fileUrlMap = useFileUrls(files);

  const attachments = useMemo(() => {
    if (!files) {
      return [];
    }

    return Array.from(files).map((file) => {
      const key = `${file.name}-${file.size}-${file.lastModified}`;
      return {
        name: file.name,
        contentType: file.type,
        url: fileUrlMap.get(key) || '',
      };
    });
  }, [files, fileUrlMap]);

  return (
    <>
      {isDragActive && <Box $position="fixed" $css={DRAG_FADE_CSS} />}
      <Box $css={containerCss}>
        {/* Bouton de scroll vers le bas */}
        {messagesLength > 1 && containerRef && onScrollToBottom && (
          <Box $css={SCROLL_DOWN_WRAPPER_CSS}>
            <ScrollDown
              onClick={onScrollToBottom}
              containerRef={containerRef}
            />
          </Box>
        )}
        {/* Message de bienvenue */}
        {isNewChat && <ProjectWelcomeMessage fallback={<WelcomeMessage />} />}

        <form onSubmit={handleFormSubmit} style={STYLES.form}>
          <Box $padding={formPadding}>
            {isIndexingFiles && (
              <InputChatBanner
                variant="neutral"
                icon={<Loader />}
                text={t(
                  "Processing documents… They'll be available when processing is finished.",
                )}
              />
            )}
            {failedIndexingCount > 0 && !isIndexingFiles && (
              <InputChatBanner
                variant="error"
                icon={<FileDelete size={18} />}
                text={t(
                  '{{number}} project file(s) failed to index and are not searchable.',
                  { number: failedIndexingCount },
                )}
                action={
                  // Without a handler the user cannot re-index (a member)
                  onRetryFailedIndexing && (
                    <Button
                      size="nano"
                      color="error"
                      variant="tertiary"
                      icon={
                        <ArrowSquarepath size={18} style={ROTATE_90_STYLE} />
                      }
                      onClick={onRetryFailedIndexing}
                      disabled={isRetryingIndexing}
                    >
                      {t('Retry')}
                    </Button>
                  )
                }
              />
            )}
            {cooldownRemaining > 0 && (
              <InputChatBanner
                icon={<WarningFilledIcon width={20} height={20} />}
                text={t(
                  'The model is under heavy load. You can send a new message in {{seconds}}s.',
                  { seconds: cooldownRemaining },
                )}
              />
            )}
            <Box
              $flex={1}
              $radius="12px"
              $position="relative"
              $background="white"
              $css={INPUT_BOX_CSS}
            >
              {isDragActive && (
                <Box
                  $position="absolute"
                  $align="center"
                  $direction="row"
                  $justify="center"
                  $gap="1rem"
                  $css={FILE_DROP_CSS}
                >
                  <FilesIcon />
                  <Box>
                    <Text
                      $weight="700"
                      $color="var(--c--contextuals--border--semantic--brand--primary)"
                    >
                      {t('Add file')}
                    </Text>
                    <Text
                      $weight="400"
                      $color="var(--c--contextuals--border--semantic--brand--primary)"
                    >
                      {t('To add a file to the conversation, drop it here.')}
                    </Text>
                  </Box>
                </Box>
              )}
              <textarea
                ref={textareaRef}
                aria-label={t('Enter your message or a question')}
                placeholder={textareaPlaceholder}
                value={input ?? ''}
                name="inputchat-textarea"
                onChange={handleTextareaChange}
                onKeyDown={handleTextareaKeyDown}
                onPaste={handlePaste}
                disabled={isInputDisabled}
                rows={1}
                style={textareaStyle}
              />

              {!input &&
                !textareaPlaceholder &&
                !isVoicePromptBusy &&
                cooldownRemaining <= 0 &&
                !isIndexingFiles &&
                failedIndexingCount === 0 && (
                  <SuggestionCarousel
                    messagesLength={messagesLength}
                    blocked={isAssistantBlocked}
                    banners={assistantHealth?.banners ?? []}
                  />
                )}

              <input
                accept={withMarkdownExtensions(conf?.chat_upload_accept)}
                type="file"
                multiple
                ref={fileInputRef}
                data-testid="chat-file-input"
                style={{ display: 'none' }}
                onChange={handleFileChange}
              />
              {/*Aperçu des fichiers*/}
              {files && files.length > 0 && (
                <Box
                  $margin={STYLES.attachmentMargin}
                  $padding={STYLES.attachmentPadding}
                >
                  <AttachmentList
                    attachments={attachments}
                    onRemove={handleAttachmentRemove}
                    isReadOnly={false}
                  />
                </Box>
              )}
              <InputChatActions
                fileUploadEnabled={fileUploadEnabled}
                webSearchEnabled={webSearchEnabled}
                webSearchUnsupportedReason={webSearchUnsupportedReason}
                isUploadingFiles={isUploadingFiles}
                isMobile={isMobile}
                forceWebSearch={forceWebSearch}
                smartWebSearch={user?.allow_smart_web_search ?? false}
                onAttachClick={handleAttachClick}
                onWebSearchToggle={
                  onToggleWebSearch ? handleWebSearchToggle : undefined
                }
                datagouvEnabled={datagouvEnabled}
                forceDatagouv={forceDatagouv}
                onDatagouvToggle={
                  onToggleDatagouv ? handleDatagouvToggle : undefined
                }
                onModelSelect={onModelSelect}
                selectedModel={selectedModel || null}
                status={status}
                inputHasContent={Boolean(input?.trim())}
                sendDisabled={
                  cooldownRemaining > 0 || voicePrompt.state === 'transcribing'
                }
                canSendAfterError={errorType === 'request_too_large'}
                onStop={onStop}
                voicePrompt={
                  voicePromptEnabled ? (
                    <VoicePromptButton
                      disabled={isInputDisabled}
                      onStart={() => {
                        sendTranscriptRef.current = false;
                        void voicePrompt.start();
                      }}
                    />
                  ) : undefined
                }
                recordingBar={
                  voicePrompt.state === 'idle' ? undefined : (
                    <VoicePromptBar
                      state={voicePrompt.state}
                      elapsedSeconds={voicePrompt.elapsedSeconds}
                      maxDurationSeconds={voicePromptMaxDuration}
                      getVolume={voicePrompt.getVolume}
                      onConfirm={voicePrompt.stop}
                      onCancel={voicePrompt.cancel}
                    />
                  )
                }
              />
            </Box>
          </Box>
        </form>
        {isDesktop && (
          <Box>
            <Text
              $textAlign="center"
              $size="xs"
              $color="var(--c--contextuals--content--semantic--neutral--tertiary)"
            >
              {t(
                'The Assistant can make mistakes. Please verify any important information.',
              )}
            </Text>
          </Box>
        )}
      </Box>
    </>
  );
};

export const InputChat = React.memo(InputChatComponent);
