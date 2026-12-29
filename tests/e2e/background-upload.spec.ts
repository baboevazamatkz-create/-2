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
