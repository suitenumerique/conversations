import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { LLMModel } from '@/features/chat/api/useLLMConfiguration';
import '@/i18n/initI18n';

import { ModelSelector } from '../ModelSelector';

const model = (hrid: string, is_default = false): LLMModel => ({
  hrid,
  human_readable_name: hrid,
  icon: '',
  is_default,
  model_name: hrid,
});
const MODELS = [model('Small', true), model('Medium'), model('Large')];

vi.mock('@/features/chat/api/useLLMConfiguration', () => ({
  useLLMConfiguration: () => ({ data: { models: MODELS }, isLoading: false }),
}));

const open = async () => {
  await userEvent.click(screen.getByRole('button', { name: 'Select model' }));
};

describe('ModelSelector', () => {
  it('focuses the model in use when it opens', async () => {
    render(<ModelSelector selectedModel={MODELS[2]} onModelSelect={vi.fn()} />);

    await open();

    expect(screen.getByRole('button', { name: 'Select Large' })).toHaveFocus();
  });

  it('focuses the default model when none was picked', async () => {
    render(<ModelSelector selectedModel={null} onModelSelect={vi.fn()} />);

    await open();

    expect(screen.getByRole('button', { name: 'Select Small' })).toHaveFocus();
  });

  it('gives the focus back to its button when a model is picked', async () => {
    const onModelSelect = vi.fn();
    render(
      <ModelSelector selectedModel={null} onModelSelect={onModelSelect} />,
    );

    await open();
    await userEvent.tab();
    await userEvent.keyboard('{Enter}');

    expect(onModelSelect).toHaveBeenCalledWith(MODELS[1]);
    expect(screen.getByRole('button', { name: 'Select model' })).toHaveFocus();
  });

  it('closes on Escape and gives the focus back to its button', async () => {
    render(<ModelSelector selectedModel={null} onModelSelect={vi.fn()} />);

    await open();
    await userEvent.keyboard('{Escape}');

    expect(
      screen.queryByRole('button', { name: 'Select Small' }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Select model' })).toHaveFocus();
  });

  it('marks only the model in use as the current one', async () => {
    render(<ModelSelector selectedModel={MODELS[2]} onModelSelect={vi.fn()} />);

    await open();

    const current = screen.getByRole('button', { name: 'Select Large' });
    expect(current).toHaveAttribute('aria-current', 'true');
    expect(within(current).getByTestId('model-selected-icon')).toBeVisible();

    for (const name of ['Select Small', 'Select Medium']) {
      expect(screen.getByRole('button', { name })).not.toHaveAttribute(
        'aria-current',
      );
    }
    expect(screen.getAllByTestId('model-selected-icon')).toHaveLength(1);
  });

  it('marks the default model as the current one when none was picked', async () => {
    render(<ModelSelector selectedModel={null} onModelSelect={vi.fn()} />);

    await open();

    expect(
      screen.getByRole('button', { name: 'Select Small' }),
    ).toHaveAttribute('aria-current', 'true');
  });
});
