import { act, renderHook, waitFor } from '@testing-library/react';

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

it('reports when the Clipboard API is unavailable', () => {
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: undefined,
  });
  const { result } = renderHook(() => useClipboard());

  act(() => result.current('fixture', 'Success', 'Unavailable'));

  expect(showToast).toHaveBeenCalledExactlyOnceWith(
    'error',
    'Unavailable',
    'content_copy',
    3000,
  );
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

  act(() => result.current('fixture', 'Success', 'Denied'));

  await waitFor(() =>
    expect(showToast).toHaveBeenCalledExactlyOnceWith(
      type,
      message,
      'content_copy',
      3000,
    ),
  );
  expect(writeText).toHaveBeenCalledExactlyOnceWith('fixture');
});
