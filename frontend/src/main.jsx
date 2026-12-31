import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { initAppearance } from './glass/appearance.js'
import './styles.css'

// Before the first render, so the page never paints in the wrong theme.
initAppearance()

createRoot(document.getElementById('root')).render(
  <React.StrictMode><App /></React.StrictMode>
)
