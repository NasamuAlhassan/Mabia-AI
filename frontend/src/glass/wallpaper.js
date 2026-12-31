/**
 * Wallpaper: the Northern savannah at first light, rendered once per theme to
 * a bitmap. Ridges recede into harmattan haze, one laterite ridge catches the
 * low sun, shea trees stand along the nearer slopes. It is lit from the upper
 * left, the same light source the glass highlights use, and finished with film
 * grain so it reads as a photograph rather than a vector gradient.
 * Deterministic: the same picture on every visit.
 */

const SCENES = {
  light: {
    sky: [[0, '#356169'], [0.15, '#628c8a'], [0.26, '#b9b59d'], [0.335, '#e2b47e']],
    sun: { x: 0.23, y: 0.315, r: 0.5, c: 'rgba(255,222,172,0.7)' },
    haze: 'rgba(255,236,212,0.32)',
    hazeAt: [0.2, 0.42],
    ridges: [
      { y: 0.346, amp: 0.01, f: 1.1, ph: 0.6, a: '#a3b3a2', b: '#c6ccb5' },
      { y: 0.374, amp: 0.016, f: 0.8, ph: 2.3, a: '#829a86', b: '#a5b49b', trees: { n: 54, size: 0.013 } },
      { y: 0.41, amp: 0.012, f: 1.5, ph: 1.1, a: '#b47d4e', b: '#dba978', lit: 'rgba(255,236,205,0.82)' },
      { y: 0.446, amp: 0.022, f: 0.7, ph: 0.3, a: '#55724b', b: '#7f945d', trees: { n: 24, size: 0.03 } },
      { y: 0.535, amp: 0.024, f: 1.0, ph: 2.7, a: '#2f4f39', b: '#476545', trees: { n: 8, size: 0.072 } },
      { y: 0.665, amp: 0.018, f: 0.8, ph: 1.5, a: '#1b3528', b: '#274633' },
    ],
    grass: { c: '255,238,200', a: 0.34 },
    vignette: 'rgba(8,26,20,0.24)',
    grain: 7,
  },
  dark: {
    sky: [[0, '#03090c'], [0.15, '#081a1f'], [0.25, '#143037'], [0.31, '#48402f'], [0.35, '#a8633a']],
    sun: { x: 0.23, y: 0.345, r: 0.45, c: 'rgba(230,140,76,0.5)' },
    haze: 'rgba(255,170,110,0.1)',
    hazeAt: [0.22, 0.44],
    ridges: [
      { y: 0.356, amp: 0.01, f: 1.1, ph: 0.6, a: '#1b3a3b', b: '#254746' },
      { y: 0.384, amp: 0.015, f: 0.8, ph: 2.3, a: '#122d31', b: '#1a3a3b', trees: { n: 54, size: 0.013 } },
      { y: 0.42, amp: 0.011, f: 1.5, ph: 1.1, a: '#80452a', b: '#ad6238', lit: 'rgba(255,170,100,0.66)' },
      { y: 0.456, amp: 0.02, f: 0.7, ph: 0.3, a: '#0c2420', b: '#133129', trees: { n: 24, size: 0.03 } },
      { y: 0.545, amp: 0.022, f: 1.0, ph: 2.7, a: '#081a17', b: '#0c241e', trees: { n: 8, size: 0.072 } },
      { y: 0.675, amp: 0.017, f: 0.8, ph: 1.5, a: '#050f0d', b: '#081713' },
    ],
    grass: { c: '255,176,112', a: 0.26 },
    vignette: 'rgba(0,0,0,0.4)',
    grain: 6,
  },
}

function seeded(seed) {
  return () => (seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296
}

/** Height of a ridge line at u (0..1 across the picture), as a fraction of the height. */
function ridgeAt(u, s) {
  const turn = u * Math.PI * 2
  return s.y + s.amp * (Math.sin(turn * s.f + s.ph) * 0.65 + Math.sin(turn * s.f * 2.3 + s.ph * 1.7) * 0.35)
}

/** Traces a ridge and everything below it as one closed shape; returns the ridge points. */
function ridgePath(ctx, w, h, s) {
  const pts = []
  const steps = 48
  for (let i = 0; i <= steps; i++) pts.push([(i / steps) * w, h * ridgeAt(i / steps, s)])
  ctx.beginPath()
  ctx.moveTo(-10, h + 10)
  ctx.lineTo(-10, pts[0][1])
  for (let i = 0; i < pts.length - 1; i++) {
    const [x0, y0] = pts[i]
    const [x1, y1] = pts[i + 1]
    ctx.quadraticCurveTo(x0, y0, (x0 + x1) / 2, (y0 + y1) / 2)
  }
  ctx.lineTo(w + 10, pts[pts.length - 1][1])
  ctx.lineTo(w + 10, h + 10)
  ctx.closePath()
  return pts
}

function shade(hex, k) {
  const n = parseInt(hex.slice(1), 16)
  const ch = (v) => Math.max(0, Math.min(255, Math.round(v * k)))
  return `rgb(${ch(n >> 16)},${ch((n >> 8) & 255)},${ch(n & 255)})`
}

/**
 * One tree in silhouette, standing on (x, y). Most are shea, with a rounded
 * crown built from a few overlapping discs; the rest are flat-topped acacia.
 */
function tree(ctx, x, y, size, rnd) {
  const flat = rnd() < 0.28
  const trunkH = size * (flat ? 0.58 : 0.4) * (0.85 + rnd() * 0.3)
  const trunkW = Math.max(1, size * 0.07)
  const lean = (rnd() - 0.5) * size * 0.12
  ctx.beginPath()
  ctx.moveTo(x - trunkW * 0.7, y + size * 0.04)
  ctx.lineTo(x - trunkW * 0.4 + lean, y - trunkH)
  ctx.lineTo(x + trunkW * 0.4 + lean, y - trunkH)
  ctx.lineTo(x + trunkW * 0.7, y + size * 0.04)
  ctx.closePath()
  ctx.fill()
  const cx = x + lean
  const cy = y - trunkH
  if (flat) {
    ctx.beginPath()
    ctx.ellipse(cx, cy - size * 0.06, size * (0.5 + rnd() * 0.14), size * 0.15, 0, 0, Math.PI * 2)
    ctx.fill()
    return
  }
  // Two short limbs, so the crown sits on something rather than on a pole.
  ctx.lineWidth = Math.max(1, trunkW * 0.7)
  ctx.strokeStyle = ctx.fillStyle
  ctx.lineCap = 'round'
  for (const side of [-1, 1]) {
    ctx.beginPath()
    ctx.moveTo(cx, cy + trunkH * 0.25)
    ctx.lineTo(cx + side * size * (0.16 + rnd() * 0.1), cy - size * (0.08 + rnd() * 0.06))
    ctx.stroke()
  }
  // A broad, low crown of overlapping lobes, wider than it is tall.
  const lobes = 5 + Math.floor(rnd() * 3)
  for (let i = 0; i < lobes; i++) {
    const across = (i / (lobes - 1) - 0.5) * size * (0.62 + rnd() * 0.12)
    const up = -(1 - Math.pow(Math.abs(across) / (size * 0.4), 2)) * size * 0.13 - rnd() * size * 0.07
    const r = size * (0.15 + rnd() * 0.08)
    ctx.beginPath()
    ctx.ellipse(cx + across, cy + up - size * 0.08, r * 1.25, r * 0.92, 0, 0, Math.PI * 2)
    ctx.fill()
  }
}

/** The bitmap's size for this window, rounded so a small resize reuses the same picture. */
function pictureSize() {
  const dpr = Math.min(window.devicePixelRatio || 1, 2)
  const w = Math.ceil(Math.min(2200, Math.max(900, window.innerWidth * dpr)) / 200) * 200
  const ratio = window.innerHeight / Math.max(window.innerWidth, 1)
  const h = Math.round((w * Math.max(0.62, Math.min(1.9, ratio))) / 100) * 100
  return { w, h }
}

function render(theme, w, h) {
  const S = SCENES[theme] || SCENES.light
  const k = w / 1400
  const c = document.createElement('canvas')
  c.width = w
  c.height = h
  const ctx = c.getContext('2d')
  const canFilter = ctx.filter !== undefined

  // Sky
  const sky = ctx.createLinearGradient(0, 0, 0, h)
  S.sky.forEach(([o, col]) => sky.addColorStop(o, col))
  ctx.fillStyle = sky
  ctx.fillRect(0, 0, w, h)

  // The low sun, left of centre: the scene's single light source.
  const sx = S.sun.x * w
  const sy = S.sun.y * h
  const sun = ctx.createRadialGradient(sx, sy, 0, sx, sy, S.sun.r * Math.max(w, h))
  sun.addColorStop(0, S.sun.c)
  sun.addColorStop(0.35, S.sun.c.replace(/[\d.]+\)$/, '0.25)'))
  sun.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = sun
  ctx.fillRect(0, 0, w, h)

  // Ridges, back to front, each lit from the left and softened by distance.
  const rnd = seeded(2027)
  S.ridges.forEach((b, i) => {
    const depth = S.ridges.length - i
    if (canFilter) ctx.filter = `blur(${(Math.max(0.6, depth * 0.5) * k).toFixed(2)}px)`

    // Trees stand on the ridge, so they are drawn first and the slope covers their feet.
    if (b.trees) {
      ctx.fillStyle = shade(b.a, 0.62)
      for (let t = 0; t < b.trees.n; t++) {
        // Loose clumps rather than an even row.
        const u = (Math.floor(rnd() * 9) + rnd() * 0.75 + (rnd() - 0.5) * 0.5) / 9
        const size = b.trees.size * h * (0.6 + rnd() * 0.75)
        tree(ctx, u * w, h * ridgeAt(Math.max(0, Math.min(1, u)), b) + size * 0.02, size, rnd)
      }
    }

    const pts = ridgePath(ctx, w, h, b)
    const g = ctx.createLinearGradient(0, 0, w, 0)
    g.addColorStop(0, b.b)
    g.addColorStop(0.45, b.a)
    g.addColorStop(1, b.a)
    ctx.fillStyle = g
    ctx.fill()
    // Each slope darkens a little toward its base.
    const d = ctx.createLinearGradient(0, h * b.y, 0, h)
    d.addColorStop(0, 'rgba(0,0,0,0)')
    d.addColorStop(1, 'rgba(0,0,0,0.18)')
    ctx.fillStyle = d
    ctx.fill()

    if (b.lit) {
      ctx.filter = 'none'
      ctx.beginPath()
      pts.forEach(([x, y], n) => (n ? ctx.lineTo(x, y) : ctx.moveTo(x, y)))
      const rg = ctx.createLinearGradient(0, 0, w, 0)
      rg.addColorStop(0, b.lit)
      rg.addColorStop(0.55, b.lit.replace(/[\d.]+\)$/, '0.15)'))
      rg.addColorStop(1, 'rgba(0,0,0,0)')
      ctx.strokeStyle = rg
      ctx.lineWidth = Math.max(1.5, w / 900)
      ctx.stroke()
    }
  })
  ctx.filter = 'none'

  // Dry grass catching the raking light: short flecks in a column under the
  // sun that widens toward the viewer. Besides being what the plain looks like
  // at this hour, it gives the glass above it something to bend. Drawn on its
  // own layer and softened once, because filtering each stroke separately is
  // slow enough to lose the canvas on a low-memory device.
  if (S.grass) {
    const layer = document.createElement('canvas')
    layer.width = w
    layer.height = h
    const gx = layer.getContext('2d')
    const grnd = seeded(4242)
    const top = h * (S.ridges[2].y + 0.02)
    for (let i = 0; i < 1500; i++) {
      const t = Math.pow(grnd(), 1.4)
      const y = top + t * (h - top)
      const spread = (0.05 + t * 0.3) * w
      const x = sx + ((grnd() + grnd() + grnd() - 1.5) / 1.5) * spread
      const len = (2 + t * 16) * k * (0.4 + grnd())
      const th = Math.max(0.7, (0.7 + t * 1.6) * k)
      const a = (1 - t * 0.85) * S.grass.a * (0.2 + grnd() * 0.8)
      gx.fillStyle = `rgba(${S.grass.c},${a.toFixed(3)})`
      gx.fillRect(x - len / 2, y, len, th)
    }
    if (canFilter) ctx.filter = `blur(${(0.6 * k).toFixed(2)}px)`
    ctx.drawImage(layer, 0, 0)
    ctx.filter = 'none'
    layer.width = layer.height = 0
  }

  // Harmattan haze lying on the horizon.
  const hz = ctx.createLinearGradient(0, h * S.hazeAt[0], 0, h * S.hazeAt[1])
  hz.addColorStop(0, 'rgba(0,0,0,0)')
  hz.addColorStop(0.55, S.haze)
  hz.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = hz
  ctx.fillRect(0, 0, w, h)

  // A gentle vignette.
  const v = ctx.createRadialGradient(w * 0.4, h * 0.45, Math.min(w, h) * 0.35, w * 0.5, h * 0.5, Math.max(w, h) * 0.8)
  v.addColorStop(0, 'rgba(0,0,0,0)')
  v.addColorStop(1, S.vignette)
  ctx.fillStyle = v
  ctx.fillRect(0, 0, w, h)

  // Film grain.
  const img = ctx.getImageData(0, 0, w, h)
  const px = img.data
  const nrnd = seeded(7331)
  for (let i = 0; i < px.length; i += 4) {
    const n = (nrnd() + nrnd() - 1) * S.grain
    px[i] += n
    px[i + 1] += n
    px[i + 2] += n
  }
  ctx.putImageData(img, 0, 0)
  return c
}

/* The finished picture is kept in the browser's cache storage, so every visit
   after the first shows it at once instead of drawing it again. The name
   carries a version: change it whenever the scenes above change. */
const STORE = 'mabia-wallpaper-2'

async function recall(key) {
  try {
    const store = await caches.open(STORE)
    const hit = await store.match(key)
    return hit ? await hit.blob() : null
  } catch {
    return null
  }
}

async function remember(key, blob) {
  try {
    const store = await caches.open(STORE)
    await store.put(key, new Response(blob, { headers: { 'Content-Type': blob.type } }))
    // Older pictures (another version, another window size) are not kept.
    for (const name of await caches.keys()) {
      if (name.startsWith('mabia-wallpaper-') && name !== STORE) await caches.delete(name)
    }
  } catch {
    /* no cache storage here: the picture is simply drawn again next time */
  }
}

const cache = {}
let wanted = null

/** Paints the wallpaper for a theme ('light' or 'dark') into the --wall custom property. */
export function applyWallpaper(theme) {
  wanted = theme
  const set = (url) => document.documentElement.style.setProperty('--wall', `url("${url}")`)
  if (cache[theme]) return set(cache[theme])
  const { w, h } = pictureSize()
  const key = `/wallpaper/${theme}-${w}x${h}.webp`
  const show = (blob) => {
    cache[theme] = URL.createObjectURL(blob)
    if (wanted === theme) set(cache[theme])
  }
  // Rendered off the critical path, so first paint is not delayed.
  const idle = window.requestIdleCallback || ((f) => setTimeout(f, 1))
  const attempt = (n) =>
    idle(() => {
      let c
      try {
        c = render(theme, w, h)
      } catch {
        c = null
      }
      // A canvas the browser dropped under memory pressure comes back blank:
      // try again a little later rather than show an empty picture.
      const blank =
        !c || c.getContext('2d').getImageData(c.width >> 1, c.height >> 1, 1, 1).data[3] === 0
      if (blank) {
        if (n < 3) setTimeout(() => attempt(n + 1), 1500 * (n + 1))
        return
      }
      c.toBlob(
        (blob) => {
          if (!blob) return
          show(blob)
          remember(key, blob)
        },
        'image/webp',
        0.9,
      )
    })
  recall(key).then((blob) => {
    if (cache[theme]) return
    if (blob) show(blob)
    else attempt(0)
  })
}
