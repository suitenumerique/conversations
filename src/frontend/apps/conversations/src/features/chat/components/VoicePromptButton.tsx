import { Button } from '@gouvfr-lasuite/ui-components';
import { Mic } from '@gouvfr-lasuite/ui-components/icons';
import { useTranslation } from 'react-i18next';

import { Icon } from '@/components';

interface VoicePromptButtonProps {
  disabled?: boolean;
  onStart: () => void;
}

export const VoicePromptButton = ({
  disabled = false,
  onStart,
}: VoicePromptButtonProps) => {
  const { t } = useTranslation();

  return (
    <Button
      size="small"
      type="button"
      color="neutral"
      variant="tertiary"
      className="c__button--neutral c__button--mic"
      disabled={disabled}
      aria-label={t('Dictate your message')}
      icon={
        <Icon icon={Mic} $size="18px" $theme="neutral" $variation="tertiary" />
      }
      onClick={onStart}
    />
  );
};
