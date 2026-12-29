import { useEffect, useRef, useState } from 'react'
import { Mic, Square, LoaderCircle } from 'lucide-react'
import { request, useApp } from './model'

export function Voice({ write, onStart }: { write: (text: string) => void; onStart?: () => void }) {
  const { base, tell, busy } = useApp()
  const [stage, set] = useState('idle')
  const [level, setLevel] = useState(0)
  const lastLevel = useRef(0)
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
    onStart?.()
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
        let energy = 0
        for (let i = 0; i < pcm.length; i++) { pcm[i] = Math.max(-1, Math.min(1, data[i])) * 32767; energy += data[i] * data[i] }
        packets.push(pcm.buffer)
        // The indicator follows the actual microphone samples, not a fake loop.
        if (mounted.current && performance.now() - lastLevel.current > 90) {
          lastLevel.current = performance.now()
          setLevel(Math.min(1, Math.sqrt(energy / Math.max(1, data.length)) * 6))
        }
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
        setLevel(0)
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
    <div className="voice-wrap">
    {stage === 'recording' && <div className="voice-meter" role="status" aria-label="Идёт запись речи"><span className="voice-bars" aria-hidden="true">{[0.55, 0.85, 1, 0.85, 0.55].map((factor,i) => <i key={i} style={{height: 4 + 18 * level * factor}} />)}</span><span>Запись</span></div>}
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
    </div>
  )
}
