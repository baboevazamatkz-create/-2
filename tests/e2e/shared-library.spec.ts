import { openUploadedReview } from './word-fixture'
import { test, expect, type Page } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { randomBytes } from 'node:crypto'

const bases = (page: Page) => page.getByRole('dialog', { name: 'Три базы помощника' })
const library = (page: Page) => page.getByRole('dialog', { name: 'Общая библиотека' })
const openLibrary = async (page: Page) => {
  await bases(page)
    .getByRole('button', { name: /Общая библиотека ·/ })
    .click()
}
const createProject = async (page: Page, name: string) => {
  await page.locator('.base-launch').click()
  await bases(page).getByText('Свой проект', { exact: true }).click()
  await page.getByLabel('Моя организация').fill('Макет')
  await page.getByLabel('Название проекта').fill(name)
  await page.getByLabel('Заказчик', { exact: true }).fill('Учебный заказчик')
  await page.getByText('Создать и подключить базы').click()
  await expect(bases(page)).toBeVisible()
}
const uploadApproved = async (page: Page, scope: string, name: string, data: string) => {
  await page.getByTitle('Добавить · ' + scope).click()
  await page.locator('input[accept^=".pdf"]').setInputFiles({
    name,
    mimeType: 'text/plain',
    buffer: Buffer.from(data),
  })
  await openUploadedReview(page,name)
  await page.getByText('Подтвердить данные', { exact: true }).click()
  await expect(bases(page).locator('.base-file').filter({ hasText: name })).toBeVisible()
}

test('Общая редакция: сохранение, явное подключение, чтение и отзыв', async ({ page }) => {
  const nonce = randomBytes(4).toString('hex')
  const text = 'Регламент.\nРаботы: Проверка узла ' + nonce + '\nТребуется: контроль ' + nonce
  const name = 'Регламент ' + nonce + '.txt'
  await page.goto('/')
  await createProject(page, 'Источник ' + nonce)
  await uploadApproved(page, 'База знаний', name, text)
  await openLibrary(page)
  const dialog = library(page)
  await dialog.getByLabel('Локальный документ').selectOption({ label: name + ' · знания · v1' })
  await expect(dialog.getByLabel('Исходная карточка')).toHaveValue('')
  await expect(dialog.getByRole('button', { name: 'Сохранить редакцию в библиотеку' })).toBeDisabled()
  await dialog.getByLabel('Исходная карточка').selectOption('rules')
  await dialog.getByRole('button', { name: 'Сохранить редакцию в библиотеку' }).click()
  await expect(dialog.locator('.shared-revision').filter({ hasText: name })).toContainText('Доступна')
  await dialog.getByRole('button', { name: 'Закрыть' }).click()
  await bases(page).getByRole('button', { name: 'Закрыть' }).click()
  await createProject(page, 'Получатель ' + nonce)
  await openLibrary(page)
  const revisionSelect = dialog.getByLabel('Редакция библиотеки')
  const option = revisionSelect.locator('option:not([value=""])').filter({ hasText: name })
  // Opening the modal starts a fresh library request. The empty value alone
  // is not evidence that the options have loaded; wait for the exact revision.
  await expect(option).toHaveCount(1)
  await expect(revisionSelect).toBeEnabled()
  await expect(revisionSelect).toHaveValue('')
  const revision = await option.getAttribute('value')
  expect(revision).toBeTruthy()
  await revisionSelect.selectOption(revision!)
  await expect(dialog.getByLabel('Целевая карточка')).toHaveValue('')
  await expect(dialog.getByRole('button', { name: 'Подключить выбранную редакцию' })).toBeDisabled()
  await dialog.getByLabel('Целевая карточка').selectOption('rules')
  await dialog.getByRole('button', { name: 'Подключить выбранную редакцию' }).click()
  await expect(dialog.getByRole('heading', { name: 'Подключённые источники · 1' })).toBeVisible()
  const capability = await page.evaluate(async () => {
    const token =
      localStorage.getItem('stroysvod.acceptance.v1') ||
      localStorage.getItem('stroysvod.bis2.lab') ||
      localStorage.getItem('stroysvod.session')
    const snapshot = await (
      await fetch('/api/workspace', { headers: { Authorization: 'Bearer ' + token } })
    ).json()
    return snapshot.sharedArtifacts === true && snapshot.sharedReadOnly !== true
  })
  await expect(
    dialog.getByText(capability ? /Сервер разрешает черновики/ : /Создание и выгрузка черновиков отключены/),
  ).toBeVisible()
  await dialog.locator('.base-file').filter({ hasText: name }).click()
  const viewer = page.getByRole('dialog', { name })
  await expect(viewer.getByText('Общая редакция · только чтение')).toBeVisible()
  await expect(viewer.getByText('Требуется: контроль ' + nonce, { exact: true })).toBeVisible()
  await expect(viewer.getByText('Подтвердить данные')).toHaveCount(0)
  const download = page.waitForEvent('download')
  await viewer.getByRole('button', { name: 'Скачать оригинал' }).click()
  expect(readFileSync((await (await download).path())!).toString()).toBe(text)
  await viewer.getByRole('button', { name: 'Закрыть' }).click()
  await dialog.getByRole('button', { name: 'Отключить от проекта' }).click()
  await expect(dialog.getByRole('heading', { name: 'Подключённые источники · 0' })).toBeVisible()
  await expect(dialog.locator('.shared-revision').filter({ hasText: name })).toContainText('Доступна')
  await revisionSelect.selectOption(revision!)
  await dialog.getByLabel('Целевая карточка').selectOption('rules')
  await dialog.getByRole('button', { name: 'Подключить выбранную редакцию' }).click()
  await expect(dialog.getByRole('heading', { name: 'Подключённые источники · 1' })).toBeVisible()
  const rev = dialog.locator('.shared-revision').filter({ hasText: name })
  await rev.getByRole('button', { name: 'Отозвать редакцию' }).click()
  await expect(rev.getByText(/Отзыв отключит эту редакцию во всех ваших проектах/)).toBeVisible()
  await rev.getByRole('button', { name: 'Подтвердить отзыв редакции' }).click()
  await expect(rev.getByText(/Отозвана/)).toBeVisible()
  await expect(dialog.getByRole('heading', { name: 'Подключённые источники · 0' })).toBeVisible()
  await page.reload()
  await page.locator('.base-launch').click()
  await openLibrary(page)
  await expect(library(page).locator('.shared-revision').filter({ hasText: name })).toContainText('Отозвана')
})
