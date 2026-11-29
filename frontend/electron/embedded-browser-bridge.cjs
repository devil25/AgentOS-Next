'use strict'

const fs = require('fs')

const DEFAULT_PORT = 8436
const PROTOCOL_VERSION = 1
const DEBUGGER_VERSION = '1.3'
const KEEPALIVE_MS = 20_000
const MAX_RETRY_MS = 30_000
const FORWARDED_EVENTS = ['Page.', 'Runtime.consoleAPICalled', 'Runtime.exceptionThrown', 'Inspector.']

function readJson(filePath) {
  try {
    const value = JSON.parse(fs.readFileSync(filePath, 'utf8'))
    return value && typeof value === 'object' ? value : null
  } catch {
    return null
  }
}

function createEmbeddedBrowserBridge({ pairingPath, portPath, getTabs, createTab, activateTab, closeTab }) {
  let socket = null
  let retryTimer = null
  let keepaliveTimer = null
  let retryDelay = 1000
  let stopped = false
  const attached = new Map()

  function send(message) {
    if (socket && socket.readyState === 1) socket.send(JSON.stringify(message))
  }

  function pairing() {
    const value = readJson(pairingPath)
    if (!value || typeof value.token !== 'string' || value.token.length < 32) return null
    return value
  }

  function port() {
    const value = readJson(portPath)
    const candidate = Number(value && value.port)
    return Number.isInteger(candidate) && candidate >= 1024 && candidate <= 65535 ? candidate : DEFAULT_PORT
  }

  function summary(contents, active) {
    return {
      id: contents.id,
      windowId: 1,
      url: contents.getURL() || '',
      title: contents.getTitle() || '',
      active: Boolean(active),
      focusedWindow: true,
      status: contents.isLoading() ? 'loading' : 'complete',
      groupId: -1,
    }
  }

  function scheduleReconnect() {
    if (stopped || retryTimer) return
    retryTimer = setTimeout(() => {
      retryTimer = null
      connect()
    }, retryDelay)
    retryDelay = Math.min(retryDelay * 2, MAX_RETRY_MS)
    retryTimer.unref && retryTimer.unref()
  }

  function stopKeepalive() {
    if (keepaliveTimer) clearInterval(keepaliveTimer)
    keepaliveTimer = null
  }

  function detachAll() {
    for (const [id, entry] of attached) {
      const { contents, onMessage, onDetach } = entry
      contents.removeListener('message', onMessage)
      contents.removeListener('detach', onDetach)
      try {
        if (!contents.isDestroyed() && contents.debugger.isAttached()) contents.debugger.detach()
      } catch (error) {
        console.warn('[browser-bridge] Failed to detach CDP session', id, error.message)
      }
    }
    attached.clear()
  }

  async function ensureAttached(contents) {
    if (attached.has(contents.id)) return
    if (contents.isDestroyed()) throw new Error('The embedded browser page is closed.')
    const onMessage = (_event, method, params) => {
      if (!socket || !FORWARDED_EVENTS.some(prefix => method === prefix || (prefix.endsWith('.') && method.startsWith(prefix)))) return
      send({ type: 'event', event: 'cdp', tabId: contents.id, method, params: params || {} })
    }
    const onDetach = (_event, reason) => {
      attached.delete(contents.id)
      contents.removeListener('message', onMessage)
      contents.removeListener('detach', onDetach)
      send({ type: 'event', event: 'detached', tabId: contents.id, reason: String(reason || '') })
    }
    contents.debugger.on('message', onMessage)
    contents.debugger.on('detach', onDetach)
    try {
      if (!contents.debugger.isAttached()) contents.debugger.attach(DEBUGGER_VERSION)
      attached.set(contents.id, { contents, onMessage, onDetach })
    } catch (error) {
      contents.debugger.removeListener('message', onMessage)
      contents.debugger.removeListener('detach', onDetach)
      throw error
    }
  }

  async function handle(method, params) {
    if (method === 'tabs.list') {
      const tabs = await getTabs()
      return tabs.map(tab => summary(tab.webContents, tab.active))
    }
    if (method === 'tabs.create') {
      const contents = await createTab(params.active !== false)
      const tab = (await getTabs()).find(item => item.webContents.id === contents.id)
      return summary(contents, Boolean(tab && tab.active))
    }
    if (method === 'tabs.activate') {
      const id = Number(params.tabId)
      if (!Number.isInteger(id)) throw new Error('A valid tabId is required.')
      return summary(await activateTab(id), true)
    }
    if (method === 'tabs.close') {
      const id = Number(params.tabId)
      if (!Number.isInteger(id)) throw new Error('A valid tabId is required.')
      const liveTabs = await getTabs()
      if (liveTabs.length <= 1) throw new Error('The last open page cannot be closed.')
      if (!liveTabs.some(tab => tab.webContents.id === id)) throw new Error('The requested embedded browser page does not exist.')
      const entry = attached.get(id)
      if (entry) {
        entry.contents.removeListener('message', entry.onMessage)
        entry.contents.removeListener('detach', entry.onDetach)
        try { if (!entry.contents.isDestroyed() && entry.contents.debugger.isAttached()) entry.contents.debugger.detach() } catch {}
        attached.delete(id)
      }
      const closed = await closeTab(id)
      if (!closed) throw new Error('The requested embedded browser page does not exist.')
      send({ type: 'event', event: 'tab.removed', tabId: id })
      return true
    }
    if (method === 'debugger.detach') {
      const id = Number(params.tabId)
      const entry = attached.get(id)
      if (entry) {
        entry.contents.removeListener('message', entry.onMessage)
        entry.contents.removeListener('detach', entry.onDetach)
        if (!entry.contents.isDestroyed() && entry.contents.debugger.isAttached()) entry.contents.debugger.detach()
        attached.delete(id)
      }
      return true
    }
    if (method === 'cdp') {
      const id = Number(params.tabId)
      if (!Number.isInteger(id) || typeof params.method !== 'string' || !params.method) {
        throw new Error('A valid tabId and CDP method are required.')
      }
      const tab = (await getTabs()).find(item => item.webContents.id === id)
      if (!tab) throw new Error('The requested embedded browser page does not exist.')
      await ensureAttached(tab.webContents)
      return await tab.webContents.debugger.sendCommand(params.method, params.params || {})
    }
    throw new Error('Unknown browser bridge request.')
  }

  async function onMessage(raw) {
    let message
    try { message = JSON.parse(typeof raw === 'string' ? raw : String(raw)) } catch { return }
    if (message && message.type === 'welcome') {
      retryDelay = 1000
      stopKeepalive()
      keepaliveTimer = setInterval(() => send({ type: 'ping' }), KEEPALIVE_MS)
      keepaliveTimer.unref && keepaliveTimer.unref()
      return
    }
    if (!message || message.type !== 'request' || !Number.isInteger(message.id)) return
    try {
      const result = await handle(message.method, message.params || {})
      send({ type: 'response', id: message.id, result: result === undefined ? null : result })
    } catch (error) {
      send({ type: 'response', id: message.id, error: { message: String(error && (error.message || error)) } })
    }
  }

  function connect() {
    if (stopped || socket) return
    const auth = pairing()
    if (!auth) { scheduleReconnect(); return }
    const WebSocketImpl = globalThis.WebSocket
    if (typeof WebSocketImpl !== 'function') {
      console.error('[browser-bridge] This Electron runtime does not provide a WebSocket client.')
      scheduleReconnect()
      return
    }
    const ws = new WebSocketImpl('ws://127.0.0.1:' + port() + '/native')
    socket = ws
    ws.addEventListener('open', () => {
      if (socket !== ws) return
      ws.send(JSON.stringify({
        type: 'hello',
        protocol: PROTOCOL_VERSION,
        token: auth.token,
        version: '1.0.0',
        userAgent: 'AgentOS-Next Electron/' + (process.versions.electron || process.versions.node),
        client: 'agentos-next-electron',
      }))
    })
    ws.addEventListener('message', event => { if (socket === ws) void onMessage(event.data) })
    ws.addEventListener('close', () => {
      if (socket !== ws) return
      socket = null
      stopKeepalive()
      detachAll()
      scheduleReconnect()
    })
    ws.addEventListener('error', () => {})
  }

  function start() {
    stopped = false
    connect()
  }

  function close() {
    stopped = true
    if (retryTimer) clearTimeout(retryTimer)
    retryTimer = null
    stopKeepalive()
    const current = socket
    socket = null
    try { if (current) current.close() } catch {}
    detachAll()
  }

  return { start, close, isConnected: () => Boolean(socket && socket.readyState === 1) }
}

module.exports = { createEmbeddedBrowserBridge }
