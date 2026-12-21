/** KILORAY plugin SDK v1. Include as an ambient declaration in the editor. */
type PluginPlatform = 'android' | 'ios'
type PluginPermission =
  | 'battery.read' | 'screen.hash' | 'screen.read'
  | 'input.touch' | 'input.key' | 'input.text' | 'app.open'

type PluginInput = { label: string } & (
  | { type: 'integer'; min: number; max: number; default: number }
  | { type: 'boolean'; default: boolean }
  | { type: 'string'; default: string }
)

interface PluginManifest {
  sdkVersion: 1
  id: string
  version: string
  name: string
  kind: 'workflow' | 'node'
  platforms: PluginPlatform[]
  permissions: PluginPermission[]
  inputs: Record<string, PluginInput>
  limits: { timeoutMs: number; maxCalls: number }
}

/** Declare known fields in your project, e.g. interface PluginParams { min: number }. */
interface PluginParams {
  [key: string]: number | string | boolean
}

declare const device: Readonly<{ os: PluginPlatform }>
declare const params: Readonly<PluginParams>

interface BatteryInfo {
  level: number
  plugged: number
  status?: number
  health?: number
  voltage?: number
  temperature?: number
  present?: boolean
  technology?: string
}

interface PageNode {
  text: string
  content_desc: string
  resource_id: string
  class_name: string
  package: string
  clickable: boolean
  enabled: boolean
  bounds: [number, number, number, number]
}

type Selector = string | Partial<Omit<PageNode, 'bounds'>>
interface PageSnapshot {
  nodes: PageNode[]
  findAll(selector: Selector): PageNode[]
  has(selector: Selector): boolean
  /** Returns the first matching selector, not the matching node. */
  first(...selectors: Selector[]): Selector | undefined
}

declare function log(value: unknown): void
declare function sleep(ms: number): void
declare function check(ok: unknown, reason?: string): asserts ok
/** Use a unique name. A restored step returns its saved JSON result without running fn again. */
declare function step<T>(name: string, fn: () => T | Promise<T>): Promise<T extends void ? null : T>

/** Android · battery.read */
declare function battery(): BatteryInfo
declare function number(key: '电量'): number
/** Android · app.open */
declare function openApp(nameOrPackage: string): void
/** Android · screen.read */
declare function readPage(): PageSnapshot
declare function waitFor(selector: Selector, timeoutMs?: number): boolean
/** Android · screen.read + input.touch */
declare function tap(selector: Selector): void
/** Android · input.text */
declare function input(text: string): void
/** Android · input.key */
declare function back(): void

/** Android and iOS · input.key */
declare function home(): void
declare function pressKey(name: 'home' | 'power' | 'volup' | 'voldown' | 'recents' | 'back' | 'control_center'): void
/** Android and iOS · input.touch */
declare function tapPoint(x: number, y: number): void
declare function swipe(x0: number, y0: number, x1: number, y1: number, durationMs?: number): void
declare function swipeUp(): void
/** Android and iOS · screen.hash */
declare function screenshotHash(): string
declare function waitForChange(prevHash: string, timeoutMs?: number): boolean
