import { test, expect, type Page } from '@playwright/test'
import { readFile } from 'node:fs/promises'

async function lab(page: Page) {
  page.on('pageerror', (e) => {
    throw e
  })
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByText('Хандыга · учебный комплект ПТО').click()
  await expect(page.locator('.switch')).toContainText('Хандыга', { timeout: 40000 })
}
async function ask(page: Page, text: string, follow = false) {
  const input = page.getByLabel(follow ? 'Продолжить поручение' : 'Поручение', { exact: true }).last()
  await input.fill(text)
  await input.press('Enter')
}

test('Хандыга · условное согласие, тот же файл после обновления, вопросы и источники', async ({ page }) => {
  await lab(page)
  await ask(page, 'Подготовь АОСР по загруженным документам на армирование плиты')
  const paper = page.locator('.paper')
  await expect(paper).toContainText('У-С-89')
  await expect(paper).toContainText('⟦Дата работ⟧')
  await expect(paper).not.toContainText('А–В')
  await expect(page.getByText('Скачать Word')).toHaveCount(0)
  await ask(page, 'Сделай из того, что есть. Остальное допишу', true)
  await expect(page.locator('.file-proof')).toBeVisible()
  const first = page.waitForEvent('download')
  await page.getByText('Скачать Word').click()
  const bytes = await readFile(await (await first).path())
  expect(bytes.subarray(0, 2).toString()).toBe('PK')
  await page.reload()
  await ask(page, 'Кто должен подписать этот акт?')
  await expect(page.locator('.reply-body')).toContainText('Примеров')
  await expect(page.locator('.answer-panel .source').first()).toContainText('Приказ')
  await page.keyboard.press('Escape')
  await ask(page, 'Какой у нас аванс по этому объекту?')
  await expect(page.locator('.reply-body')).toContainText('15 %')
  await page.keyboard.press('Escape')
  const again = page.waitForEvent('download')
  await ask(page, 'Пришли файл')
  expect((await readFile(await (await again).path())).equals(bytes)).toBeTruthy()
  await page.keyboard.press('Escape')
  await page.locator('nav').getByText('Поручения').click()
  await expect(page.locator('.docrow')).toHaveCount(1)
})
test('Выбор бланка, координаты поля, мобильный вид', async ({ page }) => {
  await lab(page)
  await ask(page, 'Подготовь письмо заказчику по объекту Хандыга о переносе сроков')
  await expect(page.locator('.paper')).toContainText('У-95')
  await expect(page.locator('.paper')).not.toContainText('приостанов')
  await expect(page.locator('.file-proof')).toBeVisible()
  await page.getByText('Открыть бланк').click()
  await page.getByText(/Карта полей ·/).click()
  await page.locator('.map-entry button').first().click()
  await expect(page.locator('.original .marked')).toBeVisible()
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(page.getByText('Подтвердить данные')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByText('Скачать Word')).toBeVisible()
  expect(await page.getByRole('dialog').evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy()
})
