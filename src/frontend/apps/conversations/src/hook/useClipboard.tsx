import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';

import { useToast } from '@/components';

export const useClipboard = () => {
  const { showToast } = useToast();
  const { t } = useTranslation();

  return useCallback(
    (text: string, successMessage?: string, errorMessage?: string) => {
      const failed = () =>
        showToast(
          'error',
          errorMessage ?? t('Failed to copy'),
          'content_copy',
          3000,
        );
      try {
        void navigator.clipboard.writeText(text).then(() => {
          showToast(
            'success',
            successMessage ?? t('Copied'),
            'content_copy',
            3000,
          );
        }, failed);
      } catch {
        failed();
      }
    },
    [t, showToast],
  );
};
