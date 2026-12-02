import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import i18n from 'i18next';
import type { Mock } from 'vitest';

import { AppWrapper } from '@/tests/utils';

import { ConfigProvider } from '../ConfigProvider';
import { useConfig } from '../api/useConfig';

vi.mock('../api/useConfig', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api/useConfig')>()),
  useConfig: vi.fn(),
}));

vi.mock('@/features/auth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/auth')>()),
  useAuthQuery: vi.fn(() => ({ data: undefined })),
}));

const mockUseConfig = useConfig as Mock;

const makeConfig = (overrides: Record<string, unknown> = {}) => ({
  data: {
    LANGUAGES: [
      ['en-us', 'English'],
      ['fr-fr', 'Français'],
      ['de-de', 'Deutsch'],
    ],
    LANGUAGE_CODE: 'en-us',
    ...overrides,
  },
});

describe('ConfigProvider - initial language', () => {
  beforeEach(() => {
    mockUseConfig.mockReset();
  });

  // First-time visitors have no saved preference: the UI must follow the
  // browser-detected language (resolved by i18next), not the instance's
  // LANGUAGE_CODE, which defaults to Django's "en-us".
  it('keeps the browser-detected language over the instance LANGUAGE_CODE', async () => {
    await i18n.changeLanguage('fr');
    mockUseConfig.mockReturnValue(makeConfig({ LANGUAGE_CODE: 'en-us' }));

    render(<ConfigProvider>app</ConfigProvider>, { wrapper: AppWrapper });

    await waitFor(() => expect(i18n.resolvedLanguage).toBe('fr'));
  });

  it('follows a non-French browser language over the instance default', async () => {
    i18n.addResourceBundle('zz', 'translation', { probe: 'probe' }, true, true);
    await i18n.changeLanguage('zz');
    const changeLanguageSpy = vi.spyOn(i18n, 'changeLanguage');
    mockUseConfig.mockReturnValue(makeConfig({ LANGUAGE_CODE: 'fr-fr' }));

    render(<ConfigProvider>app</ConfigProvider>, { wrapper: AppWrapper });

    await waitFor(() => expect(i18n.resolvedLanguage).toBe('zz'));
    // The instance default must never pull the UI away from the browser.
    expect(changeLanguageSpy).not.toHaveBeenCalledWith('fr');
    changeLanguageSpy.mockRestore();
    i18n.removeResourceBundle('zz', 'translation');
  });
});

it('offers a retry after the startup configuration request fails', async () => {
  await i18n.changeLanguage('en');
  const refetch = vi.fn();
  mockUseConfig.mockReturnValue({
    isError: true,
    isFetching: false,
    refetch,
  });
  const { rerender } = render(<ConfigProvider>app</ConfigProvider>, {
    wrapper: AppWrapper,
  });

  expect(screen.getByRole('alert')).toHaveTextContent(
    'Failed to load configuration.',
  );
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(refetch).toHaveBeenCalledOnce();

  mockUseConfig.mockReturnValue(makeConfig());
  rerender(<ConfigProvider>app</ConfigProvider>);
  expect(screen.getByText('app')).toBeInTheDocument();
});
