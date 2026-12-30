/**
 * dsh-virtual-desktop —— DSH 虚拟桌面 CUA 提供方插件。
 *
 * 作用:
 *   - 启用时: 通过 bundle patch 禁用官方 cua-windows 行并注册本提供方，
 *     复用官方 dsh-cua-windows helper（经 VdHelperWrapper.exe 启动到隐藏桌面），
 *     让 cua 工具在独立虚拟桌面里操作应用，不影响主桌面窗口与物理键鼠。
 *   - 停用时: bundle patch 不参与组合，官方 cua-windows 原样恢复（主桌面 CUA）。
 *
 * 额外提供 virtual_desktop_launch 工具，把未运行的应用直接启动到虚拟桌面；
 * 并在 system prompt 里追加虚拟桌面的使用说明与已知限制。
 */
import '@deepseek-ai/dsh-system-prompt'
import { execFile } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { basename, dirname, isAbsolute, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import Schema from '@deepseek-ai/schemastery'
import { installCua } from '@deepseek-ai/dsh-cua'
import { CuaConfigFields } from '@deepseek-ai/dsh-cua/config'
import { COMMON_GUIDANCE, PLATFORM_INPUT_NOTES } from '@deepseek-ai/dsh-cua/guidance'
import { defineTool } from '@deepseek-ai/dsh-tools'
import { captureDesktopSnapshot, WindowsVirtualDesktopRuntime } from './windows-runtime.js'
import { VirtualDesktopInputWorker } from './input-worker.js'
import { resolveBackend } from './backend.js'

/** Cordis 插件身份与依赖服务（与官方 dsh-cua-windows 提供方保持一致）。 */
export const name = 'dsh-virtual-desktop'
export const inject = ['computerUse', 'tools', 'systemPrompt', 'subprocess', 'agents']

/** 默认隐藏桌面名（可由环境变量 DSH_VD_DESKTOP_NAME 或插件配置覆盖）。 */
function defaultDesktopName() {
  const configured = process.env.DSH_VD_DESKTOP_NAME
  return configured && configured.trim().length > 0 ? configured.trim() : 'DSH-VirtualDesktop'
}

/** 默认后端 id（可由环境变量 DSH_VD_BACKEND 或插件配置覆盖；未实现的后端会回退隐藏桌面）。 */
function defaultBackendName() {
  const configured = process.env.DSH_VD_BACKEND
  return configured && configured.trim().length > 0 ? configured.trim() : 'hidden-desktop'
}

/** 与官方 Windows 提供方一致的输入空隙默认策略（helper hello 配置需要完整字段）。 */
function inputGapPolicySchema(quietForMs, maxWaitMs, events) {
  const milliseconds = () => Schema.number().step(1).min(1).max(2 ** 31 - 1)
  return Schema.object({
    quietForMs: milliseconds().default(quietForMs),
    maxWaitMs: milliseconds().default(maxWaitMs),
    events: Schema.union([Schema.const('keyboard'), Schema.const('all')]).default(events),
  }).default({})
}

const InputGapConfig = Schema.object({
  show: Schema.union([Schema.const('off'), inputGapPolicySchema(500, 2000, 'keyboard')]).default('off'),
  activate: inputGapPolicySchema(1000, 4000, 'keyboard'),
  useSystemInput: inputGapPolicySchema(500, 1000, 'all'),
}).default({})

/** 本提供方暴露的原生能力：移除虚拟桌面不支持或有风险的 paste / scroll / launchApp。 */
const CAPABILITIES = {
  platform: 'windows',
  methods: [
    'getCapabilities', 'listApps', 'findApps', 'getApp', 'listWindows', 'getState', 'listActions', 'getActionSchema',
    'performAction', 'invoke', 'mouseMove', 'toggleMouse', 'click', 'setValue', 'selectText', 'typeText', 'pressKey',
    'sendKeyEvent', 'drag', 'screenshot', 'activate', 'show',
  ],
  appLevelAccessibility: false,
  // 虚拟桌面模式不提供系统输入（既避免干扰主桌面键鼠，也符合 ui-cua 默认禁用系统输入的策略）。
  systemInput: false,
  keyboard: ['window'],
  browser: false,
  coordinateSpace: 'screenshot-pixels',
}

export const Config = Schema.object({
  ...CuaConfigFields,
  timeoutMs: CuaConfigFields.timeoutMs.default(60_000),
  connectTimeoutMs: CuaConfigFields.connectTimeoutMs.default(600_000),
  screenshotTimeoutMs: CuaConfigFields.screenshotTimeoutMs.default(60_000),
  axTimeoutMs: CuaConfigFields.axTimeoutMs.default(60_000),
  graceMs: CuaConfigFields.graceMs.default(60_000),
  pollIntervalMs: Schema.number().step(1).min(1).max(2 ** 31 - 1).default(25),
  maxDiffNotifications: Schema.number().step(1).min(1).max(1000).default(50),
  inputGap: InputGapConfig,
  desktopName: Schema.string().min(1).default(defaultDesktopName()),
  backend: Schema.string().default(defaultBackendName()),
  wrapperPath: Schema.string(),
})

const PLATFORM_GUIDANCE = 'Windows (virtual desktop): accessibility tree operations are available only at window level. Simulated mouse and keyboard input are available at window level. Supported modifiers: ctrl, alt, shift, win. control is an alias for ctrl.'

const VIRTUAL_DESKTOP_NOTES = `虚拟桌面模式（Virtual Desktop）说明:
- 所有应用窗口与操作都运行在独立隐藏桌面内，不会影响用户主桌面窗口、前台焦点或物理键盘鼠标。
- 该模式不支持 paste 和 scroll（宿主层会直接返回 UNSUPPORTED）；文本输入请优先用 setValue 或 typeText，滚动优先用辅助功能树里的 Scroll 相关动作（performAction）或 pressKey（PageDown/PageUp 等）。
- 启动未运行的应用请调用 virtual_desktop_launch 工具（会把可执行文件直接启动到虚拟桌面）；不要依赖 cua.getApp 的自动启动或 app.launch，它们不会把新窗口放到虚拟桌面里。
- 官方 helper 的窗口截图在隐藏桌面会失败，已由宿主自动改用 PrintWindow 兜底，screenshot 仍可正常获取图像。
- 旧式 Win32 文本控件（EDIT）的 UI Automation 文本范围代理依赖 SendInput，读取非空文本时可能让 getState 报 NATIVE_OPERATION (0x80131509)；遇到时优先操作 Chromium / Electron / 现代应用，或改用截图 + 坐标点击/按键。`

/** 组装注入给模型的平台与虚拟桌面说明（替换 COMMON_GUIDANCE 里的平台输入占位符）。 */
function virtualDesktopGuidance() {
  const notes = `${PLATFORM_GUIDANCE}\n\n${VIRTUAL_DESKTOP_NOTES}\n\n`
  return COMMON_GUIDANCE.replace(PLATFORM_INPUT_NOTES, notes)
}

/** system prompt 附加说明（独立于 cua 工具说明，保证新会话也能知道当前是虚拟桌面模式）。 */
const VIRTUAL_DESKTOP_PROMPT_NOTES = '当前已启用 dsh-virtual-desktop 插件：Computer Use（cua 工具）在独立隐藏桌面内运行，不会干扰用户主桌面与物理键鼠。需要打开新应用时请先调用 virtual_desktop_launch 工具；paste 与 scroll 在虚拟桌面不可用，文本输入优先用 setValue 或 typeText。'

/** 解析插件自带的包装器路径：优先已安装副本的 bin 目录，其次绿色版根目录 plugins 源码目录。 */
function resolveWrapperPath(configuredPath) {
  const candidates = []
  if (configuredPath) {
    candidates.push(configuredPath)
  }
  if (process.env.DSH_VD_HELPER_WRAPPER) {
    candidates.push(process.env.DSH_VD_HELPER_WRAPPER)
  }
  const moduleDirectory = dirname(fileURLToPath(import.meta.url))
  candidates.push(join(moduleDirectory, '..', 'bin', 'VdHelperWrapper.exe'))
  let cursor = resolve(moduleDirectory)
  for (let level = 0; level < 10; level++) {
    candidates.push(join(cursor, 'plugins', 'dsh-virtual-desktop', 'bin', 'VdHelperWrapper.exe'))
    const parent = dirname(cursor)
    if (parent === cursor) {
      break
    }
    cursor = parent
  }
  for (const candidate of candidates) {
    if (existsSync(candidate)) {
      return resolve(candidate)
    }
  }
  return null
}

/** 解析官方 dsh-cua-windows helper 绝对路径（配置 > 环境变量 > DSH_HOME 推导）。 */
function resolveRealHelperPath(configuredPath) {
  const candidates = []
  if (configuredPath) {
    candidates.push(configuredPath)
  }
  if (process.env.DSH_VD_REAL_HELPER) {
    candidates.push(process.env.DSH_VD_REAL_HELPER)
  }
  const dshHome = process.env.DSH_HOME
  if (dshHome) {
    candidates.push(join(dshHome, '..', 'dsh', 'node_modules', '@deepseek-ai', 'dsh-cua-windows', 'native', 'bin', 'win-x64', 'dsh-cua-windows.exe'))
  }
  for (const candidate of candidates) {
    if (existsSync(candidate)) {
      return resolve(candidate)
    }
  }
  return null
}

/** 虚拟桌面运行时可写临时目录（与浏览器独立用户数据目录、兼容性配置副本共用）。 */
function resolveVirtualDesktopTemporaryRoot() {
  const dshHome = process.env.DSH_HOME && process.env.DSH_HOME.trim().length > 0 ? process.env.DSH_HOME.trim() : ''
  return dshHome.length > 0 ? resolve(dshHome, '..', 'tmp') : join(process.cwd(), 'runtime', 'tmp')
}

/**
 * 应用兼容性启动参数:
 * 部分应用默认使用 OpenGL 等 GPU 独占渲染，在隐藏桌面里 PrintWindow 只能抓到黑屏。
 * 已知 PPSSPP 便携版支持 --config=<配置副本> + --graphics=directx11 强制 Direct3D 11:
 * 这里把用户的 ppsspp.ini 复制到 runtime/tmp/vd-compat/ 作为临时配置再启动，
 * 既不改动用户原 ppsspp.ini（避免影响主桌面使用），也让隐藏桌面预览能抓到完整界面。
 * 用户已显式传入 --graphics / --config / --appendconfig，或原配置已是 Direct3D 11 时不覆盖。
 */
function prepareCompatibilityLaunch(executablePath, extraArguments) {
  const executableName = basename(executablePath).toLowerCase()
  if (!/^ppssppwindows(64)?(arm64)?\.exe$/.test(executableName)) {
    return { arguments: extraArguments, compatibilityProfile: '' }
  }
  for (let index = 0; index < extraArguments.length; index++) {
    const argumentText = String(extraArguments[index]).trim().toLowerCase()
    if (argumentText === '--graphics' || argumentText.startsWith('--graphics=')
      || argumentText === '--config' || argumentText.startsWith('--config=')
      || argumentText === '--appendconfig' || argumentText.startsWith('--appendconfig=')) {
      return { arguments: extraArguments, compatibilityProfile: '' }
    }
  }
  const sourceConfigPath = join(dirname(executablePath), 'memstick', 'PSP', 'SYSTEM', 'ppsspp.ini')
  if (!existsSync(sourceConfigPath)) {
    return { arguments: extraArguments, compatibilityProfile: '' }
  }
  let configText = ''
  try {
    configText = readFileSync(sourceConfigPath, 'utf8')
  } catch (readError) {
    return { arguments: extraArguments, compatibilityProfile: '' }
  }
  if (configText.charCodeAt(0) === 0xFEFF) {
    configText = configText.slice(1)
  }
  if (/^GraphicsBackend\s*=\s*2(\s|\(|$)/m.test(configText)) {
    return { arguments: extraArguments, compatibilityProfile: '' }
  }
  try {
    const compatibilityDirectory = join(resolveVirtualDesktopTemporaryRoot(), 'vd-compat')
    mkdirSync(compatibilityDirectory, { recursive: true })
    const compatibilityConfigPath = join(compatibilityDirectory, 'ppsspp-direct3d11.ini')
    // 写入 BOM + UTF-8 副本: PPSSPP 退出时把运行时设置写回该副本，不触碰用户原 ppsspp.ini。
    writeFileSync(compatibilityConfigPath, '\uFEFF' + configText, 'utf8')
    return {
      arguments: [...extraArguments, '--config=' + compatibilityConfigPath, '--graphics=directx11'],
      compatibilityProfile: 'ppsspp-direct3d11',
    }
  } catch (writeError) {
    return { arguments: extraArguments, compatibilityProfile: '' }
  }
}

/** 调用包装器 --launch，把目标可执行文件启动到虚拟桌面（自动附加已知兼容性启动配置）。 */
function launchVirtualDesktopApplication(wrapperPath, realHelperPath, desktopName, executablePath, extraArguments) {
  const compatibility = prepareCompatibilityLaunch(executablePath, extraArguments)
  return new Promise((resolvePromise, rejectPromise) => {
    execFile(wrapperPath, ['--launch', executablePath, ...compatibility.arguments], {
      env: {
        ...process.env,
        DSH_VD_REAL_HELPER: realHelperPath,
        DSH_VD_DESKTOP_NAME: desktopName,
      },
      timeout: 15000,
      maxBuffer: 1024 * 1024,
      windowsHide: true,
    }, (error, stdout, stderr) => {
      const outputText = String(stdout || '').trim()
      let payload = null
      try {
        payload = JSON.parse(outputText)
      } catch (parseError) {
        payload = null
      }
      if (payload && payload.ok === true) {
        resolvePromise({ ...payload, compatibilityProfile: compatibility.compatibilityProfile })
        return
      }
      const reason = payload && payload.error
        ? payload.error
        : (String(stderr || '').trim() || (error ? error.message : '启动失败'))
      rejectPromise(new Error('虚拟桌面启动应用失败: ' + reason))
    })
  })
}

/** 弹出主桌面系统文件选择框选择可执行文件（由包装器 --pick-exe 以 STA 线程提供）。 */
function pickExecutableFile(wrapperPath) {
  return new Promise((resolvePromise, rejectPromise) => {
    execFile(wrapperPath, ['--pick-exe'], {
      timeout: 300000,
      maxBuffer: 256 * 1024,
      windowsHide: true,
    }, (error, stdout, stderr) => {
      const outputText = String(stdout || '').trim()
      let payload = null
      try {
        payload = JSON.parse(outputText)
      } catch (parseError) {
        payload = null
      }
      if (payload && (payload.ok === true || payload.cancelled === true)) {
        resolvePromise(payload)
        return
      }
      const reason = payload && payload.error
        ? payload.error
        : (String(stderr || '').trim() || (error ? error.message : '选择文件失败'))
      rejectPromise(new Error('选择可执行文件失败: ' + reason))
    })
  })
}

/** 预览小窗路由与活动判定常量。 */
const ROUTE_PREVIEW_STATUS = '/__dsh/virtual-desktop/status'
const ROUTE_PREVIEW_SNAPSHOT = '/__dsh/virtual-desktop/snapshot'
const ROUTE_TAKEOVER = '/__dsh/virtual-desktop/takeover'
const ROUTE_INPUT = '/__dsh/virtual-desktop/input'
const ROUTE_LAUNCH = '/__dsh/virtual-desktop/launch'
const ROUTE_PICK_EXECUTABLE = '/__dsh/virtual-desktop/pick-executable'
const PREVIEW_GUARD_HEADER = 'x-dsh-virtual-desktop'
const PREVIEW_LOOPBACK_ADDRESSES = new Set(['127.0.0.1', '::1', '::ffff:127.0.0.1'])
/** 人工接管输入请求体上限(字节)与文本输入长度上限(UTF-16 码元数)。 */
const MAX_INPUT_BODY_BYTES = 64 * 1024
const MAX_INPUT_TEXT_LENGTH = 10000
const ALLOWED_MOUSE_BUTTONS = new Set(['left', 'right', 'middle'])
const ALLOWED_MODIFIERS = new Set(['ctrl', 'control', 'shift', 'alt', 'win', 'meta', 'cmd'])
const SUPPORTED_KEY_NAMES = new Set([
  'backspace', 'tab', 'enter', 'return', 'escape', 'esc', 'space', 'pageup', 'pagedown', 'end', 'home',
  'arrowleft', 'left', 'arrowup', 'up', 'arrowright', 'right', 'arrowdown', 'down', 'insert', 'delete', 'del',
  'win', 'meta', 'cmd',
])
/** 最后一次 CUA 操作后，预览面板保持打开的时间（毫秒）；与官方应用投屏的空闲保留时间一致，避免模型思考间隙反复收起/弹出。 */
const PREVIEW_ACTIVE_IDLE_MS = 60000
/** 预览抓图输出 PNG 的最大宽度（像素）：面板默认 380px 宽，1280 足够清晰且控制传输/编码耗时。 */
const PREVIEW_SNAPSHOT_MAX_WIDTH = 1280
/** 手动启动应用的快捷预设名（Chrome / Edge / 记事本）。 */
const LAUNCH_PRESET_NAMES = new Set(['chrome', 'edge', 'notepad'])

/** 浏览器预设使用独立用户数据目录，避免与主桌面已运行的浏览器共享进程，导致窗口开回主桌面。 */
function resolveBrowserProfileDirectory(presetName) {
  const profileDirectory = join(resolveVirtualDesktopTemporaryRoot(), 'vd-browser-profile-' + presetName)
  try {
    mkdirSync(profileDirectory, { recursive: true })
  } catch (_error) {
    // 目录创建失败时仍交给浏览器自行创建
  }
  return profileDirectory
}

/** 解析手动启动的快捷预设（Chrome / Edge / 记事本）；找不到安装路径返回 null。 */
function resolveLaunchPreset(presetName) {
  const programFiles = process.env.ProgramFiles || 'C:\\Program Files'
  const programFilesX86 = process.env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)'
  const localAppData = process.env.LOCALAPPDATA || ''
  const systemRoot = process.env.SystemRoot || 'C:\\Windows'
  if (presetName === 'chrome') {
    const candidates = [
      join(programFiles, 'Google', 'Chrome', 'Application', 'chrome.exe'),
      join(programFilesX86, 'Google', 'Chrome', 'Application', 'chrome.exe'),
    ]
    if (localAppData.length > 0) {
      candidates.push(join(localAppData, 'Google', 'Chrome', 'Application', 'chrome.exe'))
    }
    for (const candidate of candidates) {
      if (existsSync(candidate)) {
        return {
          executablePath: candidate,
          arguments: [
            '--user-data-dir=' + resolveBrowserProfileDirectory('chrome'),
            '--no-first-run',
            '--no-default-browser-check',
            '--new-window',
          ],
        }
      }
    }
    return null
  }
  if (presetName === 'edge') {
    const candidates = [
      join(programFilesX86, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
      join(programFiles, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    ]
    for (const candidate of candidates) {
      if (existsSync(candidate)) {
        return {
          executablePath: candidate,
          arguments: [
            '--user-data-dir=' + resolveBrowserProfileDirectory('edge'),
            '--no-first-run',
            '--no-default-browser-check',
            '--new-window',
          ],
        }
      }
    }
    return null
  }
  if (presetName === 'notepad') {
    const candidates = [
      join(systemRoot, 'System32', 'notepad.exe'),
      join(systemRoot, 'notepad.exe'),
    ]
    for (const candidate of candidates) {
      if (existsSync(candidate)) {
        return { executablePath: candidate, arguments: [] }
      }
    }
    return null
  }
  return null
}

/** 校验并规整手动启动请求：快捷预设，或绝对可执行文件路径 + 参数数组。 */
function normalizeLaunchRequest(payload) {
  if (payload === null || typeof payload !== 'object') {
    throw new Error('启动请求无效')
  }
  const presetName = typeof payload.preset === 'string' ? payload.preset.trim().toLowerCase() : ''
  if (presetName.length > 0) {
    if (!LAUNCH_PRESET_NAMES.has(presetName)) {
      throw new Error('未知的启动快捷方式: ' + presetName)
    }
    const resolvedPreset = resolveLaunchPreset(presetName)
    if (resolvedPreset === null) {
      throw new Error('未找到 ' + presetName + ' 的安装路径，请在下方填写可执行文件路径')
    }
    return {
      preset: presetName,
      executablePath: resolvedPreset.executablePath,
      arguments: resolvedPreset.arguments,
    }
  }
  let executablePath = typeof payload.executablePath === 'string' ? payload.executablePath.trim() : ''
  if (executablePath.length >= 2 && executablePath.startsWith('"') && executablePath.endsWith('"')) {
    executablePath = executablePath.slice(1, -1).trim()
  }
  if (executablePath.length === 0) {
    throw new Error('请填写应用可执行文件路径，或点击快捷启动按钮')
  }
  if (executablePath.length > 4096) {
    throw new Error('可执行文件路径过长')
  }
  if (!isAbsolute(executablePath)) {
    throw new Error('请填写可执行文件的绝对路径')
  }
  let extraArguments = []
  if (Array.isArray(payload.arguments)) {
    if (payload.arguments.length > 64) {
      throw new Error('启动参数过多')
    }
    extraArguments = payload.arguments.map((item) => {
      const value = String(item)
      if (value.length > 4096) {
        throw new Error('单个启动参数过长')
      }
      return value
    })
  } else if (payload.arguments !== undefined && payload.arguments !== null) {
    throw new Error('启动参数格式无效')
  }
  return { preset: '', executablePath, arguments: extraArguments }
}

/** 取原始请求的 TCP 来源地址（与 lan-visibility 相同的回环判定方式）。 */
function requestRemoteAddress(request) {
  if (request !== null && typeof request === 'object' && request.socket !== null
    && typeof request.socket === 'object' && typeof request.socket.remoteAddress === 'string') {
    return request.socket.remoteAddress
  }
  return ''
}

/** 预览路由守卫：必须带自定义头（防跨站）且来自本机回环（虚拟桌面画面仅本机可见）。 */
function isPreviewRouteRequest(request) {
  if (request === null || typeof request !== 'object' || request.headers === null
    || typeof request.headers !== 'object' || request.headers[PREVIEW_GUARD_HEADER] !== '1') {
    return false
  }
  const address = requestRemoteAddress(request)
  if (address === '') {
    return true
  }
  return PREVIEW_LOOPBACK_ADDRESSES.has(address)
}

function writeJsonResponse(response, statusCode, payload) {
  response.writeHead(statusCode, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
  })
  response.end(JSON.stringify(payload))
}

/** 读取 JSON 请求体(带大小上限)。 */
function readJsonBody(request) {
  return new Promise((resolve, reject) => {
    const chunks = []
    let totalBytes = 0
    request.on('data', (chunk) => {
      totalBytes += chunk.length
      if (totalBytes > MAX_INPUT_BODY_BYTES) {
        reject(new Error('请求体过大'))
        request.destroy()
        return
      }
      chunks.push(chunk)
    })
    request.on('end', () => {
      const text = Buffer.concat(chunks).toString('utf8').trim()
      if (text.length === 0) {
        resolve({})
        return
      }
      try {
        resolve(JSON.parse(text))
      } catch {
        reject(new Error('请求体不是合法 JSON'))
      }
    })
    request.on('error', reject)
  })
}

/** 校验并规整鼠标坐标(屏幕物理像素, 范围限制在 0..32767)。 */
function normalizeCoordinate(value, label) {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new Error(label + ' 无效')
  }
  const rounded = Math.round(value)
  if (rounded < -32768 || rounded > 32767) {
    throw new Error(label + ' 超出范围')
  }
  return rounded
}

/** 规整修饰键列表(仅保留允许的修饰键名)。 */
function normalizeModifiers(value) {
  if (!Array.isArray(value)) {
    return []
  }
  const result = []
  for (const item of value) {
    const name = String(item).trim().toLowerCase()
    if (ALLOWED_MODIFIERS.has(name) && !result.includes(name)) {
      result.push(name)
    }
  }
  return result.slice(0, 4)
}

/** 校验并规整人工接管输入命令(白名单字段, 防止把任意内容转发给输入进程)。 */
function normalizeInputCommand(payload) {
  if (payload === null || typeof payload !== 'object') {
    throw new Error('输入命令无效')
  }
  const action = typeof payload.action === 'string' ? payload.action.trim().toLowerCase() : ''
  if (action === 'click') {
    const button = typeof payload.button === 'string' ? payload.button.trim().toLowerCase() : 'left'
    if (!ALLOWED_MOUSE_BUTTONS.has(button)) {
      throw new Error('不支持的鼠标按键')
    }
    const clickCountValue = payload.clickCount === undefined ? 1 : Number(payload.clickCount)
    const clickCount = clickCountValue >= 2 ? 2 : 1
    return {
      action: 'click',
      x: normalizeCoordinate(payload.x, 'x'),
      y: normalizeCoordinate(payload.y, 'y'),
      button,
      clickCount,
      modifiers: normalizeModifiers(payload.modifiers),
    }
  }
  if (action === 'wheel') {
    const deltaValue = Number(payload.delta)
    if (!Number.isFinite(deltaValue) || deltaValue === 0) {
      throw new Error('滚轮增量无效')
    }
    const delta = Math.max(-2400, Math.min(2400, Math.round(deltaValue)))
    return {
      action: 'wheel',
      x: normalizeCoordinate(payload.x, 'x'),
      y: normalizeCoordinate(payload.y, 'y'),
      delta,
    }
  }
  if (action === 'drag') {
    return {
      action: 'drag',
      fromX: normalizeCoordinate(payload.fromX, 'fromX'),
      fromY: normalizeCoordinate(payload.fromY, 'fromY'),
      toX: normalizeCoordinate(payload.toX, 'toX'),
      toY: normalizeCoordinate(payload.toY, 'toY'),
    }
  }
  if (action === 'text') {
    if (typeof payload.text !== 'string') {
      throw new Error('文本内容无效')
    }
    if (payload.text.length > MAX_INPUT_TEXT_LENGTH) {
      throw new Error('文本内容过长')
    }
    return { action: 'text', text: payload.text }
  }
  if (action === 'key') {
    const key = typeof payload.key === 'string' ? payload.key.trim() : ''
    const lowerKey = key.toLowerCase()
    const singlePrintable = key.length === 1 && /^[A-Za-z0-9 \-=\[\];',./\\`]$/.test(key)
    if (!singlePrintable && !SUPPORTED_KEY_NAMES.has(lowerKey) && !/^f([1-9]|1[0-2])$/.test(lowerKey)) {
      throw new Error('不支持的按键: ' + key)
    }
    return {
      action: 'key',
      key,
      modifiers: normalizeModifiers(payload.modifiers),
    }
  }
  if (action === 'restore') {
    let windowId = ''
    if (typeof payload.windowId === 'string') {
      windowId = payload.windowId.trim()
    } else if (typeof payload.windowId === 'number' && Number.isFinite(payload.windowId)) {
      windowId = String(Math.round(payload.windowId))
    }
    if (!/^[0-9]{1,20}$/.test(windowId)) {
      throw new Error('要恢复的窗口标识无效')
    }
    return { action: 'restore', windowId }
  }
  throw new Error('未知的输入动作: ' + action)
}

/**
 * 注册虚拟桌面预览路由（需要 webServer 服务；非 web 环境自动跳过）：
 *   GET  /__dsh/virtual-desktop/status   -> 最近一次 CUA 活动时间、是否活跃与接管状态
 *   GET  /__dsh/virtual-desktop/snapshot -> 隐藏桌面合成画面（PNG base64 + 窗口清单）
 *   POST /__dsh/virtual-desktop/takeover -> 开启/退出人工接管
 *   POST /__dsh/virtual-desktop/input    -> 人工接管输入命令
 *   POST /__dsh/virtual-desktop/launch   -> 手动在虚拟桌面启动应用（快捷预设或自定义路径）
 *   POST /__dsh/virtual-desktop/pick-executable -> 弹出系统文件选择框选择可执行文件
 * 抓图单飞：客户端连续轮询时复用同一个抓图 Promise，避免进程堆积。
 */
function installPreviewRoutes(scopeContext, wrapperPath, realHelperPath, desktopName, runtime, inputWorker, backend) {
  let snapshotInFlight = null
  let pickExecutableInFlight = null
  scopeContext.effect(() => scopeContext.webServer.register({
    kind: 'exact',
    path: ROUTE_PREVIEW_STATUS,
    handler: async (request, response) => {
      if (!isPreviewRouteRequest(request)) {
        writeJsonResponse(response, 403, { ok: false, error: 'forbidden' })
        return
      }
      // 客户端处于人工接管模式时会在轮询状态里带 ?takeover=1 续租, 页面关闭后租约自然过期。
      const requestUrl = typeof request.url === 'string' ? request.url : ''
      if (requestUrl.includes('takeover=1')) {
        runtime.touchTakeover()
      }
      const lastActivityAt = runtime.getLastActivityAt()
      const now = Date.now()
      const idleMs = lastActivityAt > 0 ? Math.max(0, now - lastActivityAt) : null
      writeJsonResponse(response, 200, {
        ok: true,
        desktopName,
        lastActivityAt,
        lastMethod: runtime.getLastActivityMethod(),
        idleMs,
        active: idleMs !== null && idleMs < PREVIEW_ACTIVE_IDLE_MS,
        activeIdleMs: PREVIEW_ACTIVE_IDLE_MS,
        takeoverActive: runtime.isTakeoverActive(),
        // 后端描述符与能力上报：future 独立虚拟屏/独立会话后端按同一字段结构接入。
        backend: {
          id: backend.id,
          requestedId: backend.requestedId,
          fallback: backend.fallback,
          reason: backend.reason,
          capabilities: backend.capabilities,
        },
      })
    },
  }), 'dsh-virtual-desktop: preview status route')

  scopeContext.effect(() => scopeContext.webServer.register({
    kind: 'exact',
    path: ROUTE_PREVIEW_SNAPSHOT,
    handler: async (request, response) => {
      if (!isPreviewRouteRequest(request)) {
        writeJsonResponse(response, 403, { ok: false, error: 'forbidden' })
        return
      }
      if (request.method !== 'GET' && request.method !== 'HEAD') {
        writeJsonResponse(response, 405, { ok: false, error: 'method not allowed' })
        return
      }
      try {
        if (snapshotInFlight === null) {
          snapshotInFlight = captureDesktopSnapshot(wrapperPath, desktopName, PREVIEW_SNAPSHOT_MAX_WIDTH)
            .finally(() => {
              snapshotInFlight = null
            })
        }
        const snapshot = await snapshotInFlight
        writeJsonResponse(response, 200, {
          ...snapshot,
          ok: true,
          desktopName,
          capturedAt: Date.now(),
        })
      } catch (error) {
        writeJsonResponse(response, 200, {
          ok: false,
          desktopName,
          error: error && error.message ? error.message : String(error),
        })
      }
    },
  }), 'dsh-virtual-desktop: preview snapshot route')

  // 人工接管开关: active=true 开启(暂停 AI 的 CUA 操作), active=false 退出。
  scopeContext.effect(() => scopeContext.webServer.register({
    kind: 'exact',
    path: ROUTE_TAKEOVER,
    handler: async (request, response) => {
      if (!isPreviewRouteRequest(request)) {
        writeJsonResponse(response, 403, { ok: false, error: 'forbidden' })
        return
      }
      if (request.method !== 'POST') {
        writeJsonResponse(response, 405, { ok: false, error: 'method not allowed' })
        return
      }
      try {
        const body = await readJsonBody(request)
        runtime.setTakeover(body && body.active === true)
        writeJsonResponse(response, 200, {
          ok: true,
          takeoverActive: runtime.isTakeoverActive(),
          desktopName,
        })
      } catch (error) {
        writeJsonResponse(response, 200, {
          ok: false,
          error: error && error.message ? error.message : String(error),
        })
      }
    },
  }), 'dsh-virtual-desktop: takeover route')

  // 人工接管输入转发: 仅在接管模式有效, 把点击/滚轮/拖动/文本/按键送到隐藏桌面输入进程。
  scopeContext.effect(() => scopeContext.webServer.register({
    kind: 'exact',
    path: ROUTE_INPUT,
    handler: async (request, response) => {
      if (!isPreviewRouteRequest(request)) {
        writeJsonResponse(response, 403, { ok: false, error: 'forbidden' })
        return
      }
      if (request.method !== 'POST') {
        writeJsonResponse(response, 405, { ok: false, error: 'method not allowed' })
        return
      }
      if (!runtime.isTakeoverActive()) {
        writeJsonResponse(response, 200, { ok: false, error: '尚未开启人工接管（或接管已超时），请先在预览小窗点击「接管」' })
        return
      }
      runtime.touchTakeover()
      try {
        const body = await readJsonBody(request)
        const command = normalizeInputCommand(body)
        await inputWorker.perform(command)
        writeJsonResponse(response, 200, { ok: true })
      } catch (error) {
        writeJsonResponse(response, 200, {
          ok: false,
          error: error && error.message ? error.message : String(error),
        })
      }
    },
  }), 'dsh-virtual-desktop: input route')

  // 手动启动应用: AI 未启动任何应用时，用户可在预览小窗直接拉起应用（仅本机回环 + 守卫头可访问）。
  scopeContext.effect(() => scopeContext.webServer.register({
    kind: 'exact',
    path: ROUTE_LAUNCH,
    handler: async (request, response) => {
      if (!isPreviewRouteRequest(request)) {
        writeJsonResponse(response, 403, { ok: false, error: 'forbidden' })
        return
      }
      if (request.method !== 'POST') {
        writeJsonResponse(response, 405, { ok: false, error: 'method not allowed' })
        return
      }
      try {
        const body = await readJsonBody(request)
        const launchRequest = normalizeLaunchRequest(body)
        const launchResult = await launchVirtualDesktopApplication(
          wrapperPath,
          realHelperPath,
          desktopName,
          launchRequest.executablePath,
          launchRequest.arguments,
        )
        writeJsonResponse(response, 200, {
          ok: true,
          pid: launchResult.pid,
          desktop: launchResult.desktop,
          executablePath: launchRequest.executablePath,
          preset: launchRequest.preset,
          compatibilityProfile: launchResult.compatibilityProfile || '',
        })
      } catch (error) {
        writeJsonResponse(response, 200, {
          ok: false,
          error: error && error.message ? error.message : String(error),
        })
      }
    },
  }), 'dsh-virtual-desktop: launch route')

  // 选择可执行文件: 弹出系统文件选择框, 返回选中路径(供预览小窗「浏览…」按钮使用)。
  scopeContext.effect(() => scopeContext.webServer.register({
    kind: 'exact',
    path: ROUTE_PICK_EXECUTABLE,
    handler: async (request, response) => {
      if (!isPreviewRouteRequest(request)) {
        writeJsonResponse(response, 403, { ok: false, error: 'forbidden' })
        return
      }
      if (request.method !== 'POST') {
        writeJsonResponse(response, 405, { ok: false, error: 'method not allowed' })
        return
      }
      try {
        if (pickExecutableInFlight === null) {
          pickExecutableInFlight = pickExecutableFile(wrapperPath).finally(() => {
            pickExecutableInFlight = null
          })
        }
        const pickResult = await pickExecutableInFlight
        if (pickResult.ok === true && typeof pickResult.path === 'string') {
          writeJsonResponse(response, 200, { ok: true, path: pickResult.path })
        } else if (pickResult.cancelled === true) {
          writeJsonResponse(response, 200, { ok: false, cancelled: true })
        } else {
          writeJsonResponse(response, 200, { ok: false, error: pickResult.error || '选择文件失败' })
        }
      } catch (error) {
        writeJsonResponse(response, 200, {
          ok: false,
          error: error && error.message ? error.message : String(error),
        })
      }
    },
  }), 'dsh-virtual-desktop: pick executable route')
}

/**
 * 等待旧的 Computer Use 提供方释放注册槽位。
 * dsh 0.4.x 在线启用本插件时, HMR 会在同一批更新里禁用官方 cua-windows 行并插入本插件;
 * Group.update 并行处理两行, 官方提供方的异步释放可能晚于本插件 apply 执行,
 * 此时直接 installCua 会报 `computer use provider "dsh-cua" is already registered`。
 * 这里轮询 providerName 直到槽位空闲 (通常只需几十毫秒), 超时后继续由 installCua 给出原始冲突错误。
 * @param ctx - Cordis 插件上下文。
 * @param timeoutMs - 最长等待毫秒数。
 */
async function waitForComputerUseProviderReleased(ctx, timeoutMs) {
  const registry = ctx.computerUse
  if (registry === undefined || registry === null) return
  const providerName = registry.providerName
  if (providerName === undefined || providerName === null || providerName === '') return
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 25))
    const currentProviderName = registry.providerName
    if (currentProviderName === undefined || currentProviderName === null || currentProviderName === '') return
  }
}

/**
 * 安装虚拟桌面 CUA 提供方、virtual_desktop_launch 工具与 system prompt 说明。
 * @param ctx - Cordis 插件上下文。
 * @param config - 已校验配置。
 */
export async function apply(ctx, config) {
  const wrapperPath = resolveWrapperPath(config.wrapperPath)
  const realHelperPath = resolveRealHelperPath(config.helperPath)
  const desktopName = (config.desktopName && config.desktopName.trim().length > 0) ? config.desktopName.trim() : defaultDesktopName()
  const backend = resolveBackend(config.backend)
  if (backend.fallback && ctx.logger && typeof ctx.logger.warn === 'function') {
    ctx.logger.warn('[dsh-virtual-desktop] ' + backend.reason + '（请求后端: ' + backend.requestedId + '，实际后端: ' + backend.id + '）')
  }

  if (wrapperPath === null) {
    throw new Error('[dsh-virtual-desktop] 找不到虚拟桌面包装器 VdHelperWrapper.exe；请确认插件 bin 目录完整，或在插件管理里停用本插件以恢复官方主桌面 CUA')
  }
  if (realHelperPath === null) {
    throw new Error('[dsh-virtual-desktop] 找不到官方 CUA helper（@deepseek-ai/dsh-cua-windows/native/bin/win-x64/dsh-cua-windows.exe）；请确认 DSH 安装完整，或在插件配置 helperPath 指定路径')
  }

  const runtime = new WindowsVirtualDesktopRuntime(ctx, config.pollIntervalMs, {
    wrapperPath,
    realHelperPath,
    desktopName,
  })

  // 0) 人工接管输入通道(按需启动常驻隐藏桌面输入进程) + 预览/接管路由
  const inputWorker = new VirtualDesktopInputWorker(ctx, wrapperPath, desktopName, config.graceMs)
  ctx.effect(() => () => {
    runtime.setTakeover(false)
    return inputWorker.dispose()
  }, 'dsh-virtual-desktop.input-worker')
  ctx.inject(['webServer'], (scopeContext) => {
    try {
      installPreviewRoutes(scopeContext, wrapperPath, realHelperPath, desktopName, runtime, inputWorker, backend)
    } catch (error) {
      if (ctx.logger && typeof ctx.logger.warn === 'function') {
        ctx.logger.warn('[dsh-virtual-desktop] 注册预览路由失败: ' + (error && error.message ? error.message : String(error)))
      }
    }
  })

  // 1) 注册辅助工具：把应用启动进虚拟桌面
  const launchTool = defineTool({
    name: 'virtual_desktop_launch',
    description: '把指定可执行文件启动到 DSH 虚拟桌面（独立隐藏桌面）中，不影响主桌面。返回启动进程 PID 与桌面名；随后可用 cua.listApps() / cua.getApp() 选择该应用窗口。',
    parameters: {
      executablePath: {
        type: 'string',
        required: true,
        description: '目标可执行文件的绝对路径，例如 C:\\Windows\\System32\\notepad.exe',
      },
      arguments: {
        type: 'array',
        items: { type: 'string' },
        description: '可选：传给目标程序的参数列表',
      },
    },
    output: {
      schema: { type: 'json' },
      render(_args, value) {
        return [{ type: 'text', text: JSON.stringify(value) }]
      },
    },
    timeoutMs: 30000,
    isConcurrencySafe: () => true,
    async execute(args, execution) {
      if (execution && execution.signal && execution.signal.aborted) {
        throw new Error('virtual_desktop_launch 已取消')
      }
      const executablePath = args && typeof args.executablePath === 'string' ? args.executablePath.trim() : ''
      if (executablePath.length === 0) {
        throw new Error('executablePath 不能为空')
      }
      const extraArguments = Array.isArray(args.arguments) ? args.arguments.map((item) => String(item)) : []
      const launchResult = await launchVirtualDesktopApplication(wrapperPath, realHelperPath, desktopName, executablePath, extraArguments)
      return {
        ok: true,
        pid: launchResult.pid,
        desktop: launchResult.desktop,
        executablePath,
        compatibilityProfile: launchResult.compatibilityProfile || '',
      }
    },
  })
  ctx.effect(() => ctx.tools.register(launchTool), 'dsh-virtual-desktop.launch-tool')

  // 2) 追加 system prompt 说明
  ctx.on('system-prompt/assemble', async (assembly, _context, next) => {
    try {
      if (assembly && Array.isArray(assembly.contexts)) {
        assembly.contexts.push({
          name: 'virtual-desktop:cua-notes',
          text: VIRTUAL_DESKTOP_PROMPT_NOTES,
          weight: 0.9,
        })
      }
    } catch (error) {
      if (ctx.logger && typeof ctx.logger.warn === 'function') {
        ctx.logger.warn('[dsh-virtual-desktop] system-prompt/assemble 挂载说明失败: ' + (error && error.message ? error.message : String(error)))
      }
    }
    return next()
  })

  // 3) 等待旧提供方释放注册槽位(在线启用时官方 cua-windows 正在异步卸载)
  await waitForComputerUseProviderReleased(ctx, 15000)

  // 4) 安装共享 CUA 执行管线，把原生通道指向包装器 + 隐藏桌面 helper
  installCua(ctx, config, {
    helperPath: realHelperPath,
    createChannel: (_owner, nativeConfig) => runtime.connect({
      ...nativeConfig,
      inputGap: config.inputGap,
      recentActivityWindowMs: 'off',
      maxDiffNotifications: config.maxDiffNotifications,
    }),
    getGuidance: () => virtualDesktopGuidance(),
    capabilities: CAPABILITIES,
    disposeNative: () => runtime.dispose(),
    heldInputState: true,
    permissionParameters: (_method, permission) => ({ permission }),
  })

  if (ctx.logger && typeof ctx.logger.info === 'function') {
    ctx.logger.info('[dsh-virtual-desktop] 已启用虚拟桌面 CUA: desktop=' + desktopName + ', backend=' + backend.id + ', wrapper=' + wrapperPath + ', helper=' + realHelperPath)
  }
}
