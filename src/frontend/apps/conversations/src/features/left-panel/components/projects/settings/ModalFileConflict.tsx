import { Button, Modal, ModalSize } from '@gouvfr-lasuite/cunningham-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { Box, Text } from '@/components';

import { ConflictChoice } from './useProjectFileUploads';

interface ChoiceProps {
  label: string;
  checked: boolean;
  onSelect: () => void;
}

const Choice = ({ label, checked, onSelect }: ChoiceProps) => (
  <Box
    $direction="row"
    $align="center"
    $gap="12px"
    $css="cursor: pointer;"
    role="radio"
    aria-checked={checked}
    tabIndex={0}
    onClick={onSelect}
    onKeyDown={(e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        onSelect();
      }
    }}
  >
    <input type="radio" checked={checked} readOnly tabIndex={-1} />
    <Text $size="sm">{label}</Text>
  </Box>
);

interface ModalFileConflictProps {
  onResolve: (choice: ConflictChoice) => void;
}

/** Asks what to do with a file whose name or content is already in the project. */
export const ModalFileConflict = ({ onResolve }: ModalFileConflictProps) => {
  const { t } = useTranslation();
  const [choice, setChoice] = useState<'replace' | 'keep'>('replace');

  return (
    <Modal
      isOpen
      closeOnClickOutside
      onClose={() => onResolve('cancel')}
      aria-label={t('File already exists')}
      size={ModalSize.SMALL}
      rightActions={
        <>
          <Button
            color="brand"
            variant="bordered"
            onClick={() => onResolve('cancel')}
          >
            {t('Cancel')}
          </Button>
          <Button
            color="brand"
            variant="primary"
            onClick={() => onResolve(choice)}
          >
            {t('Import')}
          </Button>
        </>
      }
      title={
        <Box $direction="column" $gap="4px">
          <Text $size="h6" as="h6" $margin={{ all: '0' }} $variation="1000">
            {t('File already exists')}
          </Text>
          <Text $size="sm" $theme="neutral" $variation="secondary">
            {t('How would you like to proceed?')}
          </Text>
        </Box>
      }
    >
      <Box
        $direction="column"
        $gap="16px"
        $padding={{ vertical: 'sm' }}
        role="radiogroup"
      >
        <Choice
          label={t('Replace existing file')}
          checked={choice === 'replace'}
          onSelect={() => setChoice('replace')}
        />
        <Choice
          label={t('Keep both files')}
          checked={choice === 'keep'}
          onSelect={() => setChoice('keep')}
        />
      </Box>
    </Modal>
  );
};
