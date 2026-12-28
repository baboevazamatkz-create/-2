import { test, expect } from '@playwright/test'

test('uploading your own file into a tutorial project disables invented example prompts',async({page})=>{
  await page.goto('/')
  await expect(page.locator('.switch')).toContainText('Орбита')
  // Exercise the actual upload boundary, not an intercepted/fabricated API state.
  const uploaded=await page.evaluate(async()=>{
    const token=localStorage.getItem('stroysvod.acceptance.v1')||localStorage.getItem('stroysvod.bis2.lab')||localStorage.getItem('stroysvod.session')
    const headers={Authorization:'Bearer '+token}
    const state=await (await fetch('/api/workspace',{headers})).json()
    if(!state.project.docs.length||!state.project.docs.every((d:{demoSource?:boolean})=>d.demoSource))
      throw Error('Expected a genuine seeded tutorial project')
    const block=state.project.blocks.find((b:{type:string})=>b.type==='object').id
    const form=new FormData()
    form.set('file',new Blob(['Работы: Монтаж вентиляционной решётки ВР-64\nДата работ: 13.04.2026']),'Собственный журнал ВР-64.txt')
    const r=await fetch('/api/p/'+state.project.id+'/upload?scope=project&block='+block,{method:'POST',headers,body:form})
    if(!r.ok)throw Error(await r.text())
    const result=await r.json()
    return result.project.docs.find((d:{id:string})=>d.id===result.uploaded)
  })
  expect(uploaded.name).toContain('Собственный журнал')
  expect(uploaded.demoSource).not.toBe(true)
  await page.reload()
  await expect(page.locator('.switch')).toContainText('Орбита')
  const input=page.getByLabel('Поручение',{exact:true}).last()
  for(const [label,value] of [
    ['Составить письмо','Составь письмо '],
    ['Подготовить акт','Подготовь акт '],
    ['АОСР','Подготовь АОСР на ']
  ]){
    await input.clear()
    await page.getByRole('button',{name:label,exact:true}).click()
    await expect(input).toHaveValue(value)
    await expect(input).toBeFocused()
    await expect(page.getByTestId('chat-turn')).toHaveCount(0)
  }
})
