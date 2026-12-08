import { Button, Input } from '@gouvfr-lasuite/cunningham-react';
import { useTranslation } from 'react-i18next';
import { css } from 'styled-components';

import { Box, DropButton, Icon, Text } from '@/components';
import { useCunninghamTheme } from '@/cunningham';

import { ModalIconColorPicker } from '../ModalIconColorPicker';
import { PROJECT_COLORS, PROJECT_ICONS } from '../project-constants';

import { GeneralDraft } from './useProjectSettingsSave';

const avatarCss = css`
  width: 42px;
  height: 42px;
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
    $gap="base"
    $margin={{ top: 'base' }}
  >
    <Box $gap="2xs">
      <Text $size="md" $weight="500" $theme="neutral" $variation="850">
        {title}
      </Text>
      <Text $size="sm" $theme="neutral" $variation="secondary">
        {description}
      </Text>
    </Box>
    {action}
  </Box>
);

interface ProjectGeneralTabProps {
  draft: GeneralDraft;
  onChange: (draft: GeneralDraft) => void;
  canEdit: boolean;
  canDelete: boolean;
  canLeave: boolean;
  onDelete: () => void;
  onLeave: () => void;
}

export const ProjectGeneralTab = ({
  draft,
  onChange,
  canEdit,
  canDelete,
  canLeave,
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
        <Box $direction="row" $align="top" $gap="8px" $height="42px">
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
          <Box $width="100%" $height="40px">
            <Input
              type="text"
              aria-label={t('Project name')}
              maxLength={100}
              value={draft.title}
              fullWidth
              placeholder={t('Project name')}
              disabled={!canEdit}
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
          description={t(
            'After you leave, you will find your chats from this project under Your chats.',
          )}
          action={
            <Button
              color="warning"
              variant="bordered"
              size="small"
              icon={<Icon iconName="logout" $size="18px" />}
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
          description={t(
            'This will permanently delete the project, its instructions, and its files. Everyone will find their own chats under Your chats.',
          )}
          action={
            <Button
              color="error"
              variant="bordered"
              size="small"
              icon={<Icon iconName="delete" $size="18px" />}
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
