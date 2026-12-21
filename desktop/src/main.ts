import { installLanguage } from './i18n'
import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { router } from './router'
import App from './App.vue'
import './styles/theme.css'
import { dialogDirective } from './composables/dialog'
import { applySystemAppearance } from './composables/appearance'

applySystemAppearance()

const app = createApp(App)
installLanguage(app)
app.use(createPinia())
app.use(router)
app.directive('dialog', dialogDirective)
let labelSequence = 0
function associateFields(changes: MutationRecord[]) {
  // Frame swaps and timers elsewhere in the wall should not repeatedly scan
  // every form and button in the window.
  const touched = new Set<Element>()
  const selector = '.field, button[title]'
  for (const change of changes) {
    if (change.target instanceof Element) {
      const parent = change.target.closest(selector)
      if (parent) touched.add(parent)
    }
    for (const node of change.addedNodes) {
      if (!(node instanceof Element) || !node.isConnected) continue
      if (node.matches(selector)) touched.add(node)
      if (node.childElementCount) node.querySelectorAll(selector).forEach(el => touched.add(el))
    }
  }
  for (const field of touched) {
    if (field.matches('button[title]')) {
      if (!field.textContent?.trim() && (!field.hasAttribute('aria-label') || field.hasAttribute('data-auto-label'))) {
        field.setAttribute('aria-label', field.getAttribute('title') || '')
        field.setAttribute('data-auto-label', '')
      }
      continue
    }
    const label = field.querySelector('label')
    const input = field.querySelector('input, select, textarea')
    if (!label || !input || label.htmlFor || label.contains(input)) continue
    if (!input.id) input.id = `field-${++labelSequence}`
    label.htmlFor = input.id
  }
}
new MutationObserver(associateFields).observe(document.getElementById('app')!, { childList: true, subtree: true, attributes:true, attributeFilter:['title'] })
app.mount('#app')
