import { openChatDraft } from './chat-helper'
import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { wordFixture, uploadFixture } from './word-fixture'
import { randomBytes } from 'node:crypto'
import { readFileSync } from 'node:fs'

test('Незнакомая форма из трёх баз и повторное скачивание после перезагрузки', async ({ page }) => {
  const marker = randomBytes(4).toString('hex')
  const form = wordFixture(`
import sys, docx
d = docx.Document()
d.add_heading("Лист наладки " + sys.argv[1], 1)
d.add_paragraph("{{Работы}}")
d.add_paragraph("{{Протокол}}")
d.add_paragraph("{{Требуется}}")
d.save(sys.argv[-1])
`, [marker])
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByRole('button',{name:'Новый проект с участниками',exact:true}).click()
  await page.getByLabel('Моя организация').fill('Макет')
  await page.getByLabel('Название проекта').fill('Стенд Янтарь')
  await page.getByLabel('Заказчик', { exact: true }).fill('Учебная мастерская')
  await page.getByText('Создать и подключить базы').click()
  const upload = async (base: string, name: string, data: string | Buffer) => {
    await page.getByTitle('Загрузить · ' + base).click()
    await uploadFixture(page, {
      name,
      mimeType:
        typeof data === 'string'
          ? 'text/plain'
          : 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      buffer: typeof data === 'string' ? Buffer.from(data) : data,
    })
    await page.getByText('Подтвердить данные', { exact: true }).click()
    await expect(page.locator('.base-file').filter({ hasText: name })).toBeVisible()
  }
  await upload('База проекта', 'Журнал.txt', 'Работы: Балансировка ротора')
  await upload(
    'База проекта',
    'Протокол испытаний.txt',
    'Работы: Балансировка ротора\nПротокол: П-' + marker,
  )
  await upload('База знаний', 'Регламент.txt', 'Работы: Балансировка ротора\nТребуется: контроль вибрации')
  await upload('База организации', '37.docx', form)
  await page.locator('nav').getByText('Схема проекта').click()
  const ask = async (q: string) => {
    const input = page.getByLabel('Поручение', { exact: true }).last()
    await input.fill(q)
    await input.press('Enter')
  }
  await ask('Оформи лист наладки ' + marker + ' по балансировке ротора')
  await openChatDraft(page)
  await expect(page.locator('.paper')).toContainText('контроль вибрации')
  const first = page.waitForEvent('download')
  await page.getByRole('dialog').getByText('Скачать Word').click()
  const file = await (await first).path()
  const text = execFileSync('pandoc', ['-f', 'docx', '-t', 'plain', file], { encoding: 'utf8' })
  for (const needle of ['П-' + marker, 'Балансировка ротора', 'контроль вибрации'])
    expect(text).toContain(needle)
  await page.reload()
  const second = page.waitForEvent('download')
  await ask('Пришли файл')
  expect(readFileSync(await (await second).path()).equals(readFileSync(file))).toBe(true)
})
