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
  const pending = page.waitForResponse(response =>
    response.request().method() === 'POST' && new URL(response.url()).pathname.endsWith('/upload'),
  )
  await page.locator('input[accept^=".pdf"]').setInputFiles(data)
  const response = await pending
  expect(response.ok(), 'Upload response: ' + await response.text()).toBeTruthy()
  await openUploadedReview(page,data.name)
}

// Upload is asynchronous; open the optional detail explicitly.
export async function openUploadedReview(page: Page, name: string) {
  const dialog = page.getByRole('dialog', { name: 'Загрузить документы' })
  await dialog.locator('[data-testid=upload-job]').filter({ hasText: name }).last().getByRole('button', {name:'Открыть и проверить'}).click({timeout:60000})
}
