import { test, expect, chromium } from '@playwright/test'

test('Workspace keeps compact chat, separate AI settings, and full conversation', async ({ page }) => {
  await page.goto('/')
  const header = page.locator('header')
  await expect(header.getByRole('button', {name:'Добавить блок'})).toBeVisible()
  await expect(header.getByRole('button', {name:'Очередь загрузки'})).toBeVisible()
  await expect(header.getByRole('button', {name:'Поиск', exact:true})).toHaveCount(0)
  await expect(header.getByRole('button', {name:'Загрузить', exact:true})).toHaveCount(0)
  await expect(page.locator('.arrange,.magic')).toHaveCount(0)
  await expect(page.locator('nav > button').nth(1)).toHaveText('Три базы')
  await page.locator('nav').getByRole('button',{name:'Три базы'}).click()
  await expect(page.getByRole('dialog',{name:'Три базы помощника'})).toBeVisible()
  await expect(page.getByText('Локальное понимание поручений',{exact:true})).toHaveCount(0)
  await page.keyboard.press('Escape')
  await page.getByRole('button',{name:'Подключение ИИ'}).click()
  await expect(page.getByRole('dialog',{name:'Подключение ИИ'})).toBeVisible()
  await expect(page.getByText('Локальное понимание поручений',{exact:true})).toBeVisible()
  await page.locator('.tabbar').getByText('Подключения',{exact:true}).click()
  await expect(page.locator('.tabbar').getByText('Подключения',{exact:true})).toHaveClass('current')
  await page.keyboard.press('Escape')
  const input=page.getByLabel('Поручение',{exact:true})
  await expect(page.locator('.chat-panel,.shortcuts')).toHaveCount(0)
  await input.fill('Черновик поручения')
  await expect(page.locator('.chat-panel')).toBeVisible()
  await page.locator('.react-flow__pane').click({position:{x:20,y:110}})
  await expect(page.locator('.chat-panel')).toHaveCount(0)
  await expect(input).toHaveValue('Черновик поручения')
  await input.click()
  await page.getByRole('button',{name:'Открыть чат полностью'}).click()
  await expect(page.locator('.composer-full')).toBeVisible()
  await expect(input).toHaveValue('Черновик поручения')
  await page.getByRole('button',{name:'К схеме'}).click()
  await expect(input).toHaveValue('Черновик поручения')
  await expect(page.locator('.chat-panel')).toHaveCount(0)
  await page.setViewportSize({width:390,height:844})
  await input.click()
  await expect(page.locator('.chat-panel')).toBeVisible()
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy()
  await page.getByRole('button',{name:'Открыть чат полностью'}).click()
  await expect(page.locator('.composer-full')).toBeVisible()
  await expect(input).toHaveValue('Черновик поручения')
})

test('Microphone level reflects captured samples instead of a timed animation', async ({baseURL}) => {
  const browser=await chromium.launch({
    executablePath:process.env.CHROMIUM_PATH,
    args:['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream'],
  })
  try {
    const context=await browser.newContext({permissions:['microphone']})
    const page=await context.newPage()
    await page.goto(baseURL!)
    await page.getByRole('button',{name:'Голосовой ввод'}).click()
    await expect(page.getByRole('status',{name:'Идёт запись речи'})).toBeVisible()
    await expect.poll(()=>page.locator('.voice-bars i').evaluateAll(els=>
      els.some(el=>parseFloat((el as HTMLElement).style.height)>4)
    ),{timeout:15000}).toBe(true)
    // Navigation intentionally stops the microphone without submitting audio.
    await page.locator('nav').getByRole('button',{name:'Поручения'}).click()
    await expect(page.getByRole('status',{name:'Идёт запись речи'})).toHaveCount(0)
  } finally { await browser.close() }
})

