'use strict'
// HTTPS carries all management traffic. LAN discovery only advertises a public certificate digest.
const dgram = require('node:dgram')
const net = require('node:net')
const https = require('node:https')
const http = require('node:http')
const { timingSafeEqual, createHmac, X509Certificate } = require('node:crypto')
const path = require('node:path')
const projectRoot = require('./project-root.cjs')
const fs = require('node:fs')
const { streamPath, forward, upgrade, fail, reject } = require(path.join(projectRoot, 'desktop/electron/secure-transport.cjs'))

function livePorts(api) {
  return new Promise((resolve, reject) => {
    const request = http.request({ ...api, method: 'POST', path: '/container_api/v1/get_db',
      agent: false, signal: AbortSignal.timeout(5500), headers: { 'Content-Type': 'application/json', 'Content-Length': 2 } },
    async response => {
      try {
        let data = ''
        for await (const chunk of response.setEncoding('utf8')) {
          data += chunk
          if (data.length > 8 * 1024 * 1024) throw Error('Invalid inventory')
        }
        const result = JSON.parse(data)
        if (result.code !== 200 || !Array.isArray(result.data?.list)) throw Error('Inventory unavailable')
        const streams = new Map()
        for (const row of result.data.list) {
          if (row.state !== 'running' || (row.stream_ready !== true && row.relay_ready !== true)) continue
          const port = row.tcp_port
          if (!Number.isInteger(port) || port < 18200 || port + 2 > 49999 ||
              row.tcp_audio_port !== port + 1 || row.tcp_control_port !== port + 2) continue
          streams.set(port, 'video')
          streams.set(port + 1, 'audio')
          streams.set(port + 2, 'control')
        }
        // Also allow H.264 + touch WebSocket ports for running iOS containers.
        await new Promise(done => {
          const iosReq = http.request({ ...api, method: 'GET', path: '/ios_api/v1/list?probe=0',
            agent: false, signal: AbortSignal.timeout(3000) }, async iosRes => {
            try {
              let raw = ''
              for await (const c of iosRes.setEncoding('utf8')) {
                raw += c
                if (raw.length > 8 * 1024 * 1024) throw Error('Invalid inventory')
              }
              const parsed = JSON.parse(raw)
              if (parsed.code !== 200 || !Array.isArray(parsed.data?.list)) throw Error('Invalid inventory')
              for (const vm of parsed.data?.list || []) {
                const wsPort = Number(vm.ws_port || (vm.web_port ? Number(vm.web_port) + 1000 : 0))
                if (vm.state === 'running' && /^IOS[A-F0-9]{20}$/.test(vm.id) &&
                    Number.isInteger(wsPort) && wsPort >= 19400 && wsPort <= 19999 && !streams.has(wsPort)) {
                  streams.set(wsPort, vm.id)
                }
              }
            } catch { /* ignore */ }
            done()
          })
          iosReq.on('error', () => done())
          iosReq.end()
        })
        resolve(streams)
      } catch (e) { reject(e) }
    })
    request.on('error', reject)
    request.end('{}')
  })
}

function createPublicGateway(config, gatewayPort = 18182) {
  if (!/^[A-Za-z0-9_-]{43}$/.test(config.token)) throw Error('Invalid controller credential')
  const expected = Buffer.from('Bearer ' + config.token)
  function authenticated(req) {
    const actual = Buffer.from(req.headers.authorization || '')
    return actual.length === expected.length && timingSafeEqual(actual, expected)
  }
  const api = { hostname: '127.0.0.1', port: gatewayPort }
  const server = https.createServer({
    cert: config.cert, key: config.key, minVersion: 'TLSv1.2', handshakeTimeout: 10000,
    maxHeaderSize: 16384, headersTimeout: 15000, requestTimeout: 900000
  }, (req, res) => {
    if (!authenticated(req)) return fail(res, 401)
    let relayProof
    if (req.method === 'POST' && ['/tunnel/enable', '/tunnel/disable', '/v1/automation'].includes(req.url)) {
      const stamp = Math.floor(Date.now() / 1000)
      relayProof = stamp + '.' + createHmac('sha256', config.token).update(stamp + ':' + req.url).digest('hex')
    }
    forward(req, res, { options: api, relayProof }, req.url)
  })
  server.maxConnections = 256
  // Coalesce simultaneous video/audio/control checks. Only ports in the latest
  // running inventory may be reached, never ADB or arbitrary HTTP services.
  let inventory
  server.on('upgrade', async (req, socket, head) => {
    socket.on('error', () => socket.destroy())
    if (!authenticated(req)) return reject(socket, 401)
    const match = streamPath.exec(req.url)
    if (!match) return reject(socket, 404)
    try {
      if (!inventory) inventory = livePorts(api).finally(() => { inventory = null })
      const port = Number(match[1])
      const role = (await inventory).get(port)
      if (!role || ((match[2] || match[4]) && role !== 'video')) return reject(socket, 403)
      if (role.startsWith('IOS') ? match[3] !== role : !!match[3]) return reject(socket, 403)
      const path = role.startsWith('IOS') ? '/?id=' + role
        : match[4] ? '/?max_size=' + match[4] : match[2] || '/'
      if (!socket.destroyed) upgrade(req, socket, head, { options: { hostname: '127.0.0.1', port } }, path)
    } catch { reject(socket, 503) }
  })
  return server
}

function discoveryReply({ host, port, cert, lan_network: network, relay_only: relay }) {
  if (!network || relay || !net.isIPv4(host)) return null
  const [base, prefix] = network.split('/')
  const lan = new net.BlockList()
  lan.addSubnet(base, Number(prefix))
  if (!lan.check(host) || !Number.isInteger(port) || port < 1024 || port > 65535) return null
  const digest = new X509Certificate(cert).fingerprint256.replaceAll(':', '').toLowerCase()
  const recent = new Map()
  return (message, peer, now = Date.now()) => {
    if (message.length !== 43 || peer.port < 1024 || !lan.check(peer.address)) return
    const match = /^KILORAY\/1\? ([a-f0-9]{32})$/.exec(message.toString('latin1'))
    if (!match) return
    for (const [ip, stamp] of recent) if (now - stamp >= 200) recent.delete(ip)
    if (recent.size >= 32 || recent.has(peer.address)) return
    recent.set(peer.address, now)
    return Buffer.from('KILORAY/1! ' + match[1] + ' ' + port + ' ' + digest)
  }
}

function startDiscovery(config) {
  const answer = discoveryReply(config)
  if (!answer) return
  const socket = dgram.createSocket('udp4')
  socket.on('message', (message, peer) => {
    const reply = answer(message, peer)
    if (reply) socket.send(reply, peer.port, peer.address, () => {})
  })
  socket.on('error', error => {
    console.error('LAN discovery unavailable', error.code)
    socket.close()
  })
  socket.bind(7678, '0.0.0.0', () => console.log('KILORAY LAN discovery listening on UDP 7678'))
}

if (require.main === module) {
  const file = path.join(process.env.CREDENTIALS_DIRECTORY || '/etc/kiloray', 'public.json')
  const config = JSON.parse(fs.readFileSync(file, 'utf8'))
  if (!Number.isInteger(config.port) || config.port < 1024 || config.port > 65535) throw Error('Invalid HTTPS port')
  createPublicGateway(config).listen(config.port, config.relay_only ? '127.0.0.1' : '0.0.0.0', () => console.log('KILORAY HTTPS listening on port ' + config.port))
  startDiscovery(config)
}
module.exports = { createPublicGateway, discoveryReply }
