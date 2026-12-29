import { test, expect } from '@playwright/test'

test('Загрузка двух баз продолжается в фоне без окна проверки', async ({page}) => {
  await page.goto('/')
  await expect(page.locator('.project-card')).toBeVisible()
  await page.locator('.switch').click()
  await page.getByRole('button',{name:'Новый проект с участниками',exact:true}).click()
  await page.getByLabel('Моя организация').fill('Учебная организация')
  await page.getByLabel('Название проекта').fill('Фоновая загрузка')
  await page.getByLabel('Заказчик', {exact:true}).fill('Учебный заказчик')
  await page.getByText('Создать и подключить базы').click()
  const observed = new Set<string>()
  let release!: () => void
  const gate = new Promise<void>(resolve=>{release=resolve})
  await page.route('**/api/p/*/upload?**', async route => {
    observed.add(new URL(route.request().url()).searchParams.get('scope') || '')
    await gate
    await route.continue()
  })
  const submit = async (scope: string, name: string) => {
    await page.getByTitle('Загрузить · '+scope).click()
    await page.locator('input[accept^=".pdf"]').setInputFiles({name,mimeType:'text/plain',buffer:Buffer.from(name+'\nУсловный текст для проверки фоновой загрузки')})
    await expect(page.getByRole('dialog',{name:'Загрузить документы'}).locator('select')).toHaveCount(0)
    await expect(page.getByRole('dialog',{name:'Загрузить документы'})).not.toContainText('Импорт схемы')
    await page.getByRole('button',{name:/^Загрузить \(/}).click()
  }
  try {
    await submit('База знаний','регламент.txt')
    await submit('База организации','реквизиты.txt')
    await expect.poll(()=>Array.from(observed).sort()).toEqual(['knowledge','organization'])
    await expect(page.getByTestId('bases-loading')).toBeVisible()
    await expect(page.getByTestId('base-loading-knowledge')).toBeVisible()
    await expect(page.getByTestId('base-loading-organization')).toBeVisible()
    await page.locator('nav').getByText('Схема проекта').click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    const uploaded = page.waitForResponse(r=>r.request().method()==='POST' && r.url().includes('/upload?') && r.ok())
    release()
    await uploaded
    await expect(page.getByTestId('bases-loading')).toHaveCount(0,{timeout:60000})
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(page.locator('nav').getByText('Проверка')).toHaveCount(0)
    await expect(page.getByRole('button',{name:'Очередь загрузки'})).toHaveCount(0)
    await page.locator('.base-launch').click()
    const bases = page.getByRole('region', {name:'Три базы'})
    await bases.getByRole('button',{name:/^База знаний/}).click()
    await expect(page.locator('.base-file').filter({hasText:'регламент.txt'})).toBeVisible()
    await expect(page.locator('.base-file').filter({hasText:'реквизиты.txt'})).toHaveCount(0)
    await bases.getByRole('button',{name:/^База организации/}).click()
    await expect(page.locator('.base-file').filter({hasText:'реквизиты.txt'})).toBeVisible()
  } finally { release() }
})

test('Большой файл: реальный процент передачи, затем обычный источник без обязательной проверки', async({page})=>{
  test.setTimeout(90000)
  await page.goto('/')
  await page.locator('nav').getByText('Три базы',{exact:true}).click()
  const network=await page.context().newCDPSession(page)
  await network.send('Network.enable')
  const normal={offline:false,latency:0,downloadThroughput:-1,uploadThroughput:-1}
  await network.send('Network.emulateNetworkConditions',{offline:false,latency:10,downloadThroughput:-1,uploadThroughput:200*1024})
  try{
    const name='Большой тестовый источник.txt'
    const data=Buffer.alloc(2*1024*1024,32)
    Buffer.from('Объект: учебный проект\nСинтетический источник').copy(data)
    await page.getByTitle('Загрузить · База проекта').click()
    await page.locator('input[accept^=".pdf"]').setInputFiles({name,mimeType:'text/plain',buffer:data})
    const done=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().includes('/upload?'))
    await page.getByRole('button',{name:/^Загрузить \(/}).click()
    const job=page.getByTestId('upload-job').filter({hasText:name})
    await expect(job).toContainText('Загрузка файла')
    await expect.poll(async()=>{
      const value=await job.locator('progress').getAttribute('value').catch(()=>null)
      return value!==null && Number(value)>0 && Number(value)<100
    },{timeout:15000}).toBeTruthy()
    const response=await done
    expect(response.ok()).toBeTruthy()
    await expect(job).toHaveCount(0)
    await expect(page.getByRole('dialog')).toHaveCount(0)
    const row=page.locator('.base-file').filter({hasText:name})
    await expect(row).toContainText('Не проверен')
    await row.click()
    const viewer=page.getByRole('dialog',{name})
    await expect(viewer.locator('.original')).toContainText('Синтетический источник')
    await expect(viewer.getByRole('button',{name:'Подтвердить данные'})).toHaveCount(0)
    await expect(viewer.getByRole('button',{name:'Уточнить данные'})).toBeVisible()
    await viewer.getByRole('button',{name:'Уточнить данные'}).click()
    await expect(viewer.getByRole('button',{name:'Подтвердить данные'})).toBeVisible()
    // Closing without reviewing leaves the source unverified.
    await page.keyboard.press('Escape')
    await expect(row).toContainText('Не проверен')
  }finally{
    await network.send('Network.emulateNetworkConditions',normal)
    await network.detach()
  }
})
