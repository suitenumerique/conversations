import type { Locator, Page } from '@playwright/test';
import { expect } from '@playwright/test';

import packageJson from '../../package.json';

export const CONFIG = {
  DOCS_BASE_URL: null,
  ENVIRONMENT: 'development',
  FEATURE_FLAGS: {
    'datagouv-connector': 'disabled',
    'docs-link-fetching': 'disabled',
    'document-upload': 'enabled',
    'presentation-generation': 'disabled',
    'project-sharing': 'disabled',
    'voice-prompt': 'disabled',
    'web-search': 'enabled',
  },
  FILE_UPLOAD_MODE: 'presigned_url',
  FRONTEND_CONTACT_EMAIL: null,
  FRONTEND_DOCUMENTATION_URL: null,
  FRONTEND_CSS_URL: null,
  FRONTEND_HOMEPAGE_FEATURE_ENABLED: true,
  FRONTEND_SILENT_LOGIN_ENABLED: true,
  FRONTEND_THEME: null,
  MEDIA_BASE_URL: 'http://localhost:8083',
  LANGUAGES: [
    ['en-us', 'English'],
    ['fr-fr', 'Français'],
    // ['de-de', 'Deutsch'],
    ['nl-nl', 'Nederlands'],
    // ['es-es', 'Español'],
  ],
  LANGUAGE_CODE: 'en-us',
  POSTHOG_KEY: {},
  // Released together with the backend, which reports its own version.
  RELEASE: packageJson.version,
  SENTRY_DSN: null,
  STATUS_PAGE_URL: null,
  theme_customization: {},
  chat_upload_accept:
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document,' +
    'application/vnd.openxmlformats-officedocument.presentationml.presentation,' +
    'application/vnd.ms-excel,' +
    'application/excel,' +
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,' +
    'text/plain,' +
    'text/csv,' +
    'application/csv,' +
    'application/pdf,' +
    'text/html,' +
    'application/xhtml+xml,' +
    'text/markdown,' +
    'application/markdown,' +
    'application/x-markdown' +
    ',application/vnd.ms-outlook,' +
    'image/jpeg,' +
    'image/png,' +
    'image/gif,' +
    'image/webp,' +
    'application/vnd.oasis.opendocument.text',
  maintenance: null,
  project_files_max_count: 10,
  project_images_max_count: 3,
  attachment_max_size: 10,
  status_banner: null,
  voice_prompt_enabled: false,
  voice_prompt_max_duration: 300,
} as const;

export const overrideConfig = async (
  page: Page,
  newConfig: { [K in keyof typeof CONFIG]?: unknown },
) =>
  await page.route('**/api/v1.0/config/', async (route) => {
    const request = route.request();
    if (request.method().includes('GET')) {
      await route.fulfill({
        json: {
          ...CONFIG,
          ...newConfig,
        },
      });
    } else {
      await route.continue();
    }
  });

export const keyCloakSignIn = async (
  page: Page,
  browserName: string,
  fromHome: boolean = true,
) => {
  if (fromHome) {
    await page
      .getByRole('button', { name: 'Start conversation' })
      .first()
      .click();
  }

  const login = `user-e2e-${browserName}`;
  const password = `password-e2e-${browserName}`;

  await expect(page).toHaveURL(/http:\/\/localhost:8083\/.+/);
  await expect(page.getByText('conversations')).toBeVisible();

  if (await page.getByLabel('Restart login').isVisible()) {
    await page.getByLabel('Restart login').click();
  }

  await page.getByRole('textbox', { name: 'username' }).fill(login);
  await page.getByRole('textbox', { name: 'password' }).fill(password);
  await page.getByRole('button', { name: 'Sign In' }).click({ force: true });
};

export const randomName = (name: string, browserName: string, length: number) =>
  Array.from({ length }, (_el, index) => {
    return `${browserName}-${Math.floor(Math.random() * 10000)}-${index}-${name}`;
  });

export const expectLoginPage = async (page: Page) =>
  await expect(
    page.getByRole('heading', { name: 'Your sovereign AI assistant' }),
  ).toBeVisible();

export const headerUserMenuTrigger = (page: Page) =>
  page.locator('header').locator('.user-menu__button');

export async function getLanguagePickerTrigger(page: Page): Promise<Locator> {
  const picker = page.locator('.c__language-picker').first();
  try {
    await picker.waitFor({ state: 'visible', timeout: 5000 });
    return picker;
  } catch {
    await headerUserMenuTrigger(page).click();
    await picker.waitFor({ state: 'visible', timeout: 10_000 });
    return picker;
  }
}

export async function clickLanguageDropdownOption(
  page: Page,
  optionLabel: string,
) {
  await page.getByRole('menuitem', { name: optionLabel }).first().click();
}

export const clickUserMenuLogout = async (page: Page) => {
  await headerUserMenuTrigger(page).click();
  await page
    .locator('.user-menu__item')
    .filter({ hasText: /Log ?out/i })
    .click();
};
