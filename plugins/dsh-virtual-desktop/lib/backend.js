/**
 * dsh-virtual-desktop 后端描述符与接口预留。
 *
 * 当前版本只有 hidden-desktop 后端（CreateDesktop 隐藏桌面 + 包装器 PrintWindow 快照 + 窗口消息输入），
 * 不安装任何驱动、不改系统。未来若接入独立虚拟屏 / 虚拟显示器后端，需要实现同一套契约：
 *   - 运行上下文：创建/销毁独立的隐藏桌面或独立 Windows 会话（虚拟屏所在的活动桌面）；
 *   - 快照采集：返回与 hidden-desktop 一致的快照字段（PNG base64、屏幕区域字段、windows、blankClientWindows 等）；
 *   - 输入转发：接管模式下把点击/拖动/滚轮/文本/按键送到目标上下文；
 *   - 应用启动：把指定可执行文件启动到目标上下文并绑定生命周期。
 * 预留的后端 id（rdp-session / virtual-display）当前只做能力上报与回退，不包含实现。
 */

export const HIDDEN_DESKTOP_BACKEND_ID = 'hidden-desktop'

/** 已预留但尚未实现的后端及回退原因。 */
export const RESERVED_BACKENDS = {
  'rdp-session': '独立 Windows 会话后端需本机支持并启用 RDP 主机（如 Windows Pro/Enterprise）与凭据管理，当前版本只预留接口，已回退隐藏桌面',
  'virtual-display': '虚拟显示器后端需安装 IddCx 虚拟显示驱动（管理员权限与驱动签名），不符合当前纯绿色无驱动约束，当前版本只预留接口，已回退隐藏桌面',
}

/** 隐藏桌面后端能力（客户端与诊断路由可据此判断是否支持 GPU 抓屏 / 虚拟显示器）。 */
export const HIDDEN_DESKTOP_CAPABILITIES = {
  gpuCapture: false,
  virtualDisplay: false,
  snapshotRegionCropping: true,
  isolatedInput: true,
}

/** 归一化后端 id：去空白；非字符串或空值返回空串。 */
function normalizeBackendId(value) {
  return typeof value === 'string' ? value.trim() : ''
}

/**
 * 解析请求的后端并给出实际生效的后端描述符。
 * 优先级：插件配置 > 环境变量 DSH_VD_BACKEND > 默认 hidden-desktop。
 * 未实现/未知后端会回退为 hidden-desktop，并在 reason 中说明原因。
 * @param {string} configuredBackend - 插件配置的 backend 值（可为空）。
 * @param {string} environmentBackend - 可选：覆盖环境变量值（默认读取 process.env.DSH_VD_BACKEND，便于测试）。
 * @returns {{ id: string, requestedId: string, fallback: boolean, reason: string, capabilities: object }}
 */
export function resolveBackend(configuredBackend, environmentBackend) {
  const environmentValue = environmentBackend === undefined
    ? (process.env.DSH_VD_BACKEND || '')
    : environmentBackend
  const requestedId = normalizeBackendId(configuredBackend)
    || normalizeBackendId(environmentValue)
    || HIDDEN_DESKTOP_BACKEND_ID
  if (requestedId === HIDDEN_DESKTOP_BACKEND_ID) {
    return {
      id: HIDDEN_DESKTOP_BACKEND_ID,
      requestedId,
      fallback: false,
      reason: '',
      capabilities: { ...HIDDEN_DESKTOP_CAPABILITIES },
    }
  }
  const reservedReason = RESERVED_BACKENDS[requestedId]
  const reason = reservedReason || ('未知后端 "' + requestedId + '"，当前版本仅支持 ' + HIDDEN_DESKTOP_BACKEND_ID + '，已回退隐藏桌面')
  return {
    id: HIDDEN_DESKTOP_BACKEND_ID,
    requestedId,
    fallback: true,
    reason,
    capabilities: { ...HIDDEN_DESKTOP_CAPABILITIES },
  }
}
