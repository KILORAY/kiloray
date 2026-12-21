/** CSS follows system appearance; retained settings never override the OS. */
export function applySystemAppearance() {
  document.documentElement.dataset.theme = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}
export function watchSystemAppearance() {
  const appearance = window.matchMedia('(prefers-color-scheme: dark)')
  applySystemAppearance()
  appearance.addEventListener('change', applySystemAppearance)
  return () => appearance.removeEventListener('change', applySystemAppearance)
}
