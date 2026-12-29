import {
  Button,
  DropdownMenu,
  type DropdownMenuItem,
} from '@gouvfr-lasuite/ui-components';
import { Globe, Plus, Upload } from '@gouvfr-lasuite/ui-components/icons';
import { type ReactNode, memo, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

import DatagouvIcon from '@/assets/icons/uikit-custom/datagouv.svg?react';
import { Box, Icon, Text } from '@/components';
import { useCunninghamTheme } from '@/cunningham';
import { LLMModel } from '@/features/chat/api/useLLMConfiguration';

import { ModelSelector } from './ModelSelector';
import { SendButton } from './SendButton';

interface InputChatActionsProps {
  /** Whether file upload feature is enabled */
  fileUploadEnabled: boolean;
  /** Whether web search feature is enabled */
  webSearchEnabled: boolean;
  /** Why the model cannot search the web - if set, the button is greyed out */
  webSearchUnsupportedReason?: string;
  /** Whether files are currently being uploaded */
  isUploadingFiles: boolean;
  /** Whether the device is mobile */
  isMobile: boolean;
  /** Whether web search is forced/active */
  forceWebSearch: boolean;
  /** Whether the user lets the assistant decide when to search the web */
  smartWebSearch: boolean;
  /** Whether the DataGouv connector is available to this user */
  datagouvEnabled: boolean;
  /** Whether the DataGouv connector is forced for the next message */
  forceDatagouv: boolean;
  /** Handler for attach button click */
  onAttachClick: () => void;
  /** Handler for web search toggle - if undefined, button is hidden */
  onWebSearchToggle?: () => void;
  /** Handler for the DataGouv toggle - if undefined, option is hidden */
  onDatagouvToggle?: () => void;
  /** Handler for model selection - if undefined, selector is hidden */
  onModelSelect?: (model: LLMModel) => void;
  /** Currently selected model */
  selectedModel: LLMModel | null;
  /** Current chat status */
  status: string | null;
  /** Whether input has content (for send button) */
  inputHasContent: boolean;
  /** Whether sending is blocked (e.g. during an inference-load cooldown) */
  sendDisabled?: boolean;
  /** The last send failed, but in a way a new send can fix */
  canSendAfterError?: boolean;
  /** Handler for stop button */
  onStop?: () => void;
  /** Voice prompt control, rendered next to the send button - hidden if undefined */
  voicePrompt?: ReactNode;
  /** Voice prompt recording bar - when set, it replaces every action of the row but Send/Stop */
  recordingBar?: ReactNode;
}

const STYLES = {
  actionsGap: { bottom: 'base' },
  horizontalPadding: { horizontal: 'base' },
  horizontalPaddingXs: { horizontal: 'xs' },
} as const;

const ACTIONS_OPACITY_CSS = 'opacity: 1;';

const ACTIVE_CHIP_CSS = `
  .research-web-chip,
  .datagouv-chip {
    background-color: var(--c--contextuals--background--semantic--brand--secondary) !important;
    color: var(--c--contextuals--content--semantic--brand--secondary) !important;
  }
`;

const UNSUPPORTED_CHIP_CSS = `
  .research-web-chip {
    cursor: not-allowed;
    opacity: 0.5;
  }
`;

/**
 * Action buttons for the chat input.
 * Includes: Attach/DataGouv dropdown, Web search toggle, Model selector, Send button.
 *
 * Memoized to prevent re-renders when parent updates but props haven't changed.
 */
export const InputChatActions = memo(
  ({
    fileUploadEnabled,
    webSearchEnabled,
    webSearchUnsupportedReason,
    isUploadingFiles,
    isMobile,
    forceWebSearch,
    smartWebSearch,
    datagouvEnabled,
    forceDatagouv,
    onAttachClick,
    onWebSearchToggle,
    onDatagouvToggle,
    onModelSelect,
    selectedModel,
    status,
    inputHasContent,
    sendDisabled = false,
    canSendAfterError = false,
    onStop,
    voicePrompt,
    recordingBar,
  }: InputChatActionsProps) => {
    const { t } = useTranslation();
    const { spacingsTokens } = useCunninghamTheme();
    const [isMenuOpen, setIsMenuOpen] = useState(false);
    // Not forced, but the assistant can still search: the button must not
    // look off.
    const webSearchSupported = !webSearchUnsupportedReason;
    const isWebSearchForced = webSearchSupported && forceWebSearch;
    const isWebSearchAuto =
      webSearchSupported && smartWebSearch && !forceWebSearch;
    const webSearchTheme =
      isWebSearchForced || isWebSearchAuto ? 'brand' : 'neutral';
    const webSearchLabel = isWebSearchAuto
      ? t('Web search: auto')
      : t('Research on the web');
    const webSearchMobileLabel = isWebSearchAuto ? t('Web: auto') : t('Web');
    let webSearchTitle: string | undefined;
    if (!webSearchSupported) {
      webSearchTitle = webSearchUnsupportedReason;
    } else if (isWebSearchAuto) {
      webSearchTitle = t(
        'The assistant decides when to search the web. Click to search for every message.',
      );
    }

    let webSearchChipCss: string | undefined;
    if (!webSearchSupported) {
      webSearchChipCss = UNSUPPORTED_CHIP_CSS;
    } else if (isWebSearchForced) {
      webSearchChipCss = ACTIVE_CHIP_CSS;
    }

    const options: DropdownMenuItem[] = useMemo(() => {
      const items: DropdownMenuItem[] = [
        {
          label: t('Attach file'),
          icon: <Icon icon={Upload} $theme="neutral" $variation="tertiary" />,
          isDisabled: !fileUploadEnabled || isUploadingFiles,
          callback: onAttachClick,
        },
      ];

      // Hidden outside the beta cohort: no option, no way to force it.
      if (datagouvEnabled && onDatagouvToggle) {
        items.push(
          { type: 'separator' },
          {
            label: 'DataGouv',
            // Same 24px slot as the Material glyphs above, so labels align.
            icon: (
              <Box
                $width="24px"
                $align="center"
                $justify="center"
                $theme="neutral"
                $variation="tertiary"
              >
                <DatagouvIcon width={16} height={16} />
              </Box>
            ),
            isChecked: forceDatagouv,
            isDisabled: isUploadingFiles,
            callback: onDatagouvToggle,
          },
        );
      }

      return items;
    }, [
      t,
      fileUploadEnabled,
      isUploadingFiles,
      onAttachClick,
      datagouvEnabled,
      onDatagouvToggle,
      forceDatagouv,
    ]);

    if (recordingBar) {
      return (
        <Box
          $direction="row"
          $padding={STYLES.actionsGap}
          $align="center"
          $css={ACTIONS_OPACITY_CSS}
        >
          {recordingBar}
          {/* Sends the dictation, or stops a reply that is still streaming. */}
          <Box $padding={STYLES.horizontalPadding}>
            <SendButton
              status={status}
              disabled={isUploadingFiles || sendDisabled}
              canSendAfterError={canSendAfterError}
              onClick={onStop}
            />
          </Box>
        </Box>
      );
    }

    return (
      <Box
        $direction="row"
        $gap={spacingsTokens.sm}
        $padding={STYLES.actionsGap}
        $align="center"
        $justify="space-between"
        $css={ACTIONS_OPACITY_CSS}
      >
        {/* Left side: Menu + active chips */}
        <Box
          $flex="1"
          $direction="row"
          $align="center"
          $padding={STYLES.horizontalPadding}
          $gap={spacingsTokens.sm}
        >
          <Box $shrink="0">
            <DropdownMenu
              options={options}
              isOpen={isMenuOpen}
              onOpenChange={setIsMenuOpen}
            >
              <Button
                size="nano"
                type="button"
                color="neutral"
                className="c__button--neutral"
                variant="tertiary"
                disabled={isUploadingFiles}
                onClick={() => setIsMenuOpen((prev) => !prev)}
                aria-label={t('Open input actions menu')}
                aria-haspopup="menu"
                aria-expanded={isMenuOpen}
                icon={
                  <Icon $theme="neutral" $variation="tertiary" icon={Plus} />
                }
              />
            </DropdownMenu>
          </Box>

          {/* Always visible, not in the menu: users must see that web search
              is off to know they can turn it on. */}
          {webSearchEnabled && onWebSearchToggle && (
            <Box $css={webSearchChipCss} $shrink="0">
              <Button
                size="nano"
                color={webSearchTheme}
                variant="tertiary"
                type="button"
                disabled={isUploadingFiles}
                onClick={onWebSearchToggle}
                aria-label={webSearchLabel}
                title={webSearchTitle}
                aria-pressed={isWebSearchForced}
                // Not `disabled`: that would block focus and the tooltip.
                aria-disabled={!webSearchSupported || undefined}
                className="c__button--neutral research-web-chip"
                icon={
                  <Icon
                    icon={Globe}
                    $theme={webSearchTheme}
                    $variation="tertiary"
                  />
                }
              >
                <Text $theme={webSearchTheme} $variation="tertiary">
                  {isMobile ? webSearchMobileLabel : webSearchLabel}
                </Text>
              </Button>
            </Box>
          )}

          {forceDatagouv && datagouvEnabled && onDatagouvToggle && (
            <Box $css={ACTIVE_CHIP_CSS} $shrink="0">
              <Button
                size="nano"
                color="brand"
                variant="tertiary"
                type="button"
                disabled={isUploadingFiles}
                onClick={onDatagouvToggle}
                aria-label="DataGouv"
                aria-pressed={true}
                className="c__button--neutral datagouv-chip"
                icon={<DatagouvIcon width={16} height={16} />}
              >
                <Text $theme="brand" $variation="tertiary">
                  {isMobile ? 'Data' : 'DataGouv'}
                </Text>
              </Button>
            </Box>
          )}
        </Box>

        {/* Right side: Model selector + Send */}
        <Box
          $direction="row"
          $align="center"
          $padding={STYLES.horizontalPadding}
          $gap={spacingsTokens.xs}
        >
          {onModelSelect && (
            <Box $padding={STYLES.horizontalPaddingXs}>
              <ModelSelector
                selectedModel={selectedModel}
                onModelSelect={onModelSelect}
              />
            </Box>
          )}

          {voicePrompt}

          <SendButton
            status={status}
            disabled={!inputHasContent || isUploadingFiles || sendDisabled}
            canSendAfterError={canSendAfterError}
            onClick={onStop}
          />
        </Box>
      </Box>
    );
  },
);

InputChatActions.displayName = 'InputChatActions';
