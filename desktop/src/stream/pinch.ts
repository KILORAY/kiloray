import { encodeTouchEvent } from './scrcpyStream'

type Position = { x: number; y: number; width: number; height: number }
type Pair = [Position, Position]

// scrcpy tracks a finger by its signed 64-bit ID. Mouse events use -1,
// so a synthetic pinch uses two distinct non-negative identifiers.
export class Pinch {
  private points?: Pair
  private wheel?: { center: Position; distance: number; max: number }
  private timer = 0
  constructor(private send: (packet: Uint8Array) => void) {}
  get active() { return !!this.points }
  private emit(points: Pair, action: 0 | 1 | 2) {
    for (const i of (action === 1 ? [1, 0] : [0, 1])) {
      const p = points[i]
      this.send(encodeTouchEvent(action, p.x, p.y, p.width, p.height, BigInt(i)))
    }
  }
  private update(pair: Pair) {
    this.emit(pair, this.points ? 2 : 0)
    this.points = pair
  }
  touch(pair: Pair) {
    if (this.wheel) this.end()
    this.update(pair)
  }
  scroll(p: Position, deltaY: number) {
    if (!deltaY || this.points && !this.wheel) return
    if (!this.wheel) {
      const max = p.width * .23
      const x = Math.max(max + 1, Math.min(p.width - max - 1, p.x))
      this.wheel = { center: { ...p, x }, distance: max * .45, max }
    }
    const state = this.wheel
    const pair = (): Pair => [
      { ...state.center, x: state.center.x - state.distance },
      { ...state.center, x: state.center.x + state.distance }
    ]
    if (!this.points) this.update(pair())
    state.distance = Math.max(state.max * .08, Math.min(state.max, state.distance * Math.exp(-deltaY * .008)))
    this.update(pair())
    window.clearTimeout(this.timer)
    this.timer = window.setTimeout(() => this.end(), 160)
  }
  end() {
    window.clearTimeout(this.timer)
    if (this.points) this.emit(this.points, 1)
    this.wheel = this.points = undefined
  }
}
