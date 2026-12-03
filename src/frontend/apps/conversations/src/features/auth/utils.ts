import { getCSRFToken } from '@/api';

import { User } from './api/types';
import {
  HOME_URL,
  LOGIN_URL,
  LOGOUT_URL,
  PATH_AUTH_LOCAL_STORAGE,
} from './conf';

/** Safe email for display, since the API may return a null email. */
export const getUserEmail = (user: User) => user.email ?? '';

/** Best available display name, falling back through email/short name to a default. */
export const getUserFullName = (user: User, fallback: string) =>
  user.full_name || user.email || user.short_name || fallback;

export const getAuthUrl = () => {
  const path_auth = localStorage.getItem(PATH_AUTH_LOCAL_STORAGE);
  if (path_auth) {
    localStorage.removeItem(PATH_AUTH_LOCAL_STORAGE);
    return path_auth;
  }
};

export const setAuthUrl = () => {
  // The homepage is where an anonymous user lands, never the page they asked
  // for: logging in from it must not replace the page remembered on the way.
  // Strip the trailing slash like Auth.tsx, so /home/ counts as the homepage.
  const pathname = window.location.pathname.replace(/\/+$/, '') || '/';
  if (pathname !== '/' && pathname !== HOME_URL) {
    localStorage.setItem(PATH_AUTH_LOCAL_STORAGE, pathname);
  }
};

export const gotoLogin = (withRedirect = true) => {
  if (withRedirect) {
    setAuthUrl();
  }

  window.location.replace(LOGIN_URL);
};

/**
 * Log out with a POST form submission: the backend refuses GET logout (CSRF),
 * and a navigation (not fetch) lets it redirect to the identity provider.
 */
export const gotoLogout = () => {
  const form = document.createElement('form');
  form.method = 'POST';
  form.action = LOGOUT_URL;
  form.style.display = 'none';

  const csrfInput = document.createElement('input');
  csrfInput.type = 'hidden';
  csrfInput.name = 'csrfmiddlewaretoken';
  csrfInput.value = getCSRFToken() ?? '';
  form.appendChild(csrfInput);

  document.body.appendChild(form);
  form.submit();
};
