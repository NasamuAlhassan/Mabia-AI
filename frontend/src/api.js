// Talking to the backend, and remembering who we are.

import { cache } from './db.js'
import { refusal } from './lib/refusal.js'

const BASE = import.meta.env.VITE_API_BASE || ''

// What a request says when the network is not there. Offline is the normal
// case here, not the exception, so it reads as a sentence a worker can act on.
const NO_CONNECTION = 'No connection. This will work again when you have signal.'

// The frontend and the API live on different hosts in production, so anything
// the server names by path (a voice clip, a file) needs the host put in front.
export const apiUrl = (path) => (/^https?:/.test(path || '') ? path : BASE + (path || ''))
const TOKEN_KEY = 'mabia.token'
const USER_KEY = 'mabia.user'

export const token = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (t) => localStorage.setItem(TOKEN_KEY, t),
  clear: () => {
    localStorage.removeItem(TOKEN_KEY); localStorage.removeItem(USER_KEY)
    // What was read stays readable offline, which is the point of the cache,
    // but not for whoever signs in next on a handset that is passed around.
    // The outbox is untouched: unsent work survives a sign-out, still sealed.
    cache.clear().catch(() => {})
  },
}

// Told when the server stops accepting this session, so the shell can take the
// worker to the sign-in screen instead of leaving her on a page that keeps
// offering to try again.
const signedOut = new Set()
export function onSignedOut(fn) {
  signedOut.add(fn)
  return () => signedOut.delete(fn)
}

// Which database the server is holding. The hosted demo starts from an empty
// disk every time it wakes up, and a visitor can put the demo back to the
// start, so "the server" is not always the same set of records it was. The
// server gives its database an id; when that id changes, everything this
// browser saved from the old one describes people and emergencies that are no
// longer there, and is dropped. Unsent work is kept: it is the only copy.
const EPOCH_KEY = 'mabia.epoch'
export function noteEpoch(epoch) {
  if (!epoch) return false
  const was = localStorage.getItem(EPOCH_KEY)
  localStorage.setItem(EPOCH_KEY, epoch)
  if (!was || was === epoch) return false
  cache.clear().catch(() => {})
  localStorage.removeItem('mabia.lastSync')
  return true
}

export const user = {
  get: () => { try { return JSON.parse(localStorage.getItem(USER_KEY)) } catch { return null } },
  set: (u) => localStorage.setItem(USER_KEY, JSON.stringify(u)),
}

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status }
}

export const isOffline = (e) => e instanceof ApiError && e.status === 0

function authHeaders(extra = {}) {
  const t = token.get()
  return t ? { ...extra, Authorization: `Bearer ${t}` } : extra
}

// The server explains a refusal either as a sentence or, when a form did not
// pass its checks, as a list with one entry per field. Both become a sentence.
function inWords(detail, fallback) {
  if (typeof detail === 'string' && detail) return detail
  if (Array.isArray(detail) && detail.length) {
    return detail.map((item) => {
      const where = (Array.isArray(item?.loc) ? item.loc : [])
        .filter((part) => !['body', 'query', 'path'].includes(part))
        .join(' ').replace(/_/g, ' ')
      const what = item?.msg || 'is not valid'
      return where ? `${where}: ${what}` : what
    }).join('. ')
  }
  return fallback
}

async function failure(res, fallback) {
  let detail
  try { detail = (await res.json()).detail } catch { /* not JSON */ }
  return new ApiError(inWords(detail, fallback), res.status)
}

export async function api(path, { method = 'GET', body, auth = true } = {}) {
  const headers = { 'Content-Type': 'application/json' }
  const t = token.get()
  if (auth && t) headers.Authorization = `Bearer ${t}`

  let res
  try {
    res = await fetch(BASE + path, {
      method, headers, body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(NO_CONNECTION, 0)
  }

  if (res.status === 401) {
    let detail = ''
    try { detail = (await res.json()).detail || '' } catch {}
    const { message, signOut } = refusal(detail, Boolean(auth && t))
    if (signOut) {
      token.clear()
      signedOut.forEach(fn => fn())
    }
    throw new ApiError(message, 401)
  }
  if (!res.ok) throw await failure(res, `Request failed (${res.status})`)
  if (res.status === 204) return null
  return res.json()
}

export const get = (p) => api(p)
export const post = (p, body) => api(p, { method: 'POST', body })
export const put = (p, body) => api(p, { method: 'PUT', body })
export const patch = (p, body) => api(p, { method: 'PATCH', body })

export async function upload(path, blob, filename, fields = {}) {
  const form = new FormData()
  // No file is a form of fields only: some routes take either a recording or
  // the name of a sample to use in its place.
  if (blob) form.append('file', blob, filename)
  for (const [key, value] of Object.entries(fields)) form.append(key, value)

  let res
  try {
    res = await fetch(BASE + path, { method: 'POST', headers: authHeaders(), body: form })
  } catch {
    throw new ApiError(NO_CONNECTION, 0)
  }
  if (!res.ok) throw await failure(res, `Upload failed (${res.status})`)
  return res.json()
}

// A file the server only gives to someone signed in (a voice clip from the
// demo phones, a list of recordings). An <audio> or <a> element cannot send
// the session with its request, so it is fetched here and handed over whole.
// `timeoutMs` gives up on a slow answer: a voice clip that has to be made first
// can take most of a minute, and a caller may prefer to do without it.
export async function blob(path, { timeoutMs = 0 } = {}) {
  const stop = timeoutMs ? new AbortController() : null
  const timer = stop ? setTimeout(() => stop.abort(), timeoutMs) : 0
  let res
  try {
    res = await fetch(BASE + path, { headers: authHeaders(), signal: stop?.signal })
  } catch (e) {
    if (e?.name === 'AbortError') throw new ApiError('That took too long.', 408)
    throw new ApiError(NO_CONNECTION, 0)
  } finally {
    clearTimeout(timer)
  }
  if (!res.ok) throw await failure(res, `Could not fetch that (${res.status})`)
  return res.blob()
}

export async function login(phone, pin) {
  const out = await api('/api/auth/login', {
    method: 'POST', body: { phone, pin }, auth: false,
  })
  noteEpoch(out.epoch)
  token.set(out.token); user.set(out.user)
  return out.user
}

// Ask the server which database it is holding. True when it is not the one
// this browser last saw.
export async function lookForReset() {
  const health = await api('/api/health', { auth: false })
  return noteEpoch(health?.epoch)
}
