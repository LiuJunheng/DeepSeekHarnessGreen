# dsh-virtual-desktop · 虚拟桌面 CUA（测试功能）

> **测试功能（实验性）**：仍在持续完善，部分能力存在客观限制（`paste` / `scroll` / `launchApp` 拦截、组合快捷键、抓图帧率等，见「已知限制」），不建议依赖它完成不可中断的关键操作。

把官方「自动电脑操作」（Computer Use / CUA）的 Windows 辅助程序放到一个**独立的隐藏桌面**里运行：模型打开并操作的浏览器 / 应用只出现在隐藏桌面上，**不会弹到主桌面、不会抢焦点、不会动你的键盘和鼠标**；截图、读取控件树（UIA）、点击、输入等操作照常进行。

本插件由「绿色版整合」项目内置，不修改任何官方文件，**默认停用**（试验测试版目前不稳定，`package.json` 标了 `launcher.defaultDisabled: true`，需在插件管理手动启用）。虚拟桌面名称默认 `DSH-VirtualDesktop`，可通过环境变量 `DSH_VD_DESKTOP_NAME` 修改（启动器注入）。

## 开关方式（插件启停即开关）

| 插件状态 | 生效的 CUA 提供方 | 行为 |
|---|---|---|
| **启用**（需在插件管理手动开启） | `dsh-virtual-desktop`（本插件） | 官方 helper 包装后跑在隐藏桌面，主桌面不受干扰 |
| **停用**（默认） | 官方 `@deepseek-ai/dsh-cua-windows` | 完全恢复官方主桌面 CUA，与未装本插件时一致 |

原理：`cordis.patch.yml` 只在插件启用时参与配置组合——把官方 `cua-windows` 行设为 `disabled: true`，并把 `cua-virtual-desktop` 插入官方 `cua-runtime` 组（同样受 `ui-cua` 的「自动电脑操作」总开关控制）；停用时 patch 不生效，官方行原样保留。修改后需**重启服务**生效。

默认停用的落实方式：插件 `package.json` 标了 `launcher.defaultDisabled: true`，安装时自动写入 profile 的 `dsh.profile.disabled`；已装过的用户升级同步 `package.json` 时，若之前未带该标记，会被一次性移入停用列表，之后在插件管理里手动启用即可，不会被反复停用。

## 使用说明（给模型的行为约定）

> 使用前需先在「插件管理」启用本插件并重启服务；停用状态下官方 CUA 仍运行在主桌面。

- 隐藏桌面是全新会话，里面**一开始没有窗口**。要让模型操作某个应用，先调用本插件工具：

  | 工具 | 参数 | 说明 |
  |---|---|---|
  | `virtual_desktop_launch` | `executablePath`（必填）、`arguments`（可选字符串数组） | 在隐藏桌面里启动应用，返回 `{ ok, pid, desktop, executablePath, compatibilityProfile }` |

  然后即可用官方 CUA 工具（`listApps` / `getApp` / `getState` / `screenshot` / `click` / `typeText` 等）操作它。
- 直接使用官方 CUA 的「启动应用」类动作不可用（见已知限制），一律走 `virtual_desktop_launch` 或预览小窗的「启动」栏。

## 功能说明

### 预览小窗（WebUI 浮动预览）

WebUI 页面右下角提供常驻「虚拟桌面」胶囊按钮和可拖动/可缩放的浮动小窗，实时显示隐藏桌面所有可见窗口的合成画面，用于观察模型操作或切到人工接管亲自操作。

- **打开 / 收起**：短按右下角按钮手动打开预览并保持（空闲不自动收起），点 `×` 关闭；按钮支持按住约 200 ms 拖动，位置与面板位置/宽度记忆在 `localStorage`（`dsh-vd-preview-v1`），窗口缩放时夹回视口。CUA 活动期间预览会自动弹出并持续抓图。
- **自动弹出 / 收起**：通道层收到任意 CUA 操作调用就刷新活动时间（`getCapabilities` / `listApps` / `findApps` / `permissionStatus` / `getHeldInputs` / `releaseHeldInputs` 这类纯探测请求不计入）；最近 60 秒有操作时自动显示，超过 60 秒无操作自动收起。手动打开或接管中的预览不会被自动收起；关闭时若本轮 CUA 仍在活动，则本轮活动期间不再自动弹出。
- **抓图与坐标**：包装器在隐藏桌面上下文枚举可见顶层窗口（排除系统外壳/叠加层，过滤过小窗口与已最小化窗口），按 z 序用 `PrintWindow` 合成到 `Format32bppRgb` 画布并输出 1280 px 宽 PNG（约 1–2 帧/秒，单帧约 0.5 秒）。有可见窗口时画布裁剪为所有可见窗口的并集包围盒（与虚拟屏幕求交；无窗口或区域过小时回退整张虚拟屏幕），`captureRegion` 为 `windows` 或 `virtual-screen`；`screenLeft/Top/Width/Height` 表示当前捕获区域（与 `pixelWidth/pixelHeight` 同比例），`virtualScreen*` 保留裁剪前虚拟屏幕范围。面板隐藏时只轮询轻量 `status`，页面切到后台时暂停抓图。
- **全黑提示（OpenGL / 硬件渲染）**：隐藏桌面不是活动桌面，DWM 不为 OpenGL / Direct3D9 等 GPU 表面提供重定向内容，`PrintWindow` 只能抓到标题栏与边框、客户区全黑。快照会检测客户区纯黑（≥64×64、RGB 均 ≤4）的窗口并通过 `blankClientWindows` 返回，预览在画面与底栏之间显示琥珀色提示条，建议改用 Direct3D 11 渲染或关闭硬件加速。
- **已最小化窗口恢复条**：快照把可见、`IsIconic`、有标题且非排除类名的窗口收集到 `minimizedWindows`（不参与合成与裁剪），预览下方显示「已最小化: 窗口名 [恢复]」恢复条；接管中点击发 `{ action:"restore", windowId }`，包装器投递 `WM_SYSCOMMAND / SC_RESTORE` 还原窗口，非接管时提示先开启接管。
- **仅本机可用**：预览/输入/启动等路由只允许 TCP 回环来源（127.0.0.1 / ::1）+ 自定义守卫头 `x-dsh-virtual-desktop: 1`；局域网设备页面不启用预览（403），避免画面泄漏。
- **多语言**：标题、按钮、提示与错误文案跟随 DSH 界面语言（中/英）实时切换。

### 手动启动应用

- 预览标题栏「启动」按钮展开启动栏：快捷启动 Chrome / Edge / 记事本，或填写可执行文件绝对路径与可选参数（Enter 提交、Esc 取消，支持引号包裹含空格参数）；「浏览…」调用宿主文件选择框（包装器 `--pick-exe` 在主桌面弹出系统对话框）选择 `.exe`。上次路径与参数保存在 `localStorage`（`dsh-vd-launch-v1`）。
- 启动由宿主调用包装器 `--launch` 在隐藏桌面拉起并挂到现有命名 Job，AI 尚未启动应用时也可用；成功后提示「已启动: 名称」并收起启动栏，失败保留启动栏并显示原因。空桌面时底栏提示可手动启动。
- 浏览器预设自动追加独立 `--user-data-dir`（`runtime/tmp/vd-browser-profile-chrome|edge`）、`--no-first-run`、`--no-default-browser-check`、`--new-window`，避免与主桌面已运行的浏览器共享进程导致窗口开回主桌面。

### PPSSPP 兼容启动（自动附加 Direct3D 11）

PPSSPP 便携版默认 `GraphicsBackend = 0 (OPENGL)`，隐藏桌面预览只能抓到黑屏。手动 `/launch` 与 AI 的 `virtual_desktop_launch` 共用 `launchVirtualDesktopApplication()`，启动 PPSSPP（`PPSSPPWindows64.exe` / `PPSSPPWindows.exe` / `PPSSPPWindowsARM64.exe`）时自动准备兼容配置：把同级 `memstick/PSP/SYSTEM/ppsspp.ini` 复制到 `runtime/tmp/vd-compat/ppsspp-direct3d11.ini`，并附加 `--config=<该副本> --graphics=directx11`，使 PPSSPP 在隐藏桌面用 Direct3D 11 渲染，同时**不修改用户原 `ppsspp.ini`**。用户已显式传入 `--graphics` / `--config` / `--appendconfig`，或原配置已是 Direct3D 11 时不覆盖；应用兼容配置时响应带 `compatibilityProfile: "ppsspp-direct3d11"`，启动提示追加「（已附加 Direct3D 11 兼容配置）」。

> 注意：**不要用 `--appendconfig=` 或单独 `--graphics=directx11` 测试**，PPSSPP 会把覆盖后的 `GraphicsBackend` 写回原 `ppsspp.ini`；只有 `--config=<副本>` 能把读写都重定向到临时副本。

### 人工接管（接管模式）

预览标题栏「接管」按钮可让用户亲自操作隐藏桌面：

- **进入 / 退出**：点「接管」→ 宿主切到人工接管状态，按钮高亮为「退出接管」，底部提示「人工接管中：AI 已暂停，点击画面并直接输入」。接管带 10 秒租约，客户端轮询 `/status?takeover=1` 自动续租；再次点击、关闭预览、页面隐藏/关闭或租约过期后自动退出并恢复 AI。
- **接管期间暂停 AI**：通道层拒绝 AI 发来的非探测类 CUA 请求（返回 `PERMISSION_DENIED`），探测类请求仍放行，避免 AI 与用户同时操作互相打架。
- **鼠标**：预览画面上左键单击 = 点击该位置；按住拖动超过 5px = 左键拖动；右键 = 右键点击；滚轮 = 上下滚动。画布坐标按快照的捕获区域换算回物理屏幕坐标后交给隐藏桌面输入进程。
- **键盘**：点击画面后可直接打字（支持中文输入法合成文本，经隐藏 `textarea` 捕获 `input`/`compositionend` 整段转发）；`Backspace` / `Tab` / `Enter` / `Esc` / `Delete` / 方向键 / `Home` / `End` / `PageUp` / `PageDown` / `Insert` / `F1–F12` 作为按键转发；带 `Ctrl` / `Shift` / `Alt` 的单字符组合键也会尝试转发。
- **输入进程**：首次收到输入命令时启动 `VdHelperWrapper.exe --input-serve` 常驻父进程，父进程以隐藏桌面为 `lpDesktop` 启动自身 `--input-here` 子进程（继承 stdin/stdout，制表符行协议 `id\taction\targs...` → `id\tok` / `id\terror\tmessage`，支持 `click` / `wheel` / `drag` / `text` / `key` / `restore` / `ping`）。宿主侧串行队列保证输入顺序，单条超时 15 秒，进程异常退出后下一次输入自动重启。子进程在隐藏桌面上下文内用 `WindowFromPoint` 命中窗口、`ScreenToClient` 换算坐标，用 `PostMessageW` 发送鼠标/键盘消息；所有输入经 `PostInputMessageOrThrow` 检查返回值，失败时返回明确错误（如 Win32 错误 1816 提示目标窗口消息队列已满/卡死），不会把失败当成功。
- **焦点处理**：需要切换焦点时用 `AttachThreadInput + SetForegroundWindow/SetFocus`（只影响隐藏桌面），但先用 `GetGUIThreadInfo(目标线程)` 判断目标窗口或根后代是否已激活/聚焦，已激活则直接跳过；点击/拖动只在操作前必要时切换一次，避免标题栏激活态闪烁和抢走被点击控件的焦点。
- **标题栏系统按钮**：点击前先用 `SendMessageTimeoutW(WM_NCHITTEST)` 判断命中区域。非客户区的 `HTMINBUTTON(8)` / `HTMAXBUTTON(9)` / `HTCLOSE(20)` / `HTHELP(21)` 不发送客户区鼠标消息，而是投递对应 `WM_SYSCOMMAND`（`SC_MINIMIZE` / `SC_MAXIMIZE`（已最大化时发 `SC_RESTORE`）/ `SC_CLOSE` / `SC_CONTEXTHELP`）；`HTCAPTION(2)` 只激活窗口。命中区随 DPI/主题/窗口大小变化，始终以 `WM_NCHITTEST` 为准。
- **最小化恢复**：最小化后窗口在隐藏桌面变为 `IsIconic=true` 的角落小图标（进程仍存活），由快照 `minimizedWindows` 与预览恢复条找回；恢复动作 `restore` 投递 `WM_SYSCOMMAND / SC_RESTORE`。最大化/还原正常（`SC_MAXIMIZE` / `SC_RESTORE`）。
- **原生菜单（通用 Win32 菜单支持）**：标准 `HMENU` 菜单栏与 `#32768` 弹出菜单（适用于 PPSSPP、经典记事本、7-Zip、MFC/Delphi/Win32 SDK 等桌面应用，不针对某个应用写死）都能在接管模式里直接点击。
  - 菜单栏在 `WM_NCHITTEST` 中是 `HTMENU(5)`，不在客户区；点击时用 `GetMenuItemRect` 定位顶级项：该顶级项的 `&` 助记字符在所有顶级项中唯一时，用 `WM_SYSCOMMAND / SC_KEYMENU` + 助记字符打开下拉菜单；无 `&` 助记符、助记符重复（如两个顶级菜单都用 `&T`）或打开失败时，自动回退为菜单栏键盘导航（`SC_KEYMENU` lParam=0 进入菜单栏模式 → 向右键移动并轮询 `GetMenuState` 的 `MFS_HILITE` 确认高亮 → 向下键展开）。再次点击同一顶级项关闭，点击另一顶级项直接切换，点击菜单外区域收起菜单并忽略这次点击。
  - 下拉菜单与右键上下文菜单（应用用 `TrackPopupMenu` 弹出的 `#32768`）：用 `MN_GETHMENU` 取弹出菜单句柄、`GetMenuItemRect` 定位点击项，再向 `#32768` 投递方向键把高亮移到目标项后按回车激活；带子菜单的项按向右键展开子菜单。禁用项与分隔符点击无反应且菜单保持打开；子菜单展开后继续点击子菜单项即可。
  - 关闭已打开菜单用 `WM_CANCELMODE` 投递给 `#32768` 的所有者窗口（取不到所有者或未响应时向回退窗口补发）；**不要对 `#32768` 发 ESC**，否则所有者窗口菜单模态残留，后续 `SC_KEYMENU` 无法再打开菜单。
  - 菜单弹出后 `#32768` 是可见顶层窗口，会自动纳入快照合成与裁剪。
- **已知输入限制**：输入基于窗口消息（`PostMessage`），不依赖系统输入，因此不会动主桌面键鼠；实测 Chrome 的点击/输入框、中文文本输入、`Backspace`、滚轮、拖动正常；**部分浏览器组合快捷键（如 `Ctrl+A` 全选）在 Chromium 中不生效**（Chromium 处理快捷键时检查异步键盘状态，窗口消息只带单次按键修饰），需要在页面里用鼠标选择或换用菜单；个别自绘/直接读取硬件输入（Raw Input / DirectInput）的应用可能不响应窗口消息；`drag` 仅支持左键，不支持横向滚动；下拉菜单项基于方向键导航，菜单项较多时单次点击可能耗时数百毫秒（仍在 15 秒超时内）。

### 虚拟显示器与独立虚拟屏兼容

同会话虚拟显示器（IddCx 驱动，如 Parsec VDD / virtual-display-rs）与当前隐藏桌面实现没有直接 API 冲突，但**不能**当作隐藏桌面的升级方案：

- 不能解决 GPU 黑屏：虚拟显示器只给当前活动桌面增加显示器，隐藏桌面仍是非活动桌面，DWM/WGC 依然抓不到 OpenGL / Direct3D9 表面；
- 共享会话显示拓扑：虚拟显示器会扩大 `SM_*VIRTUALSCREEN`，已通过窗口包围盒裁剪、`virtualScreen*` 诊断字段与 `--pick-exe` 跟随鼠标所在显示器适配（`virtualLikely` 仅诊断，不参与行为分支）；
- 把应用放到虚拟显示器所在的活动桌面会与用户共享焦点 / Alt+Tab / 剪贴板，`SendInput` 也会影响物理键鼠，违背隔离目标；
- IddCx 驱动需管理员安装与签名，不符合当前「不装驱动、不改系统」的纯绿色约束。

`DSH_VD_BACKEND` / 插件配置 `backend` 已预留 `rdp-session` / `virtual-display` 后端描述与能力上报，当前仅 `hidden-desktop` 实现，其余回退隐藏桌面并在 `/status` 的 `reason` 说明。未来真正独立虚拟屏需放宽约束走 RDP 回环独立会话（Windows Pro/Enterprise）或虚拟机；本机只读探测为 Windows 10 家庭中文版，无 RDP 主机监听、无 Hyper-V/Sandbox、无 VirtualBox/VMware，纯绿色无驱动前提下无法创建独立虚拟屏。

## 已知限制

1. **`paste` / `scroll` / `launchApp` 三个方法不可用**，通道层直接返回 `UNSUPPORTED`：`paste` 在隐藏桌面会永久阻塞；`scroll` 无消息路径；`launchApp` 经 Explorer 会落回主桌面（改用 `virtual_desktop_launch`）。
2. **截图由 PrintWindow 兜底**：官方 helper 的 `screenshot` 在隐藏桌面恒报 `WINDOW_CHANGED: The window has no usable capture size`，通道层改用包装器 `--screenshot` 在隐藏桌面上下文 `PrintWindow` 抓图并按官方结构返回。`bounds` 来自 `GetWindowRect`，与官方 DWM 扩展帧 bounds 可能有十几像素差，坐标映射以截图返回的 `bounds` 为准；非 DPI 感知应用的截图可能未按系统缩放（白边）。
3. **旧式 Win32 原生 EDIT 控件 UIA 读取可能失败**：其 .NET UIA 代理取文本时会用 `SendInput` 设焦点，隐藏桌面不可用 → `getState` 返回 `NATIVE_OPERATION (0x80131509)`；Chrome / Electron 等自带 UIA 提供方的现代应用正常，空 EDIT 正常。
4. **桌面无窗口时 `listApps` 报 `APP_DISCOVERY_FAILED`**：先用 `virtual_desktop_launch` 启动应用，待窗口出现后再列举。
5. **应用随服务生命周期回收**：包装器用命名 Job 绑定隐藏桌面内启动的应用，helper 随 DSH 服务退出时应用一并结束；每次服务重启隐藏桌面都是全新的。
6. **不能手动强杀 helper**：官方 helper 有跨进程共享的桌面服务；若另一 DSH 服务/宿主占用旧共享服务或曾手动杀过 helper，新 helper 可能报 `The Windows desktop service could not join the Host lifetime Job (Win32 error 5)`。处置：用启动器停掉占用方 DSH 服务后重新启动，不要手动杀 helper。
7. **预览小窗的限制**：静态合成画面（约 1–2 帧/秒），非实时视频；无鼠标指针与硬件光标；非 DPI 感知应用可能略模糊；透明/异形窗口可能带黑底；最小化窗口不参与合成但出现在恢复条；OpenGL / Direct3D9 客户区全黑并显示琥珀色提示（改用 Direct3D 11 或关闭硬件加速；PPSSPP 便携版由本插件自动附加兼容配置）；有可见窗口时只合成窗口并集包围盒；页面未打开或切后台不抓图。
8. **人工接管的限制**：窗口消息注入限制（见上文）；接管依赖 10 秒租约，页面关闭/切后台/断网超时自动退出；接管与快照共用隐藏桌面，输入命令在宿主侧串行执行（单条超时 15 秒）。
9. **手动启动的限制**：快捷预设依赖本机默认安装路径，找不到时填写绝对路径；浏览器预设使用独立用户数据目录，不共享主桌面登录态/书签/扩展；Win11 新版记事本等单实例应用重复启动可能复用已有窗口；手动启动的应用同样随服务回收；「浏览…」文件对话框显示在主桌面（需有图形界面的用户会话）；PPSSPP 兼容启动依赖同目录 `memstick/PSP/SYSTEM/ppsspp.ini`（非便携布局不会自动附加，仍显示黑屏提示），用户显式传入 `--graphics` / `--config` / `--appendconfig` 时尊重用户参数。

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

- **`cordis.patch.yml`**：`cua-windows` 设 `disabled: true`，`cua-runtime` 组 `insert` 一行本插件（`inject: [cuaEnabled]`、`config.agentPreset: ptc`）。官方 `@deepseek-ai/dsh-computer-use` 注册表同一时间只允许一个 CUA 提供方，所以必须禁用官方行再插入自己的行。
- **不能只覆盖官方 `cua-windows.helperPath`**：官方 runtime 用 `helperPath` 文件计算 sha256 作为 `--runtime-key`，真实 helper 会校验自身哈希，指向包装器必然握手失败（`NATIVE_STARTUP: The helper executable changed before startup`）。因此自建 runtime，`--runtime-key` 一律用**真实 helper 文件**的 sha256。
- **`lib/windows-runtime.js`**：改写自官方编译后的 Windows native runtime（MIT），保留相同 JSONL 协议与握手校验。差异：启动 `VdHelperWrapper.exe --serve` 并通过 `env` 显式传 `DSH_VD_REAL_HELPER` / `DSH_VD_DESKTOP_NAME`（DSH 子进程会清洗 `DSH_*` 变量）；通道层拦截 `paste` / `scroll` / `launchApp` 为 `UNSUPPORTED`；`screenshot` 失败时调包装器 `--screenshot` 兜底并转成官方 `NativeScreenshotResult`；记录 CUA 活动（`markActivity`，排除 `ACTIVITY_IGNORED_METHODS` 探测类方法与 `setTakeover/touchTakeover/isTakeoverActive` 接管状态，10 秒租约；接管激活时对非探测请求本地回 `PERMISSION_DENIED` 错误帧）；导出 `captureDesktopSnapshot(wrapperPath, desktopName, maxWidth)`。
- **`lib/index.js`**：`apply` 解析后端描述符（`lib/backend.js`：`resolveBackend(configuredBackend, environmentBackend)`，配置 `backend` / 环境变量 `DSH_VD_BACKEND` / 默认 `hidden-desktop`，未实现或未知后端回退隐藏桌面并 `ctx.logger.warn`），创建 `VirtualDesktopInputWorker`，`installPreviewRoutes` 注册六条路由（均要求守卫头 + 本机回环来源；`snapshot` / `pick-executable` 单飞；`snapshot` / `input` 失败也以 HTTP 200 + `{ ok:false, error }` 返回）：
  - `GET /__dsh/virtual-desktop/status`：`{ ok, desktopName, lastActivityAt, lastMethod, idleMs, active, activeIdleMs, takeoverActive, backend }`；`active` = 最近 60 秒内有 CUA 操作；带 `?takeover=1` 时续租人工接管；`backend = { id, requestedId, fallback, reason, capabilities:{ gpuCapture, virtualDisplay, snapshotRegionCropping, isolatedInput } }`。
  - `GET /__dsh/virtual-desktop/snapshot`：调用 `captureDesktopSnapshot()`（包装器 `--desktop-snapshot 1280`），返回 `{ ok, mimeType, pixelWidth, pixelHeight, screenWidth, screenHeight, screenLeft, screenTop, captureRegion, virtualScreenWidth, virtualScreenHeight, virtualScreenLeft, virtualScreenTop, sessionId, monitors, virtualDisplayLikely, windows:[{windowId,title,className,x,y,width,height}], minimizedWindows:[{windowId,title,className}], blankClientWindows:[{windowId,title,className}], data(base64), capturedAt }`；`windows` 内坐标始终是虚拟屏幕物理坐标；`monitors` / `sessionId` / `virtualDisplayLikely` 仅诊断。
  - `POST /__dsh/virtual-desktop/takeover`：`{ active: true|false }` → `{ ok, takeoverActive, desktopName }`。
  - `POST /__dsh/virtual-desktop/input`：人工接管输入（`click` / `wheel` / `drag` / `text` / `key` / `restore`，白名单字段校验；`restore` 的 `windowId` 只接受 1–20 位数字；坐标范围 ±32768；文本长度 ≤10000；未接管或租约过期返回 `{ ok:false, error }`）；`MAX_INPUT_BODY_BYTES = 64 * 1024`。
  - `POST /__dsh/virtual-desktop/launch`：`{ preset: 'chrome'|'edge'|'notepad' }` 或 `{ executablePath, arguments: string[] }`（要求绝对路径、参数最多 64 个、单个 ≤4096 字符），经 `launchVirtualDesktopApplication()` 调包装器 `--launch`（内部 `prepareCompatibilityLaunch()` 为 PPSSPP 便携版附加 `--config=<runtime/tmp/vd-compat/ppsspp-direct3d11.ini> --graphics=directx11`），返回 `{ ok, pid, desktop, executablePath, preset, compatibilityProfile }`。
  - `POST /__dsh/virtual-desktop/pick-executable`：调包装器 `--pick-exe` 弹系统 `OpenFileDialog`（单飞、超时 5 分钟），返回 `{ ok:true, path }` 或 `{ ok:false, cancelled:true }`。
  - `ctx.effect` 在插件卸载时退出接管并 `dispose()` 输入进程；`launchVirtualDesktopApplication()` 内先调用 `prepareCompatibilityLaunch()`；`resolveVirtualDesktopTemporaryRoot()` 统一提供 `runtime/tmp` 路径。
- **`lib/backend.js`**：后端描述符与接口预留（`HIDDEN_DESKTOP_BACKEND_ID`、`RESERVED_BACKENDS`、`HIDDEN_DESKTOP_CAPABILITIES`、`resolveBackend()`；文件头注明未来独立虚拟屏后端契约：运行上下文创建/销毁、快照采集、输入转发、应用启动）。
- **在线启用兼容（dsh 0.4.x）**：`apply()` 在 `installCua()` 前调用 `waitForComputerUseProviderReleased(ctx, 15000)` 轮询 `ctx.computerUse.providerName`，等待 HMR 并行卸载的官方 `cua-windows` 释放 `dsh-cua` 注册槽位；否则在线启用会报 `computer use provider "dsh-cua" is already registered` 导致 `cua-virtual-desktop` 激活失败。冷启动无旧提供方时直接跳过等待。
- **`lib/input-worker.js`**：输入子进程管理与串行队列（`VirtualDesktopInputWorker` 用 `ctx.subprocess.spawn` 启动 `--input-serve`，env 仅显式传 `DSH_VD_DESKTOP_NAME`；请求/响应行协议；15 秒超时；异常退出后下次请求自动重启；`dispose()` 清理）。
- **`lib/client.js`**：原生 DOM 浮动面板（`#dsh-vd-preview-panel`）与右下角常驻按钮（`#dsh-vd-preview-open`），通过 `dsh.client` 声明加载（`window.__ModuleLoader__.load` 契约，`exports.apply` 立即建 UI，不依赖 React，仅回环页面启用）。轮询 `status` 决定自动弹出/收起与接管续租，面板可见时顺序拉取 `snapshot` 写入 `<img>`；接管时捕获 `pointerdown/move/up`、`contextmenu`、`wheel`，用 1×1 透明 `textarea` 捕获文本/按键/输入法合成，按快照捕获区域换算物理屏幕坐标发 `/input`；标题栏「启动」按钮展开 `.vd-launch-bar`（预设 + 路径/参数输入 + 启动/取消），调 `/launch`；「浏览…」调 `/pick-executable`；面板隐藏时自动收起启动栏。语言按 `<html lang>` 解析并监听 `dsh-i18n-change`，同时在状态轮询中比对 `state.appliedLanguage` 兜底刷新（避免 `buildUI` 早于宿主设 `<html lang>` 错过事件）。样式备注：接管激活按钮与启动确认按钮固定蓝底 `#2d6cdf` + 白字（不跟随主题 `--dsw-alias-button-primary-fill`，部分主题下该变量为浅色会看不清）；`blankClientWindows` 非空显示 `.vd-notice` 琥珀色提示条；`minimizedWindows` 非空显示 `.vd-minimized` 恢复条（纯 DOM `textContent` 构建，避免标题注入；多个窗口逐个列出，非接管点击提示先开启接管）。
- **`src/VdHelperWrapper.cs` → `bin/VdHelperWrapper.exe`**（.NET Framework 4.8，无 `var`，中文注释，`EnableDpiAwareness()` 设 DPI 感知）：
  - `--serve`：`CreateDesktopW`（权限 `0x000F01FF`，已存在 `ERROR_ALREADY_EXISTS(183)` 时 `OpenDesktopW`）→ 创建命名 Job `Local\DSH-VirtualDesktop-<名称>`（`KILL_ON_JOB_CLOSE | BREAKAWAY_OK`）→ 绑定真实 helper → 以 `STARTUPINFO.lpDesktop = WinSta0\<桌面名>`、继承标准输入输出启动真实 helper，并镜像其退出码。
  - `--launch <exe> [args...]`：在隐藏桌面以 `CREATE_SUSPENDED` 启动应用，加入已存在的命名 Job（Job 不存在则不创建，避免包装器退出时误杀应用）后 `ResumeThread`，输出 `{"ok":true,"pid":...,"desktop":"..."}`。
  - `--screenshot <hwnd>`：跨桌面调用窗口 API 会报 1400，因此以隐藏桌面为 `lpDesktop` 启动自身 `--screenshot-here <hwnd> <临时文件>` 子进程，在隐藏桌面上下文 `PrintWindow`（先 `PW_RENDERFULLCONTENT=2`，失败退 0）抓 PNG，父进程读回并输出 JSON。
  - `--desktop-snapshot [最大宽度]`：以隐藏桌面为 `lpDesktop` 启动自身 `--desktop-snapshot-here` 子进程，枚举隐藏桌面可见顶层窗口并按 z 序 `PrintWindow` 合成 `Format32bppRgb` 画布（捕获区域为窗口并集包围盒或整张虚拟屏幕，`captureRegion`/`screen*`/`virtualScreen*`/`monitors`/`sessionId`/`virtualDisplayLikely`），检测客户区纯黑（`GetClientRect` + `ClientToScreen` 定位，≥64×64 且 RGB≤4）输出 `blankClientWindows`，收集可见且 `IsIconic` 带标题窗口输出 `minimizedWindows`，连同 `windows` 清单与 PNG base64 输出单行 JSON。
  - `--input-serve` / `--input-here`：人工接管输入转发，父进程以隐藏桌面启动子进程并转发制表符行协议；子进程在隐藏桌面上下文内用 `WindowFromPoint` 命中目标窗口、`GetAncestor(GA_ROOT)` 取顶层、`ScreenToClient` 换算客户区坐标、`PostMessageW` 发送鼠标/键盘消息（`WM_MOUSEWHEEL` 的 lParam 用屏幕坐标，文本走 `WM_CHAR`，按键用 `MapVirtualKeyW` 生成扫描码），`restore` 发 `WM_SYSCOMMAND/SC_RESTORE`。点击先用 `WM_NCHITTEST` 判断：非客户区标题栏按钮走 `WM_SYSCOMMAND`，`HTCAPTION` 只激活窗口，其余走客户区消息。原生菜单走独立分支（通用 Win32 菜单）：`#32768` 弹出菜单（含右键上下文菜单）用 `MN_GETHMENU` 取菜单句柄、`GetMenuItemRect` 定位项、`VK_DOWN` 轮询 `GetMenuState(..., MF_BYPOSITION) & MFS_HILITE` 移到目标项后 `VK_RETURN`/`VK_RIGHT` 激活，禁用项/分隔符忽略；菜单栏 `HTMENU` 用 `GetMenuItemRect`/`GetMenuStringW` 定位顶级项，助记字符在所有顶级项中唯一时用 `SC_KEYMENU` + 助记字符（`WaitForPopupMenuHandle` 轮询目标下拉菜单出现），否则/失败时 `OpenMenuBarByNavigation`（`SC_KEYMENU` lParam=0 → `VK_RIGHT` 轮询 `MFS_HILITE` → `VK_DOWN`）；`CloseVisibleMenuPopups` 向弹出菜单所有者窗口投递 `WM_CANCELMODE`（取不到所有者或未响应时向回退窗口补发）。
  - `--pick-exe`：在独立 STA 线程弹出系统 `OpenFileDialog`（以 1×1 透明置顶 `Form` 作 owner 保证置顶；owner 优先放在鼠标所在显示器 `Screen.FromPoint(Cursor.Position)`，失败回退主屏），输出 `{ok:true,path}` 或 `{ok:false,cancelled:true}`；编译需 `-r:System.Windows.Forms.dll`。
  - 环境变量：`DSH_VD_REAL_HELPER`（真实 helper 路径）、`DSH_VD_DESKTOP_NAME`（桌面名）；插件宿主还读取 `DSH_VD_BACKEND`（可选，预留独立虚拟屏/会话后端，当前仅 `hidden-desktop`）。
- **`launcher.py` `virtual_desktop_env()`**：启动服务时查找包装器（优先运行副本，回退 `plugins/dsh-virtual-desktop/bin/`）与真实 helper，设置 `DSH_VD_HELPER_WRAPPER` / `DSH_VD_REAL_HELPER` / `DSH_VD_DESKTOP_NAME`；缺任一文件时只警告、不注入，不静默退回主桌面。
- **`.gitignore`**：用户全局忽略 `*.exe`，已加 `!plugins/dsh-virtual-desktop/bin/VdHelperWrapper.exe` 例外；包装器随仓库提交。
- **同步与日志**：`bin/VdHelperWrapper.exe` 与 `lib/*.js` 改动后需同步到运行副本并重启服务（运行副本：`runtime/dsh-home/profiles/web/node_modules/dsh-virtual-desktop/`）；服务运行中包装器 exe 被占用，需先停止服务再覆盖。真实 helper 在自身同目录写 `dsh-cua-windows.log`，排查握手/桌面问题时先看它。

## 重建包装器

修改 `src/VdHelperWrapper.cs` 后执行（纯 ASCII + CRLF 批处理，使用系统自带 .NET Framework 编译器，无需安装 SDK）：

```
build_helper.bat
```

产物覆盖 `bin/VdHelperWrapper.exe`，然后重启服务生效。**注意**：服务运行中包装器 exe 被正在运行的 helper 进程占用，直接覆盖会报 `CS0016` 无法写入；请先停止服务（启动器「停止服务」或 `launcher.py --stop`）再编译。插件源码改动需同步到运行副本（打开插件管理 / 一键更新内置插件 / 重启启动器自动同步），并在服务重启后验证。
