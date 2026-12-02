import { Button, Loader } from '@gouvfr-lasuite/cunningham-react';
import { PropsWithChildren, useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import { Box } from '@/components';
import { useCunninghamTheme } from '@/cunningham';
import { useAuthQuery } from '@/features/auth';
import {
  useCustomTranslations,
  useSynchronizedLanguage,
} from '@/features/language';
import { MaintenancePage } from '@/features/maintenance';
import { useAnalytics } from '@/libs';
import { PostHogAnalytic } from '@/services';
import { useSentryStore } from '@/stores/useSentryStore';

import { useConfig } from './api/useConfig';

export const ConfigProvider = ({ children }: PropsWithChildren) => {
  const { data: conf, isError, isFetching, refetch } = useConfig();
  const { data: user } = useAuthQuery();
  const { setSentry } = useSentryStore();
  const { setTheme } = useCunninghamTheme();
  const { changeLanguageSynchronized } = useSynchronizedLanguage();
  const { customizeTranslations } = useCustomTranslations();
  const { AnalyticsProvider } = useAnalytics();
  const { t, i18n } = useTranslation();
  const hasSyncedInitialLanguage = useRef(false);
  const lastSyncedUserLanguage = useRef<string | null>(null);

  useEffect(() => {
    if (!conf || hasSyncedInitialLanguage.current) {
      return;
    }

    const targetLanguage = i18n.resolvedLanguage || i18n.language;

    void changeLanguageSynchronized(targetLanguage).then(() => {
      hasSyncedInitialLanguage.current = true;
    });
  }, [conf, i18n.resolvedLanguage, i18n.language, changeLanguageSynchronized]);

  useEffect(() => {
    const language = user?.language;
    if (!user || !language) {
      return;
    }
    if (lastSyncedUserLanguage.current === language) {
      return;
    }

    void changeLanguageSynchronized(language, user).then(() => {
      lastSyncedUserLanguage.current = language;
    });
  }, [user, changeLanguageSynchronized]);

  useEffect(() => {
    if (!conf?.theme_customization?.translations) {
      return;
    }

    customizeTranslations(conf.theme_customization.translations);
  }, [conf?.theme_customization?.translations, customizeTranslations]);

  useEffect(() => {
    if (!conf?.SENTRY_DSN) {
      return;
    }

    setSentry(conf.SENTRY_DSN, conf.ENVIRONMENT);
  }, [conf?.SENTRY_DSN, conf?.ENVIRONMENT, setSentry]);

  useEffect(() => {
    if (!conf?.FRONTEND_THEME) {
      return;
    }

    setTheme(conf.FRONTEND_THEME);
  }, [conf?.FRONTEND_THEME, setTheme]);

  useEffect(() => {
    if (!conf?.POSTHOG_KEY) {
      return;
    }

    new PostHogAnalytic(conf.POSTHOG_KEY);
  }, [conf?.POSTHOG_KEY]);

  if (!conf) {
    return (
      <Box
        $height="100vh"
        $width="100vw"
        $align="center"
        $justify="center"
        $gap="12px"
      >
        {isError && !isFetching ? (
          <>
            <p role="alert">{t('Failed to load configuration.')}</p>
            <Button onClick={() => void refetch()}>{t('Retry')}</Button>
          </>
        ) : (
          <Loader />
        )}
      </Box>
    );
  }

  if (conf.maintenance?.enabled) {
    return <MaintenancePage maintenance={conf.maintenance} />;
  }

  return (
    <>
      {conf?.FRONTEND_CSS_URL && (
        // React only hoists a stylesheet into <head> when it carries a
        // precedence; without it the tag stays where it is rendered and the
        // custom theme never applies.
        <link
          rel="stylesheet"
          href={conf?.FRONTEND_CSS_URL}
          precedence="default"
        />
      )}
      <AnalyticsProvider>{children}</AnalyticsProvider>
    </>
  );
};
