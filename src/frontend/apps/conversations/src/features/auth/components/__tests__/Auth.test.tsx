import { render, screen } from '@testing-library/react';
import fetchMock from 'fetch-mock';
import { PropsWithChildren } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router';

import { AppWrapper } from '@/tests/utils';
import { navigate } from '@/utils/system';

import { PATH_AUTH_LOCAL_STORAGE } from '../../conf';
import { Auth } from '../Auth';

vi.mock('@/utils/system', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/utils/system')>()),
  navigate: vi.fn(),
}));

const API_BASE = 'http://test.jest/api/v1.0/';
const CHAT_PATH = '/chat/1234';

const CONFIG = {
  ENVIRONMENT: 'test',
  FEATURE_FLAGS: {},
  LANGUAGES: [['en-us', 'English']],
  LANGUAGE_CODE: 'en-us',
};

const renderAuth = (path: string) => {
  window.history.replaceState({}, '', path);
  const Wrapper = ({ children }: PropsWithChildren) => (
    <MemoryRouter initialEntries={[path]}>
      <AppWrapper>{children}</AppWrapper>
    </MemoryRouter>
  );
  render(
    <Routes>
      <Route
        path="*"
        element={
          <Auth>
            <p>protected page</p>
          </Auth>
        }
      />
      <Route path="/home" element={<p>home page</p>} />
    </Routes>,
    { wrapper: Wrapper },
  );
};

describe('Auth', () => {
  beforeEach(() => {
    fetchMock.restore();
    localStorage.clear();
    vi.mocked(navigate).mockClear();
  });

  afterEach(() => {
    window.history.replaceState({}, '', '/');
  });

  describe('when the user is not authenticated', () => {
    beforeEach(() => {
      fetchMock.get(`${API_BASE}users/me/`, { status: 401, body: {} });
    });

    it('remembers the requested page before a silent login', async () => {
      fetchMock.get(`${API_BASE}config/`, {
        status: 200,
        body: { ...CONFIG, FRONTEND_SILENT_LOGIN_ENABLED: true },
      });

      // A real navigation leaves the page: read the storage when it happens.
      let savedPath: string | null = null;
      vi.mocked(navigate).mockImplementationOnce(() => {
        savedPath = localStorage.getItem(PATH_AUTH_LOCAL_STORAGE);
      });

      renderAuth(CHAT_PATH);

      await vi.waitFor(() => expect(navigate).toHaveBeenCalled());
      expect(savedPath).toBe(CHAT_PATH);
    });

    it('remembers the requested page before sending to the homepage', async () => {
      fetchMock.get(`${API_BASE}config/`, {
        status: 200,
        body: {
          ...CONFIG,
          FRONTEND_SILENT_LOGIN_ENABLED: false,
          FRONTEND_HOMEPAGE_FEATURE_ENABLED: true,
        },
      });

      renderAuth(CHAT_PATH);

      expect(await screen.findByText('home page')).toBeInTheDocument();
      expect(localStorage.getItem(PATH_AUTH_LOCAL_STORAGE)).toBe(CHAT_PATH);
    });
  });

  it('sends an authenticated user back to the remembered page', async () => {
    fetchMock.get(`${API_BASE}users/me/`, {
      status: 200,
      body: { id: 'user-1', email: 'jane@test.fr' },
    });
    fetchMock.get(`${API_BASE}config/`, { status: 200, body: CONFIG });
    localStorage.setItem(PATH_AUTH_LOCAL_STORAGE, '/home');

    renderAuth('/');

    expect(await screen.findByText('home page')).toBeInTheDocument();
    expect(localStorage.getItem(PATH_AUTH_LOCAL_STORAGE)).toBeNull();
  });
});
