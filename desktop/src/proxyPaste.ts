type ProxyProtocol = 'http' | 'https' | 'socks5'
const endpoint = /^(\[[\da-f:]+\]|[\w.-]+)(?:[:,]|\s+)\s*(\d{1,5})$/i
const fields = /^(\[[\da-f:]+\]|[\w.-]+)([:,]|\s+)\s*(\d{1,5})(?:[:,]|\s+)\s*([^:,\s]+)(?:[:,]|\s+)(.+)$/i

export function parseProxy(text: string, fallback: ProxyProtocol = 'socks5') {
  let line = text.trim()
  if (!line || /[\r\n]/.test(line) || line.length > 4096) throw Error('请粘贴一条完整代理地址')
  const scheme = line.match(/^([\w+.-]+):\/\//)?.[1].toLowerCase()
  if (scheme && !['http', 'https', 'socks', 'socks5', 'socks5h'].includes(scheme))
    throw Error('自动识别支持 SOCKS5、HTTP 和 HTTPS，请检查协议')
  if (scheme) line = line.slice(scheme.length + 3)
  const protocol: ProxyProtocol = !scheme ? fallback : scheme === 'http' || scheme === 'https' ? scheme : 'socks5'
  let username = '', password = '', label = ''
  // Provider exports use literal passwords. Never treat part of one as a menu label.
  const row = fields.exec(line)
  if (row) {
    username = row[4]
    password = row[5]
    line = row[1] + ':' + row[3]
  } else {
    const at = line.lastIndexOf('@')
    if (at >= 0) {
      const credentials = line.slice(0, at)
      const colon = credentials.indexOf(':')
      const decode = (value: string) => scheme ? decodeURIComponent(value) : value
      username = decode(colon < 0 ? credentials : credentials.slice(0, colon))
      password = colon < 0 ? '' : decode(credentials.slice(colon + 1))
      line = line.slice(at + 1)
    }
    const hash = line.indexOf('#')
    if (hash >= 0) {
      label = decodeURIComponent(line.slice(hash + 1))
      line = line.slice(0, hash)
    }
    line = line.replace(/\/$/, '')
  }
  const match = endpoint.exec(line)
  if (!match) throw Error('请检查主机地址和端口')
  const host = match[1].replace(/^\[|\]$/g, '')
  const port = Number(match[2])
  if (port < 1 || port > 65535) throw Error('端口范围为 1–65535')
  if (/[\x00-\x1f]/.test(username + password + label)) throw Error('代理中含有无效字符')
  return { protocol, host, port, username, password, name: label || match[1] + ':' + port }
}
