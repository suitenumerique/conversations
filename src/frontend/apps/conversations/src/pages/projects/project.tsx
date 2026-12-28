import { Button } from '@gouvfr-lasuite/ui-components';
import { House } from '@gouvfr-lasuite/ui-components/icons';
import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate, useParams } from 'react-router';

import { Box, Icon, Loader, StyledLink, Text } from '@/components';
import { useProject } from '@/features/chat/api/useProject';
import { usePendingChatStore } from '@/features/chat/stores/usePendingChatStore';

/**
 * Target of a project's copied link: opens a new conversation in the project,
 * or says the user has no access to it.
 */
const Page = () => {
  const { t } = useTranslation();
  const { id = '' } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const setProjectId = usePendingChatStore((s) => s.setProjectId);
  const { data: project, error, isFetchedAfterMount } = useProject(id);
  // A project kept from an earlier visit does not tell whether the user still
  // has access: wait for the answer to this one
  const accessibleId = isFetchedAfterMount && !error ? project?.id : undefined;

  useEffect(() => {
    if (accessibleId) {
      setProjectId(accessibleId);
      void navigate('/chat', { replace: true });
    }
  }, [accessibleId, setProjectId, navigate]);

  if (!error) {
    return <Loader />;
  }

  // A project the user has no access to answers 404, like one that does not exist
  const noAccess = error.status === 404 || error.status === 403;

  return (
    <Box $align="center" $margin="auto" $gap="0.8rem" $padding="2rem">
      <Text as="p" $textAlign="center" $maxWidth="380px" $theme="primary">
        {noAccess
          ? t(
              'You do not have access to this project. Ask one of its administrators to share it with you.',
            )
          : t('An error occurred, please try again.')}
      </Text>
      <StyledLink href="/" onClick={() => setProjectId(null)}>
        <Button icon={<Icon icon={House} $color="white" />}>{t('Home')}</Button>
      </StyledLink>
    </Box>
  );
};

export default Page;
