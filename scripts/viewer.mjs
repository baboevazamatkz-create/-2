import { build } from 'vite'
import { mkdir, writeFile } from 'node:fs/promises'

// One portable file. No external imports, server state or API credentials.
const bundle = await build({
  root: 'viewer',
  publicDir: false,
  base: './',
  build: {
    write: false,
    assetsInlineLimit: 400000,
    cssCodeSplit: false,
    rollupOptions: { output: { inlineDynamicImports: true } },
  },
})
const assets = bundle.output
const asset = (ext) => assets.find((i) => i.fileName.endsWith(ext))
const js = asset('.js').code.replace(/<\/script/gi, '<\\/script')
const html = String(asset('.html').source)
  .replace(/<script[^>]+src="[^"]+"[^>]*><\/script>/, () => '<script type="module">' + js + '</script>')
  .replace(/<link[^>]+stylesheet[^>]*>/, () => '<style>' + asset('.css').source + '</style>')
if (!html.includes('<style>') || html.length < js.length)
  throw Error('Не удалось встроить ресурсы просмотрщика')
await mkdir('dist-web', { recursive: true })
await writeFile('dist-web/index.html', html)
