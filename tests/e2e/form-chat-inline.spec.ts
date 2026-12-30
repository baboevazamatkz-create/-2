import { test, expect } from '@playwright/test'
import { wordFixture, uploadFixture } from './word-fixture'
import { readFileSync } from 'node:fs'
import { execFileSync } from 'node:child_process'

const wordText=(bytes:Buffer)=>execFileSync('python',['-c',
  'import sys,io,docx; d=docx.Document(io.BytesIO(sys.stdin.buffer.read())); print(d.sections[0].header.paragraphs[0].text); print("\\n".join(p.text for p in d.paragraphs))'
],{input:bytes,encoding:'utf8'})

test('Неоднозначный выбор бланка разрешается в чате, Word и уточнение переживают перезагрузку',async({page})=>{
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByRole('button',{name:'Новый проект с участниками',exact:true}).click()
  await page.getByLabel('Моя организация').fill('Учебная организация Сосна')
  await page.getByLabel('Название проекта').fill('Независимый проект двух бланков')
  await page.getByLabel('Заказчик',{exact:true}).fill('Учебный заказчик')
  await page.getByText('Создать и подключить базы').click()
  const examples=[['Фирменный бланк Ветвь.docx','Layout Branch 247'],['Фирменный бланк Шишка.docx','Layout Cone 831']]
  for (const [name,marker] of examples){
    const raw=wordFixture(`
import sys,docx
d=docx.Document()
d.sections[0].header.paragraphs[0].text=sys.argv[1]
d.add_paragraph("Исходящая корреспонденция")
d.add_paragraph("Адресат: {{Адресат}}")
d.add_paragraph("{{Текст письма}}")
d.add_paragraph("Подписант: {{Подписант}}")
d.save(sys.argv[-1])
`,[marker])
    await page.getByTitle('Загрузить · База организации').click()
    await uploadFixture(page,{name,mimeType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',buffer:raw})
    await page.getByRole('dialog',{name}).getByText('Подтвердить данные',{exact:true}).click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
  }
  await page.locator('nav').getByText('Схема проекта').click()
  const ask=async(q:string)=>{
    const input=page.getByLabel('Поручение',{exact:true}).last()
    await input.fill(q);await input.press('Enter')
    return page.getByTestId('chat-turn').last()
  }
  const turn=await ask('Составь письмо о согласовании графика')
  const select=turn.getByRole('button',{name:'Использовать '+examples[1][0],exact:true})
  await expect(select).toBeVisible({timeout:60000})
  await expect(turn.getByRole('button',{name:'Использовать '+examples[0][0],exact:true})).toBeVisible()
  await expect(turn.getByRole('button',{name:'Уточнить форму'})).toHaveCount(0)
  await expect(turn.getByRole('button',{name:'Скачать Word'})).toHaveCount(0)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const id=await turn.locator('.chat-file').getAttribute('data-draft-id')
  await page.reload()
  await page.getByLabel('Поручение',{exact:true}).click()
  await expect(select).toBeVisible()
  await select.click()
  const after=page.getByTestId('chat-turn').last()
  await expect(after.getByRole('button',{name:'Скачать Word',exact:true})).toBeVisible({timeout:60000})
  await expect(after.locator('.chat-file')).toHaveAttribute('data-draft-id',id!)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const dl=async()=>{
    const event=page.waitForEvent('download');await page.getByTestId('chat-turn').last().getByRole('button',{name:'Скачать Word',exact:true}).click()
    return wordText(readFileSync((await (await event).path())!))
  }
  const body=await dl()
  expect(body).toContain(examples[1][1])
  expect(body).not.toContain(examples[0][1])
  expect(body).toContain('согласовании графика')
  await expect(page.getByTestId('chat-turn').first().getByRole('button',{name:'Скачать Word'})).toHaveCount(0)
  await expect(page.getByTestId('chat-turn').first().getByRole('button',{name:/Использовать/})).toHaveCount(0)
  await page.reload()
  await page.getByLabel('Поручение',{exact:true}).click()
  const filled=await ask('Подписант: Иванов Сергей Петрович; адресат: ООО Ель')
  await expect(filled.getByRole('button',{name:'Скачать Word',exact:true})).toBeVisible({timeout:60000})
  await expect(filled.locator('.chat-file')).toHaveAttribute('data-draft-id',id!)
  expect(await dl()).toContain('Иванов Сергей Петрович')
  await page.locator('nav').getByText('Поручения').click()
  await expect(page.locator('.orders-page .docrow')).toHaveCount(1)
  await expect(page.getByRole('button',{name:'Уточнить форму'})).toHaveCount(0)
  await expect(page.getByRole('dialog')).toHaveCount(0)
})
