import { render, screen } from '@testing-library/react';
import type { Mock } from 'vitest';

import { useConfig } from '@/core';
import { AppWrapper } from '@/tests/utils';

import { LanguagePicker } from '../LanguagePicker';

vi.mock('@gouvfr-lasuite/ui-kit', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@gouvfr-lasuite/ui-kit')>()),
  LanguagePicker: ({
    languages,
  }: {
    languages: { label: string; value: string }[];
  }) => (
    <ul>
      {languages.map(({ label, value }) => (
        <li key={value} data-testid={`language-${value}`}>
          {label}
        </li>
      ))}
    </ul>
  ),
}));

vi.mock('@/core', () => ({
  useConfig: vi.fn(),
}));

vi.mock('@/features/auth/hooks', () => ({
  useAuth: () => ({ user: null }),
}));

vi.mock('@/features/language/hooks/useSynchronizedLanguage', () => ({
  useSynchronizedLanguage: () => ({
    changeLanguageSynchronized: vi.fn(),
  }),
}));

const mockUseConfig = useConfig as Mock;

const makeConfig = (languages: [string, string][]) => ({
  data: {
    LANGUAGES: languages,
    LANGUAGE_CODE: 'en-us',
  },
});

describe('LanguagePicker', () => {
  beforeEach(() => {
    mockUseConfig.mockReset();
  });

  it('offers every configured language that has a frontend bundle', () => {
    mockUseConfig.mockReturnValue(
      makeConfig([
        ['en-us', 'English'],
        ['fr-fr', 'Français'],
        ['nl-nl', 'Nederlands'],
      ]),
    );

    render(<LanguagePicker />, { wrapper: AppWrapper });

    expect(screen.getByTestId('language-en-US')).toHaveTextContent('English');
    expect(screen.getByTestId('language-fr-FR')).toHaveTextContent('Français');
    expect(screen.getByTestId('language-nl-NL')).toHaveTextContent(
      'Nederlands',
    );
  });

  it('falls back to French and English when LANGUAGES is empty', () => {
    mockUseConfig.mockReturnValue(makeConfig([]));

    render(<LanguagePicker />, { wrapper: AppWrapper });

    expect(screen.getByTestId('language-fr-FR')).toBeInTheDocument();
    expect(screen.getByTestId('language-en-US')).toBeInTheDocument();
    expect(screen.queryByTestId('language-nl-NL')).not.toBeInTheDocument();
    expect(screen.queryByTestId('language-de-DE')).not.toBeInTheDocument();
  });

  it('hides configured languages with no frontend translations', () => {
    mockUseConfig.mockReturnValue(
      makeConfig([
        ['en-us', 'English'],
        ['fr-fr', 'Français'],
        ['es-es', 'Español'],
        ['de-de', 'Deutsch'],
      ]),
    );

    render(<LanguagePicker />, { wrapper: AppWrapper });

    expect(screen.getByTestId('language-en-US')).toBeInTheDocument();
    expect(screen.getByTestId('language-fr-FR')).toBeInTheDocument();
    expect(screen.queryByTestId('language-es-ES')).not.toBeInTheDocument();
    expect(screen.queryByTestId('language-de-DE')).not.toBeInTheDocument();
  });
});
