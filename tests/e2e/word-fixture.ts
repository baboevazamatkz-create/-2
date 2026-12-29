// Create an actual seekable Word file instead of transporting ZIP bytes over
// a Python subprocess's stdout (Windows pipe handling differs).
import { expect, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

export function wordFixture(code: string, args: string[] = []): Buffer {
  const directory = mkdtempSync(join(tmpdir(), 'bis-word-fixture-'))
  const file = join(directory, 'fixture.docx')
  try {
    execFileSync('python', ['-c', code, ...args, file])
    // Fail at fixture generation, not 20 seconds later at a UI locator.
    execFileSync('python', ['-c', 'import sys, zipfile; from docx import Document; z=zipfile.ZipFile(sys.argv[1]); assert z.testzip() is None; z.close(); Document(sys.argv[1])', file])
    return readFileSync(file)
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
}

export async function uploadFixture(page: Page, data: {name: string, mimeType: string, buffer: Buffer}) {
  await page.locator('input[accept^=".pdf"]').setInputFiles(data)
  await openUploadedReview(page,data.name)
}

// Explicitly confirm the selected file, wait for its upload, then open it
// from the corresponding full-page registry. No automatic review dialog.
export async function openUploadedReview(page: Page, name: string) {
  const pending = page.waitForResponse(response =>
    response.request().method() === 'POST' && new URL(response.url()).pathname.endsWith('/upload'),
  )
  const dialog = page.getByRole('dialog', { name: 'Загрузить документы' })
  await dialog.getByRole('button',{name:/^Загрузить \(/}).click()
  const response = await pending
  expect(response.ok(), 'Upload response: ' + await response.text()).toBeTruthy()
  const result=await response.json()
  const doc=result.project.docs.find((d:{id:string})=>d.id===result.uploaded)
  expect(doc?.name).toBe(name)
  const labels:Record<string,string>={knowledge:'База знаний',organization:'База организации',project:'База проекта'}
  await page.locator('nav').getByText('Три базы',{exact:true}).click()
  await page.locator('.base-info').filter({hasText:labels[doc.scope]}).click()
  await page.locator('.base-file').filter({hasText:name}).click({timeout:60000})
  await page.getByRole('button',{name:'Уточнить данные',exact:true}).click()
}
