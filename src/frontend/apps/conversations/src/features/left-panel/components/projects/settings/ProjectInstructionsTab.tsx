import { TextArea } from '@gouvfr-lasuite/ui-components';
import { useTranslation } from 'react-i18next';
import { css } from 'styled-components';

import { Box } from '@/components';

// cf. backend ChatProjectSerializer.LLM_INSTRUCTIONS_MAX_LENGTH
const INSTRUCTIONS_MAX_LENGTH = 4000;

// Read-only and not disabled, which would block scrolling long instructions.
// The library has no read-only style: grey it with its own tokens
const readOnlyCss = css`
  .c__textarea__wrapper,
  .c__textarea__wrapper .c__textarea {
    background-color: var(--c--contextuals--background--surface--secondary);
  }

  .c__textarea__wrapper .c__textarea {
    color: var(--c--components--forms-textarea--value-color--disabled);
  }
`;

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
    <Box $direction="column" $css={canEdit ? undefined : readOnlyCss}>
      <TextArea
        aria-label={t('Instructions (experimental)')}
        rows={10}
        maxLength={INSTRUCTIONS_MAX_LENGTH}
        value={value}
        readOnly={!canEdit}
        onChange={(e: React.ChangeEvent<HTMLTextAreaElement>) =>
          onChange(e.target.value)
        }
        placeholder={t('Example: Be concise and maintain a professional tone.')}
      />
    </Box>
  );
};
