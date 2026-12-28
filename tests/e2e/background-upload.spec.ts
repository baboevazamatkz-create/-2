import { test, expect } from '@playwright/test'

test('Загрузка двух баз продолжается в фоне без окна проверки', async ({page}) => {
  await page.goto('/')
  await expect(page.locator('.project-card')).toBeVisible()
  await page.locator('.base-launch').click()
  await page.getByText('Свой проект', {exact:true}).click()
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
    await page.getByTitle('Добавить · '+scope).click()
    await page.locator('input[accept^=".pdf"]').setInputFiles({name,mimeType:'text/plain',buffer:Buffer.from(name+'\nУсловный текст для проверки фоновой загрузки')})
    await page.getByRole('button',{name:'Продолжить работу'}).click()
  }
  try {
    await submit('База знаний','регламент.txt')
    await submit('База организации','реквизиты.txt')
    await expect.poll(()=>Array.from(observed).sort()).toEqual(['knowledge','organization'])
    await page.keyboard.press('Escape')
    await page.locator('nav').getByText('Документы').click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    const uploaded = page.waitForResponse(r=>r.request().method()==='POST' && r.url().includes('/upload?') && r.ok())
    release()
    await uploaded
    await expect(page.getByRole('button',{name:/регламент.txt/})).toBeVisible()
    await expect(page.getByRole('button',{name:/реквизиты.txt/})).toBeVisible()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await expect(page.locator('nav').getByText('Проверка')).toHaveCount(0)
    await page.getByRole('button',{name:'Очередь загрузки'}).click()
    const queue = page.getByRole('dialog',{name:'Очередь загрузки'})
    await expect(queue.getByTestId('upload-job').filter({hasText:'регламент.txt'})).toContainText('База знаний')
    await expect(queue.getByTestId('upload-job').filter({hasText:'реквизиты.txt'})).toContainText('База организации')
    await expect(queue.getByText('Загружен',{exact:true})).toHaveCount(2)
    await page.keyboard.press('Escape')
    await page.locator('.base-launch').click()
    const bases = page.getByRole('dialog', {name:'Три базы помощника'})
    await bases.getByRole('button',{name:/^База знаний/}).click()
    await expect(page.locator('.base-file').filter({hasText:'регламент.txt'})).toBeVisible()
    await expect(page.locator('.base-file').filter({hasText:'реквизиты.txt'})).toHaveCount(0)
    await bases.getByRole('button',{name:/^База организации/}).click()
    await expect(page.locator('.base-file').filter({hasText:'реквизиты.txt'})).toBeVisible()
  } finally { release() }
})
