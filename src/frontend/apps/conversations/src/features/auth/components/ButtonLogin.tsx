import { Button } from '@gouvfr-lasuite/ui-components';
import { Logout } from '@gouvfr-lasuite/ui-components/icons';
import { useTranslation } from 'react-i18next';
import { css } from 'styled-components';

import { BoxButton, Icon } from '@/components';
import { useResponsiveStore } from '@/stores';

import ProConnectImg from '../assets/button-proconnect.svg?react';
import { useAuth } from '../hooks';
import { gotoLogin, gotoLogout } from '../utils';

export const ButtonLogin = () => {
  const { t } = useTranslation();
  const { authenticated } = useAuth();
  const { isDesktop } = useResponsiveStore();

  if (!authenticated) {
    return (
      <Button
        onClick={() => gotoLogin()}
        color="brand"
        variant="tertiary"
        aria-label={t('Login')}
        className="--docs--button-login"
      >
        {t('Login')}
      </Button>
    );
  }

  return (
    <Button
      onClick={gotoLogout}
      color="brand"
      variant="tertiary"
      icon={!isDesktop ? <Icon icon={Logout} $theme="primary" /> : ''}
      aria-label={t('Logout')}
      className="--docs--button-logout"
    >
      {t('Logout')}
    </Button>
  );
};

export const ProConnectButton = () => {
  const { t } = useTranslation();

  return (
    <BoxButton
      onClick={() => gotoLogin()}
      aria-label={t('Proconnect Login')}
      $css={css`
        background-color: #000091;
        &:hover {
          background-color: var(--c--theme--colors--primary-action);
        }
      `}
      $radius="4px"
      className="--docs--proconnect-button"
    >
      <ProConnectImg />
    </BoxButton>
  );
};
