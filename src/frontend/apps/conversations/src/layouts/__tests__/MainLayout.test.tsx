import { render, screen } from '@testing-library/react';

import '@/i18n/initI18n';
import { AppWrapper } from '@/tests/utils';

import { MainLayout } from '../MainLayout';

vi.mock('@/stores', () => ({
  useResponsiveStore: () => ({ isDesktop: true, isMobile: false }),
}));

const mockUseChatPreferencesStore = vi.fn();
vi.mock('@/features/chat/stores/useChatPreferencesStore', () => ({
  useChatPreferencesStore: () => mockUseChatPreferencesStore(),
}));

const mockUseConfig = vi.fn();
vi.mock('@/core/config', () => ({
  useConfig: () => mockUseConfig(),
}));

const mockUseAssistantHealth = vi.fn();
vi.mock('@/features/chat/api/useAssistantHealth', () => ({
  useAssistantHealth: () => mockUseAssistantHealth(),
}));

vi.mock('@/features/header', () => ({
  Header: () => <div data-testid="header" />,
}));

vi.mock('@/features/left-panel', () => ({
  LeftPanel: () => <div data-testid="left-panel" />,
}));

vi.mock('@/features/banner', () => ({
  useNewVersionBanner: () => undefined,
  BannerStack: ({ banners }: { banners: { title: string }[] }) => (
    <div data-testid="banner-stack">
      {(banners ?? []).map((b, i) => (
        <div key={i} data-testid={`banner-item-${i}`}>
          {b.title}
        </div>
      ))}
    </div>
  ),
}));

describe('MainLayout', () => {
  beforeEach(() => {
    mockUseChatPreferencesStore.mockReturnValue({ isPanelOpen: false });
    mockUseConfig.mockReturnValue({ data: { status_banner: null } });
    mockUseAssistantHealth.mockReturnValue({
      data: { banners: [], blocked: false },
    });
  });

  it('only makes the left panel inert while it is closed', () => {
    const { rerender } = render(<MainLayout />, { wrapper: AppWrapper });
    // The animation wrapper has no role of its own.
    // eslint-disable-next-line testing-library/no-node-access
    const sidebarWrapper = screen.getByTestId('left-panel').parentElement;

    expect(sidebarWrapper).toHaveAttribute('inert');

    mockUseChatPreferencesStore.mockReturnValue({ isPanelOpen: true });
    rerender(<MainLayout />);

    expect(sidebarWrapper).not.toHaveAttribute('inert');
  });

  it('renders both config and health banners when both sources provide them', () => {
    mockUseConfig.mockReturnValue({
      data: {
        status_banner: { level: 'info', title: 'Admin notice', content: '' },
      },
    });
    mockUseAssistantHealth.mockReturnValue({
      data: {
        banners: [{ level: 'warning', title: 'Health warning', content: '' }],
        blocked: false,
      },
    });

    render(<MainLayout />, { wrapper: AppWrapper });

    const items = screen.getAllByTestId(/^banner-item-/);
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent('Admin notice');
    expect(items[1]).toHaveTextContent('Health warning');
  });

  it('renders only health banner when config banner is absent', () => {
    mockUseAssistantHealth.mockReturnValue({
      data: {
        banners: [{ level: 'alert', title: 'Model down', content: '' }],
        blocked: true,
      },
    });

    render(<MainLayout />, { wrapper: AppWrapper });

    expect(screen.getByText('Model down')).toBeInTheDocument();
    expect(screen.getAllByTestId(/^banner-item-/)).toHaveLength(1);
  });

  it('renders no banners when both sources are empty', () => {
    render(<MainLayout />, { wrapper: AppWrapper });

    expect(screen.queryByTestId('banner-item-0')).not.toBeInTheDocument();
  });
});
