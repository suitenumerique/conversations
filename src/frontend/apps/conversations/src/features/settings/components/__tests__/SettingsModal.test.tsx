import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { PropsWithChildren } from 'react';
import { MemoryRouter } from 'react-router';

import { User } from '@/features/auth/api/types';
import '@/i18n/initI18n';
import { AppWrapper } from '@/tests/utils';

import { SettingsModal } from '../SettingsModal';

// The Cunningham modal is force-cast onto tab props, so render every tab flat.
vi.mock('@gouvfr-lasuite/ui-components', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@gouvfr-lasuite/ui-components')>()),
  Modal: ({
    tabs,
  }: {
    tabs: { id: string; label: string; content: React.ReactNode }[];
  }) => (
    <div>
      {tabs.map((tab) => (
        <section key={tab.id} data-testid={`tab-${tab.id}`}>
          <h2>{tab.label}</h2>
          {tab.content}
        </section>
      ))}
    </div>
  ),
}));

const mockUser = vi.fn();
vi.mock('@/features/auth/api', () => ({
  useAuthQuery: () => ({ data: mockUser() as User | undefined }),
}));

const mockUpdateUser = vi.fn();
vi.mock('@/core/api/useUserUpdate', () => ({
  useUserUpdate: () => ({ mutateAsync: mockUpdateUser, isPending: false }),
}));

const mockFeatureEnabled = vi.fn();
vi.mock('@/core/config', () => ({
  useFeatureEnabled: (key: string) => mockFeatureEnabled(key) as boolean,
}));

const mockModels = vi.fn();
vi.mock('@/features/chat/api/useLLMConfiguration', () => ({
  useLLMConfiguration: () => ({ data: mockModels() as unknown }),
}));

const user: User = {
  id: 'user-1',
  email: 'jane@test.fr',
  full_name: 'Jane',
  short_name: 'Jane',
  allow_smart_web_search: true,
  allow_conversation_analytics: false,
  allow_datagouv_connector: false,
};

beforeEach(() => {
  vi.clearAllMocks();
  mockUser.mockReturnValue(user);
  mockFeatureEnabled.mockReturnValue(false);
  mockModels.mockReturnValue(undefined);
});

// The General tab holds a StyledLink, which needs a router in context.
const Wrapper = ({ children }: PropsWithChildren) => (
  <MemoryRouter>
    <AppWrapper>{children}</AppWrapper>
  </MemoryRouter>
);

const renderModal = () =>
  render(<SettingsModal isOpen onClose={vi.fn()} />, { wrapper: Wrapper });

describe('SettingsModal connectors tab', () => {
  it('hides the data.gouv row when the feature flag is off', () => {
    renderModal();
    expect(
      screen.queryByLabelText('DataGouv connector'),
    ).not.toBeInTheDocument();
    expect(
      within(screen.getByTestId('tab-connectors')).getByLabelText(
        'Automatic web search',
      ),
    ).toBeInTheDocument();
  });

  it('shows the data.gouv row reflecting the user opt-in when the flag is on', () => {
    mockFeatureEnabled.mockReturnValue(true);
    mockUser.mockReturnValue({ ...user, allow_datagouv_connector: true });
    renderModal();
    expect(screen.getByLabelText('DataGouv connector')).toBeChecked();
  });

  it('turns the connector on', async () => {
    mockFeatureEnabled.mockReturnValue(true);
    renderModal();
    await userEvent.click(screen.getByLabelText('DataGouv connector'));
    expect(mockUpdateUser).toHaveBeenCalledWith({
      id: 'user-1',
      allow_datagouv_connector: true,
    });
  });

  it('turns the connector back off', async () => {
    mockFeatureEnabled.mockReturnValue(true);
    mockUser.mockReturnValue({ ...user, allow_datagouv_connector: true });
    renderModal();
    await userEvent.click(screen.getByLabelText('DataGouv connector'));
    expect(mockUpdateUser).toHaveBeenCalledWith({
      id: 'user-1',
      allow_datagouv_connector: false,
    });
  });
});

describe('SettingsModal smart web search', () => {
  const UNAVAILABLE = 'Web search is not available at the moment.';

  it.each([
    ['no model can search', true, { models: [{ supports_web_search: false }] }],
    ['the feature is off', false, { models: [{ supports_web_search: true }] }],
  ])(
    'is greyed out, off, with the reason when %s',
    async (_case, flag, models) => {
      mockFeatureEnabled.mockReturnValue(flag);
      mockModels.mockReturnValue(models);
      renderModal();

      const toggle = screen.getByLabelText('Automatic web search');
      expect(toggle).toHaveAttribute('aria-disabled', 'true');
      expect(toggle).not.toBeChecked();
      expect(screen.getByText(UNAVAILABLE)).toBeInTheDocument();

      // The saved choice must survive.
      await userEvent.click(toggle);
      expect(mockUpdateUser).not.toHaveBeenCalled();
    },
  );

  it.each([
    ['a model can search', { models: [{ supports_web_search: true }] }],
    ['the models are loading', undefined],
  ])('reflects the user choice when %s', (_case, models) => {
    mockFeatureEnabled.mockReturnValue(true);
    mockModels.mockReturnValue(models);
    renderModal();

    const toggle = screen.getByLabelText('Automatic web search');
    expect(toggle).toHaveAttribute('aria-disabled', 'false');
    expect(toggle).toBeChecked();
    expect(screen.queryByText(UNAVAILABLE)).not.toBeInTheDocument();
  });
});
