import { Button, Input } from '@gouvfr-lasuite/ui-components';
import { Leave, Trash } from '@gouvfr-lasuite/ui-components/icons';
import { Trans, useTranslation } from 'react-i18next';
import { css } from 'styled-components';

import { Box, DropButton, Text } from '@/components';
import { useCunninghamTheme } from '@/cunningham';

import { ModalIconColorPicker } from '../ModalIconColorPicker';
import { PROJECT_COLORS, PROJECT_ICONS } from '../project-constants';

import { GeneralDraft } from './useProjectSettingsSave';

// Same height as the classic input next to it (2.75rem)
const avatarCss = css`
  width: 2.75rem;
  height: 2.75rem;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--c--contextuals--border--semantic--neutral--tertiary);
  border-radius: 4px;
  background-color: transparent;
  flex-shrink: 0;
`;

interface SettingsActionRowProps {
  title: string;
  description: React.ReactNode;
  action: React.ReactNode;
}

const SettingsActionRow = ({
  title,
  description,
  action,
}: SettingsActionRowProps) => (
  <Box
    $direction="row"
    $justify="space-between"
    $align="center"
    $gap="lg"
    $margin={{ top: 'md' }}
  >
    {/* About the line length of the mockup, whatever the modal width */}
    <Box $gap="2xs" $maxWidth="50ch">
      <Text $size="md" $weight="500" $theme="neutral" $variation="850">
        {title}
      </Text>
      {/* Block, not the default flex: the bold words stay inline */}
      <Text $size="sm" $theme="neutral" $variation="secondary" $display="block">
        {description}
      </Text>
    </Box>
    {action}
  </Box>
);

interface ProjectGeneralTabProps {
  draft: GeneralDraft;
  onChange: (draft: GeneralDraft) => void;
  /** Enter in the name. */
  onSubmit: () => void;
  canEdit: boolean;
  /** Focus the name, for a project being created. */
  focusName?: boolean;
  canDelete: boolean;
  canLeave: boolean;
  /** Files are uploading: the project cannot be left or deleted meanwhile. */
  isUploading: boolean;
  onDelete: () => void;
  onLeave: () => void;
}

export const ProjectGeneralTab = ({
  draft,
  onChange,
  onSubmit,
  canEdit,
  focusName = false,
  canDelete,
  canLeave,
  isUploading,
  onDelete,
  onLeave,
}: ProjectGeneralTabProps) => {
  const { t } = useTranslation();
  const { colorsTokens } = useCunninghamTheme();

  const IconComp = PROJECT_ICONS[draft.icon] ?? PROJECT_ICONS.folder;
  const colorToken = PROJECT_COLORS[draft.color];
  const iconColor = colorToken
    ? (colorsTokens[colorToken as keyof typeof colorsTokens] ?? undefined)
    : undefined;
  const avatar = (
    <Box $css={avatarCss} style={{ color: iconColor }}>
      <IconComp width={24} height={24} style={{ fill: 'currentColor' }} />
    </Box>
  );

  return (
    <Box $direction="column">
      <Box $direction="column" $gap="8px">
        <Text $size="md" $weight="500" $theme="neutral" $variation="850">
          {t('Name and icon')}
        </Text>
        <Box $direction="row" $align="center" $gap="8px">
          {canEdit ? (
            <DropButton
              button={avatar}
              buttonCss={css`
                cursor: pointer;
              `}
              label={t('Choose icon and color')}
            >
              <ModalIconColorPicker
                icon={draft.icon}
                color={draft.color}
                onIconChange={(icon) => onChange({ ...draft, icon })}
                onColorChange={(color) => onChange({ ...draft, color })}
              />
            </DropButton>
          ) : (
            avatar
          )}
          {/* Only the name: the buttons of the tab must not submit */}
          <Box
            as="form"
            onSubmit={(event: React.FormEvent) => {
              event.preventDefault();
              onSubmit();
            }}
            $width="100%"
            // globals.css zeroes the input padding: restore the library's own
            $css={css`
              .c__input__wrapper {
                padding: 0 0.5rem !important;
              }
            `}
          >
            <Input
              type="text"
              variant="classic"
              aria-label={t('Project name')}
              maxLength={100}
              value={draft.title}
              fullWidth
              placeholder={t('Project name')}
              disabled={!canEdit}
              // eslint-disable-next-line jsx-a11y/no-autofocus
              autoFocus={focusName}
              onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                onChange({ ...draft, title: e.target.value })
              }
            />
          </Box>
        </Box>
      </Box>

      {canLeave && (
        <SettingsActionRow
          title={t('Leave project')}
          description={
            <Trans
              t={t}
              i18nKey="After you leave, you will find your chats from this project under <strong>Your chats</strong>."
              components={{ strong: <strong /> }}
            />
          }
          action={
            <Button
              color="warning"
              variant="bordered"
              size="small"
              icon={<Leave size={18} />}
              disabled={isUploading}
              onClick={onLeave}
            >
              {t('Leave')}
            </Button>
          }
        />
      )}

      {canDelete && (
        <SettingsActionRow
          title={t('Delete project')}
          description={
            <Trans
              t={t}
              i18nKey="This will permanently delete the project, its instructions, and its files. Everyone will find their own chats under <strong>Your chats</strong>."
              components={{ strong: <strong /> }}
            />
          }
          action={
            <Button
              color="error"
              variant="bordered"
              size="small"
              icon={<Trash size={18} />}
              disabled={isUploading}
              onClick={onDelete}
            >
              {t('Delete')}
            </Button>
          }
        />
      )}
    </Box>
  );
};
