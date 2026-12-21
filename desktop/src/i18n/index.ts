import { ref, watch } from 'vue'
import type { App } from 'vue'
import menu from '../../electron/languages.json'

export const languages = [
  ['zh-CN', '简体中文'], ['zh-TW', '繁體中文'], ['en', 'English'],
  ['ja', '日本語'], ['ko', '한국어'], ['es', 'Español'], ['pt-BR', 'Português (Brasil)']
] as const
type Language = typeof languages[number][0]
type Variables = Record<string, unknown>
const supported = (s: unknown): s is Language => languages.some(([code]) => code === s)
const preferenceKey = 'kiloray.desktop.language'
export const preference = ref<Language | 'auto'>('auto')
export const locale = ref<Language>('zh-CN')

// The source labels stay in Simplified Chinese. Each row follows languages.slice(1).
const dictionaries = import.meta.glob<Record<string, string[]>>(['./*.ts', '!./index.ts'], { eager: true, import: 'default' })
const messages: Record<string, string[]> = Object.assign(Object.create(null), ...Object.values(dictionaries), menu)
export function t(source: string, values?: Variables): string {
  const language = locale.value
  const translated = language === 'zh-CN' ? source :
    messages[source]?.[languages.findIndex(([code]) => code === language) - 1] ?? source
  if (!values || !translated) return translated
  return translated.replace(/\{(\w+)\}/g, (token, key) =>
    Object.hasOwn(values, key) ? String(values[key]) : token)
}

export function detectLanguage(tags: readonly string[]): Language {
  for (const tag of tags) {
    try {
      const {language, script, region} = new Intl.Locale(tag)
      if (language === 'zh') {
        const traditional = script ? script === 'Hant' : ['TW','HK','MO'].includes(region ?? '')
        return traditional ? 'zh-TW' : 'zh-CN'
      }
      if (language === 'pt') return 'pt-BR'
      if (supported(language)) return language
    } catch { /* Try the next preferred locale. */ }
  }
  return 'en'
}

function apply(value: unknown) {
  preference.value = supported(value) ? value : 'auto'
  locale.value = preference.value === 'auto'
    ? detectLanguage(navigator.languages?.length ? navigator.languages : [navigator.language])
    : preference.value
}
export function chooseLanguage(value: string) {
  apply(value)
  try {
    if (preference.value === 'auto') localStorage.removeItem(preferenceKey)
    else localStorage.setItem(preferenceKey, preference.value)
  } catch { /* The current window still uses the selected language. */ }
}
export function installLanguage(app: App) {
  app.config.globalProperties.$t = t
  let saved
  try { saved = localStorage.getItem(preferenceKey) } catch { /* Storage disabled. */ }
  apply(saved)
  window.addEventListener('languagechange', () => apply(preference.value))
  window.addEventListener('storage', event => {
    if (event.key === preferenceKey || event.key === null) apply(event.newValue)
  })
  watch(locale, code => {
    document.documentElement.lang = code
    if (!location.hash.startsWith('#/phone')) {
      document.title = code.startsWith('zh') ? 'KILORAY（千曜）' : 'KILORAY'
      window.kilorayDesktop?.setMenuLanguage?.(code)
    }
  }, {immediate: true})
}

declare module 'vue' {
  interface ComponentCustomProperties { $t: typeof t }
}
