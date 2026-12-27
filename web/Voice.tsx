import { useEffect, useRef, useState } from 'react'
import { Mic, Square, LoaderCircle } from 'lucide-react'
import { request, useApp } from './model'

export function Voice({ write }: { write: (text: string) => void }) {
  const { base, tell, busy } = useApp()
  const [stage, set] = useState('idle')
  const stop = useRef<((send: boolean) => void) | null>(null)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      stop.current?.(false)
    }
  }, [])
  async function start() {
    if (stop.current) {
      stop.current(true)
      return
    }
    if (!navigator.mediaDevices?.getUserMedia)
      return tell('Микрофон доступен в браузере по HTTPS. Разрешите доступ к нему.')
    set('loading')
    let stream: MediaStream | undefined
    let audio: AudioContext | undefined
    const clean = () => {
      stream?.getTracks().forEach((t) => t.stop())
      void audio?.close()
    }
    try {
      audio = new AudioContext({ sampleRate: 16000 })
      await audio.resume()
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 }, video: false })
      if (!mounted.current) {
        clean()
        return
      }
      const input = audio.createMediaStreamSource(stream)
      const capture = audio.createScriptProcessor(4096, 1, 1)
      const packets: ArrayBuffer[] = []
      capture.onaudioprocess = (event) => {
        const data = event.inputBuffer.getChannelData(0)
        const pcm = new Int16Array(data.length)
        for (let i = 0; i < pcm.length; i++) pcm[i] = Math.max(-1, Math.min(1, data[i])) * 32767
        packets.push(pcm.buffer)
      }
      input.connect(capture)
      capture.connect(audio.destination)
      const timer = window.setTimeout(() => stop.current?.(true), 44000)
      stop.current = async (send) => {
        stop.current = null
        clearTimeout(timer)
        capture.disconnect()
        input.disconnect()
        clean()
        if (!send) return
        set('loading')
        try {
          const data = new FormData()
          data.set('file', new Blob(packets), 'speech.pcm')
          const result = await request(base + '/voice', 'POST', data)
          if (mounted.current) write(result.text)
        } catch (e) {
          if (mounted.current) tell((e as Error).message)
        } finally {
          if (mounted.current) set('idle')
        }
      }
      set('recording')
    } catch {
      clean()
      set('idle')
      tell('Микрофон недоступен. Разрешите доступ в настройках браузера.')
    }
  }
  const label =
    stage === 'recording'
      ? 'Остановить запись'
      : stage === 'loading'
        ? 'Подготовка диктовки'
        : 'Голосовой ввод'
  return (
    <button
      className={'icon voice ' + stage}
      type="button"
      title={label}
      aria-label={label}
      disabled={stage === 'loading' || (busy && stage === 'idle')}
      onClick={start}
    >
      {stage === 'recording' ? (
        <Square fill="currentColor" size={15} />
      ) : stage === 'loading' ? (
        <LoaderCircle className="spin" size={16} />
      ) : (
        <Mic size={19} />
      )}
    </button>
  )
}
