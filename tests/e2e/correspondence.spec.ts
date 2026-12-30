import { openChatDraft } from './chat-helper'
import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { wordFixture, uploadFixture } from './word-fixture'
import { randomBytes } from 'node:crypto'
import { readFileSync } from 'node:fs'

test('Произвольная корреспонденция: бланк организации, черновик и несохранённый текст', async ({ page }) => {
  const marker = randomBytes(4).toString('hex')
  const name = 'Бланк переписки ' + marker + '.docx'
  const raw = wordFixture(`
import sys,docx
d=docx.Document()
d.sections[0].header.paragraphs[0].text="Фирменная шапка"
d.add_paragraph("Исходящая корреспонденция")
d.add_paragraph("{{Текст письма}}")
d.add_paragraph("Подпись: {{Подписант}}")
d.save(sys.argv[-1])
`)
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByRole('button',{name:'Новый проект с участниками',exact:true}).click()
  await page.getByLabel('Моя организация').fill('Учебная организация ' + marker)
  await page.getByLabel('Название проекта').fill('Стенд переписки ' + marker)
  await page.getByLabel('Заказчик', { exact: true }).fill('Учебный заказчик')
  await page.getByText('Создать и подключить базы').click()
  const bases = page.getByRole('region', { name: 'Три базы' })
  await page.getByTitle('Загрузить · База организации').click()
  await uploadFixture(page, {name, mimeType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer:raw})
  const review = page.getByRole('dialog', { name })
  await expect(review).toBeVisible()
  // SourceSetup's native implicit label includes its option text for exact-label
  // matching. Target the unique visible purpose selector by its actual option.
  const purpose = review.locator('.source-setup select:has(option[value="letter_form"])')
  await expect(purpose).toHaveCount(1)
  await expect(purpose).toBeVisible()
  await purpose.selectOption('letter_form')
  await expect(purpose).toHaveValue('letter_form')
  await review.getByText('Подтвердить данные', { exact: true }).click()
  await expect(bases.locator('.base-file').filter({hasText:name})).toBeVisible()
  await page.locator('nav').getByText('Схема проекта').click()
  const prompt = page.getByLabel('Поручение', {exact:true}).last()
  const question = 'Составь письмо заказчику с просьбой оформить пропуска монтажной бригаде, если согласован график работ'
  const proposed = 'Просим согласовать оформление пропусков монтажной бригаде при условии согласования графика работ.'
  // The explicit condition deliberately requires manual review: literal fallback
  // must not remove it or create a downloadable Word. Keep the real command
  // and save, script only the optional model capability and returned preview
  // for this UI interaction (Linux CI does not install Qwen).
  await page.route('**/api/p/*/command', async route => {
    if (route.request().postDataJSON()?.query !== question) return route.continue()
    const response = await route.fetch()
    const state = await response.json()
    await route.fulfill({response, json: {...state, localPlannerAvailable: true, localPlannerEnabled: true}})
  })
  await page.route('**/api/p/*/orders/*/correspondence-suggestion', async route => {
    const data = route.request().postDataJSON()
    await route.fulfill({json: {...data, suggestion: {text:proposed, method:'Подстановка для проверки UI', topic:'о пропусках монтажной бригады при согласовании графика работ'}}})
  })
  await prompt.fill(question)
  await prompt.press('Enter')
  await openChatDraft(page)
  const draft = page.getByRole('dialog',{name:'Письмо по форме организации'})
  const body = draft.getByLabel('Текст письма (черновик, не подтверждённые факты)')
  const userText = 'Просим согласовать оформление пропусков для монтажной бригады при условии согласования графика работ.\nСписок передадим отдельно.'
  await expect(body).toBeVisible()
  await expect(draft.getByRole('button',{name:'Скачать Word'})).toHaveCount(0)
  await draft.getByRole('button',{name:'Предложить нейтральную формулировку'}).click()
  await expect(draft.getByText(proposed,{exact:true})).toBeVisible()
  await expect(body).toHaveValue('')
  await expect(draft.getByRole('button',{name:'Скачать Word'})).toHaveCount(0)
  await draft.getByRole('button',{name:'Перенести предложенный текст в редактор'}).click()
  await expect(body).toHaveValue(proposed)
  await body.fill(userText)
  await draft.getByRole('button',{name:'Вставить и проверить текст письма'}).click()
  await expect(draft.locator('.paper')).toContainText('ЧЕРНОВИК')
  await expect(draft.locator('.paper')).not.toContainText('⟦Подписант⟧')
  // Chat explicitly permits safe partial Word; older/manual drafts may still need consent.
  const partial=draft.getByRole('button',{name:'Создать с пропусками'})
  if(await partial.isVisible()) await partial.click()
  const save = draft.getByRole('button',{name:'Скачать Word'})
  await expect(save).toBeEnabled()
  const download = page.waitForEvent('download')
  await save.click()
  const bytes = readFileSync((await (await download).path())!)
  const text = execFileSync('python',['-c',`
import sys,io,docx
d=docx.Document(io.BytesIO(sys.stdin.buffer.read()))
print(d.sections[0].header.paragraphs[0].text)
print("\\n".join(p.text for p in d.paragraphs))
`],{input:bytes,encoding:'utf8'})
  expect(text).toContain('Фирменная шапка')
  expect(text.replace(/\r\n/g, '\n')).toContain(userText)
  expect(text).not.toContain('⟦Подписант⟧')
  expect(text).not.toContain('приостанов')
  await body.fill('Несохранённый черновик')
  await expect(save).toBeDisabled()
  await expect(draft.getByRole('button',{name:'Скачать комплект ПТО'})).toHaveCount(0)
  await expect(draft.getByText(/Есть несохранённый текст/)).toBeVisible()
})

test('Обычный фирменный бланк без меток: одно подтверждение, свой Word вместо образца', async ({ page }) => {
  const marker = randomBytes(4).toString('hex')
  const name = 'Фирменный бланк письма ' + marker + '.docx'
  const raw = wordFixture(`
import sys,docx
d=docx.Document()
d.sections[0].header.paragraphs[0].text="Фирменная шапка "+sys.argv[1]
d.add_paragraph("Исходящая корреспонденция")
d.add_paragraph()
d.add_paragraph("Исполнитель:")
d.save(sys.argv[-1])
`, [marker])
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByRole('button',{name:'Новый проект с участниками',exact:true}).click()
  await page.getByLabel('Моя организация').fill('Учебная организация ' + marker)
  await page.getByLabel('Название проекта').fill('Стенд обычного бланка ' + marker)
  await page.getByLabel('Заказчик', { exact: true }).fill('Учебный заказчик')
  await page.getByText('Создать и подключить базы').click()
  const bases = page.getByRole('region', { name: 'Три базы' })
  await page.getByTitle('Загрузить · База организации').click()
  await uploadFixture(page, {name, mimeType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer:raw})
  const review = page.getByRole('dialog', { name })
  await expect(review).toBeVisible()
  await expect(review.locator('.source-setup select:has(option[value="letter_form"])')).toHaveValue('letter_form')
  await review.getByRole('button',{name:'Использовать найденный пустой абзац'}).click()
  await expect(review.getByLabel('Поле формы 1',{exact:true})).toHaveValue('Текст письма')
  await review.getByText('Подтвердить данные',{exact:true}).click()
  await expect(bases.locator('.base-file').filter({hasText:name})).toBeVisible()
  await page.locator('nav').getByText('Схема проекта').click()
  const prompt=page.getByLabel('Поручение',{exact:true}).last()
  await prompt.fill('Сделать письмо в адрес заказчика')
  await prompt.press('Enter')
  await openChatDraft(page)
  const draft=page.getByRole('dialog',{name:'Письмо по форме организации'})
  await expect(draft.getByText('Бланк: '+name,{exact:true})).toBeVisible()
  await expect(draft.getByText(/Уточните тему и цель письма/)).toBeVisible()
  await expect(draft.getByRole('button',{name:'Скачать Word'})).toHaveCount(0)
  const message='Просим согласовать размещение кабельных лотков.'
  await draft.getByLabel('Текст письма (черновик, не подтверждённые факты)').fill(message)
  await draft.getByRole('button',{name:'Вставить и проверить текст письма'}).click()
  await expect(draft.locator('.paper')).toContainText(message)
  const save = draft.getByRole('button',{name:'Скачать Word'})
  if (!await save.isVisible())
    await draft.getByRole('button',{name:/Создать с пропусками|Собрать Word/}).click()
  await expect(save).toBeEnabled()
  const download=page.waitForEvent('download')
  await save.click()
  const file=await (await download).path()
  const text=execFileSync('python',['-c',`
import sys,docx
d=docx.Document(sys.argv[1])
print(d.sections[0].header.paragraphs[0].text)
print("\\n".join(p.text for p in d.paragraphs))
`,file],{encoding:'utf8'})
  expect(text).toContain('Фирменная шапка '+marker)
  expect(text).toContain(message)
  expect(text).toContain('Исполнитель:')
  expect(text).not.toContain('приостанов')
})

for (const fixture of [
  {
    title: 'Номинальная тема автоматически даёт нейтральный Word на своём бланке без модели',
    question: 'Составь письмо о прекращении работ',
    explanation: /Нейтральный черновик составлен по точной теме/,
    body: /Просим рассмотреть вопрос о прекращении работ/,
    rendered: 'о прекращении работ',
    forbidden: 'Работы прекращены',
  },
  {
    title: 'Дословная просьба автоматически даёт Word на своём бланке без модели',
    question: 'Составь письмо заказчику с просьбой оформить пропуска монтажной бригаде',
    explanation: /Черновик составлен из дословной просьбы пользователя/,
    body: 'Просим оформить пропуска монтажной бригаде.',
    rendered: 'Просим оформить пропуска монтажной бригаде.',
    forbidden: 'Пропуска оформлены',
  },
]) {
test(fixture.title, async ({page})=>{
  const marker=randomBytes(4).toString('hex')
  const name='Фирменный автоматический бланк '+marker+'.docx'
  const raw=wordFixture(`
import sys,docx
d=docx.Document()
d.sections[0].header.paragraphs[0].text="Фирменная шапка "+sys.argv[1]
d.add_paragraph("Исходящая корреспонденция")
d.add_paragraph("{{Текст письма}}")
d.add_paragraph("Подпись: {{Подписант}}")
d.save(sys.argv[-1])
`,[marker])
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByRole('button',{name:'Новый проект с участниками',exact:true}).click()
  await page.getByLabel('Моя организация').fill('Учебная организация '+marker)
  await page.getByLabel('Название проекта').fill('Автоматический черновик '+marker)
  await page.getByLabel('Заказчик',{exact:true}).fill('Учебный заказчик')
  await page.getByText('Создать и подключить базы').click()
  const bases=page.getByRole('region',{name:'Три базы'})
  await page.getByTitle('Загрузить · База организации').click()
  await uploadFixture(page,{name,mimeType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',buffer:raw})
  const review=page.getByRole('dialog',{name})
  await expect(review).toBeVisible()
  await review.getByText('Подтвердить данные',{exact:true}).click()
  await page.locator('nav').getByText('Схема проекта').click()
  const prompt=page.getByLabel('Поручение',{exact:true}).last()
  await prompt.fill(fixture.question)
  await prompt.press('Enter')
  await openChatDraft(page)
  const draft=page.getByRole('dialog',{name:'Письмо по форме организации'})
  await expect(draft.getByText('Бланк: '+name,{exact:true})).toBeVisible()
  await expect(draft.getByText(fixture.explanation)).toBeVisible()
  await expect(draft.getByLabel('Текст письма (черновик, не подтверждённые факты)')).toHaveValue(fixture.body)
  const save=draft.getByRole('button',{name:'Скачать Word'})
  await expect(save).toBeEnabled()
  const download=page.waitForEvent('download')
  await save.click()
  const bytes=readFileSync((await (await download).path())!)
  const text=execFileSync('python',['-c',`
import sys,io,docx
d=docx.Document(io.BytesIO(sys.stdin.buffer.read()))
print(d.sections[0].header.paragraphs[0].text)
print("\\n".join(p.text for p in d.paragraphs))
`],{input:bytes,encoding:'utf8'})
  expect(text).toContain('Фирменная шапка '+marker)
  expect(text).toContain(fixture.rendered)
  expect(text).toContain('не подписано')
  expect(text).not.toContain(fixture.forbidden)
})
}
