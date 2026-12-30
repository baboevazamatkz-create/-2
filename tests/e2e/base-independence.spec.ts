import { test, expect } from '@playwright/test'

test('Deleting a contractor preserves its project-base original and searchable contract',async({page})=>{
  await page.goto('/')
  await expect(page.locator('.switch')).toBeVisible()
  const receipt=await page.evaluate(async()=>{
    const token=localStorage.getItem('stroysvod.acceptance.v1')||localStorage.getItem('stroysvod.bis2.lab')||localStorage.getItem('stroysvod.session')
    const auth={Authorization:'Bearer '+token}
    const headers={...auth,'Content-Type':'application/json'}
    const req=async(path:string,options:RequestInit={})=>{
      const r=await fetch('/api'+path,options)
      if(!r.ok) throw Error(await r.text())
      return r.json()
    }
    const s=await req('/projects?own=org',{method:'POST',headers,body:JSON.stringify({project:{name:'Независимая база'},blocks:[{id:'site',type:'object',name:'Объект'},{id:'org',type:'organization',kind:'Генподрядчик',name:'Учебная компания'},{id:'foreign',type:'organization',kind:'Подрядчик',name:'Учебный подрядчик'}]})})
    const base='/p/'+s.project.id
    const file=new FormData()
    file.set('file',new Blob(['Договор: Н-77\nАванс: 17 %']),'Независимый договор.txt')
    const u=await req(base+'/upload?scope=project&block=foreign',{method:'POST',headers:auth,body:file})
    const d=await req(base+'/docs/'+u.uploaded,{headers:auth})
    await req(base+'/docs/'+d.id+'/review',{method:'POST',headers,body:JSON.stringify({kind:'contract',scope:'project',status:'confirmed',version:d.revision,facts:d.facts.map((f:{key:string,ref:string,value:string})=>({key:f.key,ref:f.ref,value:f.value,state:'confirmed'}))})})
    return {url:'/api'+base, id:d.id, token}
  })
  await page.reload()
  await page.locator('[data-card=foreign]').getByTitle('Изменить блок').click()
  await page.getByRole('button',{name:'Удалить блок',exact:true}).click()
  await page.getByRole('button',{name:'Подтвердить удаление',exact:true}).click()
  await expect(page.locator('[data-card=foreign]')).toHaveCount(0)
  await page.locator('nav').getByText('Три базы',{exact:true}).click()
  await expect(page.getByText('Независимый договор.txt',{exact:true})).toBeVisible()
  const auth={Authorization:'Bearer '+receipt.token}
  const doc=await page.request.get(receipt.url+'/docs/'+receipt.id,{headers:auth})
  expect(doc.ok()).toBeTruthy()
  expect((await doc.json()).blocks).not.toContain('foreign')
  const original=await page.request.get(receipt.url+'/docs/'+receipt.id+'/file',{headers:auth})
  expect(await original.text()).toContain('Аванс: 17 %')
  const created=await page.request.post(receipt.url+'/blocks',{headers:auth,data:{id:'foreign2',type:'organization',kind:'Подрядчик',name:'Учебный подрядчик',x:900,y:300}})
  expect(created.ok()).toBeTruthy()
  await page.reload()
  await page.locator('nav').getByText('Схема проекта',{exact:true}).click()
  await expect(page.locator('[data-card=foreign2]')).toBeVisible()
  const input=page.getByLabel('Поручение',{exact:true}).last()
  await input.fill('Какой аванс по договору?'); await input.press('Enter')
  await expect(page.getByTestId('chat-turn').last()).toContainText('17 %')
})

