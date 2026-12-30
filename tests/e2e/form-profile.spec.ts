import { openChatDraft } from './chat-helper'
import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { wordFixture, uploadFixture } from './word-fixture'
import { randomBytes } from 'node:crypto'
import { readFileSync } from 'node:fs'

test('Подтверждение профиля плановой формы, устаревшая версия и редактируемый Word', async ({ page }) => {
  const marker = randomBytes(4).toString('hex')
  const name = 'Лист ' + marker + '.docx'
  const raw = wordFixture(`
import sys, docx
d = docx.Document()
d.add_heading("Лист планирования", 1)
for label in ("Работы","Объём","Единица","Номер зоны"):
    p = d.add_paragraph(label + ": ")
    p.add_run("{{" + label + "}}")
d.save(sys.argv[-1])
`)
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByRole('button',{name:'Новый проект с участниками',exact:true}).click()
  await page.getByLabel('Моя организация').fill('Учебная организация')
  await page.getByLabel('Название проекта').fill('Плановый стенд ' + marker)
  await page.getByLabel('Заказчик', { exact: true }).fill('Учебный заказчик')
  await page.getByText('Создать и подключить базы').click()
  const bases = page.getByRole('region', { name: 'Три базы' })
  const upload = async (base: string, name: string, buffer: Buffer, mimeType: string) => {
    await page.getByTitle('Загрузить · ' + base).click()
    await uploadFixture(page, { name, mimeType, buffer })
    await page.getByText('Подтвердить данные', { exact: true }).click()
    await expect(bases.locator('.base-file').filter({ hasText: name })).toBeVisible()
  }
  await upload(
    'База проекта',
    'Смета.csv',
    Buffer.from('Работы;Объём;Единица\nМонтаж короба К-' + marker + ';37;м\n'),
    'text/csv',
  )
  await upload(
    'База знаний',
    name,
    raw,
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  )
  await bases.locator('.base-file').filter({ hasText: name }).click()
  const review = page.getByRole('dialog', { name })
  await review.getByRole('button', { name: 'Настроить профиль формы' }).click()
  const editor = page.getByRole('dialog', { name: 'Профиль формы' })
  const confirm = editor.getByRole('button', { name: 'Подтвердить профиль формы' })
  const ack = editor.getByLabel('Подтверждаю назначения всех мест заполнения и создание новой редакции.')
  await expect(confirm).toBeDisabled()
  await expect(editor.getByText('Неизвестная метка: только ручное заполнение.')).toBeVisible()
  async function configure() {
    await editor.getByLabel('Назначение формы').selectOption('planned')
    await editor.getByLabel('Вид записи-основания').selectOption('estimate')
    await editor.getByLabel('Поле идентификации сущности').selectOption('Работы')
    await editor.getByLabel('Назначение поля «Работы»').selectOption('manual')
    await editor.getByRole('button', { name: 'Предложить назначения по записи-основанию' }).click()
    await expect(editor.getByLabel('Назначение поля «Работы»')).toHaveValue('manual')
    await editor.getByLabel('Назначение поля «Работы»').selectOption('')
    await editor.getByRole('button', { name: 'Предложить назначения по записи-основанию' }).click()
    for (const key of ['Работы', 'Объём', 'Единица']) {
      await expect(editor.getByLabel('Назначение поля «' + key + '»')).toHaveValue('planned')
      await expect(editor.getByLabel('Вид источника поля «' + key + '»')).toHaveValue('estimate')
    }
    await expect(editor.getByLabel('Назначение поля «Номер зоны»')).toHaveValue('manual')
    await expect(editor.getByText('Смысловые поля · 4 из 4')).toBeVisible()
    await expect(confirm).toBeDisabled()
    await ack.check()
    await expect(confirm).toBeEnabled()
  }
  await configure()
  // Competing project edit between form configuration and approval: server
  // must reject the exact pinned version; refresh never silently re-approves.
  const update = await page.evaluate(async () => {
    const token =
      localStorage.getItem('stroysvod.acceptance.v1') ||
      localStorage.getItem('stroysvod.bis2.lab') ||
      localStorage.getItem('stroysvod.session')
    const headers = { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' }
    const ws = await (await fetch('/api/workspace', { headers })).json()
    const point = ws.project.blocks[0]
    return (
      await fetch('/api/p/' + ws.project.id + '/positions', {
        headers,
        method: 'POST',
        body: JSON.stringify([{ id: point.id, x: point.x, y: point.y }]),
      })
    ).status
  })
  expect(update).toBe(200)
  await confirm.click()
  await expect(editor.getByRole('alert')).toContainText('Сервер не подтвердил профиль')
  await editor.getByRole('button', { name: 'Обновить редакцию и профиль' }).click()
  await configure()
  await confirm.click()
  await expect(review.getByRole('button', { name: 'Профиль подтверждён · открыть' })).toBeVisible()
  await review.getByRole('button', { name: 'Профиль подтверждён · открыть' }).click()
  await expect(editor.getByRole('status')).toContainText('Профиль подтверждён для этой редакции')
  await expect(ack).not.toBeChecked()
  await editor.getByRole('button', { name: 'Закрыть' }).click()
  await review.getByRole('button', { name: 'Закрыть' }).click()
  await page.locator('nav').getByText('Схема проекта').click()
  const input = page.getByLabel('Поручение', { exact: true }).last()
  await input.fill('Создай лист планирования для монтажа короба К-' + marker + ' с пропусками')
  await input.press('Enter')
  await openChatDraft(page)
  await expect(page.locator('.paper')).toContainText('37')
  await expect(page.locator('.paper')).not.toContainText('⟦Номер зоны⟧')
  const download = page.waitForEvent('download')
  await page.getByRole('dialog').getByRole('button', { name: 'Скачать Word' }).click()
  const bytes = readFileSync((await (await download).path())!)
  const text = execFileSync(
    'python',
    [
      '-c',
      `
import sys, io, docx
d=docx.Document(io.BytesIO(sys.stdin.buffer.read()))
print("\\n".join(p.text for p in d.paragraphs))
`,
    ],
    { input: bytes, encoding: 'utf8' },
  )
  expect(text).toContain('Монтаж короба К-' + marker)
  expect(text).toContain('37')
  expect(text).not.toContain('⟦Номер зоны⟧')

  // CI does not download Qwen. Script ONLY its proposed choice, then check the
  // real browser confirmation and actual server's revision-bound Word response.
  await page.getByRole('button', { name: 'Закрыть' }).last().click()
  const current = await page.evaluate(async (filename) => {
    const token = localStorage.getItem('stroysvod.acceptance.v1') ||
      localStorage.getItem('stroysvod.bis2.lab') ||
      localStorage.getItem('stroysvod.session')
    const headers = { Authorization: 'Bearer ' + token }
    const state = await (await fetch('/api/workspace', { headers })).json()
    const doc = state.project.docs.find((d: {name:string}) => d.name === filename)
    const detail = await (await fetch('/api/p/' + state.project.id + '/docs/' + doc.id, { headers })).json()
    return { state, detail }
  }, name)
  const paraphrase = 'Подготовь карточку будущей операции для монтажа короба К-' + marker
  const chosenQuery = 'Создай Лист планирования для монтажа короба К-' + marker + ' с пропусками'
  const suggestion = {
    id: current.detail.id, revision: current.detail.revision, digest: current.detail.digest,
    title: 'Лист планирования', query: chosenQuery,
  }
  await page.route('**/api/p/*/command', async (route) => {
    if (route.request().postDataJSON()?.query !== paraphrase) return route.continue()
    await route.fulfill({ json: {
      ...current.state,
      result: {kind: 'clarify', intent: 'custom', method: 'Подстановочная проверка UI',
        answer: 'Предложение формы требует подтверждения', sources: [], formSuggestion: suggestion},
    }})
  })
  await input.fill(paraphrase)
  await input.press('Enter')
  await expect(page.getByText('Поручение после уточнения: ' + chosenQuery, { exact: true })).toBeVisible()
  const confirmed = page.waitForRequest((req) =>
    req.url().endsWith('/command') && req.postDataJSON()?.formChoice?.id === suggestion.id)
  await page.getByRole('button', { name: 'Подтвердить форму и подготовить черновик' }).click()
  expect((await confirmed).postDataJSON().formChoice).toEqual({
    id: suggestion.id, revision: suggestion.revision, digest: suggestion.digest,
  })
  await openChatDraft(page)
  await expect(page.locator('.paper')).toContainText('37')
  await expect(page.locator('.paper')).not.toContainText('⟦Номер зоны⟧')
})
