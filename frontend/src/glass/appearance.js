/**
 * Appearance: which theme is showing, and whether the glass is real.
 *
 * Light is the default, because a health worker reads this outdoors and a dark
 * screen in daylight is the harder one to read. Dark is a choice, and "Match
 * device" follows the phone's own setting. Sunlight mode sits over all three:
 * it drops the wallpaper and every translucent surface for black on white.
 *
 * A device that asks for less transparency, or reports very little memory,
 * gets solid panes: the same layout with nothing blurred.
 */

import { startLiquidGlass } from './liquid.js'
import { applyWallpaper } from './wallpaper.js'

const THEME_KEY = 'mabia.theme'
const SUN_KEY = 'mabia.sun'
const CHOICES = ['light', 'dark', 'auto']
const root = document.documentElement
const listeners = new Set()

const read = (key) => {
  try { return localStorage.getItem(key) } catch { return null }
}
const write = (key, value) => {
  try { localStorage.setItem(key, value) } catch { /* private mode: the choice lasts for this visit */ }
}

export function getAppearance() {
  const saved = read(THEME_KEY)
  return CHOICES.includes(saved) ? saved : 'light'
}

export function getSun() {
  return read(SUN_KEY) === 'on'
}

function deviceDark() {
  return window.matchMedia('(prefers-color-scheme: dark)').matches
}

/** The theme actually on screen: 'light' or 'dark'. */
export function resolvedTheme() {
  if (getSun()) return 'light'
  const choice = getAppearance()
  return choice === 'auto' ? (deviceDark() ? 'dark' : 'light') : choice
}

function solidMaterial() {
  if (window.matchMedia('(prefers-reduced-transparency: reduce)').matches) return true
  // Reported in gigabytes, and only by some browsers. Two or less is a phone
  // that should not be asked to blur a full screen on every scroll.
  return typeof navigator.deviceMemory === 'number' && navigator.deviceMemory <= 2
}

export function applyAppearance() {
  const sun = getSun()
  const theme = resolvedTheme()
  root.dataset.theme = theme
  root.dataset.sun = sun ? 'on' : 'off'
  if (solidMaterial()) root.dataset.material = 'solid'
  else delete root.dataset.material

  const meta = document.querySelector('meta[name="theme-color"]')
  if (meta) meta.setAttribute('content', sun ? '#ffffff' : theme === 'dark' ? '#03090c' : '#3d6b73')

  if (!sun) applyWallpaper(theme)
  listeners.forEach((fn) => fn())
}

export function setAppearance(choice) {
  if (!CHOICES.includes(choice)) return
  write(THEME_KEY, choice)
  applyAppearance()
}

export function setSun(on) {
  write(SUN_KEY, on ? 'on' : 'off')
  applyAppearance()
}

/** Calls back whenever the appearance changes; returns a function that stops it. */
export function onAppearanceChange(fn) {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

let started = false

export function initAppearance() {
  if (started) return
  started = true
  applyAppearance()
  startLiquidGlass()
  const dark = window.matchMedia('(prefers-color-scheme: dark)')
  const follow = () => { if (getAppearance() === 'auto') applyAppearance() }
  if (dark.addEventListener) dark.addEventListener('change', follow)
  else if (dark.addListener) dark.addListener(follow)
}
