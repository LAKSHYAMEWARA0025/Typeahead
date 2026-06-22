import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
// Type system: Fraunces (titles only), Inter (body), Spline Sans Mono (data).
import '@fontsource-variable/fraunces'
import '@fontsource-variable/inter'
import '@fontsource-variable/spline-sans-mono'
import './index.css'
import App from './App.tsx'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
