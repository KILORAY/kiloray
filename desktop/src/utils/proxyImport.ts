// Proxy import preview for TXT, CSV and JSON files.

function stripBom(text: string) {
  return text.replace(/^\uFEFF/, '')
}

function parseCsvLine(line: string): string[] {
  const out: string[] = []
  let cur = ''
  let inQuotes = false
  for (let i = 0; i < line.length; i++) {
    const ch = line[i]
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') {
        cur += '"'
        i++
      } else {
        inQuotes = !inQuotes
      }
    } else if (ch === ',' && !inQuotes) {
      out.push(cur.trim())
      cur = ''
    } else {
      cur += ch
    }
  }
  out.push(cur.trim())
  return out
}

export async function readTextFile(file: File): Promise<string> {
  return stripBom(await file.text())
}

/**
 * 将 .txt / .csv / .json 文件解析为标准化文本行（可直接回填到批量导入框供预览确认）
 */
export async function parseProxyFile(file: File): Promise<string[]> {
  const raw = (await readTextFile(file)).trim()
  if (!raw) return []
  const ext = file.name.split('.').pop()?.toLowerCase() || ''

  // 1. JSON array or object with list/items
  if (ext === 'json' || raw.startsWith('[') || raw.startsWith('{')) {
    try {
      const parsed = JSON.parse(raw)
      const arr: any[] = Array.isArray(parsed)
        ? parsed
        : Array.isArray(parsed?.items)
          ? parsed.items
          : Array.isArray(parsed?.list)
            ? parsed.list
            : Array.isArray(parsed?.data)
              ? parsed.data
              : []
      if (arr.length) {
        return arr
          .map((item) => {
            if (typeof item === 'string') return item.trim()
            if (!item || typeof item !== 'object') return ''
            if (item.url) return String(item.url).trim()
            const proto = String(item.protocol || item.type || 'socks5').toLowerCase()
            const host = String(item.host || item.ip || item.server || '').trim()
            const port = item.port || ''
            if (!host || !port) return ''
            const user = item.username || item.account || ''
            const pass = item.password || ''

            const auth = user ? `${encodeURIComponent(user)}:${encodeURIComponent(pass)}@` : ''
            return `${proto}://${auth}${host}:${port}${item.name ? `#${encodeURIComponent(item.name)}` : ''}`
          })
          .filter(Boolean)
      }
    } catch {
      // Fall through to line/CSV parser
    }
  }

  // 2. CSV with header auto-detection
  const lines = raw.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
  if (!lines.length) return []

  if (ext === 'csv' || (lines.length > 1 && lines[0].includes(','))) {
    const firstCols = parseCsvLine(lines[0]).map((c) => c.toLowerCase())
    const hasHeader = firstCols.some((c) =>
      ['host', 'ip', 'server', 'url', 'proxy', 'uri'].includes(c)
    )
    if (hasHeader) {
      const idxOf = (...names: string[]) => firstCols.findIndex((c) => names.includes(c))
      const out: string[] = []
      for (const rowLine of lines.slice(1)) {
        const cols = parseCsvLine(rowLine)
        const iUrl = idxOf('url', 'proxy', 'uri')
        if (iUrl >= 0 && cols[iUrl]) { out.push(cols[iUrl]); continue }
        const host = cols[idxOf('host', 'ip', 'server')] || ''
        const port = cols[idxOf('port')] || ''
        if (!host || !port) continue
        const proto = (cols[idxOf('protocol', 'type')] || 'socks5').toLowerCase()
        const user = cols[idxOf('username', 'user', 'account')] || ''
        const pass = cols[idxOf('password', 'pass')] || ''
        const name = cols[idxOf('name', 'tag', 'label')] || ''
        const auth = user ? `${encodeURIComponent(user)}:${encodeURIComponent(pass)}@` : ''
        out.push(`${proto}://${auth}${host}:${port}${name ? `#${encodeURIComponent(name)}` : ''}`)
      }
      return out
    }
  }

  // 3. Plain text lines
  return lines
}
