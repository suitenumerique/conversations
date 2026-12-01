import { Button } from '@gouvfr-lasuite/cunningham-react';
import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';
import styled from 'styled-components';

import Icon404 from '@/assets/icons/icon-404.svg?react';
import { Box, Icon, StyledLink, Text } from '@/components';
import { productName } from '@/core';
import { gotoLogout, useAuth } from '@/features/auth';
import { useDocumentTitle } from '@/utils';

const StyledButton = styled(Button)`
  width: fit-content;
`;

const Page = () => {
  const { t } = useTranslation();
  const { authenticated } = useAuth();
  const navigate = useNavigate();

  useDocumentTitle(`${t('Access denied')} - ${productName}`);

  // An authorized user should never see this page; send them to the app.
  useEffect(() => {
    if (authenticated) {
      void navigate('/', { replace: true });
    }
  }, [authenticated, navigate]);

  return (
    <>
      <meta
        property="og:title"
        content={`${t('Access denied')} - ${productName}`}
      />
      <Box
        $align="center"
        $margin="auto"
        $gap="1rem"
        $padding={{ bottom: '2rem' }}
      >
        <Icon404
          className="c__image-system-filter"
          aria-hidden
          style={{
            maxWidth: '100%',
            height: 'auto',
          }}
        />

        <Box $align="center" $gap="0.8rem">
          <Text
            as="h2"
            $textAlign="center"
            $maxWidth="420px"
            $theme="primary"
            $weight="bold"
          >
            {t('Access denied')}
          </Text>
          <Text as="p" $textAlign="center" $maxWidth="420px" $theme="primary">
            {t("Your account isn't authorized to use {{productName}}.", {
              productName,
            })}
          </Text>
          <Text as="p" $textAlign="center" $maxWidth="420px" $theme="primary">
            {t(
              'Access requires the appropriate role for your administration. If you think this is a mistake, contact your administrator.',
            )}
          </Text>

          {/* A denied user is still signed in at the identity provider: logging
              out ends that session so they can sign in with another account. */}
          <Box $direction="row" $gap="0.8rem" $wrap="wrap" $justify="center">
            <StyledButton
              onClick={gotoLogout}
              icon={<Icon iconName="logout" $color="white" />}
            >
              {t('Logout')}
            </StyledButton>
            <StyledLink href="/">
              <StyledButton
                color="brand"
                variant="tertiary"
                icon={<Icon iconName="house" $theme="primary" />}
              >
                {t('Home')}
              </StyledButton>
            </StyledLink>
          </Box>
        </Box>
      </Box>
    </>
  );
};

export default Page;
