import { act, renderHook } from '@testing-library/react';

import '@/i18n/initI18n';

import { useClipboard } from '../useClipboard';

const { showToast } = vi.hoisted(() => ({ showToast: vi.fn() }));
vi.mock('@/components', () => ({ useToast: () => ({ showToast }) }));

const clipboardDescriptor = Object.getOwnPropertyDescriptor(
  navigator,
  'clipboard',
);

beforeEach(() => {
  showToast.mockClear();
});

afterEach(() => {
  if (clipboardDescriptor) {
    Object.defineProperty(navigator, 'clipboard', clipboardDescriptor);
  } else {
    Reflect.deleteProperty(navigator, 'clipboard');
  }
});

it('reports when the Clipboard API is unavailable', async () => {
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: undefined,
  });
  const { result } = renderHook(() => useClipboard());

  await act(() => result.current('fixture', 'Success', 'Unavailable'));

  expect(showToast.mock.calls).toEqual([
    ['error', 'Unavailable', 'content_copy', 3000],
  ]);
});

it.each([
  {
    outcome: 'succeeds',
    writeText: vi.fn().mockResolvedValue(undefined),
    type: 'success',
    message: 'Success',
  },
  {
    outcome: 'is denied',
    writeText: vi
      .fn()
      .mockRejectedValue(new DOMException('Denied', 'NotAllowedError')),
    type: 'error',
    message: 'Denied',
  },
])('reports when copying $outcome', async ({ writeText, type, message }) => {
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText },
  });
  const { result } = renderHook(() => useClipboard());

  await act(async () => {
    const copying = result.current('fixture', 'Success', 'Denied');

    expect(writeText.mock.calls).toEqual([['fixture']]);
    await copying;
  });

  expect(showToast.mock.calls).toEqual([[type, message, 'content_copy', 3000]]);
});
