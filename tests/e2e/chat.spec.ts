import { test, expect } from '@playwright/test'
import { openChatDraft } from './chat-helper'

test('помощник отвечает в чате, черновик открывается по кнопке, история переживает обновление', async ({page}) => {
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByText('Хандыга · учебный комплект ПТО').click()
  await expect(page.locator('.switch')).toContainText('Хандыга')
  const ask=async(q:string) => {
    const input=page.getByLabel('Поручение',{exact:true}).last()
    await input.fill(q)
    await input.press('Enter')
  }
  const q='Какой у нас аванс по этому объекту?'
  await ask(q)
  const history=page.getByRole('log',{name:'Чат помощника'})
  await expect(history).toContainText(q)
  await expect(history).toContainText('15 %')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await ask('Подготовь АОСР на армирование плиты')
  await expect(history.getByTestId('chat-turn')).toHaveCount(2)
  await expect(history.getByTestId('chat-turn').last().getByRole('button',{name:'Открыть',exact:true})).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await openChatDraft(page)
  await expect(page.locator('.paper')).toBeVisible()
  await page.keyboard.press('Escape')
  await page.locator('nav').getByText('Поручения').click()
  await expect(history).toContainText(q)
  await page.reload()
  await expect(history.getByTestId('chat-turn')).toHaveCount(2)
  await expect(history).toContainText('15 %')
  await openChatDraft(page)
  await expect(page.locator('.paper')).toBeVisible()
  await page.keyboard.press('Escape')
  await page.locator('.switch').click()
  await page.getByText('ЖК «Орбита»', {exact:false}).first().click()
  await expect(page.locator('.switch')).not.toContainText('Хандыга')
  await expect(history).toHaveCount(0)
})
