import { test, expect, type Page } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'

async function lab(page: Page) {
  page.on('pageerror', (e) => {
    throw e
  })
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByText('Хандыга · учебный комплект ПТО').click()
  await expect(page.locator('.switch')).toContainText('Хандыга', {
    timeout: 40000,
  })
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
test('Подсказка E5 для незнакомой метки требует решения инженера', async ({ page }) => {
  test.skip(!existsSync('.data/e5/model_quantized.onnx'), 'Требуется локальная E5')
  await lab(page)
  const buffer = execFileSync('python', [
    '-c',
    'import sys,docx; d=docx.Document(); d.add_heading("Акт освидетельствования скрытых работ"); d.add_paragraph("{{Название строительного объекта}}"); d.add_paragraph("{{Работы}}"); d.save(sys.stdout.buffer)',
  ])
  await page.getByTitle('Загрузить', { exact: true }).click()
  await page.locator('input[accept^=".pdf"]').setInputFiles({
    name: 'Другая форма.docx',
    mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    buffer,
  })
  const hint = page.getByText('Подсказка E5 · выбрать «Объект»')
  await expect(hint).toBeVisible()
  const field = page.getByLabel('Поле формы 1', { exact: true })
  await expect(field).toHaveValue('')
  await hint.click()
  await expect(field).toHaveValue('Объект')
  await expect(page.locator('.original .marked')).toContainText('строительного объекта')
  await field.selectOption('Участок')
  await expect(field).toHaveValue('Участок')
  await expect(page.getByText('Подтвердить данные')).toBeVisible()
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

test('Комплектность, скачиваемая версия просмотра схем и кнопки ПТО на телефоне', async ({ page }) => {
  await lab(page)
  await page.setViewportSize({ width: 390, height: 844 })
  const rail = page.locator('.phone .shortcuts')
  await expect(rail).toBeVisible()
  expect(await rail.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy()
  await rail.getByText('Комплектность').click()
  await expect(page.locator('.reply-body')).toContainText('схем')
  await page.keyboard.press('Escape')
  await rail.getByText('Аванс').click()
  await expect(page.locator('.reply-body')).toContainText('15 %')
  await page.keyboard.press('Escape')
  await page.locator('.phone .switch').click()
  const file = page.waitForEvent('download')
  await page.getByText('Скачать BIS Web для просмотра схем').click()
  const saved = await file
  expect(saved.suggestedFilename()).toEqual('BIS-Web.html')
  expect((await readFile(await saved.path())).equals(await readFile('dist-web/index.html'))).toBeTruthy()
})

test('Хандыга · просмотр и внутренний комплект с проверенными оригиналами', async ({ page }) => {
  await lab(page)
  await page.getByText('АОСР', { exact: true }).click()
  await page.getByText('Создать с пропусками').click()
  const proof = page.locator('.file-proof')
  await expect(proof).toBeVisible()
  const sheets = page.getByText('Посмотреть листы', { exact: true })
  if (await sheets.count()) {
    await sheets.click()
    await expect(page.getByAltText('Лист 1')).toBeVisible({ timeout: 40000 })
    await page.getByText('Увеличить', { exact: true }).click()
    await expect(page.getByAltText('Лист 1')).toHaveClass(/zoomed/)
    await page.keyboard.press('Escape')
  }
  const first = page.waitForEvent('download')
  await page.getByText('Скачать комплект ПТО').click()
  const zip = await readFile(await (await first).path())
  expect(zip.includes('manifest.json')).toBeTruthy()
  expect(zip.includes('index.html')).toBeTruthy()
  const next = page.waitForEvent('download')
  await ask(page, 'Пришли комплект ПТО', true)
  expect((await readFile(await (await next).path())).equals(zip)).toBeTruthy()
})

test('Редактирование основания, память и пауза переживают обновление страницы', async ({ page }) => {
  await lab(page)
  await ask(page, 'Составь АОСР на армирование плиты по имеющимся документам')
  await expect(page.locator('.file-proof')).toBeVisible()
  await page.getByText('Выбор для следующих поручений').click()
  await page.getByText('Запомнить бланк', { exact: true }).click()
  await expect(page.getByText('Забыть бланк', { exact: true })).toBeVisible()
  await page.getByText('Запомнить основание подписи').click()
  await expect(page.getByText('Забыть основание подписи')).toBeVisible()
  await page.getByText('Пауза', { exact: true }).click()
  await expect(page.getByText('Возобновить', { exact: true })).toBeVisible()
  await page.reload()
  await ask(page, 'Возобнови поручение')
  await expect(page.locator('.file-proof')).toBeVisible()
  await ask(page, 'Исправь дату', true)
  await expect(page.getByText(/Зависимые черновики/)).toBeVisible()
  await page.getByText('Добавить дату по выбранной записи').click()
  await page.getByLabel('Дата работ', { exact: true }).fill('18.04.2025')
  await page.getByText('Подтвердить данные').click()
  await expect(page.locator('.paper')).toContainText('18.04.2025')
  await expect(page.locator('.file-proof')).toBeVisible()
})
