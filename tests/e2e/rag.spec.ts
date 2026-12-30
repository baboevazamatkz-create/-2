import { openChatDraft } from './chat-helper'
import { openUploadedReview } from './word-fixture'
import { test, expect } from '@playwright/test'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { execFileSync } from 'node:child_process'

test('Три базы · новый проект, девять Word и Excel, ответ, КП, акт', async ({ page }) => {
  test.setTimeout(240000)
  const dir = mkdtempSync(join(tmpdir(), 'bis-check-'))
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  try {
    execFileSync('python', ['tests/rag_examples.py', dir])
    await page.goto('/')
    await page.locator('.switch').click()
    await page.getByRole('button',{name:'Новый проект с участниками',exact:true}).click()
    await page.getByLabel('Моя организация').fill('ООО СтройПроверка')
    await page.getByLabel('Название проекта').fill('Терминал')
    await page.getByLabel('Заказчик', { exact: true }).fill('ООО Учебный порт')
    await page.getByLabel(/Субподрядчики через/).fill('ООО БетонПример')
    await page.getByText('Создать и подключить базы').click()
    const groups = {
      'База знаний': ['АОСР.docx', 'Регламент.docx'],
      'База организации': ['Коммерческое предложение.docx'],
      'База проекта': [
        'Договор генподряда.docx',
        'Договор субподряда.docx',
        'Журнал работ.docx',
        'Рабочая документация КЖ.docx',
        'Рабочая документация.xlsx',
        'Смета.xlsx',
      ],
    }
    for (const [base, files] of Object.entries(groups)) {
      for (const f of files) {
        await page.getByTitle('Загрузить · ' + base).click()
        await page.locator('input[accept^=".pdf"]').setInputFiles(join(dir, f))
        await openUploadedReview(page,f)
        await page.getByText('Подтвердить данные', { exact: true }).click({ timeout: 45000 })
        await expect(page.locator('.base-file').filter({ hasText: f })).toBeVisible()
        // The registry no longer displays technical vector counts. Check the
        // underlying index for the exact uploaded revision instead.
        await expect.poll(async()=>page.evaluate(async name=>{
          const token=localStorage.getItem('stroysvod.session')||localStorage.getItem('stroysvod.acceptance.v1')||localStorage.getItem('stroysvod.bis2.lab')
          const response=await fetch('/api/workspace',{headers:{Authorization:'Bearer '+token}})
          const {project}=await response.json()
          const doc=project.docs.find((d:{name:string})=>d.name===name)
          return doc ? (project.vectors?.[doc.id]||0) : 0
        },f),{timeout:50000}).toBeGreaterThan(0)
      }
    }
    await page.locator('nav').getByText('Схема проекта').click()
    await page.reload()
    const ask = async (q: string) => {
      const input = page.getByLabel('Поручение', { exact: true }).last()
      await input.fill(q)
      await input.press('Enter')
    }
    await ask('Какая сумма отведена на разработку котлована под фундамент Ф-2?')
    const answer = page.locator('.reply-body').last()
    await expect(answer).toContainText('120 м³')
    await expect(answer).toContainText('совпадает')
    console.log(await answer.innerText())
    await page.keyboard.press('Escape')
    for (const [q, needle] of [
      ['Подготовь коммерческое предложение на устройство временной дороги', 'БИН 000000000007'],
      ['Подготовь АОСР на устройство фундамента Ф-2', 'КЖ-22'],
    ]) {
      await ask(q)
      await openChatDraft(page)
      await expect(page.locator('.paper')).toContainText(needle)
      await expect(page.locator('.file-proof')).toBeVisible()
      const download = page.waitForEvent('download')
      await page.getByRole('dialog').getByText('Скачать Word').click()
      const file = await download
      const parsed = execFileSync('pandoc', ['-f', 'docx', '-t', 'plain', await file.path()], {
        encoding: 'utf8',
      })
      expect(parsed).toContain(needle)
      if (q.includes('АОСР')) expect(parsed).toContain('11.03.2025')
      console.log(parsed)
      await page.keyboard.press('Escape')
    }
    expect(errors).toEqual([])
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('Терминал · телефон, загрузка примера и четыре поручения', async ({ page }) => {
  test.setTimeout(150000)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await page.getByRole('button',{name:'Показать боковую панель'}).click()
  await page.locator('aside .switch').click()
  await page.getByText('Открыть учебный проект «Терминал»').click()
  await expect(page.locator('.canvas.phone')).toBeVisible()
  await page.getByLabel('Поручение',{exact:true}).click()
  const rail = page.locator('.phone .shortcuts')
  await expect(rail).toBeVisible()
  for (const [name, needle] of [
    ['Котлован Ф-2', '1 850 000 тг'],
    ['Сверить Ф-20', '504 м³'],
    ['Составить КП', 'временной дороги'],
    ['АОСР на Ф-2', 'КЖ-22'],
  ]) {
    await page.getByLabel('Поручение',{exact:true}).click()
    await rail.getByText(name, { exact: true }).click()
    if (name === 'Составить КП' || name === 'АОСР на Ф-2') { await openChatDraft(page); await expect(page.getByRole('dialog')).toContainText(needle, { timeout: 40000 }) }
    else await expect(page.getByTestId('chat-turn').last()).toContainText(needle, {timeout:40000})
    await page.keyboard.press('Escape')
    const canvas=page.getByRole('button',{name:'К схеме',exact:true})
    if(await canvas.isVisible())await canvas.click()
  }
})
