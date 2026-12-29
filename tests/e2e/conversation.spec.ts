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
