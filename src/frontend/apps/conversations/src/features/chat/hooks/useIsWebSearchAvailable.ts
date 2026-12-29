import { useFeatureEnabled } from '@/core';
import { useLLMConfiguration } from '@/features/chat/api/useLLMConfiguration';

/**
 * Whether at least one active model can search the web, `undefined` while the
 * models are loading. The selected model may still be one that cannot.
 */
export const useIsWebSearchAvailable = (): boolean | undefined => {
  const isFeatureEnabled = useFeatureEnabled('web-search');
  const { data: llmConfig } = useLLMConfiguration();

  if (!isFeatureEnabled) {
    return false;
  }
  return llmConfig?.models.some(
    (model) => model.is_active !== false && model.supports_web_search,
  );
};
