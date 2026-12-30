import { test, expect } from '@playwright/test'

test('Условия одного договора переключаются в произвольном порядке без ожидания срока',async({page})=>{
  test.setTimeout(160000)
  await page.goto('/')
  await page.locator('.switch').click()
  await page.getByRole('button',{name:'Новый проект с участниками',exact:true}).click()
  await page.getByLabel('Моя организация').fill('ООО Озеро')
  await page.getByLabel('Название проекта').fill('Проверка независимых вопросов')
  await page.getByLabel('Заказчик',{exact:true}).fill('ООО Сокол')
  await page.getByText('Создать и подключить базы').click()
  const cases=[
    {n:'ТР-811',price:'5 430 000',adv:'13',days:'46',pay:'19',date:'09.03.2025'},
    {n:'ТР-812',price:'7 210 000',adv:'39',days:'83',pay:'27',date:'14.08.2024'},
  ]
  await page.getByTitle('Загрузить · База проекта').click()
  await page.locator('input[type=file]').first().setInputFiles(cases.map(c=>({
    name:'Договор '+c.n+'.txt',mimeType:'text/plain',
    buffer:Buffer.from('Договор строительного подряда № '+c.n+'\nг. Казань '+c.date+'\n'
      +'1.1. Цена договора составляет '+c.price+' рублей, без учёта НДС.\n'
      +'2.1. Аванс установлен в размере '+c.adv+'%.\n'
      +'3.1. Окончание выполнения работ: '+c.days+' календарных дней с момента подписания договора.\n'
      +'4.1. Оплата за выполненные работы производится в течение '+c.pay+' рабочих дней после подписания акта.\n')
  })))
  await page.getByRole('button',{name:'Загрузить (2)',exact:true}).click()
  for(const c of cases) await expect(page.locator('.base-file').filter({hasText:c.n+'.txt'})).toBeVisible({timeout:30000})
  await page.locator('nav').getByText('Схема проекта').click()
  const ask=async(q:string,wanted:string,excluded?:string)=>{
    const input=page.getByLabel('Поручение',{exact:true}).last()
    await input.click()
    await input.fill(q)
    await input.press('Enter')
    const turn=page.getByTestId('chat-turn').last()
    await expect(turn).toContainText(q)
    await expect(turn.locator('.reply-body')).toContainText(wanted,{timeout:30000})
    if(excluded)await expect(turn.locator('.reply-body')).not.toContainText(excluded)
    await expect(turn.locator('.reply-body')).not.toContainText('Уточните вопрос о сроках договора')
  }
  await ask('какая цена по договору № ТР-811?',cases[0].price,cases[1].price)
  await ask('а размер аванса?',cases[0].adv+'%',cases[1].adv+'%')
  await ask('а когда подписан договор?',cases[0].date,cases[1].date)
  await page.reload()
  await ask('а оплата?',cases[0].pay+' рабочих',cases[1].pay+' рабочих')
  await ask('а сумма?',cases[0].price,cases[1].price)
  await ask('сколько процентов предоплаты?',cases[0].adv+'%',cases[1].adv+'%')
  await ask('а сроки?',cases[0].days+' календарных',cases[1].days+' календарных')
  await ask('а ндс?','без учёта НДС')
  await ask('какая цена по договору № ТР-812?',cases[1].price,cases[0].price)
  await ask('а сроки?',cases[1].days+' календарных',cases[0].days+' календарных')
  await ask('предоплата какая?',cases[1].adv+'%',cases[0].adv+'%')
  await ask('а когда его подписали?',cases[1].date,cases[0].date)
})
