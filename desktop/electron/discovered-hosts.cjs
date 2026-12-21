// The same CBS responder may answer a scan through loopback, unicast and broadcast.
// A missing identity must never merge two unrelated machines.
function recordHost(found, message, address) {
  const text = message.toString('utf8').trim()
  if (!text.startsWith('CBS:')) return
  const [, id, ...parts] = text.split(':')
  const nodeId = id.trim()
  const key = nodeId ? 'device:' + nodeId : 'address:' + address
  const prior = found.get(key)
  if (prior && (prior.ip === '127.0.0.1' || address !== '127.0.0.1')) return
  found.set(key, { ip: address, port: 18182, nodeId: nodeId || undefined,
    name: parts.join(':') || 'KILORAY (' + address + ')' })
}

const { randomBytes } = require('node:crypto')
const { isIPv4 } = require('node:net')
const dgram = require('node:dgram')
const os = require('node:os')

function broadcasts(interfaces) {
  const targets = new Set(['255.255.255.255'])
  for (const info of Object.values(interfaces).flat()) {
    if (info.internal || !isIPv4(info.address) || !isIPv4(info.netmask)) continue
    const mask = info.netmask.split('.').map(Number)
    if (mask[3] >= 254) continue
    targets.add(info.address.split('.').map((n, i) => Number(n) | (255 ^ mask[i])).join('.'))
  }
  return targets
}

function recordSecureHost(found, message, peer, nonce) {
  if (peer.port !== 7678 || !isIPv4(peer.address) || message.length > 128 ||
      !/^(?:10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)/.test(peer.address)) return
  const reply = /^KILORAY\/1! ([a-f0-9]{32}) (\d{4,5}) ([a-f0-9]{64})$/.exec(message.toString('latin1'))
  if (!reply || reply[1] !== nonce || found.size >= 128) return
  const port = Number(reply[2])
  if (port < 1024 || port > 65535 || String(port) !== reply[2]) return
  // Never accept an advertised address, name, credential or stable ID.
  const ip = peer.address
  found.set('tls:' + ip + ':' + port, { ip, port, fingerprint: reply[3], secure: true })
}

function discoverLanHosts(timeoutMs = 1600, secureOnly = false) {
  return new Promise((resolve, reject) => {
    const found = new Map()
    const nonce = randomBytes(16).toString('hex')
    const query = Buffer.from('KILORAY/1? ' + nonce)
    const interfaces = os.networkInterfaces()
    const targets = broadcasts(interfaces)
    const sock = dgram.createSocket('udp4')
    let deadline, retry, done = false
    function finish(error) {
      if (done) return
      done = true
      clearTimeout(deadline)
      clearTimeout(retry)
      try { sock.close() } catch {}
      if (error) reject(error)
      else resolve(Array.from(found.values()))
    }
    sock.on('error', finish)
    sock.on('message', (msg, peer) => {
      if (msg.length > 1024 || found.size >= 128) return
      if (!secureOnly && msg.subarray(0, 4).toString() === 'CBS:') recordHost(found, msg, peer.address)
      else recordSecureHost(found, msg, peer, nonce)
    })
    sock.bind(0, () => {
      try { sock.setBroadcast(true) } catch (error) { return finish(error) }
      function send(data, ip) { sock.send(data, 7678, ip, () => {}) }
      const scan = () => { for (const ip of targets) send(query, ip) }
      scan()
      retry = setTimeout(scan, 550)
      if (!secureOnly) {
        const local = Object.values(interfaces).flat().filter(x => isIPv4(x.address)).map(x => x.address)
        for (const ip of new Set([...targets, ...local, '127.0.0.1'])) send('lgcloud', ip)
      }
      deadline = setTimeout(finish, Math.max(700, Math.min(Number(timeoutMs) || 1600, 5000)))
    })
  })
}

module.exports = { recordHost, recordSecureHost, broadcasts, discoverLanHosts }
