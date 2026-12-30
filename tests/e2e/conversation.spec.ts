import { test, expect } from '@playwright/test'

test('chat follow-up uses the previously returned exact contract even after reload',async({page})=>{
  await page.goto('/')
  await expect(page.locator('.switch')).toBeVisible()
  // Synthetic independent inputs; no prebuilt answer or model in the fixture.
  await page.evaluate(async()=>{
    const token=localStorage.getItem('stroysvod.acceptance.v1')||localStorage.getItem('stroysvod.bis2.lab')||localStorage.getItem('stroysvod.session')
    const auth={Authorization:'Bearer '+token}
    const headers={...auth,'Content-Type':'application/json'}
    const req=async(path:string,options:RequestInit={})=>{
      const r=await fetch('/api'+path,options)
      if(!r.ok) throw Error(await r.text())
      return r.json()
    }
    const s=await req('/projects?own=org',{method:'POST',headers,body:JSON.stringify({
      project:{name:'Контекст · независимая проверка'},
      blocks:[{id:'site',type:'object',name:'Цех Берёза'},{id:'org',type:'organization',kind:'Генподрядчик',name:'Учебная организация'}],
      links:[{from:'site',to:'org',relation:'генподряд'}]
    })})
    const base='/p/'+s.project.id
    for(const [name,body] of [
      ['Договор по вентиляции.txt','Договор: В-72\nАванс: 12 %\nСрок установки вентиляторов составляет 31 рабочий день.'],
      ['Памятка по хранению.txt','Какой срок по этому договору? Срок хранения документации составляет 88 рабочих дней.']
    ]){
      const file=new FormData()
      file.set('file',new Blob([body]),name)
      const uploaded=await req(base+'/upload?scope=project&block=site',{method:'POST',headers:auth,body:file})
      const d=await req(base+'/docs/'+uploaded.uploaded,{headers:auth})
      await req(base+'/docs/'+d.id+'/review',{method:'POST',headers,body:JSON.stringify({
        status:'confirmed',version:d.revision,
        facts:d.facts.map((f:{key:string,ref:string,value:string})=>({key:f.key,ref:f.ref,value:f.value,state:'confirmed'}))
      })})
    }
  })
  await page.reload()
  await expect(page.locator('.switch')).toContainText('Контекст')
  const input=page.getByLabel('Поручение',{exact:true}).last()
  await input.fill('Какой аванс по договору?')
  await input.press('Enter')
  await expect(page.getByTestId('chat-turn').last()).toContainText('12 %')
  await page.reload()
  await page.getByLabel('Поручение',{exact:true}).click()
  await expect(page.getByTestId('chat-turn')).toHaveCount(1)
  const request=page.waitForRequest(r=>r.url().endsWith('/command')&&r.method()==='POST')
  await input.fill('А по этому договору какой срок?')
  await input.press('Enter')
  expect((await request).postDataJSON().context).toMatch(/^[a-f0-9]{32}$/)
  const answer=page.getByTestId('chat-turn').last()
  await expect(answer).toContainText('31 рабочий день')
  await expect(answer).not.toContainText('88 рабочих дней')
  await expect(answer).toContainText('Договор по вентиляции.txt')
  await expect(page.getByRole('dialog')).toHaveCount(0)
})


test('concise pending contract answer expands on request and survives opening a new tab',async({page,context})=>{
  await page.goto('/')
  await expect(page.locator('.switch')).toBeVisible()
  await page.evaluate(async()=>{
    const token=localStorage.getItem('stroysvod.acceptance.v1')||localStorage.getItem('stroysvod.bis2.lab')||localStorage.getItem('stroysvod.session')
    const auth={Authorization:'Bearer '+token}
    const response=await fetch('/api/projects?own=org',{method:'POST',headers:{...auth,'Content-Type':'application/json'},body:JSON.stringify({
      project:{name:'Контекст · короткий ответ'},
      blocks:[{id:'site',type:'object',name:'Строительство моста'},{id:'org',type:'organization',kind:'Генподрядчик',name:'Учебный стенд'}],
      links:[{from:'site',to:'org',relation:'генподряд'}]
    })})
    if(!response.ok) throw Error(await response.text())
    const state=await response.json()
    const form=new FormData()
    form.set('file',new Blob(['Договор субподряда № Б-21\n3.1. Цена договора согласно приложению № 2 составляет 21 456 780 рублей, без учёта НДС. Начисление производится дополнительно.\n4.1. Начало выполнения работ: с даты подписания договора.\n4.2. Окончание выполнения работ: 19 недель с момента подписания договора.\n5.1. Оплата производится в течение 16 рабочих дней после подписания акта.\n6.1. Подрядчик сообщает заказчику о повышении цены за 4 календарных дня.']),'Договор субподряда.txt')
    const upload=await fetch('/api/p/'+state.project.id+'/upload?scope=project&block=site',{method:'POST',headers:auth,body:form})
    if(!upload.ok) throw Error(await upload.text())
  })
  await page.reload()
  const ask=async(p:typeof page,question:string)=>{
    const input=p.getByLabel('Поручение',{exact:true}).last()
    await input.fill(question)
    await input.press('Enter')
    return p.getByTestId('chat-turn').last()
  }
  const first=await ask(page,'Какая общая цена по договору?')
  await expect(first.locator('.reply-body')).toContainText('21 456 780')
  await expect(first.locator('.reply-body')).toContainText('без учёта НДС')
  await expect(first.locator('.reply-body')).not.toContainText('согласно приложению')
  await expect(first.locator('.chat-details')).not.toHaveAttribute('open','')
  await expect(first.locator('.chat-sources .source').first()).toBeHidden()
  const newPage=await context.newPage()
  await newPage.goto('/')
  await expect(newPage.locator('.switch')).toContainText('короткий ответ')
  await newPage.getByLabel('Поручение',{exact:true}).click()
  await expect(newPage.getByTestId('chat-turn')).toHaveCount(1)
  await page.close()
  const next=await ask(newPage,'Ну чё там?')
  await expect(next.locator('.reply-body')).toContainText('21 456 780')
  await expect(next.locator('.chat-sources .source').first()).toBeHidden()
  const detail=await ask(newPage,'Подробнее')
  await expect(detail.locator('.reply-body')).toContainText('согласно приложению')
  await expect(detail.locator('.chat-sources .source').first()).toBeVisible()
  const deadline=await ask(newPage,'а сроки?')
  await expect(deadline.locator('.reply-body')).toContainText('19 недель')
  await expect(deadline.locator('.reply-body')).not.toContainText('4 календарных')
  await expect(deadline.locator('.chat-full-answer')).toHaveCount(0)
  await newPage.reload()
  await newPage.getByLabel('Поручение',{exact:true}).click()
  const refine=await ask(newPage,'работ')
  await expect(refine.locator('.reply-body')).toContainText('19 недель')
  await expect(refine.locator('.chat-sources .source')).toHaveCount(0)
  await refine.locator('summary').click()
  await expect(refine.locator('.chat-sources .source').first()).toBeVisible()
  const payment=await ask(newPage,'оплаты')
  await expect(payment.locator('.reply-body')).toContainText('16 рабочих дней')
  await expect(payment.locator('.reply-body')).not.toContainText('19 недель')
  await newPage.close()
})

test('a stuck command stops showing pending and permits a new question',async({page})=>{
  await page.clock.install()
  await page.goto('/')
  await expect(page.locator('.switch')).toBeVisible()
  // This request is deliberately never answered. No server-side mutation is sent.
  let held: import('@playwright/test').Route | undefined
  await page.route('**/api/p/*/command',route=>{held=route})
  const input=page.getByLabel('Поручение',{exact:true}).last()
  await input.fill('Какой срок выполнения работ по договору?')
  const issued=page.waitForRequest(r=>r.url().endsWith('/command')&&r.method()==='POST')
  await input.press('Enter')
  await issued
  const turn=page.getByTestId('chat-turn').last()
  await expect(turn.getByRole('status')).toContainText('Выполняю поручение')
  await page.clock.fastForward(180_001)
  await expect(turn.getByRole('alert')).toContainText('Ответ не получен за 3 минуты')
  await expect(turn.getByRole('status')).toHaveCount(0)
  await expect(input).toBeEnabled()
  if(held) await held.abort().catch(()=>{})
})

test('browser recovers a committed answer when the first network response is lost',async({page})=>{
  await page.goto('/')
  await expect(page.locator('.switch')).toBeVisible()
  await page.evaluate(async()=>{
    const token=localStorage.getItem('stroysvod.acceptance.v1')||localStorage.getItem('stroysvod.session')
    const auth={Authorization:'Bearer '+token}
    const a=await fetch('/api/projects?own=org',{method:'POST',headers:{...auth,'Content-Type':'application/json'},body:JSON.stringify({
      project:{name:'Восстановление · договор Лиственница'},
      blocks:[{id:'site',type:'object',name:'Цех Лиственница'},{id:'org',type:'organization',kind:'Генподрядчик',name:'Учебная организация'}],
      links:[{from:'site',to:'org',relation:'генподряд'}]
    })})
    if(!a.ok) throw Error(await a.text())
    const state=await a.json()
    const form=new FormData()
    form.set('file',new Blob(['Договор подряда № ЛС-66\n1.1. Цена договора составляет 136 000 рублей.\n2.1. Окончание выполнения работ: 27 календарных дней с даты подписания договора.']),'Договор.txt')
    const r=await fetch('/api/p/'+state.project.id+'/upload?scope=project&block=site',{method:'POST',headers:auth,body:form})
    if(!r.ok) throw Error(await r.text())
  })
  await page.reload()
  const input=page.getByLabel('Поручение',{exact:true}).last()
  await input.fill('Какая общая цена по договору?')
  await input.press('Enter')
  await expect(page.getByTestId('chat-turn').last()).toContainText('136 000')
  let held: import('@playwright/test').Route | undefined
  await page.route('**/api/p/*/command',async route=>{
    held=route
    const response=await route.fetch()
    expect(response.ok()).toBeTruthy()
    // Backend really committed. Hold the original HTTP response.
  })
  await input.fill('срок работы')
  await input.press('Enter')
  const answer=page.getByTestId('chat-turn').last()
  await expect(answer).toContainText('27 календарных дней',{timeout:20000})
  await expect(answer).not.toContainText('Результат поручения получен с сервера')
  await expect(answer).not.toContainText('Выполняю поручение')
  await expect(input).toBeEnabled()
  if(held) await held.abort().catch(()=>{})
  await page.unroute('**/api/p/*/command')
  await input.fill('Ну чё там?')
  await input.press('Enter')
  await expect(page.getByTestId('chat-turn').last()).toContainText('27 календарных дней')
})
