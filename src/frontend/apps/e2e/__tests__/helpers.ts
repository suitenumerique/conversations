import { Page, expect } from '@playwright/test';

export const createProject = async (page: Page, projectName: string) => {
  await page
    .getByRole('button', { name: /New project|Nouveau projet/ })
    .click();
  // A new project opens its settings: the first save creates it
  const settingsModal = page.getByRole('dialog', {
    name: /Project settings|Paramètres du projet/,
  });
  await settingsModal
    .getByRole('textbox', { name: /Project name|Nom du projet/ })
    .fill(projectName);
  await settingsModal
    .getByRole('button', { name: /Save changes|Enregistrer/ })
    .click();
  await expect(
    page.getByText(/The project has been created\.|Le projet a été créé\./),
  ).toBeVisible();
  // Close the settings to get back to the page
  await page.keyboard.press('Escape');
  await expect(settingsModal).toBeHidden();
};
