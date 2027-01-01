/**
 * Liquid Glass engine.
 *
 * For a glass surface it builds an SVG filter whose displacement map is
 * computed from that element's exact size and corner radius. Near the rim the
 * backdrop is bent inward along the surface normal (a convex bevel, strongest
 * at the very edge), so whatever sits behind appears to curve around the glass;
 * the centre stays optically clean. The filter becomes the element's
 * backdrop-filter, which only Chromium supports; every other browser keeps the
 * CSS material (blur, saturation, lit rim), which looks the same at rest.
 *
 * Two kinds of surface:
 *   .glass  the floating control layer (bars, menus, toasts). Always refracted.
 *   .pane   content. Refracted only while on screen, only when small, and only
 *           a few at a time: a filter over a large scrolling panel is the one
 *           thing here that can make a modest laptop stutter.
 *
 * It also keeps --lx / --ly pointed at the pointer for the specular sheen and
 * gives .pressable surfaces a physical press response.
 */

const NS = 'http://www.w3.org/2000/svg'
const GLASS = '.glass'
const PANE = '.pane'
const MAX_PANES = 10
const MAX_PANE_AREA = 300000
const MAP_GRID = 16

const root = document.documentElement
let started = false
let canRefract = false
let hover = false
let defs = null
let seq = 0
let resizeWatch = null
let viewWatch = null

const mapCache = new Map()
const surfaces = new Set()
const watchedPanes = new Set()
const livePanes = new Set()

function refractionAllowed() {
  return canRefract && root.dataset.sun !== 'on'
}

function ensureDefs() {
  if (defs) return defs
  const svg = document.createElementNS(NS, 'svg')
  svg.setAttribute('width', '0')
  svg.setAttribute('height', '0')
  svg.setAttribute('aria-hidden', 'true')
  svg.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden'
  defs = document.createElementNS(NS, 'defs')
  svg.appendChild(defs)
  document.body.appendChild(svg)
  return defs
}

/**
 * Displacement map for a rounded rectangle, and a rim mask to go with it.
 * Red and green carry the x and y sampling offset (128 means none). Inside the
 * bevel the backdrop is sampled toward the centre, scaled by a convex profile,
 * 1 - sqrt(1 - t^2). The mask's alpha rises from 0 where the bevel starts to 1
 * at the edge, which keeps the rim crisp while the middle stays frosted.
 */
function displacementMap(w, h, r, bezel) {
  const key = `${w}x${h}r${r}b${bezel}`
  if (mapCache.has(key)) return mapCache.get(key)
  const c = document.createElement('canvas')
  c.width = w
  c.height = h
  const ctx = c.getContext('2d')
  const img = ctx.createImageData(w, h)
  const d = img.data
  const mc = document.createElement('canvas')
  mc.width = w
  mc.height = h
  const mctx = mc.getContext('2d')
  const mimg = mctx.createImageData(w, h)
  const md = mimg.data
  const hw = w / 2
  const hh = h / 2
  const ix = hw - r
  const iy = hh - r
  for (let y = 0; y < h; y++) {
    const py = y + 0.5 - hh
    const ay = Math.abs(py)
    for (let x = 0; x < w; x++) {
      const px = x + 0.5 - hw
      const ax = Math.abs(px)
      const qx = ax - ix
      const qy = ay - iy
      // Signed distance to the rounded rectangle, negative inside.
      const ox = Math.max(qx, 0)
      const oy = Math.max(qy, 0)
      const sd = Math.hypot(ox, oy) + Math.min(Math.max(qx, qy), 0) - r
      const inside = -sd
      let R = 128
      let G = 128
      let A = 0
      if (inside >= 0 && inside < bezel) {
        // Outward normal of the nearest edge.
        let nx
        let ny
        if (qx > 0 && qy > 0) {
          const l = Math.hypot(qx, qy) || 1
          nx = (qx / l) * Math.sign(px)
          ny = (qy / l) * Math.sign(py)
        } else if (qx > qy) {
          nx = Math.sign(px)
          ny = 0
        } else {
          nx = 0
          ny = Math.sign(py)
        }
        const t = 1 - inside / bezel // 0 where the bevel starts, 1 at the rim
        const m = 1 - Math.sqrt(1 - t * t)
        R = 128 - nx * m * 127
        G = 128 - ny * m * 127
        A = Math.min(1, t * t * (3 - 2 * t) * 1.25)
      }
      const i = (y * w + x) * 4
      d[i] = R
      d[i + 1] = G
      d[i + 2] = 128
      d[i + 3] = 255
      md[i] = md[i + 1] = md[i + 2] = 255
      md[i + 3] = A * 255
    }
  }
  ctx.putImageData(img, 0, 0)
  mctx.putImageData(mimg, 0, 0)
  const out = { map: c.toDataURL('image/png'), mask: mc.toDataURL('image/png') }
  if (mapCache.size > 90) mapCache.clear()
  mapCache.set(key, out)
  return out
}

function build(el) {
  if (!refractionAllowed()) return
  const w = Math.round(el.offsetWidth)
  const h = Math.round(el.offsetHeight)
  if (w < 8 || h < 8) return
  const cs = getComputedStyle(el)
  const r = Math.min(parseFloat(cs.borderTopLeftRadius) || 0, w / 2, h / 2)
  const bezel = Math.max(
    6,
    Math.min(parseFloat(el.dataset.bezel || '') || Math.min(24, r * 0.9), Math.min(w, h) / 2 - 1),
  )
  const frost = parseFloat(el.dataset.frost || '') || 3
  const strength = parseFloat(el.dataset.refraction || '') || bezel * 2.4
  const sat = parseFloat(el.dataset.saturate || '') || 1.8
  const key = `${w}|${h}|${r}|${bezel}|${frost}|${strength}|${sat}`
  if (el._lgKey === key) return
  el._lgKey = key
  const id = el._lgId || (el._lgId = `lg-${++seq}`)
  const old = document.getElementById(id)
  if (old) old.remove()

  const f = document.createElementNS(NS, 'filter')
  f.setAttribute('id', id)
  f.setAttribute('x', '0')
  f.setAttribute('y', '0')
  f.setAttribute('width', w)
  f.setAttribute('height', h)
  f.setAttribute('filterUnits', 'userSpaceOnUse')
  f.setAttribute('primitiveUnits', 'userSpaceOnUse')
  f.setAttribute('color-interpolation-filters', 'sRGB')

  // Dispersion: red, green and blue bend by slightly different amounts, so the
  // rim shows the faint colour fringing of thick glass. The rim is left nearly
  // sharp so the bending reads; the middle keeps the frost.
  const rimBlur = Math.min(frost, 0.9)
  // The map is drawn on a coarse grid of sizes and stretched to fit. A pane
  // whose text changes grows a pixel or two at a time, and drawing a new map
  // for every one of those sizes (a loop over every pixel, then two PNGs) is
  // what made a page of changing captions stutter on a small laptop. Stretched
  // by at most a few pixels the rim is indistinguishable, and nearly every
  // resize now finds its map already made.
  const mw = Math.ceil(w / MAP_GRID) * MAP_GRID
  const mh = Math.ceil(h / MAP_GRID) * MAP_GRID
  const { map, mask } = displacementMap(mw, mh, Math.round(r), Math.round(bezel))
  const disp = (s, res) =>
    `<feDisplacementMap in="sharp" in2="map" scale="${s.toFixed(1)}" xChannelSelector="R" yChannelSelector="G" result="${res}"/>`
  const only = (inp, row, res) =>
    `<feColorMatrix in="${inp}" type="matrix" values="${row}" result="${res}"/>`
  f.innerHTML =
    `<feGaussianBlur in="SourceGraphic" stdDeviation="${rimBlur}" result="sharp"/>` +
    `<feGaussianBlur in="SourceGraphic" stdDeviation="${frost}" result="frost"/>` +
    `<feImage href="${map}" x="0" y="0" width="${w}" height="${h}" preserveAspectRatio="none" result="map"/>` +
    `<feImage href="${mask}" x="0" y="0" width="${w}" height="${h}" preserveAspectRatio="none" result="mask"/>` +
    disp(strength * 1.08, 'dr') + only('dr', '1 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 1 0', 'r') +
    disp(strength, 'dg') + only('dg', '0 0 0 0 0  0 1 0 0 0  0 0 0 0 0  0 0 0 1 0', 'g') +
    disp(strength * 0.9, 'db') + only('db', '0 0 0 0 0  0 0 0 0 0  0 0 1 0 0  0 0 0 1 0', 'b') +
    '<feBlend in="r" in2="g" mode="screen" result="rg"/><feBlend in="rg" in2="b" mode="screen" result="rim"/>' +
    '<feComposite in="rim" in2="mask" operator="in" result="rimOnly"/>' +
    '<feComposite in="rimOnly" in2="frost" operator="over" result="lens"/>' +
    `<feColorMatrix in="lens" type="saturate" values="${sat}"/>`
  ensureDefs().appendChild(f)
  el.style.backdropFilter = `url(#${id})`
  el.style.webkitBackdropFilter = `url(#${id})`
}

function unbuild(el) {
  const old = el._lgId && document.getElementById(el._lgId)
  if (old) old.remove()
  el._lgKey = null
  el.style.backdropFilter = ''
  el.style.webkitBackdropFilter = ''
}

function onMove(e) {
  const el = e.currentTarget
  const r = el.getBoundingClientRect()
  el.style.setProperty('--lx', `${((e.clientX - r.left) / r.width) * 100}%`)
  el.style.setProperty('--ly', `${((e.clientY - r.top) / r.height) * 100 - 40}%`)
}
function onLeave(e) {
  e.currentTarget.style.removeProperty('--lx')
  e.currentTarget.style.removeProperty('--ly')
}
function press(e) {
  e.currentTarget.classList.add('pressed')
}
function release(e) {
  e.currentTarget.classList.remove('pressed')
}

function listen(el) {
  if (hover) {
    el.addEventListener('pointermove', onMove)
    el.addEventListener('pointerleave', onLeave)
  }
  if (el.classList.contains('pressable')) {
    el.addEventListener('pointerdown', press)
    for (const t of ['pointerup', 'pointerleave', 'pointercancel']) el.addEventListener(t, release)
  }
}

function registerSurface(el) {
  if (surfaces.has(el)) return
  surfaces.add(el)
  listen(el)
  build(el)
  if (resizeWatch) resizeWatch.observe(el)
}

function registerPane(el) {
  if (watchedPanes.has(el)) return
  watchedPanes.add(el)
  if (!el.dataset.bezel) el.dataset.bezel = '18'
  if (!el.dataset.frost) el.dataset.frost = '6'
  listen(el)
  if (viewWatch) viewWatch.observe(el)
}

function dropPane(el) {
  if (!livePanes.has(el)) return
  livePanes.delete(el)
  unbuild(el)
  if (resizeWatch) resizeWatch.unobserve(el)
}

function sweep() {
  document.querySelectorAll(GLASS).forEach(registerSurface)
  document.querySelectorAll(PANE).forEach(registerPane)
  // Forget whatever has left the page, and take its filter with it.
  for (const el of surfaces) {
    if (el.isConnected) continue
    surfaces.delete(el)
    unbuild(el)
    if (resizeWatch) resizeWatch.unobserve(el)
  }
  for (const el of watchedPanes) {
    if (el.isConnected) continue
    watchedPanes.delete(el)
    if (viewWatch) viewWatch.unobserve(el)
    dropPane(el)
  }
}

/** Rebuild or strip every filter, after the theme or Sunlight mode changes. */
function retune() {
  const on = refractionAllowed()
  root.classList.toggle('lg-on', on)
  for (const el of surfaces) {
    el._lgKey = null
    if (on) build(el)
    else unbuild(el)
  }
  for (const el of [...livePanes]) {
    el._lgKey = null
    if (on) build(el)
    else dropPane(el)
  }
}

export function startLiquidGlass() {
  if (started || typeof window === 'undefined') return
  started = true

  const brands = (navigator.userAgentData && navigator.userAgentData.brands) || []
  const chromium = brands.some((b) => /Chromium/i.test(b.brand))
  const reduceTransparency = matchMedia('(prefers-reduced-transparency: reduce)').matches
  canRefract = chromium && !reduceTransparency
  hover = matchMedia('(hover: hover) and (pointer: fine)').matches
  root.classList.toggle('lg-on', refractionAllowed())

  if ('ResizeObserver' in window) {
    resizeWatch = new ResizeObserver((entries) => {
      requestAnimationFrame(() => entries.forEach((e) => build(e.target)))
    })
  }
  if (canRefract && 'IntersectionObserver' in window) {
    viewWatch = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          const el = e.target
          if (!e.isIntersecting) {
            dropPane(el)
            continue
          }
          if (livePanes.has(el) || livePanes.size >= MAX_PANES || !refractionAllowed()) continue
          if (el.offsetWidth * el.offsetHeight > MAX_PANE_AREA) continue
          livePanes.add(el)
          build(el)
          if (resizeWatch) resizeWatch.observe(el)
        }
      },
      { rootMargin: '80px 0px' },
    )
  }

  // React adds and removes surfaces constantly: pick the changes up once per frame.
  let pending = false
  new MutationObserver(() => {
    if (pending) return
    pending = true
    requestAnimationFrame(() => {
      pending = false
      sweep()
    })
  }).observe(document.body, { childList: true, subtree: true })

  new MutationObserver(retune).observe(root, {
    attributes: true,
    attributeFilter: ['data-sun', 'data-theme'],
  })

  sweep()
}
