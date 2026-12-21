export type UiNode = {
  bounds: [number, number, number, number]
  resource_id?: string
  content_desc?: string
  text?: string
  enabled?: boolean
  clickable?: boolean
}

// Prefer an inner label over a large list container, regardless of traversal order.
export function hitNode(nodes:UiNode[], x:number, y:number) {
  let best:UiNode | undefined, area = Infinity
  for (const node of nodes) {
    const [l,t,r,b] = node.bounds, pixels = (r-l)*(b-t)
    if (l<=x && x<r && t<=y && y<b && pixels<=area) {
      best = node
      area = pixels
    }
  }
  return best
}

export function uniqueSelector(nodes:UiNode[], node:UiNode) {
  const fields = (['resource_id','text','content_desc'] as const).filter(k=>node[k]?.trim())
  for (const keys of [...fields.map(k=>[k]),fields]) {
    if (keys.length && nodes.filter(n=>keys.every(k=>n[k]===node[k])).length === 1)
      return Object.fromEntries(keys.map(k=>[k,node[k]!]))
  }
}
