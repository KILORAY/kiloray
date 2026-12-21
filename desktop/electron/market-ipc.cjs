'use strict'
const { createMarketAccount, isMarketError } = require('./market-account.cjs')
const { createBatches } = require('./hosted-batches.cjs')

function registerMarket({ ipcMain, appUrl, getMainWindow, lookup, account = createMarketAccount() }) {
  const batches = createBatches({ account, lookup })
  const denied = code => ({ ok: false, code })
  const ok = value => ({ ok: true, value })
  const batchErrors = new Set(['BUSY', 'NO_HOST', 'CAPACITY', 'EXHAUSTED'])
  let pending = null
  let owner = null

  function forget() {
    owner = null
    batches.clear()
  }
  function cancel() {
    if (pending?.action === 'start') pending.cancelled = true
    batches.cancel()
  }

  ipcMain.handle('market:desktop', async (event, action, payload) => {
    const frame = event.senderFrame
    const ownPage = appUrl('/plugins')
    if (!frame || event.sender !== getMainWindow()?.webContents || frame !== event.sender.mainFrame ||
        !(frame.url === ownPage || frame.url.startsWith(ownPage + '?'))) return denied('FORBIDDEN')
    if (action === 'status' || action === 'cancel') {
      if (action === 'cancel') cancel()
      // An expired account may still have a host call in flight. Keep the busy
      // guard until it settles, but never expose the old result to a guest.
      if (!owner) batches.clear()
      return ok(owner ? batches.view() : null)
    }
    if (action !== 'snapshot' && (pending || batches.busy())) return denied('BUSY')
    if (action === 'clear') { forget(); return ok(null) }

    // A remounted plugin page can request a snapshot during a previous read,
    // login, acquisition or start. Share only the public account state.
    const current = { action, cancelled: false }
    try {
      if (pending) return ok(await pending.state)
      switch (action) {
        case 'snapshot':
        case 'start': current.state = account.snapshot(); break
        case 'login': current.state = account.login(payload); break
        case 'logout': forget(); current.state = account.logout(); break
        case 'acquire': current.state = account.acquire(payload); break
        default: return denied('INVALID_INPUT')
      }
      pending = current
      const state = await current.state
      if (action === 'login' || owner !== state.user?.id) forget()
      if (action !== 'start') return ok(state)
      if (current.cancelled) return denied('CANCELLED')
      const batch = batches.start(payload, state)
      owner = state.user.id
      return ok(batch)
    } catch (err) {
      if (err?.code === 'LOGIN_REQUIRED') forget()
      if (current.cancelled) return denied('CANCELLED')
      return denied(isMarketError(err?.code) || batchErrors.has(err?.code) ? err.code : 'INVALID_RESPONSE')
    } finally {
      if (pending === current) pending = null
    }
  })
  return { shutdown() {
    cancel()
    void account.logout().catch(() => {})
  } }
}

module.exports = { registerMarket }
