import { test, expect } from '@playwright/test'

test('own project shortcuts ask for task details; do not create a fabricated work topic', async ({page}) => {
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByRole('button',{name:'Новый проект',exact:true}).click()
  await page.getByLabel('Название проекта').fill('Проверка новых обращений')
  await page.getByRole('button',{name:'Создать проект'}).click()
  await expect(page.locator('.switch')).toContainText('Проверка новых обращений')
  const input=page.getByLabel('Поручение',{exact:true}).last()
  await expect(page.getByRole('button',{name:'Выполнить'})).toBeDisabled()
  await input.click()
  await page.getByRole('button',{name:'Составить письмо',exact:true}).click()
  await expect(input).toHaveValue('Составь письмо ')
  await expect(input).toBeFocused()
  await expect(page.getByTestId('chat-turn')).toHaveCount(0)
  await input.fill('Создай произвольное техническое письмо')
  await page.getByRole('button',{name:'Подготовить акт',exact:true}).click()
  await expect(input).toHaveValue('Создай произвольное техническое письмо')
  await input.clear()
  await page.getByRole('button',{name:'Подготовить акт',exact:true}).click()
  await expect(input).toHaveValue('Подготовь акт ')
  await expect(page.getByTestId('chat-turn')).toHaveCount(0)
})

test('chat revocation and errors remain visible after reload', async ({page}) => {
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByText('Хандыга · учебный комплект ПТО').click()
  await expect(page.locator('.switch')).toContainText('Хандыга')
  const input=page.getByLabel('Поручение',{exact:true}).last()
  const response=page.waitForResponse(r=>r.url().endsWith('/command') && r.request().method()==='POST')
  await input.fill('Какой у нас аванс по этому объекту?')
  await input.press('Enter')
  const state=await (await response).json()
  await expect(page.getByTestId('chat-turn').last()).toContainText('15 %')
  const source=state.result.sources[0]
  // Real server review of exact source; revision changes under same document ID.
  const status=await page.evaluate(async ({pid,source})=>{
    const token=localStorage.getItem('stroysvod.acceptance.v1')||localStorage.getItem('stroysvod.bis2.lab')||localStorage.getItem('stroysvod.session')
    const headers={Authorization:'Bearer '+token,'Content-Type':'application/json'}
    const doc=await(await fetch('/api/p/'+pid+'/docs/'+source.doc,{headers})).json()
    return (await fetch('/api/p/'+pid+'/docs/'+source.doc+'/review',{method:'POST',headers,body:JSON.stringify({status:'rejected',version:doc.revision,facts:[]})})).status
  },{pid:state.project.id,source})
  expect(status).toBe(200)
  await page.reload()
  await input.click()
  const old=page.getByTestId('chat-turn').first()
  await expect(old).toContainText('Ответ скрыт: источник изменился')
  await expect(old).not.toContainText('15 %')
  // Exercise failure visibility without needing to race a real concurrent update.
  await page.route('**/api/p/*/command',r=>r.fulfill({status:409,json:{detail:'Проект изменился. Обновите страницу.'}}))
  await input.fill('Какой теперь аванс?')
  await input.press('Enter')
  await expect(page.getByTestId('chat-turn').last().getByRole('alert')).toContainText('Проект изменился')
  await page.reload()
  await input.click()
  await expect(page.getByTestId('chat-turn').last().getByRole('alert')).toContainText('Проект изменился')
})
