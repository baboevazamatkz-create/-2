import { test, expect, type Page } from '@playwright/test'
import { wordFixture, uploadFixture } from './word-fixture'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const button = (page: Page, label: string) => page.getByRole('button',{name:label,exact:true})
const start = async (page: Page) => {
  page.once('dialog', d => d.accept())
  await button(page,'Перечитать документ').click()
  await expect(page.getByRole('dialog')).toContainText(/Повторное чтение/)
}
const openDoc = async (page: Page, name: string) => {
  await page.locator('nav').getByText('Три базы').click()
  await page.locator('.base-info').filter({hasText:'База проекта'}).click()
  await page.getByText(name,{exact:true}).click()
  await expect(page.getByRole('dialog')).toContainText(name)
}
async function workspace(page: Page) {
  const token = await page.evaluate(() => localStorage.getItem('stroysvod.session'))
  const headers = {Authorization:'Bearer '+token}
  const result = await page.request.get('/api/workspace',{headers})
  expect(result.ok()).toBeTruthy()
  return {headers, p:(await result.json()).project}
}
function manyPages() {
  const dir = mkdtempSync(join(tmpdir(),'bis-reread-pdf-'))
  const file = join(dir,'many.pdf')
  try {
    execFileSync('python',['-c','import sys;sys.path.insert(0,"tests");from test_structured_documents import native_pdf;open(sys.argv[1],"wb").write(native_pdf(260))',file])
    return readFileSync(file)
  } finally {rmSync(dir,{recursive:true,force:true})}
}
test('В фоне перечитать настоящий Word, открыть другую базу и историю',async ({page}) => {
  await page.goto('/')
  await expect(page.locator('.project-card')).toBeVisible()
  await page.getByTitle('Прикрепить документ',{exact:true}).click()
  const name='Повторное чтение.docx'
  const raw = wordFixture('import sys;from docx import Document;d=Document();d.add_paragraph("Поставщик: Синтетическая организация");d.save(sys.argv[1])')
  await uploadFixture(page,{name,mimeType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',buffer:raw})
  await button(page,'Подтвердить данные').click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await openDoc(page,name)
  await start(page)
  await expect(page.getByRole('dialog')).toContainText(/Повторное чтение в очереди|Повторное чтение завершено/)
  await page.keyboard.press('Escape')
  await page.getByTitle('Три базы',{exact:true}).click()
  await page.locator('.base-info').filter({hasText:'База знаний'}).click()
  await page.locator('.base-info').filter({hasText:'База проекта'}).click()
  await page.keyboard.press('Escape')
  await openDoc(page,name)
  await expect(page.getByRole('dialog')).toContainText('Повторное чтение завершено',{timeout:30000})
  await expect(page.getByRole('dialog')).toContainText('История чтения (1)')
  await expect(page.getByRole('dialog')).toContainText('Синтетическая организация')
  const {p,headers}=await workspace(page)
  const doc=p.docs.find((d:any)=>d.name===name)
  expect(doc.status).toBe('review')
  const original=await page.request.get('/api/p/'+p.id+'/docs/'+doc.id+'/file',{headers})
  expect(await original.body()).toEqual(raw)
})

test('Реальный многостраничный PDF: отмена, конфликт изменений и повтор',async({page})=>{
  test.setTimeout(120000)
  await page.goto('/')
  await expect(page.locator('.project-card')).toBeVisible()
  await page.getByTitle('Прикрепить документ',{exact:true}).click()
  const name='Пакет страниц.pdf'
  await uploadFixture(page,{name,mimeType:'application/pdf',buffer:manyPages()})
  await start(page)
  await expect(button(page,'Отменить чтение')).toBeVisible()
  await button(page,'Отменить чтение').click()
  await expect(page.getByRole('dialog')).toContainText('Повторное чтение отменено')
  await start(page)
  await expect(button(page,'Отменить чтение')).toBeVisible()
  const {p,headers}=await workspace(page)
  const d=p.docs.find((x:any)=>x.name===name)
  const block=p.blocks.find((b:any)=>!d.blocks.includes(b.id))
  expect(block).toBeTruthy()
  const response=await page.request.post('/api/p/'+p.id+'/docs/'+d.id+'/blocks',{headers,data:{blocks:[block.id]}})
  expect(response.ok()).toBeTruthy()
  await expect(page.getByRole('dialog')).toContainText(/(?:Документ|Источник) изменился во время (?:чтения|ожидания)/,{timeout:30000})
  await page.keyboard.press('Escape')
  await openDoc(page,name)
  await start(page)
  await expect(page.getByRole('dialog')).toContainText(/Повторное чтение: \d+ из 260 страниц|Повторное чтение завершено/,{timeout:40000})
  await expect(page.getByRole('dialog')).toContainText('Повторное чтение завершено',{timeout:40000})
  await expect(page.getByRole('dialog')).toContainText('История чтения (1)')
  const latest=(await workspace(page)).p.docs.find((x:any)=>x.name===name)
  expect(latest.blocks).toEqual([block.id])
  expect(latest.status).toBe('review')
})

test('Неполный PDF: перепроверить только пропущенную страницу без потери редакции',async({page})=>{
  const dir = mkdtempSync(join(tmpdir(),'bis-reread-gap-'))
  const file = join(dir,'gap.pdf')
  let raw: Buffer
  try {
    // Native PDF with a truly blank physical page 2. Same-length replacement
    // preserves PDF stream lengths/xref and leaves the other pages readable.
    execFileSync('python',['-c','import sys;sys.path.insert(0,"tests");from test_structured_documents import native_pdf;old=b"Synthetic page 2";open(sys.argv[1],"wb").write(native_pdf(3).replace(old,b" "*len(old)))',file])
    raw = readFileSync(file)
  } finally {rmSync(dir,{recursive:true,force:true})}
  await page.goto('/')
  await expect(page.locator('.project-card')).toBeVisible()
  await page.getByTitle('Прикрепить документ',{exact:true}).click()
  const name='PDF с пустой страницей.pdf'
  await uploadFixture(page,{name,mimeType:'application/pdf',buffer:raw!})
  const {p,headers}=await workspace(page)
  const old=p.docs.find((d:any)=>d.name===name)
  const url='/api/p/'+p.id+'/docs/'+old.id
  const prior=await (await page.request.get(url,{headers})).json()
  expect(prior.pdf_coverage).toEqual({first:1,total:3,completed:3,incomplete:[2]})
  await start(page)
  await expect(page.getByRole('dialog')).toContainText('Повторное распознавание пропущенных страниц не улучшило чтение.',{timeout:50000})
  await expect(page.getByRole('dialog')).toContainText('Проверено 1 из 1 запланированных страниц.')
  expect(await (await page.request.get(url,{headers})).json()).toEqual(prior)
  expect(await (await page.request.get(url+'/reading-history',{headers})).json()).toEqual([])
  expect(await (await page.request.get(url+'/file',{headers})).body()).toEqual(raw!)
})
