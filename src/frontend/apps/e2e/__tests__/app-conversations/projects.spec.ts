import { expect, test } from '@playwright/test';

import { createProject } from '../helpers';

import { randomName } from './common';

const OPPOSITE_EXPANDED: Record<string, string> = {
  true: 'false',
  false: 'true',
};

test.describe('Projects', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/');
  });

  // Delete every project this browser's e2e tests have created so the next
  // test (and the next in-band run) starts from a clean panel. The dev DB is
  // shared across runs; without this, the projects list paginates and a
  // freshly-created project can land past the first page.
  //
  // `title` is an icontains filter (TitleSearchFilter), and storageState is
  // per-browser, so only this browser-user's e2e artifacts are touched.
  test.afterEach(async ({ request, browserName }) => {
    const response = await request.get('/api/v1.0/projects/', {
      params: { title: `${browserName}-`, page_size: 200 },
    });
    if (!response.ok()) return;
    const body = (await response.json()) as {
      results?: Array<{ id: string; title: string }>;
    };
    const prefix = new RegExp(`^${browserName}-\\d+-\\d+-`);
    for (const project of body.results ?? []) {
      if (!prefix.test(project.title)) continue;
      await request.delete(`/api/v1.0/projects/${project.id}/`);
    }
  });

  test('checks the create project button is visible', async ({ page }) => {
    const createButton = page.getByRole('button', {
      name: /New project|Nouveau projet/,
    });
    await expect(createButton).toBeVisible();
  });

  test('it creates a project', async ({ page, browserName }) => {
    const [projectName] = randomName('project', browserName, 1);
    await createProject(page, projectName);

    // Project should appear in the left panel
    await expect(
      page.getByRole('button', {
        name: `Start new conversation in ${projectName}`,
        exact: true,
      }),
    ).toBeVisible();
  });

  test('it edits a project', async ({ page, browserName }) => {
    const [projectName] = randomName('project-edit', browserName, 1);
    const updatedName = `${projectName}-updated`;

    await createProject(page, projectName);

    // Hover the project item to reveal actions
    const projectItem = page.getByRole('button', {
      name: `Start new conversation in ${projectName}`,
      exact: true,
    });
    await projectItem.hover();

    // Open the actions menu
    const actionsButton = page.getByLabel(
      `Actions list for project ${projectName}`,
    );
    await actionsButton.click();

    // Click settings
    await page.getByRole('menuitem', { name: 'Settings' }).click();

    // Edit the name
    const settingsModal = page.getByRole('dialog', {
      name: 'Project settings',
    });
    await expect(settingsModal).toBeVisible();

    const nameInput = settingsModal.getByRole('textbox', {
      name: 'Project name',
    });
    await nameInput.clear();
    await nameInput.fill(updatedName);

    await settingsModal.getByRole('button', { name: 'Save changes' }).click();

    // Toast confirmation
    await expect(page.getByText('The project has been updated.')).toBeVisible();
    // Saving keeps the settings open: close them to get back to the page
    await page.keyboard.press('Escape');
    await expect(settingsModal).toBeHidden();

    // Updated name should appear
    await expect(
      page.getByRole('button', {
        name: `Start new conversation in ${updatedName}`,
        exact: true,
      }),
    ).toBeVisible();
  });

  test('it deletes a project', async ({ page, browserName }) => {
    const [projectName] = randomName('project-delete', browserName, 1);

    await createProject(page, projectName);

    // Hover and open actions
    await page
      .getByRole('button', {
        name: `Start new conversation in ${projectName}`,
        exact: true,
      })
      .hover();
    await page.getByLabel(`Actions list for project ${projectName}`).click();

    // Delete from the settings
    await page.getByRole('menuitem', { name: 'Settings' }).click();
    await page
      .getByRole('dialog', { name: 'Project settings' })
      .getByRole('button', { name: 'Delete' })
      .click();

    // Confirm deletion
    const deleteModal = page.getByTestId('delete-project-confirm');
    await expect(deleteModal).toBeVisible();
    await expect(
      deleteModal.getByText(
        'This will permanently delete the project, its instructions, and its files.',
        { exact: false },
      ),
    ).toBeVisible();

    await page.getByRole('button', { name: 'Confirm deletion' }).click();

    // Toast confirmation
    await expect(page.getByText('The project has been deleted.')).toBeVisible();

    // Project should no longer be visible
    await expect(
      page.getByRole('button', {
        name: `Start new conversation in ${projectName}`,
        exact: true,
      }),
    ).toBeHidden();
  });

  test('it expands and collapses a project', async ({ page, browserName }) => {
    const [projectName] = randomName('project-toggle', browserName, 1);
    const [prompt] = randomName('project-toggle-conv', browserName, 1);

    await createProject(page, projectName);

    // Create one conversation so the toggle button is enabled
    await page
      .getByRole('button', {
        name: `Start new conversation in ${projectName}`,
        exact: true,
      })
      .click();
    const chatInput = page.getByRole('textbox', {
      name: /Enter your message|Entrez votre message/i,
    });
    await chatInput.fill(prompt);
    await page.keyboard.press('Enter');

    // Toggle project conversations
    const projectHeader = page.getByRole('button', {
      name: `Toggle conversations for ${projectName}`,
      exact: true,
    });
    await expect(projectHeader).toBeEnabled();
    await expect(projectHeader).toHaveAttribute(
      'aria-expanded',
      /^(true|false)$/,
    );
    const initialExpanded = String(
      await projectHeader.getAttribute('aria-expanded'),
    );
    await projectHeader.click();

    // Should invert state after first click
    const toggledExpanded = OPPOSITE_EXPANDED[initialExpanded];
    await expect(projectHeader).toHaveAttribute(
      'aria-expanded',
      toggledExpanded,
    );

    // Click again to collapse
    await projectHeader.click();
    await expect(projectHeader).toHaveAttribute(
      'aria-expanded',
      initialExpanded,
    );
  });
});
