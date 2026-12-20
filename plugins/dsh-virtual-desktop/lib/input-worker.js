/**
 * 虚拟桌面人工接管输入通道。
 *
 * 通过 VdHelperWrapper.exe --input-serve 常驻进程在隐藏桌面内注入窗口消息:
 *   click  鼠标点击(左/右/中键、单击/双击)
 *   wheel  鼠标滚轮
 *   drag   鼠标拖动(左键)
 *   text   文本输入(按 UTF-8 发送 WM_CHAR)
 *   key    按键(Backspace/Enter/Tab/方向键等，支持修饰键)
 *   restore 恢复隐藏桌面内已最小化的窗口(按窗口句柄发送 SC_RESTORE)
 *
 * 宿主与包装器之间使用简单的制表符分隔行协议:
 *   请求: id \t action \t args...
 *   回复: id \t ok  或  id \t error \t message
 * 所有命令串行执行(输入顺序必须保持)，进程按需启动、异常退出后下次请求自动重启。
 */
import { randomUUID } from 'node:crypto'
import { StringDecoder } from 'node:string_decoder'

/** 单条输入命令的默认超时时间(毫秒)。 */
const COMMAND_TIMEOUT_MS = 15000

/** 把宿主侧输入命令序列化为制表符分隔的协议行(不含换行)。 */
function serializeCommand(requestId, command) {
  const action = command.action
  if (action === 'click') {
    return [
      requestId,
      'click',
      String(command.x),
      String(command.y),
      command.button,
      String(command.clickCount),
      (command.modifiers || []).join(','),
    ].join('\t')
  }
  if (action === 'wheel') {
    return [requestId, 'wheel', String(command.x), String(command.y), String(command.delta)].join('\t')
  }
  if (action === 'drag') {
    return [
      requestId,
      'drag',
      String(command.fromX),
      String(command.fromY),
      String(command.toX),
      String(command.toY),
    ].join('\t')
  }
  if (action === 'text') {
    return [requestId, 'text', Buffer.from(String(command.text), 'utf8').toString('base64')].join('\t')
  }
  if (action === 'key') {
    return [requestId, 'key', String(command.key), (command.modifiers || []).join(',')].join('\t')
  }
  if (action === 'restore') {
    return [requestId, 'restore', String(command.windowId)].join('\t')
  }
  throw new Error('未知的人工接管输入动作: ' + String(action))
}

/** 人工接管输入进程管理器(一个插件实例共用一个常驻隐藏桌面输入进程)。 */
export class VirtualDesktopInputWorker {
  constructor(owner, wrapperPath, desktopName, graceMs) {
    this.owner = owner
    this.wrapperPath = wrapperPath
    this.desktopName = desktopName
    this.graceMs = graceMs
    this.handle = undefined
    this.pending = new Map()
    this.decoder = new StringDecoder('utf8')
    this.buffer = ''
    this.queue = Promise.resolve()
    this.disposed = false
  }

  /** 按需启动 --input-serve 常驻进程。 */
  ensureWorker() {
    if (this.handle) {
      return this.handle
    }
    const handle = this.owner.subprocess.spawn({
      argv: [this.wrapperPath, '--input-serve'],
      cwd: process.cwd(),
      graceMs: this.graceMs,
      env: {
        DSH_VD_DESKTOP_NAME: this.desktopName,
      },
      stdio: {
        stdin: 'pipe',
        stdout: 'pipe',
        stderr: { maxBytes: 65536 },
      },
    })
    this.handle = handle
    this.buffer = ''
    this.decoder = new StringDecoder('utf8')
    handle.stdout.on('data', (chunk) => {
      const text = this.decoder.write(chunk)
      if (text.length > 0) {
        this.consumeText(text)
      }
    })
    handle.stdout.on('error', (error) => {
      this.failWorker(handle, error)
    })
    handle.stdout.on('end', () => {
      this.failWorker(handle, new Error('人工接管输入进程已结束'))
    })
    handle.done.then(() => {
      this.failWorker(handle, new Error('人工接管输入进程已退出'))
    }, (error) => {
      this.failWorker(handle, error instanceof Error ? error : new Error(String(error)))
    })
    return handle
  }

  /** 处理包装器回复行; 按 requestId 匹配等待中的命令。 */
  consumeText(text) {
    const combined = this.buffer + text
    const lines = combined.split('\n')
    this.buffer = lines.pop()
    for (const rawLine of lines) {
      const line = rawLine.replace(/\r$/, '')
      if (line.length === 0) {
        continue
      }
      const parts = line.split('\t')
      const requestId = parts[0]
      const entry = this.pending.get(requestId)
      if (!entry) {
        continue
      }
      this.pending.delete(requestId)
      clearTimeout(entry.timer)
      if (parts[1] === 'ok') {
        entry.resolve()
      } else {
        entry.reject(new Error(parts.slice(2).join('\t') || '人工接管输入执行失败'))
      }
    }
  }

  /** 输入进程失败/退出: 清空句柄并让所有等待中的命令失败。 */
  failWorker(handle, error) {
    if (this.handle === handle) {
      this.handle = undefined
    }
    const failure = error instanceof Error ? error : new Error(String(error))
    for (const [requestId, entry] of this.pending) {
      clearTimeout(entry.timer)
      this.pending.delete(requestId)
      entry.reject(failure)
    }
    if (this.handle === undefined && handle && !this.disposed) {
      // 让后续请求可以重新启动新进程
      try {
        handle.stdin?.destroy()
      } catch {
        // 忽略清理错误
      }
    }
  }

  /** 发送一条输入命令(在链上串行执行, 保证点击/按键/输入顺序)。 */
  perform(command) {
    if (this.disposed) {
      return Promise.reject(new Error('人工接管输入通道已关闭'))
    }
    const task = this.queue.then(() => this.performNow(command), () => this.performNow(command))
    this.queue = task.catch(() => {})
    return task
  }

  performNow(command) {
    if (this.disposed) {
      return Promise.reject(new Error('人工接管输入通道已关闭'))
    }
    const handle = this.ensureWorker()
    const requestId = randomUUID()
    let line
    try {
      line = serializeCommand(requestId, command)
    } catch (error) {
      return Promise.reject(error)
    }
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        if (this.pending.has(requestId)) {
          this.pending.delete(requestId)
          reject(new Error('人工接管输入命令超时'))
        }
      }, COMMAND_TIMEOUT_MS)
      this.pending.set(requestId, { resolve, reject, timer })
      try {
        handle.stdin.write(line + '\n', (error) => {
          if (error) {
            const entry = this.pending.get(requestId)
            if (entry) {
              clearTimeout(entry.timer)
              this.pending.delete(requestId)
              entry.reject(error)
            }
            this.failWorker(handle, error)
          }
        })
      } catch (error) {
        const entry = this.pending.get(requestId)
        if (entry) {
          clearTimeout(entry.timer)
          this.pending.delete(requestId)
          entry.reject(error)
        }
        this.failWorker(handle, error)
      }
    })
  }

  /** 关闭输入进程并让等待中的命令失败(插件卸载/服务退出时调用)。 */
  async dispose() {
    if (this.disposed) {
      return
    }
    this.disposed = true
    const handle = this.handle
    this.handle = undefined
    for (const [requestId, entry] of this.pending) {
      clearTimeout(entry.timer)
      this.pending.delete(requestId)
      entry.reject(new Error('人工接管输入通道已关闭'))
    }
    if (!handle) {
      return
    }
    try {
      handle.stdin?.end()
    } catch {
      // 忽略
    }
    const timer = setTimeout(() => {
      try {
        handle.terminate()
      } catch {
        // 忽略
      }
    }, this.graceMs)
    try {
      await handle.done
    } catch {
      // 忽略退出错误
    } finally {
      clearTimeout(timer)
    }
  }
}
