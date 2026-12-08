import { TextArea } from '@gouvfr-lasuite/cunningham-react';
import { useTranslation } from 'react-i18next';

import { Box } from '@/components';

// cf. backend ChatProjectSerializer.LLM_INSTRUCTIONS_MAX_LENGTH
const INSTRUCTIONS_MAX_LENGTH = 4000;

interface ProjectInstructionsTabProps {
  value: string;
  onChange: (value: string) => void;
  canEdit: boolean;
}

export const ProjectInstructionsTab = ({
  value,
  onChange,
  canEdit,
}: ProjectInstructionsTabProps) => {
  const { t } = useTranslation();

  return (
    <Box $direction="column">
      <TextArea
        aria-label={t('Instructions (experimental)')}
        rows={10}
        maxLength={INSTRUCTIONS_MAX_LENGTH}
        value={value}
        disabled={!canEdit}
        onChange={(e: React.ChangeEvent<HTMLTextAreaElement>) =>
          onChange(e.target.value)
        }
        placeholder={t('Example: Be concise and maintain a professional tone.')}
      />
    </Box>
  );
};
