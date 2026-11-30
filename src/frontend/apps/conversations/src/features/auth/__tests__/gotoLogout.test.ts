import { LOGOUT_URL } from '../conf';
import { gotoLogout } from '../utils';

describe('gotoLogout', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.cookie = 'csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT';
    document.body.innerHTML = '';
  });

  it('submits a POST form to the logout URL with the CSRF token', () => {
    document.cookie = 'csrftoken=token-123';
    const submit = vi
      .spyOn(HTMLFormElement.prototype, 'submit')
      .mockImplementation(() => {});

    gotoLogout();

    expect(submit).toHaveBeenCalledTimes(1);
    const form = document.querySelector('form');
    expect(form?.method).toBe('post');
    expect(form?.action).toBe(LOGOUT_URL);
    const csrfInput = form?.querySelector<HTMLInputElement>(
      'input[name="csrfmiddlewaretoken"]',
    );
    expect(csrfInput?.value).toBe('token-123');
  });

  it('still submits, with an empty CSRF token, when the cookie is missing', () => {
    const submit = vi
      .spyOn(HTMLFormElement.prototype, 'submit')
      .mockImplementation(() => {});

    gotoLogout();

    expect(submit).toHaveBeenCalledTimes(1);
    const csrfInput = document.querySelector<HTMLInputElement>(
      'form input[name="csrfmiddlewaretoken"]',
    );
    expect(csrfInput?.value).toBe('');
  });
});
