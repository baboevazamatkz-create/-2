import { expect, type Page } from '@playwright/test'
// Explicit advanced editor for legacy review/selection tests; generated
// files themselves are now delivered directly from chat.
export async function openChatDraft(page: Page) {
  const turn=page.getByTestId('chat-turn').last()
  const card=turn.locator('.chat-file')
  await expect(card).toBeVisible({timeout:60000})
  const id=await card.getAttribute('data-draft-id')
  const correction=turn.getByRole('button',{name:'Исправить источник'})
  if(await correction.isVisible()){await correction.click();return}
  // Only explicit advanced review via the order registry, never a form clarification popup.
  if(await page.locator('.review-fields').isVisible()) return
  const full=page.getByRole('button',{name:'Открыть чат полностью'})
  if(await full.isVisible()) await full.click()
  else if(!await page.locator('.orders-page').isVisible()) await page.locator('nav').getByText('Поручения',{exact:false}).first().click()
  const row=page.locator('.orders-page .docrow[data-draft-id="'+id+'"]')
  await expect(row).toBeVisible()
  await row.getByRole('button',{name:'Настроить черновик'}).click()
}
