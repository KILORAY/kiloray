'use strict'
// Explicit, noninteractive local enrollment. Never put credentials in argv,
// URLs, the renderer, the host catalog, or error messages.
async function enroll(input, registry, getStore, saveStore) {
  if (input.isTTY) throw Error('需要从标准输入读取配对码')
  let payload = ''
  for await (const chunk of input) {
    payload += chunk
    if (payload.length > 65536) throw Error('输入过长')
  }
  const lines = payload.trim().split(/\r?\n/)
  if (!lines.length || lines.length > 16) throw Error('配对数量无效')
  let added = 0
  for (const line of lines) {
    const [code, label, ...extra] = line.split('\t')
    if (!/^kiloray1\.[\w-]+$/.test(code) || extra.length || (label &&
        (label.length > 64 || /[\x00-\x1f]|kiloray1\./i.test(label)))) throw Error('配对输入无效')
    const store = getStore()
    if (!Array.isArray(store.hosts)) throw Error('主机列表不可用')
    await registry.pair(code, paired => {
      const old = store.hosts.find(h => h.ip === paired.ip)
      const previousLabel = old?.pairedAddress !== old?.name ? old?.name : undefined
      const name = label?.trim() || previousLabel || paired.name
      const host = { ...paired, name, pairedAddress: paired.name }
      if (old) {
        if (old.port !== paired.port) {
          const prefix = port => paired.ip + (port === 18182 ? ':' : ':' + port + ':')
          const from = prefix(old.port)
          for (const [key, group] of Object.entries(store.deviceGroups || {})) {
            if (!key.startsWith(from) || key.slice(from.length).includes(':')) continue
            const target = prefix(paired.port) + key.slice(from.length)
            if (!store.deviceGroups[target] || store.deviceGroups[target] === 'default') store.deviceGroups[target] = group
            if (store.deviceGroups[target] === group || group === 'default') delete store.deviceGroups[key]
          }
        }
        Object.assign(old, host)
      } else {
        store.hosts.push({ ...host, id: 'paired-' + paired.nodeId, addedAt: Date.now() })
        added++
      }
      saveStore(store)
    })
  }
  return added
}
module.exports = { enroll }
