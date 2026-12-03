import { HOME_URL, PATH_AUTH_LOCAL_STORAGE } from '../conf';
import { setAuthUrl } from '../utils';

describe('setAuthUrl', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    window.history.replaceState({}, '', '/');
  });

  it('remembers the current page', () => {
    window.history.replaceState({}, '', '/chat/1234');

    setAuthUrl();

    expect(localStorage.getItem(PATH_AUTH_LOCAL_STORAGE)).toBe('/chat/1234');
  });

  it('keeps the remembered page when logging in from the homepage', () => {
    localStorage.setItem(PATH_AUTH_LOCAL_STORAGE, '/chat/1234');
    window.history.replaceState({}, '', HOME_URL);

    setAuthUrl();

    expect(localStorage.getItem(PATH_AUTH_LOCAL_STORAGE)).toBe('/chat/1234');
  });

  it('keeps the remembered page when the homepage has a trailing slash', () => {
    localStorage.setItem(PATH_AUTH_LOCAL_STORAGE, '/chat/1234');
    window.history.replaceState({}, '', `${HOME_URL}/`);

    setAuthUrl();

    expect(localStorage.getItem(PATH_AUTH_LOCAL_STORAGE)).toBe('/chat/1234');
  });
});
