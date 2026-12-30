import { Button, ButtonElement } from '@gouvfr-lasuite/ui-components';
import {
  Checkmark2,
  ChevronDown,
  ChevronUp,
} from '@gouvfr-lasuite/ui-components/icons';
import React, { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { Box, Icon, Text } from '@/components';
import {
  LLMModel,
  useLLMConfiguration,
} from '@/features/chat/api/useLLMConfiguration';

interface ModelSelectorProps {
  selectedModel: LLMModel | null;
  onModelSelect: (model: LLMModel) => void;
}

export const ModelSelector = ({
  selectedModel,
  onModelSelect,
}: ModelSelectorProps) => {
  const { t } = useTranslation();
  const { data: llmConfig, isLoading } = useLLMConfiguration();
  const [isOpen, setIsOpen] = useState(false);
  const buttonRef = useRef<ButtonElement>(null);
  const currentRowRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (isOpen) {
      currentRowRef.current?.focus();
    }
  }, [isOpen]);

  const close = () => {
    setIsOpen(false);
    buttonRef.current?.focus();
  };

  if (isLoading || !llmConfig?.models) {
    return null;
  }

  const activeModels = llmConfig.models.filter(
    (model) => model.is_active !== false,
  );

  if (activeModels.length <= 1) {
    return null;
  }

  const defaultModel = activeModels.find((model) => model.is_default);
  const currentModel = selectedModel || defaultModel;

  const getModelIcon = (
    model: LLMModel,
    size: 'small' | 'medium' = 'small',
  ) => {
    const iconSize = size === 'small' ? '16px' : '24px';

    if (model.icon) {
      return (
        <Box
          $radius="sm"
          $css={`
            width: ${iconSize};
            height: ${iconSize};
            overflow: hidden;
            display: flex;
            align-items: center;
            justify-content: center;
            position: relative;
          `}
        >
          <img
            src={`${model.icon}`}
            alt={model.human_readable_name}
            // Reproduces next/image's `fill`: cover the positioned parent.
            style={{
              position: 'absolute',
              inset: 0,
              width: '100%',
              height: '100%',
              objectFit: 'cover',
            }}
          />
        </Box>
      );
    }

    return (
      <Box
        $css={`
          width: ${iconSize};
          height: ${iconSize};
          display: flex;
          align-items: center;
          justify-content: center;
          font-size: ${size === 'small' ? '12px' : '25px'};
        `}
      >
        🤖
      </Box>
    );
  };

  return (
    <Box
      $position="relative"
      $css={`
        display: inline-block;
        z-index: ${isOpen ? 1000 : 'auto'};
      `}
    >
      <Box
        $css={`
          .model-selector-button {
            transition: all 0.2s ease;
            padding-right: 0 !important;
          }
        `}
      >
        <Button
          ref={buttonRef}
          size="nano"
          type="button"
          color="neutral"
          variant="tertiary"
          onClick={() => setIsOpen(!isOpen)}
          aria-label={t('Select model')}
          className="c__button--neutral model-selector-button"
          icon={
            <Box $css="display: flex; align-items: center;">
              {currentModel && getModelIcon(currentModel, 'small')}
            </Box>
          }
        >
          <Icon
            icon={isOpen ? ChevronUp : ChevronDown}
            $theme="greyscale"
            $variation="600"
            $size="18px"
          />
        </Button>
      </Box>

      {isOpen && (
        <>
          {/* Backdrop to close dropdown when clicking outside */}
          <Box
            $css={`
              position: fixed;
              top: 0;
              left: 0;
              right: 0;
              bottom: 0;
              z-index: 999;
            `}
            onClick={close}
            onKeyDown={(e: React.KeyboardEvent) => {
              if (e.key === 'Escape') {
                close();
              }
            }}
            role="button"
            tabIndex={0}
            aria-label={t('Close model selector')}
          />

          <Box
            $css={`
              position: absolute;
              bottom: 100%;
              right: -30px;
              width: 300px;
              background: var(--c--contextuals--background--surface--tertiary);
              border: 1px solid var(--c--contextuals--background--surface--secondary);
              border-radius: 4px;
              box-shadow: 0 0 6px 0 rgba(0, 0, 145, 0.10);
              z-index: 1000;
              margin-bottom: 8px;
              max-height: 320px;
              overflow-y: auto;
              overflow-x: hidden;
              justify-content: space-between;
    
              /* Custom scrollbar */
              &::-webkit-scrollbar {
                width: 6px;
              }
              &::-webkit-scrollbar-track {
                background: transparent;
              }
              &::-webkit-scrollbar-thumb {
                background: var(--c--contextuals--background--surface--secondary);
                border-radius: 3px;
              }
              &::-webkit-scrollbar-thumb:hover {
                background: var(--c--contextuals--background--surface--secondary);
              }
            `}
          >
            {activeModels.map((model) => {
              const isCurrent = currentModel?.hrid === model.hrid;

              return (
                <Box
                  key={model.hrid}
                  ref={isCurrent ? currentRowRef : undefined}
                  $css={`
                  padding: 8px 16px;
                  cursor: pointer;
                  display: flex;
                  align-items: center;
                  justify-content: space-between;
                  transition: all 0.2s ease;
                  position: relative;

                  ${
                    isCurrent
                      ? `
                    background-color: var(--c--contextuals--background--semantic--brand--tertiary);
                    box-shadow: inset 0 0 0 2px var(--c--contextuals--border--semantic--brand--primary);
                    border-radius: 4px;
                  `
                      : `
                    &:hover {
                      background-color: var(--c--contextuals--background--surface--secondary);
                    }
                  `
                  }
                `}
                  onClick={() => {
                    onModelSelect(model);
                    close();
                  }}
                  onKeyDown={(e: React.KeyboardEvent) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onModelSelect(model);
                      close();
                    } else if (e.key === 'Escape') {
                      close();
                    }
                  }}
                  role="button"
                  aria-current={isCurrent ? 'true' : undefined}
                  tabIndex={0}
                  aria-label={`${t('Select')} ${model.human_readable_name}`}
                >
                  <Box
                    $align="center"
                    $direction="row"
                    $gap="1rem"
                    $width="100%"
                  >
                    {getModelIcon(model, 'medium')}
                    <Box $css="display: flex; flex-direction: column; gap: 2px; flex: 1;">
                      <Box
                        $direction="row"
                        $css="display: flex; align-items: center; justify-content: space-between; gap: 16px;"
                      >
                        <Text
                          $theme="neutral"
                          $variation="primary"
                          $weight="500"
                          $size="s"
                        >
                          {model.human_readable_name}
                        </Text>
                        {model.is_default && (
                          <Box>
                            <Text
                              $theme="neutral"
                              $variation="tertiary"
                              $size="xs"
                              $weight="400"
                            >
                              {t('Default')}
                            </Text>
                          </Box>
                        )}
                      </Box>
                    </Box>
                    {isCurrent && (
                      <Icon
                        icon={Checkmark2}
                        $size="20px"
                        $theme="brand"
                        $variation="secondary"
                        aria-hidden="true"
                        data-testid="model-selected-icon"
                      />
                    )}
                  </Box>
                </Box>
              );
            })}
          </Box>
        </>
      )}
    </Box>
  );
};
