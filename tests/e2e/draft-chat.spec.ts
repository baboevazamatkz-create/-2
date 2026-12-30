import { test, expect } from '@playwright/test'
import { wordFixture, uploadFixture } from './word-fixture'
import { readFileSync } from 'node:fs'
import { execFileSync } from 'node:child_process'

const wordText=(bytes:Buffer)=>execFileSync('python',['-c',
  'import sys,io,docx; d=docx.Document(io.BytesIO(sys.stdin.buffer.read())); print("\\n".join(p.text for p in d.paragraphs))'
],{input:bytes,encoding:'utf8'})

test('Word is downloaded directly from chat and missing data produces a new revision after reload',async({page})=>{
  const raw=wordFixture(
    'import sys,docx\nd=docx.Document()\nd.sections[0].header.paragraphs[0].text="Independent stationery Cedar"\nd.add_paragraph("Исходящая корреспонденция")\nd.add_paragraph("Адресат: {{Адресат}}")\nd.add_paragraph("{{Текст письма}}")\nd.add_paragraph("Подписант: {{Подписант}}")\nd.save(sys.argv[-1])',
    []
  )
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByRole('button',{name:'Новый проект с участниками',exact:true}).click()
  await page.getByLabel('Моя организация').fill('Фиктивная компания Кедр')
  await page.getByLabel('Название проекта').fill('Живая проверка выдачи Word')
  await page.getByLabel('Заказчик',{exact:true}).fill('Фиктивный заказчик')
  await page.getByText('Создать и подключить базы').click()
  await page.getByTitle('Загрузить · База организации').click()
  const name='Фирменный бланк Кедр.docx'
  await uploadFixture(page,{name,mimeType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',buffer:raw})
  const review=page.getByRole('dialog',{name})
  await expect(review).toBeVisible()
  await review.getByText('Подтвердить данные',{exact:true}).click()
  await page.locator('nav').getByText('Схема проекта').click()
  const ask=async(q:string)=>{
    let input=page.getByLabel('Поручение',{exact:true}).last()
    await input.fill(q);await input.press('Enter')
    const turn=page.getByTestId('chat-turn').last()
    await expect(turn.getByRole('button',{name:'Скачать Word',exact:true})).toBeVisible({timeout:60000})
    await expect(page.getByRole('dialog')).toHaveCount(0)
    return turn
  }
  const dl=async(turn:ReturnType<typeof page.locator>)=>{
    const event=page.waitForEvent('download')
    await turn.getByRole('button',{name:'Скачать Word',exact:true}).click()
    const f=await event
    return readFileSync((await f.path())!)
  }
  const first=await ask('Составь письмо о согласовании графика')
  await expect(first.locator('.draft-missing')).toContainText('Подписант')
  const old=await dl(first)
  expect(wordText(old)).not.toContain('Иванов Пётр Сергеевич')
  const id=await first.locator('.chat-file').getAttribute('data-draft-id')
  await page.reload()
  await page.getByLabel('Поручение',{exact:true}).click()
  const next=await ask('Подписант: Иванов Пётр Сергеевич; адресат: ООО Берёза')
  await expect(next.locator('.chat-file')).toHaveAttribute('data-draft-id',id!)
  await expect(next.locator('.reply-body')).toContainText('Документ обновлён')
  const revised=await dl(next)
  expect(revised.equals(old)).toBeFalsy()
  const body=wordText(revised)
  expect(body).toContain('Иванов Пётр Сергеевич')
  expect(body).toContain('ООО Берёза')
  expect(body).toContain('согласовании графика')
  await expect(page.getByTestId('chat-turn').first().getByRole('button',{name:'Скачать Word'})).toHaveCount(0)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const third=await ask('Замени подписанта на Сидоров Артём Павлович')
  const final=wordText(await dl(third))
  expect(final).toContain('Сидоров Артём Павлович')
  expect(final).not.toContain('Иванов Пётр Сергеевич')
})

