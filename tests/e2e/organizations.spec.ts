import { test, expect, type Page } from '@playwright/test'

// A synthetic UI test: explicit selection despite equal names, optimistic
// concurrency with a second request, and local association only.
const registry = (page: Page) => page.getByRole('dialog', { name: 'Реестр организаций' })
const open = async (page: Page) => {
  await page.locator('.base-launch').click()
  await page.getByRole('button', { name: /Реестр организаций ·/ }).click()
}
const createProject = async (page: Page, name: string) => {
  await page.locator('.base-launch').click()
  await page.getByText('Свой проект', { exact: true }).click()
  await page.getByLabel('Моя организация').fill('Макет')
  await page.getByLabel('Название проекта').fill(name)
  await page.getByLabel('Заказчик', { exact: true }).fill('Макет')
  await page.getByText('Создать и подключить базы').click()
  await page.getByRole('button', { name: /Реестр организаций ·/ }).click()
}

test('Реестр: явная привязка, одинаковые имена, переименование и конфликт версии', async ({ page }) => {
  await page.goto('/')
  await createProject(page, 'Стенд Реестр-1')
  const dialog = registry(page)
  const create = async () => {
    await dialog.getByLabel('Название новой организации').fill('Макет')
    await dialog.getByRole('button', { name: 'Создать запись' }).click()
  }
  await create()
  await expect(dialog.locator('.registry-row')).toHaveCount(1)
  await create()
  await expect(dialog.locator('.registry-row')).toHaveCount(2)
  await dialog.getByLabel('Карточка участника проекта').selectOption('own')
  const select = dialog.getByLabel('Выберите запись реестра')
  await expect(select).toHaveValue('')
  await expect(dialog.getByRole('button', { name: 'Привязать выбранную запись' })).toBeDisabled()
  const ids = await select
    .locator('option:not([value=""])')
    .evaluateAll((items) => items.map((item) => (item as HTMLOptionElement).value))
  expect(ids).toHaveLength(2)
  expect(ids[0]).not.toBe(ids[1])
  await select.selectOption(ids[1])
  await dialog.getByRole('button', { name: 'Привязать выбранную запись' }).click()
  await expect(dialog.getByRole('status')).toContainText('Привязана к записи реестра: Макет')
  await expect(dialog.getByText('ID: ' + ids[1] + ' · Роль карточки: Генподрядчик')).toBeVisible()
  await dialog.getByRole('button', { name: 'Переименовать Макет · ' + ids[1] }).click()
  await dialog.getByLabel('Новое название').fill('Устаревшая попытка')
  // Competing update via another client request while the rename form is open.
  const result = await page.evaluate(async (id) => {
    const token =
      localStorage.getItem('stroysvod.acceptance.v1') ||
      localStorage.getItem('stroysvod.bis2.lab') ||
      localStorage.getItem('stroysvod.session')
    const response = await fetch('/api/organizations/' + id, {
      method: 'PATCH',
      headers: {
        Authorization: 'Bearer ' + token,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ name: 'Другая новая версия', version: 1 }),
    })
    return response.status
  }, ids[1])
  expect(result).toBe(200)
  await dialog.getByRole('button', { name: 'Сохранить название' }).click()
  await expect(dialog.getByRole('alert')).toContainText('Организация изменена')
  await dialog.getByRole('button', { name: 'Обновить схему и реестр' }).click()
  await expect(dialog.getByRole('status')).toContainText('Другая новая версия')
  await expect(dialog.getByText('Локальная карточка: Макет · Генподрядчик')).toBeVisible()
  await dialog
    .getByRole('button', {
      name: 'Переименовать Другая новая версия · ' + ids[1],
    })
    .click()
  await dialog.getByLabel('Новое название').fill('Реестр · Маяк')
  await dialog.getByRole('button', { name: 'Сохранить название' }).click()
  await expect(dialog.getByRole('status')).toContainText('Реестр · Маяк')
  // A refresh/reload rehydrates the same binding from persisted snapshot.
  await page.reload()
  await open(page)
  await dialog.getByLabel('Карточка участника проекта').selectOption('own')
  await expect(dialog.getByRole('status')).toContainText('Реестр · Маяк')
  await dialog.getByRole('button', { name: 'Отключить привязку' }).click()
  await expect(dialog.getByText('Карточка не привязана к реестру.')).toBeVisible()
  await expect(dialog.locator('.registry-row')).toHaveCount(2)
  await dialog.getByRole('button', { name: 'Закрыть' }).click()
  await page
    .getByRole('dialog', { name: 'Три базы помощника' })
    .getByRole('button', { name: 'Закрыть' })
    .click()
  await createProject(page, 'Стенд Реестр-2')
  await dialog.getByLabel('Карточка участника проекта').selectOption('own')
  await expect(dialog.getByLabel('Выберите запись реестра')).toHaveValue('')
  await dialog.getByLabel('Выберите запись реестра').selectOption(ids[1])
  await dialog.getByRole('button', { name: 'Привязать выбранную запись' }).click()
  await expect(dialog.getByRole('status')).toContainText('Реестр · Маяк')
})
