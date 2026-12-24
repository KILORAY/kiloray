/**
 * 通用资源批量文件解析器（支持 .txt / .csv / .json，自动处理 UTF-8 BOM 与引号单元格）
 * 供 代理管理 / 号码池 / 邮箱池 / 私信目标 / 关注源 / 私信话术 统一复用。
 */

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
export async function parseResourceFileToLines(
  file: File,
  kind: 'proxy' | 'number' | 'email' | 'username' | 'message'
): Promise<string[]> {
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
            if (kind === 'proxy') {
              if (item.url) return String(item.url).trim()
              const proto = String(item.protocol || item.type || 'socks5').toLowerCase()
              const host = String(item.host || item.ip || item.server || '').trim()
              const port = item.port || ''
              if (!host || !port) return ''
              const user = item.username || item.account || ''
              const pass = item.password || ''
              if (proto === 'trojan') return `trojan://${encodeURIComponent(pass)}@${host}:${port}${item.sni ? `?sni=${encodeURIComponent(item.sni)}` : ''}${item.name ? `#${encodeURIComponent(item.name)}` : ''}`
              const auth = user ? `${encodeURIComponent(user)}:${encodeURIComponent(pass)}@` : ''
              return `${proto}://${auth}${host}:${port}${item.name ? `#${encodeURIComponent(item.name)}` : ''}`
            }
            if (kind === 'number') {
              const phone = String(item.phone || item.number || item.mobile || '').trim()
              const country = String(item.country || '').trim().toUpperCase()
              return phone ? (country ? `${phone},${country}` : phone) : ''
            }
            if (kind === 'email') {
              const email = String(item.email || item.address || '').trim()
              return email
            }
            if (kind === 'username') {
              return String(item.username || item.user || item.handle || item.url || '').trim()
            }
            return String(item.text || item.message || item.content || '').trim()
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
      ['host', 'ip', 'server', 'url', 'proxy', 'phone', 'number', 'mobile', 'email', 'username', 'user', 'message', 'text'].includes(c)
    )
    if (hasHeader) {
      const idxOf = (...names: string[]) => firstCols.findIndex((c) => names.includes(c))
      const out: string[] = []
      for (const rowLine of lines.slice(1)) {
        const cols = parseCsvLine(rowLine)
        if (kind === 'proxy') {
          const iUrl = idxOf('url', 'proxy', 'uri')
          if (iUrl >= 0 && cols[iUrl]) { out.push(cols[iUrl]); continue }
          const host = cols[idxOf('host', 'ip', 'server')] || ''
          const port = cols[idxOf('port')] || ''
          if (!host || !port) continue
          const proto = (cols[idxOf('protocol', 'type')] || 'socks5').toLowerCase()
          const user = cols[idxOf('username', 'user', 'account')] || ''
          const pass = cols[idxOf('password', 'pass')] || ''
          const name = cols[idxOf('name', 'tag', 'label')] || ''
          if (proto === 'trojan') {
            out.push(`trojan://${encodeURIComponent(pass)}@${host}:${port}${name ? `#${encodeURIComponent(name)}` : ''}`)
          } else {
            const auth = user ? `${encodeURIComponent(user)}:${encodeURIComponent(pass)}@` : ''
            out.push(`${proto}://${auth}${host}:${port}${name ? `#${encodeURIComponent(name)}` : ''}`)
          }
        } else if (kind === 'number') {
          const phone = cols[idxOf('phone', 'number', 'mobile')] || cols[0] || ''
          const country = (cols[idxOf('country')] || '').toUpperCase()
          if (phone) out.push(country ? `${phone},${country}` : phone)
        } else if (kind === 'email') {
          const email = cols[idxOf('email', 'address')] || cols[0] || ''
          if (email) out.push(email)
        } else if (kind === 'username') {
          const u = cols[idxOf('username', 'user', 'handle', 'url')] || cols[0] || ''
          if (u) out.push(u)
        } else {
          const m = cols[idxOf('message', 'text', 'content')] || cols[0] || ''
          if (m) out.push(m)
        }
      }
      return out
    }
  }

  // 3. Plain text lines
  return lines
}

/**
 * 将本地图片压缩为轻量 JPEG DataURL（最大边 256px），支持一次导入上百张头像不撑爆存储
 */
export async function compressAvatarImage(file: File, maxDim = 256): Promise<string> {
  const url = URL.createObjectURL(file)
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new window.Image()
      el.onload = () => resolve(el)
      el.onerror = reject
      el.src = url
    })
    const scale = Math.min(1, maxDim / Math.max(img.width || 1, img.height || 1))
    const w = Math.max(1, Math.round(img.width * scale))
    const h = Math.max(1, Math.round(img.height * scale))
    const canvas = document.createElement('canvas')
    canvas.width = w
    canvas.height = h
    const ctx = canvas.getContext('2d')
    if (!ctx) return ''
    ctx.drawImage(img, 0, 0, w, h)
    return canvas.toDataURL('image/jpeg', 0.82)
  } finally {
    URL.revokeObjectURL(url)
  }
}
