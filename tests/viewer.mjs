import { chromium, expect } from '@playwright/test'
import { createServer } from 'node:http'
import { readFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
const browser = await chromium.launch({
  executablePath:
    process.env.CHROMIUM_PATH || (existsSync('/usr/bin/chromium') ? '/usr/bin/chromium' : undefined),
})
const html = await readFile('dist-web/index.html')
const server = createServer((req, res) => {
  if (req.url !== '/') return res.writeHead(404).end()
  res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }).end(html)
})
try {
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  const url = 'http://127.0.0.1:' + server.address().port + '/'
  const ctx = await browser.newContext()
  const p = await ctx.newPage()
  const attempts = []
  p.on('request', (r) => {
    if (/^https?:/.test(r.url()) && r.url() !== url) attempts.push(r.url())
  })
  p.on('pageerror', (error) => {
    throw error
  })
  await p.goto(url)
  await ctx.setOffline(true)
  await expect(p.locator('.react-flow__node')).toHaveCount(3, { timeout: 15000 })
  await p
    .locator('input')
    .setInputFiles({
      name: 'sample.json',
      mimeType: 'application/json',
      buffer: Buffer.from(
        JSON.stringify({
          project: { name: 'Тестовый участок' },
          blocks: [{ type: 'pto', id: 'b', name: 'Отдел инженеров' }],
          links: [{ from: 'root', to: 'b', relation: 'участник' }],
        }),
      ),
    })
  await expect(p.locator('.react-flow__node')).toHaveCount(2)
  await p.setViewportSize({ width: 390, height: 844 })
  await p.locator('.react-flow__node').last().click()
  await expect(p.locator('.info b')).toHaveText('Отдел инженеров')
  await p
    .locator('input')
    .setInputFiles({
      name: 'broken.json',
      mimeType: 'application/json',
      buffer: Buffer.from('{"project":{}}'),
    })
  await expect(p.locator('.context')).toContainText('Проверьте файл')
  expect(attempts).toEqual([])
  console.log('Offline graph, local import, mobile selection, rejected invalid scheme, zero network calls')
} finally {
  server.close()
  await browser.close()
}
