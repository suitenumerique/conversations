import type { Resource } from 'i18next';

/**
 * @param {string} locale - The locale string, which can be in formats like de-DE, de-CH, de_DE, de-de, de_de, or de.
 * @returns {string} The regionless ISO 639-1 code. => de
 */
export function convertLocaleToISO639_1(locale: string): string {
  // Split the locale string by either a hyphen (-) or an underscore (_)
  return locale.split(/[-_]/)[0].toLowerCase();
}

const DEFAULT_LOCALES = ['fr-fr', 'en-us'] as const;
// i18next falls back to English, whose keys are the source strings: it stays
// usable even if its extracted bundle is empty.
const SOURCE_LOCALES = ['en'] as const;

/**
 * Returns the locales for which the frontend ships a non-empty translation
 * bundle. An empty bundle (e.g. `de`) must never be offered: it renders the
 * English fallback under a language name the UI does not actually speak.
 */
export function getTranslatedLocales(resources?: Resource): string[] {
  const locales = Object.entries(resources ?? {})
    .filter(([, namespaces]) =>
      Object.values(namespaces ?? {}).some(
        (bundle) => Object.keys(bundle ?? {}).length > 0,
      ),
    )
    .map(([locale]) => convertLocaleToISO639_1(locale));

  return Array.from(new Set([...SOURCE_LOCALES, ...locales]));
}

/**
 * Returns the locales the picker may offer: those configured by the backend
 * (`LANGUAGES`) that also have a translated frontend bundle.
 *
 * When the configuration is missing or holds no translated language, we fall
 * back to the product default (French and English) so existing deployments do
 * not start offering untranslated languages.
 */
export function getAvailableLanguageLocales(
  configuredLocales: readonly string[] | undefined,
  resources?: Resource,
): string[] {
  const translated = getTranslatedLocales(resources);
  const hasTranslation = (locale: string) =>
    translated.includes(convertLocaleToISO639_1(locale));

  const source =
    configuredLocales && configuredLocales.length > 0
      ? configuredLocales
      : DEFAULT_LOCALES;
  const supported = source.filter(hasTranslation);

  return supported.length > 0
    ? supported
    : DEFAULT_LOCALES.filter(hasTranslation);
}

/**
 * Filters the available locales to find those that match the search criteria.
 *
 * @param {readonly string[]} localesAvailable - The list of available locale strings to match against.
 * @param {readonly string[]} localesToSearch - The list of locale strings to search for.
 * @returns {string[]} Filtered list of localesAvailable that match localesToSearch, ordered by closest match.
 */
export function getMatchingLocales(
  localesAvailable: readonly string[],
  localesToSearch: readonly string[],
): string[] {
  const matchingLocales: string[] = [];
  for (const localeToSearch of localesToSearch) {
    // Exact match (case-insensitive)
    const exactMatches = localesAvailable.filter(
      (localeAvailable) =>
        localeAvailable.toLowerCase() === localeToSearch.toLowerCase(),
    );
    if (exactMatches.length > 0) {
      for (const matchingLocale of exactMatches) {
        if (!matchingLocales.includes(matchingLocale)) {
          matchingLocales.push(matchingLocale);
        }
      }
      continue;
    }
    // Soft match (ISO639-1 code)
    const softMatches = localesAvailable.filter(
      (localeAvailable) =>
        convertLocaleToISO639_1(localeAvailable) ===
        convertLocaleToISO639_1(localeToSearch),
    );
    for (const matchingLocale of softMatches) {
      if (!matchingLocales.includes(matchingLocale)) {
        matchingLocales.push(matchingLocale);
      }
    }
  }
  return matchingLocales;
}
