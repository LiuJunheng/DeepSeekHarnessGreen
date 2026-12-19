/**
 * 虚拟桌面 CUA 原生连接管理器。
 *
 * 基于官方 @deepseek-ai/dsh-cua-windows 的共享 helper 连接逻辑改写（MIT）：
 *   - 官方 helper 本身通过 wrapper 启动在隐藏桌面内；
 *   - helper 读取的 sha256(--runtime-key) 必须与真实 helper 可执行文件一致，
 *     所以这里对真实 helper 计算 runtimeKey，而进程入口使用 VdHelperWrapper.exe；
 *   - 在通道层拦截官方 helper 在隐藏桌面不可用的三个能力：
 *       paste / scroll  -> 直接返回 UNSUPPORTED（实测 paste 会阻塞 helper）
 *       launchApp       -> 直接返回 UNSUPPORTED（改走 virtual_desktop_launch 工具）
 *   - 官方 helper 的 screenshot 在隐藏桌面会报 "The window has no usable capture size"，
 *     通道层捕获该错误后调用 VdHelperWrapper.exe --screenshot 用 PrintWindow 兜底。
 */
import { execFile } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { addAbortListener } from 'node:events'
import { closeSync, createReadStream, fstatSync, openSync, readSync } from 'node:fs'
import { realpath } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { Socket } from 'node:net'
import { PassThrough, Writable } from 'node:stream'
import { StringDecoder } from 'node:string_decoder'
import assert from 'node:assert/strict'
import { NativeError } from '@deepseek-ai/dsh-cua/native-client'

const closedFrameLine = '{"type":"closed"}'
/** 人工接管租约时长(毫秒): 客户端定时续租, 页面关闭/崩溃后自动失效, 避免 AI 被永久阻塞。 */
const TAKEOVER_LEASE_MS = 10000

/**
 * 纯能力/列表/权限状态探测方法：界面加载、工具初始化或权限面板刷新也会调用它们，
 * 不代表模型正在操作虚拟桌面，不计入「CUA 正在操作」活动（避免预览小窗误弹出）。
 */
const ACTIVITY_IGNORED_METHODS = new Set(['getCapabilities', 'listApps', 'findApps', 'permissionStatus', 'getHeldInputs', 'releaseHeldInputs'])

/** 在虚拟桌面里不可用/有风险的原生方法，直接在通道层拒绝，避免阻塞官方 helper。 */
const BLOCKED_METHODS = {
  paste: '虚拟桌面模式不支持 paste（官方 helper 的剪贴板粘贴在隐藏桌面会阻塞）。文本输入请优先使用 setValue 或 typeText。',
  scroll: '虚拟桌面模式不支持 scroll（官方 helper 的滚轮只能走系统指针，无法在隐藏桌面使用）。请改用辅助功能树里的 Scroll 相关动作（performAction），或 pressKey（PageDown/PageUp 等）。',
  launchApp: '虚拟桌面模式不支持 cua 自动启动应用。请先调用 virtual_desktop_launch 工具把应用启动到虚拟桌面，再用 cua.listApps / cua.getApp 选择已运行的应用。',
}

/** 简易 JSONL 分帧所需的类型（与官方协议一致，不依赖 zod 校验即原样转发）。 */
function failure(error) {
  return error instanceof Error ? error : new Error(String(error))
}

const windowsLogAttached = Symbol('windows-native-log-attached')

function readWindowsLogTail(logPath) {
  const file = openSync(logPath, 'r')
  try {
    const size = fstatSync(file).size
    const start = Math.max(0, size - 64 * 1024)
    const buffer = Buffer.alloc(size - start)
    let length = 0
    while (length < buffer.length) {
      const count = readSync(file, buffer, length, buffer.length - length, start + length)
      if (count === 0) {
        break
      }
      length += count
    }
    let offset = 0
    if (start > 0) {
      while (offset < length && (buffer.readUInt8(offset) & 0xc0) === 0x80) {
        offset++
      }
    }
    const contents = buffer.subarray(offset, length).toString('utf8')
    return start > 0 ? `[Earlier log content omitted; showing the tail.]\n${contents}` : contents
  } finally {
    closeSync(file)
  }
}

function withWindowsLog(error, logPath) {
  const original = failure(error)
  const cause = original instanceof NativeError ? original : new NativeError('NATIVE_IO', original.message, { cause: original })
  if (Object.hasOwn(cause, windowsLogAttached)) {
    return cause
  }
  let diagnostics
  try {
    diagnostics = readWindowsLogTail(logPath)
  } catch (logError) {
    diagnostics = `Could not read the exception log: ${failure(logError).message}`
  }
  cause.message += `\nWindows CUA exception log (${logPath}):\n${diagnostics}`
  Object.defineProperty(cause, windowsLogAttached, { value: true })
  return cause
}

async function interruptible(operation, signal) {
  signal.throwIfAborted()
  return await new Promise((resolve, reject) => {
    const listener = addAbortListener(signal, () => {
      reject(failure(signal.reason))
    })
    operation.then((value) => {
      listener[Symbol.dispose]()
      resolve(value)
    }, (error) => {
      listener[Symbol.dispose]()
      reject(error)
    })
  })
}

/** 读取首帧 JSONL（helper 就绪帧或命名管道 hello 应答）。 */
function firstFrame(stream, signal) {
  signal.throwIfAborted()
  return new Promise((resolve, reject) => {
    let bytes = Buffer.alloc(0)
    const clean = () => {
      stream.off('data', onData).off('error', rejectFrame).off('end', ended).off('close', ended)
      signal.removeEventListener('abort', aborted)
    }
    const rejectFrame = (error) => {
      clean()
      reject(error)
    }
    const ended = () => {
      rejectFrame(new NativeError('NATIVE_EOF', 'Helper ended before native readiness'))
    }
    const aborted = () => {
      rejectFrame(failure(signal.reason))
    }
    const onData = (chunk) => {
      const newline = chunk.indexOf(10)
      const size = newline < 0 ? chunk.length : newline + 1
      if (bytes.length + size > 8192) {
        rejectFrame(new NativeError('NATIVE_PROTOCOL', 'Native readiness exceeded its byte limit'))
        return
      }
      bytes = Buffer.concat([bytes, chunk.subarray(0, size)])
      if (newline < 0) {
        return
      }
      stream.pause()
      clean()
      try {
        resolve({
          value: JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes.subarray(0, -1))),
          rest: chunk.subarray(size),
        })
      } catch (error) {
        reject(new NativeError('NATIVE_PROTOCOL', 'Invalid native readiness frame', { cause: error }))
      }
    }
    stream.on('data', onData).on('error', rejectFrame).on('end', ended).on('close', ended)
    signal.addEventListener('abort', aborted, { once: true })
  })
}

/** 打开 Windows 命名管道连接（隐藏桌面 helper 原生端点）。 */
function connectWindowsPipe(config, endpoint) {
  const stream = new Socket()
  const connected = new Promise((resolve, reject) => {
    stream.once('connect', resolve)
    stream.once('error', reject)
  })
  void connected.catch(() => {})
  stream.connect(endpoint)
  return {
    stream,
    connected,
    async dispose() {},
  }
}

/** 调用包装器 --screenshot 在隐藏桌面内用 PrintWindow 抓图（官方 helper 在隐藏桌面截图失败时兜底）。 */
function captureScreenshotFallback(wrapperPath, desktopName, windowId) {
  return new Promise((resolve, reject) => {
    execFile(wrapperPath, ['--screenshot', String(windowId)], {
      env: { ...process.env, DSH_VD_DESKTOP_NAME: desktopName },
      timeout: 15000,
      maxBuffer: 64 * 1024 * 1024,
      windowsHide: true,
    }, (error, stdout, stderr) => {
      const outputText = String(stdout || '').trim()
      if (outputText.length === 0) {
        reject(new NativeError('CAPTURE_FAILED', '虚拟桌面截图进程失败: ' + (String(stderr || '').trim() || (error ? error.message : '无输出'))))
        return
      }
      let payload
      try {
        payload = JSON.parse(outputText)
      } catch (parseError) {
        reject(new NativeError('CAPTURE_FAILED', '虚拟桌面截图结果无法解析', { cause: parseError }))
        return
      }
      if (!payload || payload.ok !== true) {
        reject(new NativeError((payload && payload.code) || 'CAPTURE_FAILED', (payload && payload.message) || '虚拟桌面截图失败'))
        return
      }
      resolve({
        mimeType: payload.mimeType || 'image/png',
        data: payload.data,
        pixelWidth: payload.pixelWidth,
        pixelHeight: payload.pixelHeight,
        windowId: String(windowId),
        bounds: payload.bounds,
        coordinateSpace: payload.coordinateSpace || 'window-pixels',
      })
    })
  })
}

/**
 * 调用包装器 --desktop-snapshot 抓取整个隐藏桌面的合成画面（供 WebUI 预览小窗使用）。
 * 结果由包装器在隐藏桌面上下文里用 PrintWindow 合成后以 JSON 输出:
 *   { ok:true, mimeType, pixelWidth, pixelHeight, screenWidth, screenHeight, windows:[...], data(base64) }
 * @param wrapperPath - 包装器可执行文件路径。
 * @param desktopName - 隐藏桌面名称。
 * @param maxWidth - 输出 PNG 的最大宽度（像素）。
 * @returns 解析后的 JSON 对象（ok === true 时包含图片与窗口清单）。
 */
export function captureDesktopSnapshot(wrapperPath, desktopName, maxWidth) {
  return new Promise((resolve, reject) => {
    execFile(wrapperPath, ['--desktop-snapshot', String(maxWidth)], {
      env: { ...process.env, DSH_VD_DESKTOP_NAME: desktopName },
      timeout: 20000,
      maxBuffer: 64 * 1024 * 1024,
      windowsHide: true,
    }, (error, stdout, stderr) => {
      const outputText = String(stdout || '').trim()
      if (outputText.length === 0) {
        reject(new Error('虚拟桌面预览抓图进程失败: ' + (String(stderr || '').trim() || (error ? error.message : '无输出'))))
        return
      }
      let payload
      try {
        payload = JSON.parse(outputText)
      } catch (parseError) {
        reject(new Error('虚拟桌面预览抓图结果无法解析: ' + parseError.message))
        return
      }
      if (!payload || payload.ok !== true) {
        reject(new Error((payload && (payload.message || payload.error)) || '虚拟桌面预览抓图失败'))
        return
      }
      resolve(payload)
    })
  })
}

/** 管理官方 helper 的包装器进程（在隐藏桌面内运行），并校验就绪帧身份。 */
class WindowsVirtualDesktopHelper {
  constructor(owner, config, desktopOptions) {
    this.owner = owner
    this.config = config
    this.desktopOptions = desktopOptions
    this.logPath = join(dirname(desktopOptions.realHelperPath), 'dsh-cua-windows.log')
    this.ready = Promise.withResolvers()
    this.ready.promise.catch(() => {})
    this.sockets = new Set()
    this.startup = new AbortController()
    this.phase = 'starting'
    this.handle = undefined
    this.stopTimer = undefined
    this.error = undefined
    this.done = this.run()
    this.done.catch(() => {})
  }

  get ended() {
    return this.phase === 'closing' || this.phase === 'closed'
  }

  async stop() {
    if (!this.ended) {
      this.phase = 'closing'
      this.startup.abort(new NativeError('NATIVE_CLOSED', 'Computer Use is shutting down'))
      this.handle?.stdin?.end()
      this.stopTimer = setTimeout(() => {
        this.handle?.terminate()
      }, this.config.graceMs)
    }
    await this.done
  }

  async run() {
    const startupTimer = setTimeout(() => {
      this.startup.abort(new NativeError('NATIVE_CONNECT_TIMEOUT', 'Windows helper did not become ready before connectTimeoutMs; check helper diagnostics and Windows application-control policy'))
    }, this.config.connectTimeoutMs)
    try {
      const realHelperPath = await realpath(this.desktopOptions.realHelperPath)
      const wrapperPath = await realpath(this.desktopOptions.wrapperPath)
      this.logPath = join(dirname(realHelperPath), 'dsh-cua-windows.log')
      const digest = createHash('sha256')
      for await (const chunk of createReadStream(realHelperPath, { signal: this.startup.signal })) {
        digest.update(chunk)
      }
      const runtimeKey = digest.digest('hex')
      const instanceId = randomUUID().replaceAll('-', '')
      this.startup.signal.throwIfAborted()
      const handle = this.owner.subprocess.spawn({
        argv: [
          wrapperPath,
          '--serve',
          '--instance-id', instanceId,
          '--runtime-key', runtimeKey,
          '--connect-timeout-ms', String(this.config.connectTimeoutMs),
          '--grace-ms', String(this.config.graceMs),
          '--host-pid', String(process.pid),
        ],
        cwd: this.config.cwd,
        graceMs: this.config.graceMs,
        env: {
          DSH_VD_REAL_HELPER: realHelperPath,
          DSH_VD_DESKTOP_NAME: this.desktopOptions.desktopName,
        },
        stdio: {
          stdin: 'pipe',
          stdout: 'pipe',
          stderr: { maxBytes: 65536 },
        },
      })
      this.handle = handle
      assert(handle.stdin && handle.stdout, 'The helper requested piped control and readiness streams')
      handle.stdout.on('error', (error) => {
        this.error ??= error
        this.startup.abort(error)
      })
      const exit = handle.done.then((outcome) => {
        const diagnostic = handle.collected.stderr?.readFrom(0).text.trim() || 'no diagnostic output'
        throw new NativeError('NATIVE_EXITED', `Windows helper exited before readiness (${String(outcome.exitCode)}): ${diagnostic}. Check Windows application-control policy and helper signing.`)
      })
      let frame
      try {
        frame = await Promise.race([firstFrame(handle.stdout, this.startup.signal), exit])
      } catch (error) {
        if (error instanceof NativeError && error.code === 'NATIVE_EOF') {
          await interruptible(exit, this.startup.signal)
        }
        throw error
      }
      const ready = frame.value
      if (!ready || ready.type !== 'ready' || ready.runtimeKey !== runtimeKey || ready.launcherId !== instanceId || frame.rest.length !== 0) {
        throw new NativeError('NATIVE_PROTOCOL', 'Windows helper readiness has another identity or unexpected output')
      }
      this.startup.signal.throwIfAborted()
      handle.stdout.on('data', () => {
        this.error ??= new NativeError('NATIVE_PROTOCOL', 'Windows helper wrote unsolicited readiness data')
        void this.stop().catch((error) => {
          this.error ??= failure(error)
        })
      })
      handle.stdout.resume()
      clearTimeout(startupTimer)
      this.phase = 'ready'
      this.ready.resolve(ready)
      const outcome = await handle.done
      if (!this.ended) {
        this.error ??= new NativeError('NATIVE_EXITED', `Windows helper stopped (${String(outcome.exitCode)}, ${String(outcome.signal)}); select applications again`)
      }
    } catch (error) {
      this.error ??= failure(error)
    } finally {
      clearTimeout(startupTimer)
      this.phase = 'closing'
      const error = this.error ? withWindowsLog(this.error, this.logPath) : new NativeError('NATIVE_CLOSED', 'Windows helper closed; select applications again')
      for (const socket of this.sockets) {
        socket.destroy(error)
      }
      const handle = this.handle
      try {
        if (handle) {
          handle.stdin?.end()
          const timer = setTimeout(() => {
            handle.terminate()
          }, this.config.graceMs)
          try {
            await handle.done
            if (!await handle.waitForExit()) {
              throw new NativeError('NATIVE_CLEANUP', 'Windows helper process range did not exit')
            }
          } finally {
            clearTimeout(timer)
          }
        }
      } catch (cleanupError) {
        throw withWindowsLog(cleanupError, this.logPath)
      } finally {
        clearTimeout(this.stopTimer)
        this.phase = 'closed'
        this.ready.reject(error)
      }
    }
  }
}

/** 单个 Agent 的原生 JSONL 通道：透明代理官方 helper，并拦截不可用方法与兜底截图。 */
class WindowsVirtualDesktopChannel {
  constructor(helperPromise, config, pollIntervalMs, owner, desktopOptions) {
    this.config = config
    this.pollIntervalMs = pollIntervalMs
    this.owner = owner
    this.desktopOptions = desktopOptions
    this.logPath = join(dirname(desktopOptions.realHelperPath), 'dsh-cua-windows.log')

    this.stdout = new PassThrough()
    this.startup = new AbortController()
    this.readiness = Promise.withResolvers()
    this.closed = Promise.withResolvers()
    this.closing = false
    this.socket = undefined
    this.closeTimer = undefined
    this.clientBuffer = ''
    this.serverBuffer = ''
    this.clientQueue = Promise.resolve()
    this.pendingScreenshots = new Map()
    this.clientDecoder = new StringDecoder('utf8')
    this.serverDecoder = new StringDecoder('utf8')
    // 供预览面板判断 CUA 是否正在操作虚拟桌面（由 runtime 注入；测试时可缺省）。
    this.markActivity = typeof desktopOptions.markActivity === 'function' ? desktopOptions.markActivity : () => {}
    // 人工接管期间由 runtime 注入: 返回 true 时拒绝 AI 的 CUA 操作，避免与用户输入抢占。
    this.isTakeoverActive = typeof desktopOptions.isTakeoverActive === 'function' ? desktopOptions.isTakeoverActive : () => false

    this.stdin = new Writable({
      write: (chunk, _encoding, callback) => {
        this.clientQueue = this.clientQueue.then(async () => {
          const text = this.clientDecoder.write(chunk)
          if (text.length > 0) {
            await this.consumeClientText(text)
          }
        }).then(() => callback(), (error) => callback(error))
      },
      final: (callback) => {
        this.close()
        callback()
      },
      destroy: (error, callback) => {
        this.close()
        callback(error)
      },
    })
    for (const stream of [this.stdin, this.stdout]) {
      stream.on('error', () => {})
    }
    this.readiness.promise.catch(() => {})
    this.closed.promise.catch(() => {})
    this.done = this.run(helperPromise, config, pollIntervalMs, owner)
    this.done.catch(() => {})
  }

  close() {
    if (this.closing) {
      return
    }
    this.closing = true
    this.startup.abort(new NativeError('NATIVE_CLOSED', 'Native connection closed before readiness'))
    if (this.socket && !this.socket.destroyed) {
      this.socket.write('{"type":"close"}\n')
    }
  }

  waitForClose() {
    return this.closed.promise
  }

  async consumeClientText(text) {
    const combined = this.clientBuffer + text
    const lines = combined.split('\n')
    this.clientBuffer = lines.pop()
    for (const line of lines) {
      if (line.length === 0) {
        continue
      }
      await this.handleClientLine(line)
    }
  }

  async handleClientLine(line) {
    let frame
    try {
      frame = JSON.parse(line)
    } catch (parseError) {
      await this.writeToSocket(line + '\n')
      return
    }
    if (frame && typeof frame === 'object' && typeof frame.method === 'string') {
      // 除纯能力/列表探测外，任意一次 CUA 方法调用都算一次活动（含被拦截的方法），供预览面板自动弹出与闲置收起。
      if (!ACTIVITY_IGNORED_METHODS.has(frame.method)) {
        this.markActivity(frame.method)
      }
      // 人工接管模式: 除纯探测请求外，拒绝 AI 继续操作虚拟桌面（等待用户退出接管）。
      if (this.isTakeoverActive() && !ACTIVITY_IGNORED_METHODS.has(frame.method)) {
        if (typeof frame.id === 'string') {
          this.writeLocalFrame({
            id: frame.id,
            error: {
              code: 'PERMISSION_DENIED',
              message: '用户正在人工接管虚拟桌面，AI 的电脑操作已暂停；请等待用户退出接管模式后再继续。',
            },
          })
          return
        }
      }
      const blockedMessage = BLOCKED_METHODS[frame.method]
      if (blockedMessage) {
        this.writeLocalFrame({ id: frame.id, error: { code: 'UNSUPPORTED', message: blockedMessage } })
        return
      }
      if (frame.method === 'screenshot' && typeof frame.id === 'string') {
        this.pendingScreenshots.set(frame.id, frame.params && typeof frame.params === 'object' ? frame.params : {})
      }
    }
    await this.writeToSocket(line + '\n')
  }

  writeLocalFrame(frame) {
    if (this.closing) {
      return
    }
    this.stdout.write(JSON.stringify(frame) + '\n')
  }

  async writeToSocket(payloadText) {
    const socket = await new Promise((resolve, reject) => {
      this.readiness.promise.then(resolve, reject)
    })
    if (this.closing) {
      throw new NativeError('NATIVE_CLOSED', 'Native connection is closing')
    }
    await new Promise((resolve, reject) => {
      try {
        socket.write(payloadText, (error) => {
          if (error) {
            reject(withWindowsLog(error, this.logPath))
            return
          }
          resolve()
        })
      } catch (error) {
        reject(withWindowsLog(error, this.logPath))
      }
    })
  }

  consumeServerText(text, observation) {
    const combined = this.serverBuffer + text
    const lines = combined.split('\n')
    this.serverBuffer = lines.pop()
    for (const line of lines) {
      this.handleServerLine(line, observation)
    }
  }

  handleServerLine(line, observation) {
    if (line === closedFrameLine) {
      if (!this.closing) {
        this.socket.destroy(new NativeError('NATIVE_PROTOCOL', 'Unexpected Windows cleanup acknowledgement'))
        return
      }
      observation.acknowledged = true
      return
    }
    let frame
    try {
      frame = JSON.parse(line)
    } catch (parseError) {
      if (!this.closing) {
        this.stdout.write(line + '\n')
      }
      return
    }
    if (frame && typeof frame.id === 'string' && this.pendingScreenshots.has(frame.id)) {
      const params = this.pendingScreenshots.get(frame.id)
      if (Object.hasOwn(frame, 'error')) {
        this.pendingScreenshots.delete(frame.id)
        void this.runScreenshotFallback(frame, params, line)
        return
      }
      if (Object.hasOwn(frame, 'result')) {
        this.pendingScreenshots.delete(frame.id)
      }
    }
    if (!this.closing) {
      this.stdout.write(line + '\n')
    }
  }

  async runScreenshotFallback(errorFrame, params, originalLine) {
    try {
      const screenshot = await captureScreenshotFallback(this.desktopOptions.wrapperPath, this.desktopOptions.desktopName, params.windowId)
      if (!this.closing) {
        this.stdout.write(JSON.stringify({ id: errorFrame.id, result: screenshot }) + '\n')
      }
    } catch (fallbackError) {
      // 兜底也失败时把官方 helper 的原始错误返回给 Host
      if (!this.closing) {
        this.stdout.write(originalLine + '\n')
      }
    }
  }

  async run(helperPromise, config, pollIntervalMs, owner) {
    let helper
    let connection
    let closed
    let caught
    let admitted = false
    const observation = { acknowledged: false }
    const timer = setTimeout(() => {
      this.startup.abort(new NativeError('NATIVE_CONNECT_TIMEOUT', 'Windows native connection exceeded connectTimeoutMs; check helper diagnostics and Windows application-control policy'))
    }, config.connectTimeoutMs)
    try {
      helper = await interruptible(helperPromise, this.startup.signal)
      const ready = await interruptible(helper.ready.promise, this.startup.signal)
      this.logPath = helper.logPath
      this.startup.signal.throwIfAborted()
      connection = connectWindowsPipe(config, ready.endpoint)
      const socket = connection.stream
      this.socket = socket
      helper.sockets.add(socket)
      let socketError
      closed = new Promise((resolve, reject) => {
        socket.on('error', (error) => {
          socketError = error
        })
        socket.on('close', () => {
          if (socketError) {
            reject(socketError)
          } else if (!observation.acknowledged) {
            reject(new NativeError('NATIVE_EOF', 'Windows pipe closed without cleanup acknowledgement'))
          } else {
            resolve()
          }
        })
      })
      closed.catch(() => {})
      const abort = () => {
        socket.destroy(failure(this.startup.signal.reason))
      }
      this.startup.signal.addEventListener('abort', abort, { once: true })
      try {
        const frame = firstFrame(socket, this.startup.signal)
        frame.catch(() => {})
        await connection.connected
        this.startup.signal.throwIfAborted()
        {
          const {
            maxRequestBytes, maxResponseBytes, axTimeoutMs, textEventIntervalMs, screenshotTimeoutMs, timeoutMs,
            graceMs, maxClickHoldMs, maxDiffNotifications, recentActivityWindowMs, inputGap,
          } = config
          socket.write(JSON.stringify({
            type: 'hello',
            protocol: 1,
            runtimeKey: ready.runtimeKey,
            config: {
              maxRequestBytes,
              maxResponseBytes,
              axTimeoutMs,
              textEventIntervalMs,
              screenshotTimeoutMs,
              timeoutMs,
              graceMs,
              pollIntervalMs,
              maxClickHoldMs,
              maxDiffNotifications,
              recentActivityWindowMs,
              inputGap,
            },
          }) + '\n')
        }
        const response = await frame
        const accepted = response.value
        if (!accepted || accepted.type !== 'ready' || accepted.runtimeKey !== ready.runtimeKey || accepted.instanceId !== ready.instanceId) {
          throw new NativeError('NATIVE_PROTOCOL', 'Windows pipe belongs to another helper instance')
        }
        this.startup.signal.throwIfAborted()
        admitted = true
        this.startup.signal.removeEventListener('abort', abort)
        clearTimeout(timer)
        const close = () => {
          this.closeTimer ??= setTimeout(() => {
            socket.destroy(new NativeError('NATIVE_CLEANUP', 'Windows pipe did not acknowledge cleanup'))
          }, config.graceMs)
        }
        this.startup.signal.addEventListener('abort', close, { once: true })
        socket.on('data', (chunk) => {
          const text = this.serverDecoder.write(chunk)
          if (text.length > 0) {
            this.consumeServerText(text, observation)
          }
        })
        if (response.rest.length !== 0) {
          const restText = this.serverDecoder.write(response.rest)
          if (restText.length > 0) {
            this.consumeServerText(restText, observation)
          }
        }
        socket.resume()
        this.readiness.resolve(socket)
        try {
          await closed
        } finally {
          this.startup.signal.removeEventListener('abort', close)
        }
      } finally {
        this.startup.signal.removeEventListener('abort', abort)
      }
    } catch (error) {
      if (helper) {
        this.logPath = helper.logPath
      }
      const cause = failure(error)
      if (!this.closing || admitted) {
        caught = withWindowsLog(cause, this.logPath)
      }
      this.readiness.reject(caught ?? cause)
    } finally {
      if (helper) {
        this.logPath = helper.logPath
      }
      clearTimeout(timer)
      clearTimeout(this.closeTimer)
      this.closing = true
      this.socket?.destroy()
      if (closed) {
        try {
          await closed
        } catch (error) {
          if (admitted) {
            caught ??= withWindowsLog(error, this.logPath)
          }
        }
      }
      if (this.socket) {
        helper?.sockets.delete(this.socket)
      }
      let cleanupError
      try {
        await connection?.dispose()
      } catch (error) {
        cleanupError = withWindowsLog(error, this.logPath)
        caught ??= cleanupError
      }
      if (admitted && !observation.acknowledged) {
        cleanupError = withWindowsLog(new NativeError('NATIVE_CLEANUP', 'Windows pipe ended without native cleanup acknowledgement'), this.logPath)
      }
      this.stdin.destroy()
      if (caught) {
        this.stdout.destroy(caught)
      } else {
        this.stdout.end()
      }
      if (cleanupError) {
        this.closed.reject(cleanupError)
      } else {
        this.closed.resolve()
      }
    }
    if (caught) {
      throw caught
    }
  }
}

/** 一个提供方持有一份 helper 服务租约；每个 Agent 连接拥有独立的通道与应用句柄。 */
export class WindowsVirtualDesktopRuntime {
  constructor(owner, pollIntervalMs, desktopOptions) {
    this.owner = owner
    this.pollIntervalMs = pollIntervalMs
    this.desktopOptions = desktopOptions
    this.helper = undefined
    this.disposal = undefined
    this.channels = new Set()
    // 最近一次 CUA 方法调用的时间戳（毫秒）与方法名，0 表示尚未发生过操作（方法名仅用于排查）。
    this.lastActivityAt = 0
    this.lastActivityMethod = ''
    // 人工接管状态(带租约): 开启后由预览客户端定时续租, 租约到期自动释放。
    this.takeoverActive = false
    this.takeoverLeaseUntil = 0
  }

  /** 返回最近一次 CUA 活动的时间戳（毫秒），供预览状态路由判断是否正在操作。 */
  getLastActivityAt() {
    return this.lastActivityAt
  }

  /** 返回最近一次被记为活动的 CUA 方法名（排查预览误弹出时用）。 */
  getLastActivityMethod() {
    return this.lastActivityMethod
  }

  /** 开启或关闭人工接管模式。 */
  setTakeover(active) {
    this.takeoverActive = active === true
    this.takeoverLeaseUntil = this.takeoverActive ? Date.now() + TAKEOVER_LEASE_MS : 0
  }

  /** 续租人工接管(客户端轮询状态/发送输入时调用)。 */
  touchTakeover() {
    if (this.takeoverActive) {
      this.takeoverLeaseUntil = Date.now() + TAKEOVER_LEASE_MS
    }
  }

  /** 当前是否处于有效的人工接管状态(租约过期自动释放)。 */
  isTakeoverActive() {
    if (!this.takeoverActive) {
      return false
    }
    if (Date.now() > this.takeoverLeaseUntil) {
      this.takeoverActive = false
      this.takeoverLeaseUntil = 0
      return false
    }
    return true
  }

  connect(config) {
    if (this.disposal) {
      throw new NativeError('NATIVE_CLOSED', 'Windows Virtual Desktop Computer Use is disposed')
    }
    const acquire = async () => {
      if (this.helper?.ended) {
        await this.helper.done
      }
      if (this.disposal) {
        throw new NativeError('NATIVE_CLOSED', 'Windows Virtual Desktop Computer Use is disposed')
      }
      if (!this.helper || this.helper.ended) {
        this.helper = new WindowsVirtualDesktopHelper(this.owner, config, this.desktopOptions)
      }
      return this.helper
    }
    const channelOptions = {
      ...this.desktopOptions,
      markActivity: (methodName) => {
        this.lastActivityAt = Date.now()
        if (typeof methodName === 'string') {
          this.lastActivityMethod = methodName
        }
      },
      isTakeoverActive: () => this.isTakeoverActive(),
    }
    const channel = new WindowsVirtualDesktopChannel(acquire(), config, this.pollIntervalMs, this.owner, channelOptions)
    this.channels.add(channel)
    void channel.done.then(() => this.channels.delete(channel), () => this.channels.delete(channel))
    return channel
  }

  dispose() {
    return this.disposal ??= (async () => {
      for (const channel of this.channels) {
        channel.close()
      }
      const channels = await Promise.allSettled([...this.channels].map((channel) => channel.waitForClose()))
      let processError
      try {
        await this.helper?.stop()
      } catch (error) {
        processError = error
      }
      const errors = []
      for (const result of channels) {
        if (result.status === 'rejected') {
          errors.push(result.reason)
        }
      }
      if (processError !== undefined) {
        errors.push(processError)
      }
      if (errors.length > 0) {
        throw new AggregateError(errors, 'Windows Virtual Desktop Computer Use cleanup failed')
      }
    })()
  }
}
