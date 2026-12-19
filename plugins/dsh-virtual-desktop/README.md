# dsh-virtual-desktop · 虚拟桌面 CUA（测试功能）

> **测试功能（实验性）**：本插件仍在持续验证与完善中，部分能力存在客观限制（`paste` / `scroll` / `launchApp` 拦截、组合快捷键、截图帧率等，详见下方「已知限制」）。可能随官方 dsh 更新调整，定稿前请按测试功能体验，不建议依赖它完成不可中断的关键操作。

把官方「自动电脑操作」（Computer Use / CUA）的 Windows 辅助程序放到一个**独立的隐藏桌面**里运行：
模型打开并操作的浏览器 / 应用只出现在隐藏桌面上，**不会弹到主桌面、不会抢焦点、不会动你的键盘和鼠标**；
截图、读取控件树（UIA）、点击、输入等操作照常进行。

> 本插件由「绿色版整合」项目内置，不修改任何官方文件，**默认启用**。

## 开关方式（插件启停即开关）

| 插件状态 | 生效的 CUA 提供方 | 行为 |
|---|---|---|
| **启用**（默认） | `dsh-virtual-desktop`（本插件） | 官方 helper 包装后跑在隐藏桌面，主桌面不受干扰 |
| **停用** | 官方 `@deepseek-ai/dsh-cua-windows` | 完全恢复官方主桌面 CUA，与未装本插件时一致 |

原理：本插件的 `cordis.patch.yml` 只在**插件启用时**才参与配置组合。启用时它把官方 `cua-windows` 行设为 `disabled: true`，
并把 `cua-virtual-desktop` 插入官方 `cua-runtime` 组（同样受 `ui-cua` 的「自动电脑操作」总开关控制）；
停用时该 patch 不生效，官方行原样保留。修改后需**重启服务**生效。

## 使用说明（给模型的行为约定）

- 隐藏桌面是全新会话，里面**一开始没有窗口**。要让模型操作某个应用，先调用本插件提供的工具：

  | 工具 | 参数 | 说明 |
  |---|---|---|
  | `virtual_desktop_launch` | `executablePath`（必填）、`arguments`（可选字符串数组） | 在隐藏桌面里启动一个应用，返回 `{ ok, pid, desktop, executablePath }` |

  然后即可用官方 CUA 工具（`listApps` / `getApp` / `getState` / `screenshot` / `click` / `typeText` 等）操作它。
- 直接使用官方 CUA 的「启动应用」类动作不可用（见下方限制），一律走 `virtual_desktop_launch`。
- 虚拟桌面名称默认 `DSH-VirtualDesktop`，可通过环境变量 `DSH_VD_DESKTOP_NAME` 修改（启动器注入）。

## 预览小窗与人工接管（WebUI 浮动预览）

在 WebUI 页面右下角提供一个常驻的「虚拟桌面」小按钮和一个可拖动的小浮窗，实时显示**整个虚拟桌面**的当前画面（深色桌面背景上合成所有可见应用窗口），既可以观察模型在隐藏桌面里做了什么，也可以切到接管模式亲自操作。

- **手动打开（不依赖 AI）**：右下角常驻「虚拟桌面」胶囊按钮（面板打开时隐藏），短按一下随时打开预览，空闲时也保持打开，直到再点 `×` 关闭；不想看时点 `×` 即可收起。手动打开不会影响自动弹出的逻辑。按钮支持**按住拖动**（与观星按钮一致的交互）：按住约 200 ms 后进入拖动，拖到任意位置松手即保存，位置记在 `localStorage`（`dsh-vd-preview-v1` 的 `buttonLeft`/`buttonTop`），窗口缩放后自动夹回视口内；长按生效前指针移动超过 4px 视为滑动，不会误触打开预览。
- **手动启动应用（不依赖 AI）**：预览标题栏「启动」按钮可展开启动栏，快捷启动 Chrome / Edge / 记事本，或填写应用可执行文件绝对路径与可选参数（支持 Enter 提交、Esc 取消）；路径输入框右侧有「浏览…」按钮，点击后由宿主弹出系统文件选择框选择 `.exe`，选中后自动填入路径框。上次填写的路径与参数保存在 `localStorage`（`dsh-vd-launch-v1`），下次打开预览或刷新页面自动回填。启动由宿主调用包装器 `--launch` 在隐藏桌面拉起并挂到现有命名 Job，AI 尚未启动任何应用时也能用；启动成功后底部提示「已启动: 名称」并自动收起启动栏，失败则保留启动栏并在底部显示原因。浏览器预设使用独立用户数据目录（`runtime/tmp/vd-browser-profile-chrome` / `vd-browser-profile-edge`），避免与主桌面已运行的浏览器共享进程导致窗口开回主桌面。隐藏桌面为空时底部会提示「虚拟桌面暂无窗口：可点右上角『启动』手动打开应用，或等待 AI 启动」。
- **自动弹出 / 自动收起**：任意一次 CUA 操作调用（`getCapabilities` / `listApps` / `findApps` / `permissionStatus` / `getHeldInputs` / `releaseHeldInputs` 这类纯探测请求不计入，避免页面加载或权限查询时误弹出）都会刷新「最近活动时间」；最近 60 秒内有 CUA 操作时自动显示预览并持续抓图，超过 60 秒无操作自动收起（下一轮操作开始时再次弹出）。手动打开的预览与接管中的预览不会被自动收起。页面刷新时如果 CUA 正在操作，也会立即显示当前画面。
- **操作**：拖动标题栏移动位置；拖动右下角缩放宽度（260–760 px）；点右上角 `×` 关闭预览（若当前 CUA 正在活动，本轮活动期间不再自动弹出，等 CUA 停下来后下一轮恢复；空闲或手动打开时关闭不影响下一轮）；面板位置与宽度、以及入口按钮的拖动位置都记忆在本机 `localStorage`（`dsh-vd-preview-v1`），窗口缩放后会夹回视口内。
- **标题栏信息**：显示当前虚拟桌面上的窗口数量与第一个有标题的窗口标题；底部显示「实时预览」或抓图失败原因。
- **只在实时显示期间抓图**：面板隐藏时只轮询极轻量的 `status` 路由（约 1.2 秒一次），不抓图；页面隐藏（切到后台）时暂停抓图。
- **仅本机可用**：预览路由只允许 TCP 回环来源（127.0.0.1 / ::1）+ 自定义守卫头 `x-dsh-virtual-desktop: 1` 访问；局域网设备打开的页面不显示预览也不发起请求（403），避免虚拟桌面画面泄漏到局域网。
- **性能**：抓图由包装器在隐藏桌面上下文枚举可见顶层窗口、逐个 `PrintWindow` 合成后输出 1280 px 宽的 PNG，单帧约 0.5 秒（实际约 1–2 帧/秒），只在有 CUA 活动时消耗 CPU。
- **多语言**：预览小窗标题、状态、按钮与错误文案跟随 DSH 界面语言（中/英）实时切换。

### 人工接管（接管模式）

预览小窗标题栏的「接管」按钮可让用户亲自操作隐藏桌面：

- **进入 / 退出**：点「接管」→ 宿主把虚拟桌面切到人工接管状态（带 10 秒租约，客户端轮询 `/status?takeover=1` 自动续租）；按钮高亮为「退出接管」，底部提示「人工接管中：AI 已暂停，点击画面并直接输入」。再次点击「退出接管」、关闭预览小窗、页面隐藏/关闭或租约过期后自动退出接管并恢复 AI 操作。
- **接管期间暂停 AI**：宿主通道层会拒绝 AI 发来的非探测类 CUA 请求（返回 `PERMISSION_DENIED`：用户正在人工接管虚拟桌面），避免 AI 与用户同时操作互相打架；轮询类纯探测请求（`getCapabilities` / `permissionStatus` 等）仍放行。
- **鼠标**：在预览画面上左键单击 = 点击隐藏桌面该位置；按住拖动超过 5px = 左键拖动；右键 = 右键点击；滚轮 = 上下滚动。预览画面坐标按当前快照的虚拟屏幕区域换算回物理屏幕坐标，再交给隐藏桌面输入进程。
- **键盘**：点击预览画面后即可直接打字（支持中文输入法合成文本，经隐藏 `textarea` 捕获 `input`/`compositionend` 后整段转发）；`Backspace` / `Tab` / `Enter` / `Esc` / `Delete` / 方向键 / `Home` / `End` / `PageUp` / `PageDown` / `Insert` / `F1–F12` 作为按键转发；带 `Ctrl` / `Shift` / `Alt` 的单字符组合键也会尝试转发。
- **已知输入限制**：基于隐藏桌面窗口消息（`PostMessage`）注入，不依赖系统输入，因此不会动主桌面键鼠；实测 Chrome 的点击（按钮/输入框）、中文文本输入、`Backspace`、滚轮、拖动正常；**部分浏览器组合快捷键（如 `Ctrl+A` 全选）在 Chromium 中不生效**（Chromium 处理快捷键时检查异步键盘状态，窗口消息只带单次按键修饰），需要在页面里用鼠标选择或换用菜单；个别自绘/DirectInput 应用可能不响应窗口消息。每条输入消息都会检查 `PostMessageW` 的返回值：若目标窗口已卡死、消息队列已满（Win32 错误 1816），不会把命令当作成功，而是在预览小窗底部明确显示输入失败，用户需重新打开该应用。输入失败原因会显示在预览小窗底部几秒。
- **输入进程**：首次收到输入命令时，插件通过 `ctx.subprocess` 启动 `VdHelperWrapper.exe --input-serve` 常驻父进程；父进程以隐藏桌面为 `lpDesktop` 再启动自身 `--input-here` 子进程（继承 stdin/stdout，制表符分隔行协议：`click` / `wheel` / `drag` / `text` / `key`），子进程在隐藏桌面上下文内用 `WindowFromPoint` 命中目标窗口、`ScreenToClient` 换算坐标、`PostMessageW` 发送消息，并 `AttachThreadInput + SetForegroundWindow/SetFocus` 把焦点切到隐藏桌面窗口（只影响隐藏桌面）；所有输入命令在宿主侧串行队列执行，保持点击/输入顺序，单条超时 15 秒；进程异常退出后下一次输入会自动重启。

**实现（维护参考）**：

- 宿主端 `lib/index.js` 注册六条路由（需要 `webServer` 服务，非 web 环境自动跳过；全部要求自定义守卫头 `x-dsh-virtual-desktop: 1` + 本机回环来源）：
  - `GET /__dsh/virtual-desktop/status`：返回 `{ ok, desktopName, lastActivityAt, lastMethod, idleMs, active, activeIdleMs, takeoverActive }`，`active` = 最近 60 秒内有 CUA 操作；带 `?takeover=1` 时续租人工接管；
  - `GET /__dsh/virtual-desktop/snapshot`：调用 `captureDesktopSnapshot()`（包装器 `--desktop-snapshot 1280`），返回 `{ ok, mimeType, pixelWidth, pixelHeight, screenWidth, screenHeight, screenLeft, screenTop, windows:[{windowId,title,className,x,y,width,height}], data(base64), capturedAt }`；抓图**单飞**（并发请求复用同一个 Promise）；`screenLeft/screenTop` 是虚拟屏幕原点（多显示器时可能为负），用于把画布坐标换算回物理屏幕坐标；
  - `POST /__dsh/virtual-desktop/takeover`：`{ active: true|false }`，开启/退出人工接管，返回 `{ ok, takeoverActive, desktopName }`；
  - `POST /__dsh/virtual-desktop/input`：人工接管输入命令（`click` / `wheel` / `drag` / `text` / `key`，白名单字段校验后交给 `lib/input-worker.js`）；未接管或租约过期时同样返回 `{ ok:false, error }`，执行失败原因也放在 `{ ok:false, error }`；
  - `POST /__dsh/virtual-desktop/launch`：手动启动应用，`{ preset: 'chrome'|'edge'|'notepad' }` 由宿主解析本机安装路径（浏览器预设自动追加独立 `--user-data-dir`、`--no-first-run`、`--new-window`），或 `{ executablePath, arguments: string[] }`（要求绝对路径、参数最多 64 个、单个 ≤4096 字符），校验后交给 `launchVirtualDesktopApplication()`（包装器 `--launch`）返回 `{ ok, pid, desktop, executablePath, preset }`；失败返回 `{ ok:false, error }`；
  - `POST /__dsh/virtual-desktop/pick-executable`：调用包装器 `--pick-exe` 在主桌面弹出系统文件选择框（`OpenFileDialog`，过滤 `.exe` 与所有文件，透明置顶 owner 窗体保证置顶），返回 `{ ok:true, path }`（选中路径）或 `{ ok:false, cancelled:true }`（用户取消）；同一时间只弹一个对话框（单飞，并发请求复用同一个 Promise），超时 5 分钟。
- 活动记录与接管在 `lib/windows-runtime.js`：通道收到带 `method` 的 CUA 请求时，排除 `ACTIVITY_IGNORED_METHODS`（`getCapabilities` / `listApps` / `findApps` / `permissionStatus` / `getHeldInputs` / `releaseHeldInputs` 这些探测类）后调用 `markActivity()` 更新 `lastActivityAt/lastMethod`；运行时有 `setTakeover(active)` / `touchTakeover()` / `isTakeoverActive()`（10 秒租约，过期自动释放），接管激活时通道层对非探测 CUA 请求直接回 `PERMISSION_DENIED` 错误帧。
- 输入进程 `lib/input-worker.js`：`VirtualDesktopInputWorker` 用 `ctx.subprocess.spawn` 启动 `VdHelperWrapper.exe --input-serve`（env 仅显式传 `DSH_VD_DESKTOP_NAME`），请求/响应走制表符分隔行协议（`id\taction\targs...` → `id\tok` 或 `id\terror\tmessage`）；宿主侧串行队列保证命令顺序，单条超时 15 秒，进程退出后下一次请求自动重启，插件卸载时 `ctx.effect` 清理并退出接管。
- 客户端 `lib/client.js`：原生 DOM 浮动面板（`#dsh-vd-preview-panel`）与右下角常驻按钮（`#dsh-vd-preview-open`），通过 `dsh.client` 声明加载；轮询 `status` 决定自动弹出/收起与接管租约续期，面板可见时顺序拉取 `snapshot` 并把 `data` 写入 `<img>` 的 `data:image/png;base64,...`；接管时在画面上捕获 `pointerdown/move/up`、`contextmenu`、`wheel`，并用 1×1 透明 `textarea` 捕获文本与按键（支持输入法 `compositionend`），按快照的 `screenLeft/screenTop/screenWidth/screenHeight` 把画布坐标换算为物理屏幕坐标后发给 `/input`；标题栏「启动」按钮展开 `.vd-launch-bar`（三个快捷预设按钮 + 路径/参数输入框 + 启动/取消，Enter 提交、Esc 取消，参数文本支持引号包裹空格），调用 `/launch`，成功后收起并提示 `已启动: 名称`，失败保留并显示原因；路径输入框右侧「浏览…」按钮调用 `/pick-executable` 选择 exe，路径与参数变化时保存到 `localStorage`（`dsh-vd-launch-v1`），下次打开/刷新自动回填；面板隐藏时自动收起启动栏。语言按 `<html lang>` 实时解析并监听 `dsh-i18n-change`，同时在状态轮询中比对 `state.appliedLanguage` 兜底刷新文案（避免 buildUI 早于宿主设置 `<html lang>` 而错过事件、导致标题/按钮停在英文）。样式上接管激活按钮与启动确认按钮使用固定蓝底 `#2d6cdf` + 白字（不跟随主题 `--dsw-alias-button-primary-fill`，该变量在部分主题下为浅色，配白字会不可见）。
- 包装器 `--desktop-snapshot`：与 `--screenshot` 同理，跨桌面不能直接枚举窗口，所以在隐藏桌面上下文重启自身 `--desktop-snapshot-here <最大宽度> <临时JSON文件>`；子进程 `EnumWindows` 枚举**当前隐藏桌面**的可见顶层窗口（过滤过小窗口与 `Progman`/`WorkerW`/`Shell_TrayWnd`/`UAC_InputIndicatorOverlayWnd` 等系统外壳/叠加层），按 z 序自底向上用 `PrintWindow` 画到 `Format32bppRgb` 画布（不带 alpha，避免 PrintWindow 不写 alpha 导致合成透明）并按屏幕比例缩放；返回窗口清单与 PNG base64。多显示器时按虚拟屏幕区域（`SM_XVIRTUALSCREEN` 等）合成为一张图。
- 包装器输入模式：`--input-serve` 在父进程里先以隐藏桌面为 `lpDesktop` 启动自身 `--input-here` 子进程（继承 stdin/stdout/stderr），然后转发制表符行协议并回传结果；`--input-here` 在隐藏桌面上下文内用 `WindowFromPoint` 命中目标深层窗口、`GetAncestor(GA_ROOT)` 取顶层窗口、`ScreenToClient` 换算客户区坐标，`AttachThreadInput + SetForegroundWindow/SetFocus` 设定焦点后，用 `PostMessageW` 发送鼠标移动/按下/抬起/双击、右键/中键、`WM_MOUSEWHEEL`（lParam 用屏幕坐标）、`WM_CHAR`（文本）、`WM_KEYDOWN/WM_KEYUP`（带扫描码）；所有输入消息统一经 `PostInputMessageOrThrow` 发送并检查返回值，`PostMessageW` 失败时返回明确错误（Win32 错误 1816 提示目标窗口卡死、消息队列已满），不再静默报成功；并记录最近命中的目标窗口与坐标供后续 `text` / `key` 使用。`click` 支持 `button/clickCount/modifiers`，`drag` 分 12 步移动，`key` 支持常用命名键与单字符。点击前先用 `WM_NCHITTEST` 判断命中区域：标题栏系统按钮（`HTMINBUTTON`/`HTMAXBUTTON`/`HTCLOSE`/`HTHELP`）改为投递对应 `WM_SYSCOMMAND`（`SC_MINIMIZE`/`SC_MAXIMIZE` 或已最大化时 `SC_RESTORE`/`SC_CLOSE`/`SC_CONTEXTHELP`），`HTCAPTION` 只激活窗口，其它区域才发送客户区鼠标消息；焦点只在操作前切换一次，避免标题栏激活态闪烁。

## 已知限制（隐藏桌面的客观限制，已在系统提示词中告知模型）

1. **`paste` / `scroll` / `launchApp` 三个方法不可用**，直接返回 `UNSUPPORTED`：
   - `paste`：官方 helper 在隐藏桌面会永久阻塞（超过 15 秒超时），无法可靠使用 → 用 `setValue` / `typeText` 输入；
   - `scroll`：官方 helper 没有不走系统输入的滚动路径，且要求新鲜观察 → 用点击 / 键盘翻页 / `setValue` 替代；
   - `launchApp`：经 Explorer 启动的应用会落回主桌面 → 改用 `virtual_desktop_launch`。
2. **截图由 PrintWindow 兜底**：官方 helper 的 `screenshot` 在隐藏桌面始终报 `WINDOW_CHANGED: The window has no usable capture size`，
   本插件在通道层改为调用包装器 `VdHelperWrapper.exe --screenshot <窗口句柄>`，在隐藏桌面上下文里用 `PrintWindow` 抓图后按官方格式返回。
   - `bounds` 来自 `GetWindowRect`，与官方 helper 的 DWM 扩展帧 `bounds` 可能有十几像素的边界差，**坐标映射请以截图返回的 `bounds` 为准**；
   - 目标应用若不是 DPI 感知的，PrintWindow 抓到的内容可能未按系统缩放（截图有白边），属已知现象；
   - 包装器已设为 DPI 感知（物理像素）。
3. **旧式 Win32 原生 EDIT 控件的 UIA 读取可能失败**：非空文本的传统 EDIT 控件，其 .NET UIA 代理在取文本时会用 `SendInput` 设置焦点，
   而 `SendInput` 在非活动桌面不可用 → `getState` 返回 `NATIVE_OPERATION (0x80131509)`。
   Chrome / Electron 等自带 UIA 提供方的现代应用正常；空 EDIT（例如字符映射表）正常。
4. **桌面无窗口时 `listApps` 会报 `APP_DISCOVERY_FAILED`**：先用 `virtual_desktop_launch` 启动应用，待窗口出现后再列举。
5. **应用随服务生命周期回收**：包装器用命名 Job 对象绑定隐藏桌面内启动的应用，helper 随 DSH 服务退出时应用一并结束；
   每次服务重启隐藏桌面都是全新的。
6. **不能手动强杀 helper**：官方 helper 有一个跨进程共享的桌面服务（以 `CREATE_BREAKAWAY_FROM_JOB` 启动并加入宿主生命周期 Job）。
   如果另一个 DSH 服务/宿主还占着旧共享服务，或曾手动杀过 helper，新 helper 可能报
   `The Windows desktop service could not join the Host lifetime Job (Win32 error 5)`。处置：停掉占用方的 DSH 服务（启动器「停止服务」）后重新启动即可，不要手动杀 helper。
7. 复制粘贴、滚动、多显示器等高级交互不在可用子集内；本插件交付的是「截图 + UIA + 窗口消息点击/按键/输入 + 启动应用」的可用子集（人工接管另补了鼠标拖动与滚轮，见第 9 条）。
8. **预览小窗的限制**：预览是 `PrintWindow` 逐窗口合成的静态画面（约 1–2 帧/秒），不是 15fps 的实时视频；非 DPI 感知应用的窗口在合成图里可能略模糊（按比例缩放）；鼠标指针与硬件光标不会出现在合成画面中；最小化窗口不会出现在画面上；隐藏桌面里带透明/异形特效的窗口合成后可能带黑色背景；页面未打开或切到后台时不会抓图。
9. **人工接管的限制**：
   - 输入基于隐藏桌面窗口消息（`PostMessage`），**组合快捷键（如 `Ctrl+A` 全选、`Ctrl+C/V`）在 Chromium 中不生效**（Chromium 检查异步键盘状态，窗口消息只带单次修饰键）；
   - 个别直接读硬件输入（Raw Input / DirectInput）或自绘界面的应用可能不响应窗口消息；`drag` 仅支持左键；不支持滚轮横向滚动；
   - 如果某个窗口已经卡死、消息队列已满，Windows 会拒绝新的 `PostMessageW`（Win32 错误 1816）。此时继续点标题栏按钮只会看到高亮/残留状态，不会有实际动作；插件会把失败显示在预览底部，需要**重新打开该应用**后再接管，已卡死的旧窗口不能靠重复点击恢复；
   - 接管依赖 10 秒租约：预览页面关闭、切到后台（`visibilitychange` 隐藏）或网络中断超过租约时间后自动退出接管并恢复 AI；接管期间预览画面仍按 1–2 帧/秒刷新，可能有轻微延迟；
   - 接管与快照共用隐藏桌面窗口，输入命令在宿主侧串行执行（单条超时 15 秒），快速连续点击时按队列顺序生效。
10. **手动启动的限制**：快捷预设依赖本机默认安装路径（Chrome / Edge / 记事本），找不到时请改为填写可执行文件绝对路径；浏览器预设使用隐藏桌面专用用户数据目录，不共享主桌面浏览器的登录态、书签与扩展；Win11 新版记事本等单实例应用重复启动可能复用已有窗口；手动启动的应用同样挂在隐藏桌面命名 Job 上随服务回收，服务重启后隐藏桌面清空；启动失败原因显示在预览底部约 4 秒；「浏览…」按钮弹出的系统文件对话框显示在主桌面（属于正常现象），需要服务运行在有图形界面的用户会话中，无 GUI 会话下会超时或失败。

## 机制（维护必读）

```
DSH 服务（launcher.py 注入 DSH_VD_* 环境变量）
  └─ 插件 lib/index.js：installCua(...自定义 provider...)
       └─ lib/windows-runtime.js（仿官方 WindowsNativeRuntime）
            └─ spawn bin/VdHelperWrapper.exe --serve --runtime-key <sha256(真实 helper)> ...
                 └─ 创建/打开隐藏桌面 DSH-VirtualDesktop，以 lpDesktop=WinSta0\<name> 启动真实 helper
真实 helper（@deepseek-ai/dsh-cua-windows/native/bin/win-x64/dsh-cua-windows.exe）
  └─ 在隐藏桌面内完成 UIA / 点击 / 按键 / 输入
```

- **`cordis.patch.yml`**：`cua-windows` 设 `disabled: true`，`cua-runtime` 组 `insert` 一行本插件（`inject: [cuaEnabled]`、`config.agentPreset: ptc`）。
  官方 `@deepseek-ai/dsh-computer-use` 的注册表同一时间只允许一个 CUA 提供方，所以必须这样禁用官方行再插入自己的行。
- **为什么不直接覆盖官方 `cua-windows.helperPath`**：官方 runtime 启动 helper 时会用 `helperPath` 指向的文件计算 sha256 作为 `--runtime-key`，
  真实 helper 会校验自身哈希，指向包装器必然握手失败（`NATIVE_STARTUP: The helper executable changed before startup`）。
  因此本插件自建 runtime，`--runtime-key` 一律用**真实 helper 文件**的 sha256。
- **`lib/windows-runtime.js`**：改写自官方编译后的 Windows native runtime（MIT），保留相同的 JSONL 协议与握手校验，差异点：
  - 启动 `VdHelperWrapper.exe --serve`，并通过 `env` 显式传 `DSH_VD_REAL_HELPER` / `DSH_VD_DESKTOP_NAME`（DSH 的子进程环境会清洗 `DSH_*` 变量，不能依赖继承）；
  - 通道层拦截 `paste` / `scroll` / `launchApp` 为 `UNSUPPORTED`；
  - 拦截 `screenshot` 的失败错误，调用包装器 `--screenshot` 兜底并转成官方 `NativeScreenshotResult` 结构；
  - 记录 CUA 活动（`markActivity`，排除探测类方法 `ACTIVITY_IGNORED_METHODS`）与人工接管状态（`setTakeover/touchTakeover/isTakeoverActive`，`TAKEOVER_LEASE_MS = 10000`）；接管激活时对非探测请求本地回 `PERMISSION_DENIED` 错误帧；
  - 导出 `captureDesktopSnapshot(wrapperPath, desktopName, maxWidth)` 调用包装器 `--desktop-snapshot` 生成预览快照。
- **`lib/index.js`**：`apply` 创建 `VirtualDesktopInputWorker`，`installPreviewRoutes` 注册 status / snapshot / takeover / input 路由（`MAX_INPUT_BODY_BYTES`、坐标范围与字段白名单校验），`ctx.effect` 在卸载时退出接管并 `dispose()` 输入进程。
- **`lib/input-worker.js`**：输入子进程管理与串行队列（见上文「输入进程」）。
- **`src/VdHelperWrapper.cs` / `bin/VdHelperWrapper.exe`**（.NET Framework 4.8，C#，无 `var`）：
  - `--serve`：`CreateDesktopW`（权限 `0x000F01FF`，已存在则 `OpenDesktopW`）→ 创建命名 Job `Local\DSH-VirtualDesktop-<名称>`（`KILL_ON_JOB_CLOSE | BREAKAWAY_OK`）→ 绑定真实 helper → 以 `STARTUPINFO.lpDesktop = WinSta0\<桌面名>`、继承标准输入输出启动真实 helper，并镜像其退出码；
  - `--launch <exe> [args...]`：在隐藏桌面以 `CREATE_SUSPENDED` 启动应用，加入命名 Job（Job 不存在则不创建，避免包装器退出时误杀应用）后恢复线程，输出 JSON `{"ok":true,"pid":...,"desktop":"..."}`；
  - `--screenshot <hwnd>`：主桌面上下文里对另一桌面窗口调用 `IsWindow/GetWindowRect` 会报 1400，因此以隐藏桌面为 `lpDesktop` 再启动自身 `--screenshot-here <hwnd> <临时文件>` 子进程，在隐藏桌面上下文里 `PrintWindow`（先 `PW_RENDERFULLCONTENT=2`，失败退 0）抓 PNG，父进程读回并打印 JSON；
  - `--desktop-snapshot [最大宽度]`：同样以隐藏桌面为 `lpDesktop` 启动自身 `--desktop-snapshot-here` 子进程，枚举隐藏桌面可见顶层窗口并用 `PrintWindow` 合成整张虚拟桌面 PNG（供预览小窗使用），输出与 `--screenshot` 类似的单行 JSON（含 `screenLeft/screenTop`、`windows` 清单与 `data` base64）；
  - `--input-serve` / `--input-here`：人工接管输入转发，父进程以隐藏桌面启动子进程并转发制表符行协议，子进程在隐藏桌面上下文内用窗口消息注入鼠标/键盘（见上文「包装器输入模式」）；
  - `--pick-exe`：在独立 STA 线程弹出系统 `OpenFileDialog`（主桌面可见，以 1×1 透明置顶 `Form` 作 owner 保证对话框显示在最前），输出单行 JSON `{ok:true,path}` 或 `{ok:false,cancelled:true}` 供预览小窗「浏览…」按钮使用；需要编译器引用 `System.Windows.Forms.dll`；
  - 环境变量：`DSH_VD_REAL_HELPER`（真实 helper 路径）、`DSH_VD_DESKTOP_NAME`（桌面名）。
- **同步提醒**：`bin/VdHelperWrapper.exe` 与 `lib/*.js` 改动后需同步到运行副本并重启服务；服务运行中包装器 exe 被占用，需先停止服务再覆盖（见「重建包装器」）。
- **`launcher.py` `virtual_desktop_env()`**：启动服务时查找包装器（优先运行副本，回退 `plugins/dsh-virtual-desktop/bin/`）与真实 helper，
  设置 `DSH_VD_HELPER_WRAPPER` / `DSH_VD_REAL_HELPER` / `DSH_VD_DESKTOP_NAME`；缺任一文件时只警告、不注入，插件按配置继续探测。
- **日志**：真实 helper 在自身同目录写 `dsh-cua-windows.log`，排查握手/桌面问题时先看它。

## 重建包装器

修改 `src/VdHelperWrapper.cs` 后执行（纯 ASCII + CRLF 批处理，用系统自带的 .NET Framework 编译器，无需装 SDK）：

```
build_helper.bat
```

产物覆盖 `bin/VdHelperWrapper.exe`，然后重启服务生效。**注意**：服务运行中时包装器 exe 被正在运行的 helper 进程占用，直接覆盖会报 `CS0016` 无法写入；请先停止服务（启动器「停止服务」或 `launcher.py --stop`）再编译。插件源码改动需同步到运行副本
（打开插件管理 / 一键更新内置插件 / 重启启动器自动同步），并在服务重启后验证。
