import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowLeft, ArrowRight, Globe, LoaderCircle, LockKeyhole, Plus, RotateCw, X } from 'lucide-react'

const DEFAULT_URL = 'https://www.google.com'

export function EmbeddedBrowserPanel() {
  const viewportRef = useRef<HTMLDivElement>(null)
  const [address, setAddress] = useState(DEFAULT_URL)
  const [pageTitle, setPageTitle] = useState('New tab')
  const [loading, setLoading] = useState(false)
  const [canGoBack, setCanGoBack] = useState(false)
  const [canGoForward, setCanGoForward] = useState(false)
  const [tabs, setTabs] = useState<EmbeddedBrowserTab[]>([])
  const [error, setError] = useState('')
  const api = typeof window !== 'undefined' ? window.electronAPI?.embeddedBrowser : undefined

  const applyState = useCallback((state: EmbeddedBrowserState) => {
    setAddress(state.url || DEFAULT_URL)
    setPageTitle(state.title || 'New tab')
    setLoading(state.loading)
    setCanGoBack(state.canGoBack)
    setCanGoForward(state.canGoForward)
    setTabs(state.tabs || [])
  }, [])

  const syncBounds = useCallback(() => {
    const element = viewportRef.current
    if (!element || !api) return
    const rect = element.getBoundingClientRect()
    void api.setBounds({
      x: rect.left,
      y: rect.top,
      width: rect.width,
      height: rect.height,
    }).catch((reason) => setError(reason instanceof Error ? reason.message : String(reason)))
  }, [api])

  useEffect(() => {
    if (!api) {
      setError('The embedded browser is available in the AgentOS-Next desktop app.')
      return
    }
    let active = true
    const stop = api.onState((state) => {
      if (!active) return
      applyState(state)
      if (!state.url) {
        void api.navigate(DEFAULT_URL).catch((reason) => {
          if (active) setError(reason instanceof Error ? reason.message : String(reason))
        })
      }
    })
    void api.create().then((state) => {
      if (!active) return
      applyState(state)
      requestAnimationFrame(syncBounds)
    }).catch((reason) => {
      if (active) setError(reason instanceof Error ? reason.message : String(reason))
    })
    const observer = typeof ResizeObserver !== 'undefined' && viewportRef.current
      ? new ResizeObserver(syncBounds) : null
    if (viewportRef.current) observer?.observe(viewportRef.current)
    window.addEventListener('resize', syncBounds)
    window.addEventListener('scroll', syncBounds, true)
    return () => {
      active = false
      stop()
      observer?.disconnect()
      window.removeEventListener('resize', syncBounds)
      window.removeEventListener('scroll', syncBounds, true)
      void api.setBounds({ x: 0, y: 0, width: 0, height: 0 }).catch(() => {})
    }
  }, [api, applyState, syncBounds])

  const navigate = async (value = address) => {
    if (!api) return
    setError('')
    try {
      await api.navigate(value)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    }
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    void navigate()
  }

  const createTab = async () => {
    if (!api) return
    setError('')
    try {
      applyState(await api.createTab())
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    }
  }

  const activateTab = async (id: number) => {
    if (!api) return
    setError('')
    try {
      applyState(await api.activateTab(id))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    }
  }

  const closeTab = async (id: number) => {
    if (!api) return
    setError('')
    try {
      applyState(await api.closeTab(id))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    }
  }

  return (
    <section className="flex min-h-0 min-w-0 flex-1 flex-col bg-[var(--st-bg)]" aria-label="AgentOS-Next embedded browser">
      <div className="flex shrink-0 items-center gap-2 border-b border-[var(--st-border)] bg-[var(--st-surface)] px-3 py-2">
        <div className="flex items-center gap-1">
          <button type="button" className="app-bar-icon-button" aria-label="Back" title="Back" disabled={!canGoBack} onClick={() => void api?.back()}><ArrowLeft size={16}/></button>
          <button type="button" className="app-bar-icon-button" aria-label="Forward" title="Forward" disabled={!canGoForward} onClick={() => void api?.forward()}><ArrowRight size={16}/></button>
          <button type="button" className="app-bar-icon-button" aria-label="Reload" title="Reload" onClick={() => void api?.reload()}>{loading ? <LoaderCircle size={16} className="animate-spin"/> : <RotateCw size={15}/>}</button>
        </div>
        <form onSubmit={submit} className="flex min-w-0 flex-1 items-center gap-2 rounded-lg border border-[var(--st-border-strong)] bg-[var(--st-surface-muted)] px-3 py-1.5">
          <LockKeyhole size={13} className="shrink-0 text-[var(--st-accent-text)]"/>
          <input value={address} onChange={(event) => setAddress(event.target.value)} aria-label="Website address" placeholder="Enter a website address" className="min-w-0 flex-1 bg-transparent text-sm text-[var(--st-text)] outline-none"/>
          <button type="submit" className="shrink-0 rounded-md bg-[var(--st-accent)] px-3 py-1 text-xs font-medium text-white hover:bg-[var(--st-accent-hover)]">Go</button>
        </form>
        <span className="hidden max-w-48 truncate text-xs text-[var(--st-text-muted)] xl:block" title={pageTitle}>{pageTitle}</span>
      </div>
      <div className="flex min-h-10 shrink-0 items-center gap-1 overflow-x-auto border-b border-[var(--st-border)] bg-[var(--st-surface-muted)] px-2 py-1">
        {tabs.map((tab) => (
          <div key={tab.id} className={`flex max-w-56 shrink-0 items-center rounded-md border ${tab.active ? 'border-[var(--st-border-strong)] bg-[var(--st-surface)]' : 'border-transparent hover:bg-[var(--st-surface)]'}`}>
            <button type="button" onClick={() => void activateTab(tab.id)} aria-current={tab.active ? 'page' : undefined} title={tab.title || tab.url || 'New tab'} className="flex min-w-0 items-center gap-2 px-2 py-1.5 text-xs text-[var(--st-text)]">
              <Globe size={13} className="shrink-0 text-[var(--st-accent-text)]"/>
              <span className="truncate">{tab.title || tab.url || 'New tab'}</span>
            </button>
            {tabs.length > 1 && (
              <button type="button" onClick={() => void closeTab(tab.id)} aria-label={`Close ${tab.title || 'tab'}`} title="Close tab" className="mr-1 rounded p-0.5 text-[var(--st-text-muted)] hover:bg-[var(--st-border)] hover:text-[var(--st-text)]">
                <X size={12}/>
              </button>
            )}
          </div>
        ))}
        <button type="button" onClick={() => void createTab()} aria-label="New tab" title="New tab" className="app-bar-icon-button h-7 w-7 shrink-0"><Plus size={15}/></button>
      </div>
      <div ref={viewportRef} className="relative min-h-0 flex-1 bg-white">
        {!api && <div className="absolute inset-0 grid place-items-center text-sm text-neutral-500"><Globe size={24}/>Desktop browser unavailable</div>}
        {error && <div role="alert" className="absolute inset-x-3 top-3 z-10 rounded-lg border border-red-500/30 bg-red-950/90 px-3 py-2 text-xs text-red-100">{error}</div>}
      </div>
    </section>
  )
}
