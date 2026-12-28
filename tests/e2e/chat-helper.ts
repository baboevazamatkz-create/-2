import { expect, type Page } from '@playwright/test'
export async function openChatDraft(page: Page) {
  const turn=page.getByTestId('chat-turn').last()
  await expect(turn.getByRole('button',{name:'Открыть',exact:true})).toBeVisible({timeout:40000})
  await turn.getByRole('button',{name:'Открыть',exact:true}).click()
}
