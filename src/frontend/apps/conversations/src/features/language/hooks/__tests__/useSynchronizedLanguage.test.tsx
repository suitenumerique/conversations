import { act, renderHook } from '@testing-library/react';
import type { Mock } from 'vitest';

import { useUserUpdate } from '@/core/api/useUserUpdate';
import { useConfig } from '@/core/config/api/useConfig';
import type { User } from '@/features/auth';
import i18n from '@/i18n/initI18n';
import { AppWrapper } from '@/tests/utils';

import { useSynchronizedLanguage } from '../useSynchronizedLanguage';

vi.mock('@/core/config/api/useConfig', () => ({
  useConfig: vi.fn(),
}));

vi.mock('@/core/api/useUserUpdate', () => ({
  useUserUpdate: vi.fn(),
}));

const mockUseConfig = useConfig as Mock;
const mockUseUserUpdate = useUserUpdate as Mock;

const updateUser = vi.fn();

const makeConfig = (languages: [string, string][]) => ({
  data: {
    LANGUAGES: languages,
    LANGUAGE_CODE: 'en-us',
  },
});

const makeUser = (language: string) => ({ id: 'user-1', language }) as User;

const renderLanguage = () =>
  renderHook(() => useSynchronizedLanguage(), { wrapper: AppWrapper });

describe('useSynchronizedLanguage', () => {
  beforeEach(async () => {
    updateUser.mockReset();
    updateUser.mockResolvedValue({});
    mockUseUserUpdate.mockReturnValue({ mutateAsync: updateUser });
    mockUseConfig.mockReturnValue(
      makeConfig([
        ['en-us', 'English'],
        ['fr-fr', 'Français'],
      ]),
    );
    await i18n.changeLanguage('fr');
  });

  it('leaves the UI and the saved language unchanged when nothing matches', async () => {
    const { result } = renderLanguage();
    const user = makeUser('fr-fr');

    await act(async () => {
      await result.current.changeLanguageSynchronized('es-es', user);
    });

    expect(updateUser).not.toHaveBeenCalled();
    expect(i18n.resolvedLanguage).toBe('fr');
  });

  it('does not apply a language whose frontend bundle is empty', async () => {
    const { result } = renderLanguage();
    const user = makeUser('fr-fr');

    await act(async () => {
      await result.current.changeLanguageSynchronized('de-de', user);
    });

    expect(updateUser).not.toHaveBeenCalled();
    expect(i18n.resolvedLanguage).toBe('fr');
  });

  it('switches both the UI and the saved language when the language matches', async () => {
    mockUseConfig.mockReturnValue(
      makeConfig([
        ['en-us', 'English'],
        ['nl-nl', 'Nederlands'],
      ]),
    );
    const { result } = renderLanguage();
    const user = makeUser('en-us');

    await act(async () => {
      await result.current.changeLanguageSynchronized('nl-nl', user);
    });

    expect(updateUser).toHaveBeenCalledWith({
      id: 'user-1',
      language: 'nl-nl',
    });
    expect(i18n.resolvedLanguage).toBe('nl');
  });
});
