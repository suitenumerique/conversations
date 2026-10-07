import { type Page, expect, test } from '@playwright/test';

import { CONFIG, overrideConfig } from './common';

// Only Chromium can record without a real microphone.
test.skip(({ browserName }) => browserName !== 'chromium');
test.use({
  // The default headless shell has no microphone support, even a fake one.
  channel: 'chromium',
  launchOptions: { args: ['--use-fake-device-for-media-stream'] },
});

const chatInput = (page: Page) =>
  page.getByRole('textbox', { name: 'Enter your message or a' });

const openChat = async (page: Page, config = {}) => {
  await overrideConfig(page, {
    FEATURE_FLAGS: { ...CONFIG.FEATURE_FLAGS, 'voice-prompt': 'enabled' },
    voice_prompt_enabled: true,
    ...config,
  });

  // The speech model is mocked: keep what the browser really uploads.
  const uploads: string[] = [];
  await page.route(
    '**/api/v1.0/voice-prompt/transcriptions/',
    async (route) => {
      uploads.push(route.request().postDataBuffer()?.toString('latin1') ?? '');
      await route.fulfill({ json: { text: 'dictated text' } });
    },
  );

  await page.goto('/');
  await expect(chatInput(page)).toBeVisible();
  return uploads;
};

const startRecording = async (page: Page) => {
  await page.getByRole('button', { name: 'Dictate your message' }).click();
  await expect(page.getByText(/^0:01 \//)).toBeVisible();
};

test.describe('Voice prompt', () => {
  test('the user can dictate after a typed text', async ({ page, context }) => {
    await context.grantPermissions(['microphone']);
    const uploads = await openChat(page);

    await chatInput(page).fill('Typed text');
    await startRecording(page);
    await page.getByRole('button', { name: 'Confirm recording' }).click();

    await expect(chatInput(page)).toHaveValue('Typed text dictated text');
    await expect(page.getByRole('button', { name: 'Send' })).toBeEnabled();
    expect(uploads).toHaveLength(1);
    expect(uploads[0]).toContain('Content-Type: audio/webm');
    // First bytes of any webm file.
    expect(uploads[0]).toContain('\x1a\x45\xdf\xa3');
  });

  test('the recording stops at the maximum duration', async ({
    page,
    context,
  }) => {
    await context.grantPermissions(['microphone']);
    const uploads = await openChat(page, { voice_prompt_max_duration: 2 });

    await startRecording(page);

    await expect(chatInput(page)).toHaveValue('dictated text');
    expect(uploads).toHaveLength(1);
  });

  test('the user can cancel a recording', async ({ page, context }) => {
    await context.grantPermissions(['microphone']);
    const uploads = await openChat(page);

    await startRecording(page);
    await page.getByRole('button', { name: 'Cancel recording' }).click();

    await expect(
      page.getByRole('button', { name: 'Dictate your message' }),
    ).toBeVisible();
    await expect(chatInput(page)).toHaveValue('');
    expect(uploads).toHaveLength(0);
  });

  test('the user can still type when the microphone is denied', async ({
    page,
  }) => {
    await openChat(page);

    await page.getByRole('button', { name: 'Dictate your message' }).click();

    await expect(
      page.getByText('Microphone access is needed to dictate your message.'),
    ).toBeVisible();
    await chatInput(page).fill('Typed text');
    await expect(page.getByRole('button', { name: 'Send' })).toBeEnabled();
  });
});
