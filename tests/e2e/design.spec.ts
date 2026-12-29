import { test, expect, chromium } from '@playwright/test'

test('Workspace keeps compact chat, separate AI settings, and full conversation', async ({ page }) => {
  await page.goto('/')
  const header = page.locator('header')
  await expect(header.getByRole('button', {name:'Добавить блок'})).toBeVisible()
  await expect(header.getByRole('button', {name:'Очередь загрузки'})).toHaveCount(0)
  await expect(page.locator('nav').getByText('Документы',{exact:true})).toHaveCount(0)
  await expect(page.locator('nav').getByText('Спецификация',{exact:true})).toHaveCount(0)
  await expect(header.getByRole('button', {name:'Поиск', exact:true})).toHaveCount(0)
  await expect(header.getByRole('button', {name:'Загрузить', exact:true})).toHaveCount(0)
  await expect(page.locator('.arrange,.magic')).toHaveCount(0)
  await expect(page.locator('nav > button').nth(1)).toHaveText('Три базы')
  await page.locator('nav').getByRole('button',{name:'Три базы'}).click()
  await expect(page.getByRole('region',{name:'Три базы'})).toBeVisible()
  await expect(page.getByRole('heading',{name:'Три базы',exact:true})).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('.canvas')).toHaveCount(0)
  await expect(page.getByText('Локальное понимание поручений',{exact:true})).toHaveCount(0)
  await expect(page.getByRole('button',{name:'Загрузить документы',exact:true})).toBeVisible()
  await page.locator('nav').getByText('Схема проекта').click()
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


test('Automatic links use only actual endpoints and route around intervening blocks', async({page})=>{
  await page.goto('/')
  await page.locator('nav').getByText('Три базы',{exact:true}).click()
  await page.getByText('Свой проект',{exact:true}).click()
  await page.getByLabel('Моя организация').fill('Организация теста')
  await page.getByLabel('Название проекта').fill('Проверка маршрутов')
  await page.getByLabel('Заказчик',{exact:true}).fill('Заказчик теста')
  await page.getByText('Создать и подключить базы').click()
  await page.locator('nav').getByText('Схема проекта').click()
  await expect(page.locator('.react-flow__edge')).toHaveCount(4)
  await expect(page.locator('.react-flow__handle:not(.linked)').first()).toBeHidden()
  await page.getByRole('button',{name:'Связать блоки'}).click()
  await page.locator('[data-card=own]').click()
  await page.locator('[data-card=customer]').click()
  await expect(page.locator('.react-flow__edge')).toHaveCount(5)
  const crossings=await page.evaluate(async()=>{
    const token=localStorage.getItem('stroysvod.session')||localStorage.getItem('stroysvod.acceptance.v1')||localStorage.getItem('stroysvod.bis2.lab')
    const project=(await(await fetch('/api/workspace',{headers:{Authorization:'Bearer '+token}})).json()).project
    const cards=[...document.querySelectorAll<HTMLElement>('[data-card]')].map(el=>({id:el.dataset.card,rect:el.getBoundingClientRect()}))
    const hits=[]
    for(let i=0;i<project.links.length;i++){
      const path=document.querySelector<SVGPathElement>('.react-flow__edge[data-id="'+i+'"] .react-flow__edge-path')!
      const matrix=path.getScreenCTM()!
      const link=project.links[i]
      for(let d=0;d<=path.getTotalLength();d+=4){
        const p=path.getPointAtLength(d).matrixTransform(matrix)
        for(const card of cards)if(card.id!==link.from&&card.id!==link.to&&p.x>card.rect.left+2&&p.x<card.rect.right-2&&p.y>card.rect.top+2&&p.y<card.rect.bottom-2)hits.push([i,card.id])
      }
    }
    return hits
  })
  expect(crossings).toEqual([])
  await expect(page.getByRole('button',{name:'Связать блоки'})).toHaveAttribute('aria-pressed','false')
})
test('Upload failure is shown in its own registry without a queue window', async({page})=>{
  await page.goto('/')
  await page.locator('nav').getByText('Три базы',{exact:true}).click()
  await page.route('**/api/p/*/upload?**',r=>r.fulfill({status:400,json:{detail:'Синтетическая ошибка файла'}}))
  await page.getByTitle('Добавить · База знаний').click()
  await page.locator('input[accept^=".pdf"]').setInputFiles({name:'сбой.txt',mimeType:'text/plain',buffer:Buffer.from('synthetic')})
  await page.getByRole('button',{name:'Продолжить работу'}).click()
  const alert=page.getByRole('alert').filter({hasText:'сбой.txt'})
  await expect(alert).toContainText('Синтетическая ошибка файла')
  await expect(page.getByTestId('bases-loading')).toHaveCount(0)
  await page.locator('.base-info').filter({hasText:'База организации'}).click()
  await expect(alert).toHaveCount(0)
  await page.locator('.base-info').filter({hasText:'База знаний'}).click()
  await expect(alert).toBeVisible()
  await alert.getByRole('button',{name:'Скрыть ошибку загрузки'}).click()
  await expect(alert).toHaveCount(0)
})

