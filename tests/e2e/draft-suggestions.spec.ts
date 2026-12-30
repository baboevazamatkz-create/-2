import { openChatDraft } from './chat-helper'
import { test, expect } from '@playwright/test'
import {execFileSync} from 'node:child_process'
import {wordFixture,uploadFixture} from './word-fixture'

test('Непроверенные сведения показаны отдельно от подтвержденных полей', async ({page}) => {
  await page.goto('/')
  await expect(page.locator('.project-card')).toBeVisible()
  await page.locator('.switch').click()
  await page.getByRole('button',{name:'Новый проект с участниками',exact:true}).click()
  await page.getByLabel('Моя организация').fill('Учебный Маяк')
  await page.getByLabel('Название проекта').fill('Узел Бирюза')
  await page.getByLabel('Заказчик', {exact:true}).fill('Учебный заказчик')
  await page.getByText('Создать и подключить базы').click()
  await page.getByTitle('Загрузить · База организации').click()
  const form=wordFixture('import sys;from docx import Document;d=Document();d.add_heading("Коммерческое предложение");d.add_paragraph("{{Договор}}");d.add_paragraph("{{Дополнительные работы}}");d.add_paragraph("{{Сумма}}");d.save(sys.argv[1])')
  await uploadFixture(page,{name:'Бланк КП.docx',mimeType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',buffer:form})
  await page.getByRole('button',{name:'Подтвердить данные',exact:true}).click()
  await page.getByTitle('Загрузить · База проекта').click()
  const posted = page.waitForResponse(r => r.request().method()==='POST' && r.url().includes('/upload?') && r.ok())
  await page.locator('input[accept^=".pdf"]').setInputFiles({name:'Договор.txt',mimeType:'text/plain',buffer:Buffer.from('Договор: УЧ-827\nОбъект: Узел Бирюза')})
  await page.getByRole('button',{name:/^Загрузить \(/}).click()
  await posted
  await page.locator('nav').getByText('Схема проекта').click()
  const input = page.getByLabel('Поручение',{exact:true}).last()
  await input.fill('Подготовь коммерческое предложение на замену теплоизоляции')
  await input.press('Enter')
  await openChatDraft(page)
  const hint=page.getByTestId('provisional-field').filter({hasText:'УЧ-827'})
  await expect(hint).toContainText('не проверено')
  await expect(hint).toContainText('Договор.txt')
  await expect(page.locator('.paper')).not.toContainText('⟦Договор⟧')
  // Chat already authorizes the partial draft. An additional confirmation
  // is unnecessary, but the separate appendix must still be present.
  await expect(page.getByRole('dialog').getByRole('button',{name:'Скачать Word'})).toBeVisible()
  const download=page.waitForEvent('download')
  await page.getByRole('dialog').getByRole('button',{name:'Скачать Word'}).click()
  const file=await download
  expect(file.suggestedFilename()).toMatch(/\.docx$/)
  const text=execFileSync('pandoc',['-f','docx','-t','plain',(await file.path())!],{encoding:'utf8'})
  expect(text).toContain('УЧ-827')
  expect(text).toContain('НЕ ПРОВЕРЕНО')
})
