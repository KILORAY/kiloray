import type { ObjectDirective } from 'vue'

const cleanup = new WeakMap<HTMLElement, () => void>()
const focusable = 'button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary, [tabindex="0"]'
/** Focus isolation and restoration shared by temporary sheets. */
export const dialogDirective: ObjectDirective<HTMLElement, () => void> = {
  mounted(el, binding) {
    const previous = document.activeElement as HTMLElement | null
    const dialog = el.querySelector<HTMLElement>('.modal') || el
    dialog.setAttribute('role', 'dialog')
    dialog.setAttribute('aria-modal', 'true')
    dialog.setAttribute('tabindex', '-1')
    if (!dialog.hasAttribute('aria-label')) dialog.setAttribute('aria-label', dialog.querySelector('.modal-head')?.textContent?.trim() || '快速跳转')
    // Associate existing form captions without changing their business bindings.
    for (const field of dialog.querySelectorAll<HTMLElement>('.field')) {
      const label = field.querySelector('label')
      const input = field.querySelector<HTMLElement>('input, select, textarea')
      if (label && input && !input.hasAttribute('aria-label')) input.setAttribute('aria-label', label.textContent?.trim() || '')
    }
    const siblings: HTMLElement[] = []
    for (let node = el; node.parentElement && node.id !== 'app'; node = node.parentElement) {
      for (const sibling of node.parentElement.children) {
        if (sibling !== node && sibling instanceof HTMLElement && !sibling.matches('[aria-live], .toast-stack')) siblings.push(sibling)
      }
    }
    const previousInert = siblings.map(node => node.inert)
    siblings.forEach(node => { node.inert = true })
    const visible = () => Array.from(dialog.querySelectorAll<HTMLElement>(focusable)).filter(node => node.getClientRects().length && !node.closest('[inert]'))
    const onKey = (event: KeyboardEvent) => {
      if (event.isComposing || event.defaultPrevented) return
      if (event.key === 'Escape') { event.stopPropagation(); binding.value(); return }
      if (event.key !== 'Tab') return
      const targets = visible()
      const first = targets[0], last = targets[targets.length - 1]
      if (!first) { event.preventDefault(); dialog.focus(); return }
      if (event.shiftKey && (document.activeElement === first || document.activeElement === dialog)) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && (document.activeElement === last || document.activeElement === dialog)) { event.preventDefault(); first.focus() }
    }
    el.addEventListener('keydown', onKey)
    queueMicrotask(() => {
      if (!el.isConnected || dialog.contains(document.activeElement)) return
      const fields = visible()
      const initial = fields.find(node => node.matches('input:not([type=checkbox],[type=file],[type=hidden]), select, textarea'))
      ;(initial || fields[0] || dialog).focus()
    })
    cleanup.set(el, () => {
      el.removeEventListener('keydown', onKey)
      siblings.forEach((node, index) => { node.inert = previousInert[index] })
      if (previous?.isConnected) previous.focus()
    })
  },
  unmounted(el) { cleanup.get(el)?.(); cleanup.delete(el) }
}
