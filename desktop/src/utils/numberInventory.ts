export type PhoneEntry = { phone: string; apiUrl: string; country?: string; group?: string }
type Issue = { line: number; code: 'phone' | 'url' | 'conflict' | 'format' }
type Fields = Partial<Record<keyof PhoneEntry, unknown>>

function column(name: string): keyof PhoneEntry | undefined {
  const key = name.trim().toLowerCase().replace(/[\s_-]/g, '')
  if (/^(phone|number|phonenumber|mobile|mobilenumber|手机|手机号|手机号码|电话号码|电话|号码)$/.test(key)) return 'phone'
  if (/^(api|url|apiurl|apiaddress|apilink|endpoint|地址|链接|(?:api|api接口|接口|接码|接码api)(?:地址|链接|url)?)$/.test(key)) return 'apiUrl'
  if (/^(country|countrycode|国家|国家代码|地区)$/.test(key)) return 'country'
  if (/^(group|groupname|分组|组名)$/.test(key)) return 'group'
}

// A quoted cell may contain a delimiter or a doubled quote. Reject incomplete rows.
function cells(text: string, separator: string): string[] | undefined {
  const row: string[] = []
  let value = '', quoted = false, closed = false
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    if (quoted) {
      if (ch !== '"') value += ch
      else if (text[i + 1] === '"') { value += '"'; i++ }
      else { quoted = false; closed = true }
    } else if (ch === separator) {
      row.push(value.trim())
      value = ''
      closed = false
    } else if (!closed && ch === '"' && !value.trim()) quoted = true
    else if (closed || ch === '"') {
      if (ch.trim()) return
    } else value += ch
  }
  if (!quoted) return [...row, value.trim()]
}

function pair(text: string): Fields | undefined {
  // Split once before the URL. Commas, bars and ---- inside its query are data.
  const sep = /----|[|,，\t]|\s(?=[a-z][a-z0-9+.-]*:\/\/)/i.exec(text)
  if (!sep) return
  if (text.includes('"')) {
    const row = cells(text, sep[0])
    if (row?.length !== 2) return
    return { phone: row[0], apiUrl: row[1] }
  }
  return { phone: text.slice(0, sep.index), apiUrl: text.slice(sep.index + sep[0].length) }
}

function endpointKey(value: string) {
  const authority = /^https?:\/\/([^/?#]+)/i.exec(value)?.[1]
  if (value.length > 8192 || !authority || authority.endsWith(':') || authority.includes('@') || /[\s\p{Cc}\\"]|%(?![a-f\d]{2})/iu.test(value)) return
  try {
    const url = new URL(value)
    if (!url.hostname || url.port === '0' || url.username || url.password) return
    if (!url.hostname.startsWith('[')) {
      url.hostname = url.hostname.replace(/\.$/, '')
      if (url.hostname.length > 253 || url.hostname.split('.').some(label =>
        !/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/.test(label))) return
    }
    url.hash = ''
    return url.href
  } catch { return }
}

function jsonRow(row: unknown): Fields | undefined {
  if (typeof row === 'string') return pair(row.trim())
  if (Array.isArray(row)) {
    if (row.length < 2 || row.length > 4) return
    const [phone, apiUrl, country, group] = row
    return { phone, apiUrl, country, group }
  }
  if (!row || typeof row !== 'object') return
  const fields: Fields = {}
  for (const [key, value] of Object.entries(row)) {
    const field = column(key)
    if (field) fields[field] = value
  }
  return fields
}

/** Report only physical line numbers (array indices + 1 for JSON) and error codes. */
export function parseNumberInventory(raw: string, sourceLines?: number[]) {
  const entries: PhoneEntry[] = [], issues: Issue[] = []
  const phones = new Map<string, string>(), endpoints = new Set<string>()
  let duplicates = 0
  function add(fields: Fields | undefined, line: number) {
    const fail = (code: Issue['code']) => issues.push({ line, code })
    if (!fields) return fail('format')
    const phone = String(fields.phone ?? '').replace(/[ ()\u00a0\u3000-]/g, '')
    if (!(typeof fields.phone === 'string' || Number.isSafeInteger(fields.phone) && Number(fields.phone) > 0)
        || !/^\+?\d{5,15}$/.test(phone)) return fail('phone')
    const apiUrl = typeof fields.apiUrl === 'string' ? fields.apiUrl.trim() : ''
    const key = endpointKey(apiUrl)
    if (!key) return fail('url')
    const digits = phone.replace(/^\+/, '')
    if (phones.get(digits) === key) { duplicates++; return }
    if (phones.has(digits) || endpoints.has(key)) return fail('conflict')
    const entry: PhoneEntry = { phone, apiUrl }
    if (typeof fields.country === 'string' && fields.country.trim()) entry.country = fields.country.trim()
    if (typeof fields.group === 'string' && fields.group.trim()) entry.group = fields.group.trim()
    phones.set(digits, key)
    endpoints.add(key)
    sourceLines?.push(line)
    entries.push(entry)
  }

  const trimmed = raw.trim()
  if (trimmed.startsWith('[') || trimmed.startsWith('{')) {
    try {
      const data = JSON.parse(trimmed)
      const items = Array.isArray(data) ? data : data.items ?? data.list ?? data.data ?? [data]
      if (!Array.isArray(items)) issues.push({ line: 1, code: 'format' })
      else items.forEach((row, i) => add(jsonRow(row), i + 1))
    } catch { issues.push({ line: 1, code: 'format' }) }
  } else {
    let header: { separator: string; keys: ReturnType<typeof column>[] } | undefined
    let first = true
    raw.replace(/^\uFEFF/, '').split(/\r\n?|\n/).forEach((text, i) => {
      if (!text.trim() || text.trimStart().startsWith('#')) return
      if (first) {
        first = false
        const separator = text.match(/[,，|\t]/)?.[0]
        const keys = separator && cells(text, separator)?.map(column)
        if (separator && keys && keys.includes('phone') && keys.includes('apiUrl')) {
          header = { separator, keys }
          return
        }
      }
      if (!header) return add(pair(text), i + 1)
      const row = cells(text, header.separator)
      // A two-column export may leave a query like ?vals=1,2 unquoted.
      if (row && row.length > 2 && header.keys.length === 2 && header.keys[1] === 'apiUrl' && !text.includes('"')) {
        return add(pair(text), i + 1)
      }
      if (!row || row.length !== header.keys.length) return add(undefined, i + 1)
      const fields: Fields = {}
      header.keys.forEach((key, index) => { if (key) fields[key] = row[index] })
      add(fields, i + 1)
    })
  }
  return { entries, issues, duplicates }
}
