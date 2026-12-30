// DeepSeek Harness 插件 (客户端): dsh-virtual-desktop
// 虚拟桌面预览小窗 + 人工接管:
//   - 右下角常驻「虚拟桌面」小按钮: 随时手动打开/关闭预览小窗, 不依赖 AI 是否正在操作;
//     短按打开预览, 按住约 200ms 后可拖动到任意位置(与观星按钮一致的交互), 位置记忆在 localStorage;
//   - AI 通过 CUA 操作虚拟桌面时自动弹出预览, 60 秒无操作后自动收起(手动打开或接管中不自动收起);
//   - 接管模式: 点击「接管」后暂停 AI 的 CUA 操作, 直接在预览画面上点击、拖动、滚轮、输入文本与按键,
//     输入由宿主端转发到隐藏桌面里的输入进程; 退出接管或页面关闭后恢复 AI 操作;
//   - 手动启动: AI 尚未启动任何应用时, 可点标题栏「启动」快捷拉起 Chrome/Edge/记事本或自定义应用;
//   - 拖动标题栏移动, 拖动右下角缩放, 点 × 关闭;
//   - 只在本机(回环地址)页面启用, 画面与输入路由都只走本机宿主。
// 数据走宿主端路由 (带防御头):
//   GET  /__dsh/virtual-desktop/status   -> 最近一次 CUA 活动、预览活跃与人工接管状态
//   GET  /__dsh/virtual-desktop/snapshot -> 隐藏桌面合成画面 (PNG base64 + 窗口清单 + 屏幕几何)
//   POST /__dsh/virtual-desktop/takeover -> { active: true|false } 开启/退出人工接管
//   POST /__dsh/virtual-desktop/input    -> 人工接管的鼠标/键盘输入命令
//   POST /__dsh/virtual-desktop/launch   -> 手动在虚拟桌面启动应用(快捷预设或自定义路径)
//   POST /__dsh/virtual-desktop/pick-executable -> 弹出系统文件选择框选择可执行文件
// 注意: 不修改任何官方文件; DOM 原生构建, 颜色取官方 CSS 变量自动适配主题。

window.__ModuleLoader__.load({
	id: "dsh-virtual-desktop",
	factory: () => {
		var module = { exports: {} };
		var exports = module.exports;
		Object.defineProperty(exports, Symbol.toStringTag, { value: "Module" });

		// 以下辅助函数与文案表必须放在 factory 作用域内:
		// dsh 会把多个插件的客户端脚本拼接进同一个脚本作用域, 顶层 var/function 会互相覆盖
		// (曾覆盖 dsh-lan-visibility 的 LABELS/textOf, 导致其界面文案退化成原始 key)。

		// 当前页面是否本机打开(回环地址): 预览小窗只对回环页面启用(局域网设备页面不发起请求, 避免 403)。
		function isLoopbackPage() {
			try {
				var pageHostname = window.location.hostname;
				return pageHostname === '127.0.0.1' || pageHostname === 'localhost'
					|| pageHostname === '::1' || pageHostname === '[::1]';
			} catch (_error) {
				return true;
			}
		}

		// 现场解析当前语言(读 <html lang>), 与其它原生 DOM 插件一致; 切换语言时调用 refreshTexts() 更新文案。
		function readCurrentLanguage() {
			var language = document.documentElement && document.documentElement.lang;
			var normalizedLanguage = language ? String(language).toLowerCase() : '';
			if (normalizedLanguage === 'zh-cn' || normalizedLanguage === 'zh' || normalizedLanguage.indexOf('zh-') === 0) return 'zh';
			if (normalizedLanguage.indexOf('en') === 0) return 'en';
			return 'zh';
		}

		// 中英双语文案表: 键 -> [中文, English]。
		var LABELS = {
			title: ['虚拟桌面预览', 'Virtual desktop preview'],
			close: ['关闭预览', 'Close preview'],
			waiting: ['等待虚拟桌面画面…', 'Waiting for the virtual desktop…'],
			capturing: ['正在抓取虚拟桌面画面…', 'Capturing the virtual desktop…'],
			liveHint: ['实时预览', 'Live preview'],
			emptyDesktop: ['虚拟桌面暂无窗口', 'No windows on the virtual desktop'],
			emptyDesktopHint: ['虚拟桌面暂无窗口：可点右上角「启动」手动打开应用，或等待 AI 启动', 'No windows yet: click "Launch" above to open an app, or wait for the AI'],
			blankClientWarning: [
				'提示：窗口「{title}」客户区全黑，可能使用 OpenGL 等硬件渲染，隐藏桌面预览抓不到画面；可尝试在应用设置中改用 Direct3D 11 渲染或关闭硬件加速',
				'Note: window "{title}" has an all-black client area (OpenGL/hardware rendering cannot be previewed here); try switching the app to Direct3D 11 rendering or disabling hardware acceleration',
			],
			blankClientWarningUntitled: [
				'提示：部分窗口客户区全黑，可能使用 OpenGL 等硬件渲染，隐藏桌面预览抓不到画面；可尝试在应用设置中改用 Direct3D 11 渲染或关闭硬件加速',
				'Note: some windows have an all-black client area (OpenGL/hardware rendering cannot be previewed here); try switching the app to Direct3D 11 rendering or disabling hardware acceleration',
			],
			minimizedBarLabel: ['已最小化:', 'Minimized:'],
			minimizedRestore: ['恢复', 'Restore'],
			minimizedRestoreTitle: ['恢复最小化窗口「{title}」', 'Restore minimized window "{title}"'],
			minimizedNeedsTakeover: ['请先在预览小窗点击「接管」后再恢复窗口', 'Click "Take over" above before restoring a window'],
			minimizedOnlyHint: ['窗口已最小化：点击上方「恢复」找回窗口', 'Window is minimized: click "Restore" above to bring it back'],
			launchCompatibilityNote: ['（已附加 Direct3D 11 兼容配置）', ' (Direct3D 11 compatibility applied)'],
			windowCount: ['个窗口', 'windows'],
			errorPrefix: ['预览失败: ', 'Preview failed: '],
			unknownError: ['未知错误', 'Unknown error'],
			manualButton: ['虚拟桌面', 'Virtual desktop'],
			manualButtonTitle: ['打开虚拟桌面预览（按住可拖动位置）', 'Open the virtual desktop preview (press and drag to move)'],
			takeoverEnable: ['接管', 'Take over'],
			takeoverDisable: ['退出接管', 'Stop takeover'],
			takeoverOnTitle: ['人工接管中：AI 已暂停，点击可退出接管', 'Takeover active: AI is paused; click to stop'],
			takeoverOffTitle: ['开启人工接管：暂停 AI，直接在预览中点击/输入', 'Start takeover: pause AI and click/type directly in the preview'],
			takeoverActiveHint: ['人工接管中：AI 已暂停，点击画面并直接输入', 'Takeover active: AI paused; click the preview and type directly'],
			takeoverFailed: ['接管操作失败: ', 'Takeover failed: '],
			inputFailed: ['输入失败: ', 'Input failed: '],
			launchButton: ['启动', 'Launch'],
			launchButtonTitle: ['在虚拟桌面中手动启动应用（AI 未启动任何应用时也可用）', 'Manually launch an app on the virtual desktop'],
			launchPresetChrome: ['Chrome', 'Chrome'],
			launchPresetEdge: ['Edge', 'Edge'],
			launchPresetNotepad: ['记事本', 'Notepad'],
			launchPathPlaceholder: ['应用路径，如 C:\\Windows\\System32\\notepad.exe', 'App path, e.g. C:\\Windows\\System32\\notepad.exe'],
			launchArgumentsPlaceholder: ['可选参数，如 --new-window（多个用空格分隔）', 'Optional arguments, e.g. --new-window (space separated)'],
			launchConfirm: ['启动', 'Launch'],
			launchCancel: ['取消', 'Cancel'],
			launchBrowse: ['浏览…', 'Browse…'],
			launchBrowseTitle: ['从本机选择可执行文件，并记住上次填写的路径', 'Choose an executable file on this computer; the last path is remembered'],
			launchPicking: ['选择中…', 'Selecting…'],
			launchBusy: ['正在启动…', 'Launching…'],
			launchFailed: ['启动失败: ', 'Launch failed: '],
			launchStarted: ['已启动: ', 'Launched: '],
			launchPathRequired: ['请填写应用可执行文件路径，或点击上方快捷按钮', 'Enter an executable path or click a shortcut above'],
		};

		function textOf(key) {
			var pair = LABELS[key];
			if (pair === undefined) {
				return key;
			}
			return readCurrentLanguage() === 'en' ? pair[1] : pair[0];
		}

		var API_STATUS = "/__dsh/virtual-desktop/status";
		var API_SNAPSHOT = "/__dsh/virtual-desktop/snapshot";
		var API_TAKEOVER = "/__dsh/virtual-desktop/takeover";
		var API_INPUT = "/__dsh/virtual-desktop/input";
		var API_LAUNCH = "/__dsh/virtual-desktop/launch";
		var API_PICK_EXECUTABLE = "/__dsh/virtual-desktop/pick-executable";
		var GUARD_HEADER = "x-dsh-virtual-desktop";
		var STYLE_ID = "dsh-vd-preview-css";
		var PANEL_ID = "dsh-vd-preview-panel";
		var OPEN_BUTTON_ID = "dsh-vd-preview-open";
		var STORAGE_KEY = "dsh-vd-preview-v1";
		var LAUNCH_STORAGE_KEY = "dsh-vd-launch-v1";
		// 状态轮询间隔(毫秒): 很轻量的本地请求, 用来判断 CUA 是否正在操作、接管租约续期。
		var STATUS_POLL_INTERVAL_MS = 1200;
		// 上一帧抓取完成后的间隔(毫秒): 抓图约几百毫秒, 实际约 1~2 帧/秒。
		var SNAPSHOT_INTERVAL_MS = 120;
		// 抓图失败后的重试间隔(毫秒)。
		var SNAPSHOT_RETRY_INTERVAL_MS = 1000;
		// 面板宽度范围(像素)。
		var PANEL_MIN_WIDTH = 260;
		var PANEL_MAX_WIDTH = 760;
		// 接管状态变更后, 忽略短时间内旧状态轮询的"未接管"结果(避免刚开启就被过期响应关闭)。
		var TAKEOVER_SYNC_GRACE_MS = 2500;
		// 入口按钮"按住拖动"交互(与观星按钮一致): 长按判定时长、长按前允许的指针抖动、与视口边缘的最小间距。
		var BUTTON_LONG_PRESS_MS = 200;
		var BUTTON_PRESS_MOVE_TOLERANCE = 4;
		var BUTTON_EDGE_GAP = 4;

		// 预览小窗状态与 DOM 引用。
		var state = {
			visible: false,
			suppressed: false,
			active: false,
			manualOpen: false,
			takeoverActive: false,
			takeoverBusy: false,
			takeoverSince: 0,
			launchBarOpen: false,
			launchBusy: false,
			launchPicking: false,
			launchPathText: "",
			launchArgumentsText: "",
			snapshotGeneration: 0,
			snapshotTimer: null,
			statusTimer: null,
			lastError: "",
			inputError: "",
			inputErrorTimer: null,
			windows: [],
			minimizedWindows: [],
			blankClientWindows: [],
			hasImage: false,
			snapshotScreenWidth: 0,
			snapshotScreenHeight: 0,
			snapshotScreenLeft: 0,
			snapshotScreenTop: 0,
			panelLeft: null,
			panelTop: null,
			panelWidth: 380,
			buttonLeft: null,
			buttonTop: null,
			openButtonResizeBound: false,
			dragging: false,
			dragOffsetX: 0,
			dragOffsetY: 0,
			resizing: false,
			resizeStartX: 0,
			resizeStartWidth: 0,
			pointerDrag: null,
			inputQueue: Promise.resolve(),
			i18nBound: false,
			appliedLanguage: "",
		};
		var panelElement = null;
		var headElement = null;
		var titleElement = null;
		var metaElement = null;
		var launchButtonElement = null;
		var takeoverButtonElement = null;
		var closeElement = null;
		var launchBarElement = null;
		var launchPresetChromeElement = null;
		var launchPresetEdgeElement = null;
		var launchPresetNotepadElement = null;
		var launchPathInputElement = null;
		var launchBrowseButtonElement = null;
		var launchArgumentsInputElement = null;
		var launchConfirmButtonElement = null;
		var launchCancelButtonElement = null;
		var stageElement = null;
		var imageElement = null;
		var placeholderElement = null;
		var keyboardElement = null;
		var minimizedElement = null;
		var noticeElement = null;
		var statusElement = null;
		var resizeElement = null;
		var openButtonElement = null;

		function clampNumber(value, minimum, maximum) {
			if (value < minimum) return minimum;
			if (value > maximum) return maximum;
			return value;
		}

		// 样式: 主题色用官方 CSS 变量并提供回退色; 默认位置避开右下角官方/其它插件浮动按钮。
		function buildStyleElement() {
			if (document.getElementById(STYLE_ID)) {
				return;
			}
			var style = document.createElement("style");
			style.id = STYLE_ID;
			style.textContent = [
				'#' + PANEL_ID + '{position:fixed;right:18px;bottom:96px;width:380px;z-index:2147483000;display:none;flex-direction:column;',
				'background:var(--dsw-alias-bg-layer-2,#1f2024);border:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.28));',
				'border-radius:12px;box-shadow:0 8px 28px rgba(0,0,0,0.35);color:var(--dsw-alias-label-primary,#e8e8ea);',
				'font-size:13px;overflow:hidden;}',
				'#' + PANEL_ID + ' .vd-head{display:flex;align-items:center;gap:8px;padding:7px 10px;',
				'border-bottom:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.25));cursor:grab;user-select:none;touch-action:none;}',
				'#' + PANEL_ID + ' .vd-head:active{cursor:grabbing;}',
				'#' + PANEL_ID + ' .vd-title{font-size:12.5px;font-weight:600;white-space:nowrap;flex:0 0 auto;}',
				'#' + PANEL_ID + ' .vd-meta{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;',
				'font-size:11.5px;color:var(--dsw-alias-label-tertiary,#7d818a);}',
				'#' + PANEL_ID + ' .vd-takeover{flex:0 0 auto;padding:3px 8px;border-radius:6px;white-space:nowrap;cursor:pointer;',
				'border:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.28));background:transparent;',
				'color:var(--dsw-alias-label-secondary,#a0a4ab);font-size:11px;line-height:1.4;}',
				'#' + PANEL_ID + ' .vd-takeover:hover{background:var(--dsw-alias-interactive-bg-hover,rgba(128,128,128,0.16));',
				'color:var(--dsw-alias-label-primary,#e8e8ea);}',
				// 激活态/主按钮使用固定蓝底白字: 部分主题的 --dsw-alias-button-primary-fill 是浅色(白色),
				// 配白字会导致按钮文字看不见, 因此这里不跟随该主题变量。
				'#' + PANEL_ID + ' .vd-takeover.on{background:#2d6cdf;border-color:#2d6cdf;color:#fff;font-weight:600;}',
				'#' + PANEL_ID + ' .vd-takeover.on:hover{background:#2459b8;border-color:#2459b8;color:#fff;}',
				'#' + PANEL_ID + ' .vd-launch{flex:0 0 auto;padding:3px 8px;border-radius:6px;white-space:nowrap;cursor:pointer;',
				'border:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.28));background:transparent;',
				'color:var(--dsw-alias-label-secondary,#a0a4ab);font-size:11px;line-height:1.4;}',
				'#' + PANEL_ID + ' .vd-launch:hover{background:var(--dsw-alias-interactive-bg-hover,rgba(128,128,128,0.16));',
				'color:var(--dsw-alias-label-primary,#e8e8ea);}',
				'#' + PANEL_ID + ' .vd-launch.open{background:var(--dsw-alias-interactive-bg-hover,rgba(128,128,128,0.16));',
				'color:var(--dsw-alias-label-primary,#e8e8ea);}',
				'#' + PANEL_ID + ' .vd-launch-bar{display:none;flex-direction:column;gap:6px;padding:8px 10px;',
				'border-bottom:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.25));',
				'background:var(--dsw-alias-bg-layer-3,var(--dsw-alias-bg-layer-2,#1f2024));}',
				'#' + PANEL_ID + ' .vd-launch-presets{display:flex;gap:6px;flex-wrap:wrap;}',
				'#' + PANEL_ID + ' .vd-launch-preset{flex:0 1 auto;padding:4px 9px;border-radius:999px;',
				'border:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.28));background:transparent;',
				'color:var(--dsw-alias-label-secondary,#a0a4ab);font-size:11.5px;line-height:1.3;cursor:pointer;}',
				'#' + PANEL_ID + ' .vd-launch-preset:hover{background:var(--dsw-alias-interactive-bg-hover,rgba(128,128,128,0.16));',
				'color:var(--dsw-alias-label-primary,#e8e8ea);}',
				'#' + PANEL_ID + ' .vd-launch-preset:disabled,#' + PANEL_ID + ' .vd-launch-confirm:disabled,#' + PANEL_ID + ' .vd-launch-cancel:disabled,#' + PANEL_ID + ' .vd-launch-browse:disabled{opacity:0.55;cursor:default;}',
				'#' + PANEL_ID + ' .vd-launch-input{flex:1;min-width:0;width:100%;box-sizing:border-box;padding:4px 7px;border-radius:6px;',
				'border:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.28));background:var(--dsw-alias-bg-layer-1,#17181c);',
				'color:var(--dsw-alias-label-primary,#e8e8ea);font-size:11.5px;line-height:1.4;outline:none;}',
				'#' + PANEL_ID + ' .vd-launch-input:focus{border-color:var(--dsw-alias-accent,#4f8cff);}',
				'#' + PANEL_ID + ' .vd-launch-row{display:flex;gap:6px;align-items:center;}',
				'#' + PANEL_ID + ' .vd-launch-browse{flex:0 0 auto;padding:4px 9px;border-radius:6px;white-space:nowrap;',
				'border:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.28));background:transparent;',
				'color:var(--dsw-alias-label-secondary,#a0a4ab);font-size:11.5px;line-height:1.3;cursor:pointer;}',
				'#' + PANEL_ID + ' .vd-launch-browse:hover{background:var(--dsw-alias-interactive-bg-hover,rgba(128,128,128,0.16));',
				'color:var(--dsw-alias-label-primary,#e8e8ea);}',
				'#' + PANEL_ID + ' .vd-launch-actions{display:flex;gap:6px;justify-content:flex-end;}',
				'#' + PANEL_ID + ' .vd-launch-confirm{padding:3px 10px;border-radius:6px;border:1px solid #2d6cdf;',
				'background:#2d6cdf;color:#fff;font-size:11.5px;line-height:1.4;cursor:pointer;}',
				'#' + PANEL_ID + ' .vd-launch-confirm:hover{background:#2459b8;border-color:#2459b8;}',
				'#' + PANEL_ID + ' .vd-launch-cancel{padding:3px 9px;border-radius:6px;border:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.28));',
				'background:transparent;color:var(--dsw-alias-label-secondary,#a0a4ab);font-size:11.5px;line-height:1.4;cursor:pointer;}',
				'#' + PANEL_ID + ' .vd-launch-cancel:hover{background:var(--dsw-alias-interactive-bg-hover,rgba(128,128,128,0.16));',
				'color:var(--dsw-alias-label-primary,#e8e8ea);}',
				'#' + PANEL_ID + ' .vd-close{flex:0 0 auto;width:22px;height:22px;border:0;border-radius:6px;background:transparent;',
				'color:var(--dsw-alias-label-secondary,#a0a4ab);font-size:16px;line-height:1;cursor:pointer;padding:0;}',
				'#' + PANEL_ID + ' .vd-close:hover{background:var(--dsw-alias-interactive-bg-hover,rgba(128,128,128,0.16));',
				'color:var(--dsw-alias-label-primary,#e8e8ea);}',
				'#' + PANEL_ID + ' .vd-stage{position:relative;width:100%;aspect-ratio:16 / 9;background:#14151a;overflow:hidden;}',
				'#' + PANEL_ID + ' .vd-stage.takeover{cursor:crosshair;}',
				'#' + PANEL_ID + ' .vd-image{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;display:none;',
				'pointer-events:none;user-select:none;-webkit-user-drag:none;}',
				'#' + PANEL_ID + ' .vd-placeholder{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;',
				'padding:12px;text-align:center;color:var(--dsw-alias-label-tertiary,#7d818a);font-size:12px;pointer-events:none;}',
				'#' + PANEL_ID + ' .vd-keyboard{position:absolute;left:0;bottom:0;width:1px;height:1px;padding:0;margin:0;border:0;',
				'outline:none;resize:none;opacity:0;overflow:hidden;pointer-events:none;background:transparent;color:transparent;}',
				'#' + PANEL_ID + ' .vd-notice{display:none;padding:6px 10px;border-top:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.25));',
				'background:rgba(224,178,82,0.16);color:var(--dsw-alias-label-primary,#e6bd63);font-size:11.5px;line-height:1.45;word-break:break-word;}',
				// 已最小化窗口恢复条: 隐藏桌面没有任务栏, 最小化后的窗口需要从这里恢复。
				'#' + PANEL_ID + ' .vd-minimized{display:none;flex-wrap:wrap;align-items:center;gap:6px;padding:6px 10px;',
				'border-top:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.25));background:rgba(45,108,223,0.12);',
				'color:var(--dsw-alias-label-secondary,#a0a4ab);font-size:11.5px;line-height:1.4;}',
				'#' + PANEL_ID + ' .vd-minimized-label{flex:0 0 auto;color:var(--dsw-alias-label-secondary,#a0a4ab);}',
				'#' + PANEL_ID + ' .vd-minimized-item{display:inline-flex;align-items:center;gap:5px;max-width:100%;padding:2px 5px 2px 7px;',
				'border-radius:6px;border:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.28));',
				'background:var(--dsw-alias-bg-layer-1,#17181c);color:var(--dsw-alias-label-primary,#e8e8ea);font-size:11px;}',
				'#' + PANEL_ID + ' .vd-minimized-title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:170px;}',
				'#' + PANEL_ID + ' .vd-minimized-restore{flex:0 0 auto;padding:0 5px;border:0;border-radius:4px;background:#2d6cdf;',
				'color:#fff;font-size:10.5px;line-height:1.5;cursor:pointer;}',
				'#' + PANEL_ID + ' .vd-minimized-restore:hover{background:#2459b8;}',
				'#' + PANEL_ID + ' .vd-foot{padding:5px 10px;border-top:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.25));',
				'font-size:11.5px;color:var(--dsw-alias-label-secondary,#a0a4ab);min-height:16px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}',
				'#' + PANEL_ID + ' .vd-resize{position:absolute;right:0;bottom:0;width:16px;height:16px;cursor:nwse-resize;touch-action:none;',
				'background:linear-gradient(135deg,transparent 0,transparent 55%,var(--dsw-alias-border-l1,rgba(128,128,128,0.5)) 55%,',
				'var(--dsw-alias-border-l1,rgba(128,128,128,0.5)) 65%,transparent 65%,transparent 78%,',
				'var(--dsw-alias-border-l1,rgba(128,128,128,0.5)) 78%,var(--dsw-alias-border-l1,rgba(128,128,128,0.5)) 88%,transparent 88%);}',
				'#' + OPEN_BUTTON_ID + '{position:fixed;right:18px;bottom:96px;z-index:2147483000;display:none;align-items:center;',
				'padding:7px 12px;border-radius:999px;border:1px solid var(--dsw-alias-border-l1,rgba(128,128,128,0.28));',
				'background:var(--dsw-alias-bg-layer-2,#1f2024);color:var(--dsw-alias-label-primary,#e8e8ea);font-size:12px;',
				'line-height:1;cursor:grab;touch-action:none;user-select:none;-webkit-user-select:none;box-shadow:0 4px 16px rgba(0,0,0,0.28);}',
				'#' + OPEN_BUTTON_ID + ':hover{background:var(--dsw-alias-interactive-bg-hover,rgba(128,128,128,0.16));}',
				'#' + OPEN_BUTTON_ID + '.active{border-color:var(--dsw-alias-accent,#4f8cff);}',
			].join("");
			document.head.appendChild(style);
		}

		// 读取上次保存的窗口位置/宽度(仅内存外持久化这一项; 校验失败用默认值)。
		function loadGeometry() {
			try {
				var rawText = window.localStorage.getItem(STORAGE_KEY);
				if (!rawText) return;
				var saved = JSON.parse(rawText);
				if (!saved || typeof saved !== "object") return;
				if (typeof saved.width === "number" && isFinite(saved.width)) {
					state.panelWidth = clampNumber(saved.width, PANEL_MIN_WIDTH, PANEL_MAX_WIDTH);
				}
				if (typeof saved.left === "number" && isFinite(saved.left) && typeof saved.top === "number" && isFinite(saved.top)) {
					state.panelLeft = saved.left;
					state.panelTop = saved.top;
				}
				if (typeof saved.buttonLeft === "number" && isFinite(saved.buttonLeft)
					&& typeof saved.buttonTop === "number" && isFinite(saved.buttonTop)) {
					state.buttonLeft = saved.buttonLeft;
					state.buttonTop = saved.buttonTop;
				}
			} catch (_error) {
				// 存储不可用或内容损坏: 使用默认位置
			}
		}

		function saveGeometry() {
			try {
				window.localStorage.setItem(STORAGE_KEY, JSON.stringify({
					left: state.panelLeft,
					top: state.panelTop,
					width: state.panelWidth,
					buttonLeft: state.buttonLeft,
					buttonTop: state.buttonTop,
				}));
			} catch (_error) {
				// 存储不可用不影响预览
			}
		}

		// 读取上次填写的自定义启动路径与参数(校验失败用空值)。
		function loadLaunchInputs() {
			try {
				var rawText = window.localStorage.getItem(LAUNCH_STORAGE_KEY);
				if (!rawText) return;
				var saved = JSON.parse(rawText);
				if (!saved || typeof saved !== "object") return;
				if (typeof saved.executablePath === "string") {
					state.launchPathText = saved.executablePath;
				}
				if (typeof saved.arguments === "string") {
					state.launchArgumentsText = saved.arguments;
				}
			} catch (_error) {
				// 存储不可用或内容损坏: 使用空值
			}
		}

		// 保存自定义启动路径与参数, 下次打开预览或刷新页面后自动恢复。
		function saveLaunchInputs() {
			try {
				if (launchPathInputElement) {
					state.launchPathText = launchPathInputElement.value;
				}
				if (launchArgumentsInputElement) {
					state.launchArgumentsText = launchArgumentsInputElement.value;
				}
				window.localStorage.setItem(LAUNCH_STORAGE_KEY, JSON.stringify({
					executablePath: state.launchPathText,
					arguments: state.launchArgumentsText,
				}));
			} catch (_error) {
				// 存储不可用不影响启动
			}
		}

		function applyGeometry() {
			if (!panelElement) return;
			panelElement.style.width = state.panelWidth + "px";
			if (state.panelLeft !== null && state.panelTop !== null) {
				panelElement.style.left = state.panelLeft + "px";
				panelElement.style.top = state.panelTop + "px";
				panelElement.style.right = "auto";
				panelElement.style.bottom = "auto";
			}
		}

		// 把面板夹回视口内, 保证标题栏和至少 80px 宽度始终可见可拖回。
		function clampPanelIntoViewport() {
			if (!panelElement || state.panelLeft === null || state.panelTop === null) return;
			var rectangle = panelElement.getBoundingClientRect();
			var minimumLeft = 8 - rectangle.width + 80;
			var maximumLeft = Math.max(8, window.innerWidth - 80);
			var maximumTop = Math.max(8, window.innerHeight - 48);
			state.panelLeft = clampNumber(state.panelLeft, minimumLeft, maximumLeft);
			state.panelTop = clampNumber(state.panelTop, 8, maximumTop);
			applyGeometry();
		}

		// 渲染已最小化窗口的恢复条: 隐藏桌面没有任务栏, 最小化后的窗口只能在这里恢复。
		// 窗口标题来自任意应用, 一律用 textContent 写入, 避免把标题当作 HTML 解析。
		function renderMinimizedWindows() {
			if (!minimizedElement) return;
			while (minimizedElement.firstChild) {
				minimizedElement.removeChild(minimizedElement.firstChild);
			}
			var minimizedList = state.minimizedWindows;
			if (!Array.isArray(minimizedList) || minimizedList.length === 0) {
				minimizedElement.style.display = "none";
				return;
			}
			var labelElement = document.createElement("span");
			labelElement.className = "vd-minimized-label";
			labelElement.textContent = textOf("minimizedBarLabel");
			minimizedElement.appendChild(labelElement);
			var itemCount = 0;
			for (var index = 0; index < minimizedList.length; index++) {
				var minimizedWindow = minimizedList[index];
				if (!minimizedWindow || minimizedWindow.windowId === undefined || minimizedWindow.windowId === null) {
					continue;
				}
				var windowIdText = String(minimizedWindow.windowId).trim();
				if (!/^[0-9]{1,20}$/.test(windowIdText)) {
					continue;
				}
				var titleText = "";
				if (typeof minimizedWindow.title === "string" && minimizedWindow.title.trim().length > 0) {
					titleText = minimizedWindow.title.trim();
				} else if (typeof minimizedWindow.className === "string" && minimizedWindow.className.trim().length > 0) {
					titleText = minimizedWindow.className.trim();
				} else {
					titleText = windowIdText;
				}
				var itemElement = document.createElement("span");
				itemElement.className = "vd-minimized-item";
				var titleElement = document.createElement("span");
				titleElement.className = "vd-minimized-title";
				titleElement.textContent = titleText;
				titleElement.title = titleText;
				itemElement.appendChild(titleElement);
				var restoreButton = document.createElement("button");
				restoreButton.type = "button";
				restoreButton.className = "vd-minimized-restore";
				restoreButton.textContent = textOf("minimizedRestore");
				restoreButton.title = textOf("minimizedRestoreTitle").replace("{title}", titleText);
				restoreButton.setAttribute("aria-label", restoreButton.title);
				(function(capturedWindowId) {
					restoreButton.addEventListener("click", function(event) {
						event.preventDefault();
						event.stopPropagation();
						if (!state.takeoverActive) {
							showInputError(textOf("minimizedNeedsTakeover"));
							return;
						}
						sendInputCommand({ action: "restore", windowId: capturedWindowId });
					});
				})(windowIdText);
				itemElement.appendChild(restoreButton);
				minimizedElement.appendChild(itemElement);
				itemCount = itemCount + 1;
			}
			if (itemCount > 0) {
				minimizedElement.style.display = "flex";
			} else {
				minimizedElement.style.display = "none";
			}
		}

		// 根据当前是否有画面/窗口/错误刷新标题栏信息与底部状态文案。
		function renderMetaAndStatus() {
			if (!panelElement) return;
			renderMinimizedWindows();
			if (placeholderElement) {
				if (state.lastError) {
					placeholderElement.textContent = textOf("errorPrefix") + state.lastError;
				} else if (state.inputError) {
					placeholderElement.textContent = state.inputError;
				} else {
					placeholderElement.textContent = state.hasImage ? "" : textOf("waiting");
				}
				placeholderElement.style.display = state.hasImage ? "none" : "flex";
			}
			if (imageElement) {
				imageElement.style.display = state.hasImage ? "block" : "none";
			}
			if (metaElement) {
				var windowCount = state.windows.length;
				if (!state.hasImage && !state.lastError) {
					metaElement.textContent = "";
				} else if (windowCount <= 0) {
					metaElement.textContent = state.hasImage ? textOf("emptyDesktop") : "";
				} else {
					var firstTitle = "";
					for (var index = 0; index < state.windows.length; index++) {
						var candidate = state.windows[index];
						if (candidate && typeof candidate.title === "string" && candidate.title.trim().length > 0) {
							firstTitle = candidate.title.trim();
							break;
						}
					}
					var countText = windowCount + " " + textOf("windowCount");
					metaElement.textContent = firstTitle.length > 0 ? countText + " · " + firstTitle : countText;
				}
			}
			if (noticeElement) {
				var noticeText = "";
				if (state.hasImage && !state.lastError && state.blankClientWindows.length > 0) {
					var blankTitle = "";
					for (var blankIndex = 0; blankIndex < state.blankClientWindows.length; blankIndex++) {
						var blankWindow = state.blankClientWindows[blankIndex];
						if (blankWindow && typeof blankWindow.title === "string" && blankWindow.title.trim().length > 0) {
							blankTitle = blankWindow.title.trim();
							break;
						}
					}
					noticeText = blankTitle.length > 0
						? textOf("blankClientWarning").replace("{title}", blankTitle)
						: textOf("blankClientWarningUntitled");
				}
				if (noticeText.length > 0) {
					noticeElement.textContent = noticeText;
					noticeElement.style.display = "block";
				} else {
					noticeElement.textContent = "";
					noticeElement.style.display = "none";
				}
			}
			if (statusElement) {
				if (state.lastError) {
					statusElement.textContent = textOf("errorPrefix") + state.lastError;
				} else if (state.inputError) {
					statusElement.textContent = state.inputError;
				} else if (state.takeoverActive) {
					statusElement.textContent = textOf("takeoverActiveHint");
				} else if (state.hasImage && state.windows.length === 0) {
					statusElement.textContent = state.minimizedWindows.length > 0
						? textOf("minimizedOnlyHint")
						: textOf("emptyDesktopHint");
				} else if (state.hasImage) {
					statusElement.textContent = textOf("liveHint");
				} else {
					statusElement.textContent = textOf("capturing");
				}
			}
		}

		// 把入口按钮坐标限制在视口内(用按钮实际尺寸计算; 按钮隐藏时尺寸为 0, 用最小尺寸兜底)。
		function clampOpenButtonPosition(left, top) {
			var viewWidth = window.innerWidth || 1280;
			var viewHeight = window.innerHeight || 800;
			var rectangle = openButtonElement ? openButtonElement.getBoundingClientRect() : null;
			var buttonWidth = rectangle && rectangle.width > 0 ? rectangle.width : 96;
			var buttonHeight = rectangle && rectangle.height > 0 ? rectangle.height : 28;
			var maximumLeft = Math.max(BUTTON_EDGE_GAP, viewWidth - buttonWidth - BUTTON_EDGE_GAP);
			var maximumTop = Math.max(BUTTON_EDGE_GAP, viewHeight - buttonHeight - BUTTON_EDGE_GAP);
			return {
				left: Math.round(clampNumber(left, BUTTON_EDGE_GAP, maximumLeft)),
				top: Math.round(clampNumber(top, BUTTON_EDGE_GAP, maximumTop)),
			};
		}

		// 应用入口按钮位置: 有记忆的自定义位置就用 left/top, 否则回到默认右下角(CSS 默认值)。
		function applyOpenButtonPosition() {
			if (!openButtonElement) return;
			if (state.buttonLeft !== null && state.buttonTop !== null) {
				var position = clampOpenButtonPosition(state.buttonLeft, state.buttonTop);
				state.buttonLeft = position.left;
				state.buttonTop = position.top;
				openButtonElement.style.right = "auto";
				openButtonElement.style.bottom = "auto";
				openButtonElement.style.left = position.left + "px";
				openButtonElement.style.top = position.top + "px";
			} else {
				openButtonElement.style.left = "";
				openButtonElement.style.top = "";
				openButtonElement.style.right = "";
				openButtonElement.style.bottom = "";
			}
		}

		// 入口按钮交互(与观星按钮一致): 短按打开预览, 按住约 200ms 进入拖动, 松手保存位置;
		// 长按生效前指针移动超过 4px 视为滑动并取消点击, 避免误触打开面板。
		function bindOpenButtonDrag() {
			if (!openButtonElement) return;
			var pressTimer = null;
			var dragging = false;
			var movedBeyondTolerance = false;
			var startClientX = 0;
			var startClientY = 0;
			var originLeft = 0;
			var originTop = 0;

			function clearPressTimer() {
				if (pressTimer !== null) {
					clearTimeout(pressTimer);
					pressTimer = null;
				}
			}

			function openManualPreview() {
				state.manualOpen = true;
				state.suppressed = false;
				openPanel();
			}

			function enterDragMode() {
				if (!openButtonElement) return;
				var rectangle = openButtonElement.getBoundingClientRect();
				originLeft = rectangle.left;
				originTop = rectangle.top;
				dragging = true;
				openButtonElement.style.cursor = "grabbing";
				// 切到 left/top 定位: 与 right/bottom 解耦, 避免拖动时两套定位互相干扰
				openButtonElement.style.left = originLeft + "px";
				openButtonElement.style.top = originTop + "px";
				openButtonElement.style.right = "auto";
				openButtonElement.style.bottom = "auto";
			}

			openButtonElement.addEventListener("pointerdown", function(event) {
				// 只响应鼠标左键; 触屏与触控笔没有 button 概念, 直接放行
				if (event.pointerType === "mouse" && event.button !== 0) return;
				startClientX = event.clientX;
				startClientY = event.clientY;
				dragging = false;
				movedBeyondTolerance = false;
				clearPressTimer();
				pressTimer = setTimeout(function() {
					pressTimer = null;
					enterDragMode();
				}, BUTTON_LONG_PRESS_MS);
				// 捕获指针: 指针移出按钮后仍能继续收到 move/up, 拖动不会中途断掉
				if (openButtonElement.setPointerCapture) {
					try {
						openButtonElement.setPointerCapture(event.pointerId);
					} catch (_error) {
						// 部分环境不支持指针捕获, 忽略
					}
				}
			});

			openButtonElement.addEventListener("pointermove", function(event) {
				if (!dragging) {
					if (pressTimer !== null) {
						var movedX = Math.abs(event.clientX - startClientX);
						var movedY = Math.abs(event.clientY - startClientY);
						if (movedX > BUTTON_PRESS_MOVE_TOLERANCE || movedY > BUTTON_PRESS_MOVE_TOLERANCE) {
							movedBeyondTolerance = true;
							clearPressTimer();
						}
					}
					return;
				}
				event.preventDefault();
				var position = clampOpenButtonPosition(
					originLeft + (event.clientX - startClientX),
					originTop + (event.clientY - startClientY)
				);
				openButtonElement.style.left = position.left + "px";
				openButtonElement.style.top = position.top + "px";
			});

			openButtonElement.addEventListener("pointerup", function(event) {
				var wasDragging = dragging;
				clearPressTimer();
				dragging = false;
				openButtonElement.style.cursor = "";
				try {
					openButtonElement.releasePointerCapture(event.pointerId);
				} catch (_error) {
					// 忽略
				}
				if (wasDragging) {
					var rectangle = openButtonElement.getBoundingClientRect();
					state.buttonLeft = Math.round(rectangle.left);
					state.buttonTop = Math.round(rectangle.top);
					applyOpenButtonPosition();
					saveGeometry();
					return;
				}
				if (!movedBeyondTolerance) {
					openManualPreview();
				}
			});

			openButtonElement.addEventListener("pointercancel", function() {
				clearPressTimer();
				dragging = false;
				movedBeyondTolerance = false;
				openButtonElement.style.cursor = "";
			});

			// 键盘可达性: 指针交互由 pointerup 接管, 这里补回 Enter / 空格的打开能力
			openButtonElement.addEventListener("keydown", function(event) {
				if (event.key === "Enter" || event.key === " " || event.key === "Spacebar") {
					event.preventDefault();
					openManualPreview();
				}
			});

			// 窗口尺寸变化后把按钮拉回可视区(自定义位置可能因窗口变小而越界)
			if (!state.openButtonResizeBound) {
				state.openButtonResizeBound = true;
				window.addEventListener("resize", function() {
					applyOpenButtonPosition();
				});
			}
		}

		// 更新人工接管相关控件状态(按钮文字/高亮、舞台指示、隐藏键盘输入框焦点)。
		function updateTakeoverUI() {
			if (takeoverButtonElement) {
				takeoverButtonElement.textContent = state.takeoverActive ? textOf("takeoverDisable") : textOf("takeoverEnable");
				var hint = state.takeoverActive ? textOf("takeoverOnTitle") : textOf("takeoverOffTitle");
				takeoverButtonElement.title = hint;
				takeoverButtonElement.setAttribute("aria-label", hint);
				if (state.takeoverActive) {
					takeoverButtonElement.classList.add("on");
				} else {
					takeoverButtonElement.classList.remove("on");
				}
			}
			if (stageElement) {
				if (state.takeoverActive) {
					stageElement.classList.add("takeover");
				} else {
					stageElement.classList.remove("takeover");
				}
			}
			if (keyboardElement) {
				keyboardElement.disabled = !state.takeoverActive;
				if (!state.takeoverActive) {
					try {
						keyboardElement.blur();
					} catch (_error) {
						// 忽略
					}
					keyboardElement.value = "";
				}
			}
		}

		// 更新手动启动应用栏(标题栏「启动」按钮与展开的快捷按钮/路径输入行)的文案与状态。
		function updateLaunchUI() {
			var controlsDisabled = state.launchBusy || state.launchPicking;
			if (launchButtonElement) {
				launchButtonElement.textContent = textOf("launchButton");
				launchButtonElement.title = textOf("launchButtonTitle");
				launchButtonElement.setAttribute("aria-label", textOf("launchButtonTitle"));
				launchButtonElement.disabled = controlsDisabled;
				if (state.launchBarOpen) {
					launchButtonElement.classList.add("open");
				} else {
					launchButtonElement.classList.remove("open");
				}
			}
			if (launchBarElement) {
				launchBarElement.style.display = state.launchBarOpen ? "flex" : "none";
			}
			if (launchPresetChromeElement) {
				launchPresetChromeElement.textContent = textOf("launchPresetChrome");
				launchPresetChromeElement.disabled = controlsDisabled;
			}
			if (launchPresetEdgeElement) {
				launchPresetEdgeElement.textContent = textOf("launchPresetEdge");
				launchPresetEdgeElement.disabled = controlsDisabled;
			}
			if (launchPresetNotepadElement) {
				launchPresetNotepadElement.textContent = textOf("launchPresetNotepad");
				launchPresetNotepadElement.disabled = controlsDisabled;
			}
			if (launchPathInputElement) {
				launchPathInputElement.placeholder = textOf("launchPathPlaceholder");
				launchPathInputElement.disabled = controlsDisabled;
			}
			if (launchBrowseButtonElement) {
				launchBrowseButtonElement.textContent = state.launchPicking ? textOf("launchPicking") : textOf("launchBrowse");
				launchBrowseButtonElement.title = textOf("launchBrowseTitle");
				launchBrowseButtonElement.disabled = controlsDisabled;
			}
			if (launchArgumentsInputElement) {
				launchArgumentsInputElement.placeholder = textOf("launchArgumentsPlaceholder");
				launchArgumentsInputElement.disabled = controlsDisabled;
			}
			if (launchConfirmButtonElement) {
				launchConfirmButtonElement.textContent = state.launchBusy ? textOf("launchBusy") : textOf("launchConfirm");
				launchConfirmButtonElement.disabled = controlsDisabled;
			}
			if (launchCancelButtonElement) {
				launchCancelButtonElement.textContent = textOf("launchCancel");
				launchCancelButtonElement.disabled = controlsDisabled;
			}
		}

		// 展开/收起手动启动应用栏。
		function toggleLaunchBar() {
			if (state.launchBusy || state.launchPicking) return;
			state.launchBarOpen = !state.launchBarOpen;
			updateLaunchUI();
			if (state.launchBarOpen && launchPathInputElement) {
				try {
					launchPathInputElement.focus();
				} catch (_error) {
					// 忽略
				}
			}
		}

		// 取路径文件名(用于启动成功提示)。
		function getBaseName(pathText) {
			var normalized = String(pathText || "");
			var parts = normalized.split(/[\\/]/);
			if (parts.length > 0 && parts[parts.length - 1].length > 0) {
				return parts[parts.length - 1];
			}
			return normalized;
		}

		// 解析参数输入框文本: 支持双引号/单引号包裹含空格的参数。
		function parseLaunchArguments(rawText) {
			var result = [];
			var pattern = /"([^"]*)"|'([^']*)'|(\S+)/g;
			var match = pattern.exec(rawText || "");
			while (match !== null) {
				if (match[1] !== undefined) {
					result.push(match[1]);
				} else if (match[2] !== undefined) {
					result.push(match[2]);
				} else if (match[3] !== undefined) {
					result.push(match[3]);
				}
				match = pattern.exec(rawText || "");
			}
			return result;
		}

		// 发送手动启动请求: 成功后收起启动栏并提示, 失败保留启动栏并在底部显示原因。
		function requestManualLaunch(payload, displayLabel) {
			if (state.launchBusy) return;
			state.launchBusy = true;
			updateLaunchUI();
			fetch(API_LAUNCH, {
				method: "POST",
				headers: { [GUARD_HEADER]: "1", "content-type": "application/json" },
				body: JSON.stringify(payload),
				cache: "no-store",
			}).then(function(response) {
				return response.json().catch(function() { return null; }).then(function(result) {
					if (!response.ok || !result || result.ok !== true) {
						throw new Error(result && result.error ? result.error : ("HTTP " + response.status));
					}
					return result;
				});
			}).then(function(result) {
				state.launchBusy = false;
				state.launchBarOpen = false;
				updateLaunchUI();
				var compatibilityNote = result && result.compatibilityProfile ? textOf("launchCompatibilityNote") : "";
				showInputError(textOf("launchStarted") + displayLabel + compatibilityNote);
				if (state.takeoverActive) {
					focusKeyboardSurface();
				}
			}, function(error) {
				state.launchBusy = false;
				updateLaunchUI();
				showInputError(textOf("launchFailed") + (error && error.message ? error.message : String(error)));
			});
		}

		// 点击快捷按钮: 由宿主解析本机 Chrome/Edge/记事本路径并在虚拟桌面启动。
		function launchPresetApplication(presetName, labelKey) {
			requestManualLaunch({ preset: presetName }, textOf(labelKey));
		}

		// 点击「启动」: 校验路径输入后启动自定义应用。
		function launchCustomApplication() {
			if (state.launchBusy || state.launchPicking) return;
			var pathValue = launchPathInputElement ? launchPathInputElement.value.trim() : "";
			if (pathValue.length === 0) {
				showInputError(textOf("launchPathRequired"));
				return;
			}
			saveLaunchInputs();
			var argumentText = launchArgumentsInputElement ? launchArgumentsInputElement.value : "";
			requestManualLaunch({
				executablePath: pathValue,
				arguments: parseLaunchArguments(argumentText),
			}, getBaseName(pathValue));
		}

		// 点击「浏览…」: 请求宿主弹出系统文件选择框, 选中后填入路径输入框并记住。
		function requestPickExecutable() {
			if (state.launchBusy || state.launchPicking) return;
			state.launchPicking = true;
			updateLaunchUI();
			fetch(API_PICK_EXECUTABLE, {
				method: "POST",
				headers: { [GUARD_HEADER]: "1" },
				cache: "no-store",
			}).then(function(response) {
				return response.json().catch(function() { return null; }).then(function(result) {
					if (!response.ok || !result) {
						throw new Error("HTTP " + response.status);
					}
					return result;
				});
			}).then(function(result) {
				state.launchPicking = false;
				if (result.ok === true && typeof result.path === "string" && result.path.length > 0) {
					if (launchPathInputElement) {
						launchPathInputElement.value = result.path;
					}
					saveLaunchInputs();
					if (launchPathInputElement) {
						try {
							launchPathInputElement.focus();
						} catch (_error) {
							// 忽略
						}
					}
				} else if (result.cancelled !== true) {
					showInputError(textOf("launchFailed") + (result.error ? result.error : textOf("unknownError")));
				}
				updateLaunchUI();
			}, function(error) {
				state.launchPicking = false;
				updateLaunchUI();
				showInputError(textOf("launchFailed") + (error && error.message ? error.message : String(error)));
			});
		}

		// 面板隐藏时显示右下角「虚拟桌面」常驻按钮(手动打开预览入口)。
		function updateOpenButton() {
			if (!openButtonElement) return;
			openButtonElement.style.display = state.visible ? "none" : "inline-flex";
			openButtonElement.textContent = textOf("manualButton");
			openButtonElement.title = textOf("manualButtonTitle");
			if (state.active) {
				openButtonElement.classList.add("active");
			} else {
				openButtonElement.classList.remove("active");
			}
			applyOpenButtonPosition();
		}

		// 语言切换时只更新文案, 不重建 DOM(保留已显示的画面与面板位置)。
		function refreshTexts() {
			if (!panelElement) return;
			if (titleElement) titleElement.textContent = textOf("title");
			if (closeElement) {
				closeElement.title = textOf("close");
				closeElement.setAttribute("aria-label", textOf("close"));
			}
			updateTakeoverUI();
			updateLaunchUI();
			updateOpenButton();
			renderMetaAndStatus();
		}

		// 检测 <html lang> 是否变化: 宿主初始化语言晚于插件 buildUI 时, dsh-i18n-change 事件可能已错过,
		// 因此在状态轮询里兜底比对当前语言, 变化时统一刷新所有文案(标题栏/按钮/启动栏/入口按钮)。
		function syncLanguageIfChanged() {
			var currentLanguage = readCurrentLanguage();
			if (state.appliedLanguage === currentLanguage) {
				return;
			}
			state.appliedLanguage = currentLanguage;
			if (panelElement) {
				refreshTexts();
			}
		}

		function focusKeyboardSurface() {
			if (!keyboardElement || !state.takeoverActive) return;
			try {
				keyboardElement.focus({ preventScroll: true });
			} catch (_error) {
				try {
					keyboardElement.focus();
				} catch (_error2) {
					// 忽略
				}
			}
		}

		function collectEventModifiers(event) {
			var modifiers = [];
			if (event.ctrlKey) modifiers.push("ctrl");
			if (event.shiftKey) modifiers.push("shift");
			if (event.altKey) modifiers.push("alt");
			if (event.metaKey) modifiers.push("win");
			return modifiers;
		}

		// 把预览画面上的客户端坐标换算成隐藏桌面虚拟屏幕物理坐标。
		function getStageScreenPoint(clientX, clientY) {
			if (!stageElement) return null;
			var rectangle = stageElement.getBoundingClientRect();
			if (rectangle.width <= 0 || rectangle.height <= 0) return null;
			var normalizedX = clampNumber((clientX - rectangle.left) / rectangle.width, 0, 1);
			var normalizedY = clampNumber((clientY - rectangle.top) / rectangle.height, 0, 1);
			var screenWidth = state.snapshotScreenWidth > 0 ? state.snapshotScreenWidth : 1920;
			var screenHeight = state.snapshotScreenHeight > 0 ? state.snapshotScreenHeight : 1080;
			return {
				x: Math.round(state.snapshotScreenLeft + normalizedX * screenWidth),
				y: Math.round(state.snapshotScreenTop + normalizedY * screenHeight),
			};
		}

		function showInputError(message) {
			state.inputError = message;
			if (state.inputErrorTimer !== null) {
				clearTimeout(state.inputErrorTimer);
			}
			state.inputErrorTimer = setTimeout(function() {
				state.inputErrorTimer = null;
				state.inputError = "";
				renderMetaAndStatus();
			}, 4000);
			renderMetaAndStatus();
		}

		// 发送一条人工接管输入命令(串行队列保证点击/按键/文本顺序)。
		function sendInputCommand(command) {
			if (!state.takeoverActive) {
				return Promise.resolve();
			}
			var task = state.inputQueue.then(function() {
				return fetch(API_INPUT, {
					method: "POST",
					headers: { [GUARD_HEADER]: "1", "content-type": "application/json" },
					body: JSON.stringify(command),
					cache: "no-store",
					keepalive: true,
				}).then(function(response) {
					return response.json().catch(function() { return null; }).then(function(payload) {
						if (!response.ok || !payload || payload.ok !== true) {
							throw new Error(payload && payload.error ? payload.error : ("HTTP " + response.status));
						}
					});
				});
			});
			state.inputQueue = task.catch(function() {});
			return task.catch(function(error) {
				showInputError(textOf("inputFailed") + (error && error.message ? error.message : String(error)));
			});
		}

		// 把隐藏键盘输入框里已产生的文本(含 IME 合成结果)一次性发给隐藏桌面。
		function flushKeyboardText() {
			if (!keyboardElement || !state.takeoverActive) return;
			var text = keyboardElement.value;
			if (!text) return;
			keyboardElement.value = "";
			sendInputCommand({ action: "text", text: text });
		}

		// 接管模式下的预览画面输入事件: 左键点击/拖动、右键、滚轮。
		function bindStageInput() {
			stageElement.addEventListener("pointerdown", function(event) {
				if (!state.takeoverActive) return;
				if (event.button !== 0) return;
				var point = getStageScreenPoint(event.clientX, event.clientY);
				if (!point) return;
				event.preventDefault();
				focusKeyboardSurface();
				state.pointerDrag = {
					pointerId: event.pointerId,
					startClientX: event.clientX,
					startClientY: event.clientY,
					startScreenX: point.x,
					startScreenY: point.y,
					dragging: false,
				};
				try {
					stageElement.setPointerCapture(event.pointerId);
				} catch (_error) {
					// 旧环境不支持指针捕获时仍可完成点击/拖动
				}
			});
			stageElement.addEventListener("pointermove", function(event) {
				var drag = state.pointerDrag;
				if (!drag || drag.pointerId !== event.pointerId) return;
				var deltaX = event.clientX - drag.startClientX;
				var deltaY = event.clientY - drag.startClientY;
				if (!drag.dragging && (Math.abs(deltaX) > 5 || Math.abs(deltaY) > 5)) {
					drag.dragging = true;
				}
			});
			stageElement.addEventListener("pointerup", function(event) {
				var drag = state.pointerDrag;
				if (!drag || drag.pointerId !== event.pointerId) return;
				state.pointerDrag = null;
				try {
					stageElement.releasePointerCapture(event.pointerId);
				} catch (_error) {
					// 忽略
				}
				if (!state.takeoverActive) return;
				var endPoint = getStageScreenPoint(event.clientX, event.clientY);
				if (!endPoint) return;
				if (drag.dragging) {
					sendInputCommand({
						action: "drag",
						fromX: drag.startScreenX,
						fromY: drag.startScreenY,
						toX: endPoint.x,
						toY: endPoint.y,
					});
				} else {
					sendInputCommand({
						action: "click",
						x: endPoint.x,
						y: endPoint.y,
						button: "left",
						clickCount: 1,
						modifiers: collectEventModifiers(event),
					});
				}
			});
			stageElement.addEventListener("pointercancel", function(event) {
				if (state.pointerDrag && state.pointerDrag.pointerId === event.pointerId) {
					state.pointerDrag = null;
				}
			});
			stageElement.addEventListener("contextmenu", function(event) {
				if (!state.takeoverActive) return;
				event.preventDefault();
				focusKeyboardSurface();
				var point = getStageScreenPoint(event.clientX, event.clientY);
				if (!point) return;
				sendInputCommand({
					action: "click",
					x: point.x,
					y: point.y,
					button: "right",
					clickCount: 1,
					modifiers: collectEventModifiers(event),
				});
			});
			stageElement.addEventListener("wheel", function(event) {
				if (!state.takeoverActive) return;
				event.preventDefault();
				var point = getStageScreenPoint(event.clientX, event.clientY);
				if (!point) return;
				var delta = event.deltaY > 0 ? -120 : 120;
				sendInputCommand({ action: "wheel", x: point.x, y: point.y, delta: delta });
			}, { passive: false });
		}

		// 接管模式下的键盘输入捕获: 借用隐藏 textarea 接收普通字符/IME, 特殊键单独转发。
		function bindKeyboardInput() {
			var specialKeyNames = {
				Backspace: "Backspace",
				Tab: "Tab",
				Enter: "Enter",
				Escape: "Escape",
				Delete: "Delete",
				ArrowLeft: "ArrowLeft",
				ArrowRight: "ArrowRight",
				ArrowUp: "ArrowUp",
				ArrowDown: "ArrowDown",
				Home: "Home",
				End: "End",
				PageUp: "PageUp",
				PageDown: "PageDown",
				Insert: "Insert",
			};
			keyboardElement.addEventListener("keydown", function(event) {
				if (!state.takeoverActive) return;
				if (event.isComposing || event.key === "Process") return;
				var modifiers = collectEventModifiers(event);
				var specialKey = specialKeyNames[event.key];
				if (!specialKey && /^F([1-9]|1[0-2])$/.test(event.key)) {
					specialKey = event.key;
				}
				if (specialKey) {
					event.preventDefault();
					sendInputCommand({ action: "key", key: specialKey, modifiers: modifiers });
					return;
				}
				if (modifiers.length > 0 && event.key && event.key.length === 1) {
					// 组合键(如 Ctrl+A): 转发按键消息, 避免在隐藏输入框里产生普通字符。
					event.preventDefault();
					sendInputCommand({ action: "key", key: event.key, modifiers: modifiers });
				}
			});
			keyboardElement.addEventListener("input", function(event) {
				if (!state.takeoverActive) return;
				if (event && event.isComposing) return;
				flushKeyboardText();
			});
			keyboardElement.addEventListener("compositionend", function() {
				if (!state.takeoverActive) return;
				setTimeout(flushKeyboardText, 0);
			});
		}

		function bindDragAndResize() {
			headElement.addEventListener("pointerdown", function(event) {
				if (closeElement && (event.target === closeElement || (event.target && event.target.closest && event.target.closest(".vd-close")))) {
					return;
				}
				if (takeoverButtonElement && (event.target === takeoverButtonElement || (event.target && event.target.closest && event.target.closest(".vd-takeover")))) {
					return;
				}
				if (launchButtonElement && (event.target === launchButtonElement || (event.target && event.target.closest && event.target.closest(".vd-launch")))) {
					return;
				}
				if (event.button !== undefined && event.button !== 0) return;
				var rectangle = panelElement.getBoundingClientRect();
				state.dragging = true;
				state.dragOffsetX = event.clientX - rectangle.left;
				state.dragOffsetY = event.clientY - rectangle.top;
				state.panelLeft = rectangle.left;
				state.panelTop = rectangle.top;
				try {
					headElement.setPointerCapture(event.pointerId);
				} catch (_error) {
					// 旧环境不支持指针捕获时仍可拖动到松开前
				}
				panelElement.style.left = rectangle.left + "px";
				panelElement.style.top = rectangle.top + "px";
				panelElement.style.right = "auto";
				panelElement.style.bottom = "auto";
				event.preventDefault();
			});
			headElement.addEventListener("pointermove", function(event) {
				if (!state.dragging) return;
				var rectangle = panelElement.getBoundingClientRect();
				var nextLeft = clampNumber(event.clientX - state.dragOffsetX, 8 - rectangle.width + 80, Math.max(8, window.innerWidth - 80));
				var nextTop = clampNumber(event.clientY - state.dragOffsetY, 8, Math.max(8, window.innerHeight - 48));
				state.panelLeft = nextLeft;
				state.panelTop = nextTop;
				panelElement.style.left = nextLeft + "px";
				panelElement.style.top = nextTop + "px";
			});
			function finishDrag(event) {
				if (!state.dragging) return;
				state.dragging = false;
				try {
					headElement.releasePointerCapture(event.pointerId);
				} catch (_error) {
					// 忽略
				}
				clampPanelIntoViewport();
				saveGeometry();
			}
			headElement.addEventListener("pointerup", finishDrag);
			headElement.addEventListener("pointercancel", finishDrag);

			resizeElement.addEventListener("pointerdown", function(event) {
				if (event.button !== undefined && event.button !== 0) return;
				state.resizing = true;
				state.resizeStartX = event.clientX;
				state.resizeStartWidth = panelElement.getBoundingClientRect().width;
				try {
					resizeElement.setPointerCapture(event.pointerId);
				} catch (_error) {
					// 忽略
				}
				event.preventDefault();
				event.stopPropagation();
			});
			resizeElement.addEventListener("pointermove", function(event) {
				if (!state.resizing) return;
				var maximumWidth = Math.max(PANEL_MIN_WIDTH, window.innerWidth - 24);
				var nextWidth = clampNumber(state.resizeStartWidth + (event.clientX - state.resizeStartX), PANEL_MIN_WIDTH, Math.min(PANEL_MAX_WIDTH, maximumWidth));
				state.panelWidth = nextWidth;
				panelElement.style.width = nextWidth + "px";
			});
			function finishResize(event) {
				if (!state.resizing) return;
				state.resizing = false;
				try {
					resizeElement.releasePointerCapture(event.pointerId);
				} catch (_error) {
					// 忽略
				}
				saveGeometry();
			}
			resizeElement.addEventListener("pointerup", finishResize);
			resizeElement.addEventListener("pointercancel", finishResize);
		}

		function buildUI() {
			buildStyleElement();
			if (panelElement) {
				return;
			}
			panelElement = document.createElement("div");
			panelElement.id = PANEL_ID;

			headElement = document.createElement("div");
			headElement.className = "vd-head";

			titleElement = document.createElement("span");
			titleElement.className = "vd-title";
			titleElement.textContent = textOf("title");

			metaElement = document.createElement("span");
			metaElement.className = "vd-meta";

			launchButtonElement = document.createElement("button");
			launchButtonElement.type = "button";
			launchButtonElement.className = "vd-launch";
			launchButtonElement.textContent = textOf("launchButton");
			launchButtonElement.title = textOf("launchButtonTitle");
			launchButtonElement.addEventListener("click", function(event) {
				event.stopPropagation();
				toggleLaunchBar();
			});

			takeoverButtonElement = document.createElement("button");
			takeoverButtonElement.type = "button";
			takeoverButtonElement.className = "vd-takeover";
			takeoverButtonElement.textContent = textOf("takeoverEnable");
			takeoverButtonElement.title = textOf("takeoverOffTitle");
			takeoverButtonElement.addEventListener("click", function(event) {
				event.stopPropagation();
				toggleTakeover();
			});

			closeElement = document.createElement("button");
			closeElement.type = "button";
			closeElement.className = "vd-close";
			closeElement.textContent = "×";
			closeElement.title = textOf("close");
			closeElement.setAttribute("aria-label", textOf("close"));
			closeElement.addEventListener("click", function(event) {
				event.stopPropagation();
				// 用户主动关闭: 本轮操作期间不再自动弹出; 若正在接管则先退出接管。
				if (state.takeoverActive) {
					applyTakeoverState(false);
					requestTakeoverState(false).catch(function() {});
				}
				state.manualOpen = false;
				// 只在当前 CUA 活动期间抑制自动弹出; 空闲时关闭(或手动预览关闭)不影响下一轮自动弹出。
				state.suppressed = state.active === true;
				hidePanel();
			});

			headElement.appendChild(titleElement);
			headElement.appendChild(metaElement);
			headElement.appendChild(launchButtonElement);
			headElement.appendChild(takeoverButtonElement);
			headElement.appendChild(closeElement);

			// 手动启动应用栏(默认收起): 快捷启动 Chrome/Edge/记事本, 或填绝对路径与参数启动任意应用。
			launchBarElement = document.createElement("div");
			launchBarElement.className = "vd-launch-bar";

			var presetRowElement = document.createElement("div");
			presetRowElement.className = "vd-launch-presets";

			launchPresetChromeElement = document.createElement("button");
			launchPresetChromeElement.type = "button";
			launchPresetChromeElement.className = "vd-launch-preset";
			launchPresetChromeElement.textContent = textOf("launchPresetChrome");
			launchPresetChromeElement.addEventListener("click", function(event) {
				event.stopPropagation();
				launchPresetApplication("chrome", "launchPresetChrome");
			});

			launchPresetEdgeElement = document.createElement("button");
			launchPresetEdgeElement.type = "button";
			launchPresetEdgeElement.className = "vd-launch-preset";
			launchPresetEdgeElement.textContent = textOf("launchPresetEdge");
			launchPresetEdgeElement.addEventListener("click", function(event) {
				event.stopPropagation();
				launchPresetApplication("edge", "launchPresetEdge");
			});

			launchPresetNotepadElement = document.createElement("button");
			launchPresetNotepadElement.type = "button";
			launchPresetNotepadElement.className = "vd-launch-preset";
			launchPresetNotepadElement.textContent = textOf("launchPresetNotepad");
			launchPresetNotepadElement.addEventListener("click", function(event) {
				event.stopPropagation();
				launchPresetApplication("notepad", "launchPresetNotepad");
			});

			presetRowElement.appendChild(launchPresetChromeElement);
			presetRowElement.appendChild(launchPresetEdgeElement);
			presetRowElement.appendChild(launchPresetNotepadElement);

			launchPathInputElement = document.createElement("input");
			launchPathInputElement.type = "text";
			launchPathInputElement.className = "vd-launch-input";
			launchPathInputElement.placeholder = textOf("launchPathPlaceholder");
			launchPathInputElement.value = state.launchPathText || "";
			launchPathInputElement.setAttribute("autocomplete", "off");
			launchPathInputElement.setAttribute("spellcheck", "false");
			launchPathInputElement.addEventListener("input", saveLaunchInputs);

			launchBrowseButtonElement = document.createElement("button");
			launchBrowseButtonElement.type = "button";
			launchBrowseButtonElement.className = "vd-launch-browse";
			launchBrowseButtonElement.textContent = textOf("launchBrowse");
			launchBrowseButtonElement.title = textOf("launchBrowseTitle");
			launchBrowseButtonElement.addEventListener("click", function(event) {
				event.stopPropagation();
				requestPickExecutable();
			});

			var pathRowElement = document.createElement("div");
			pathRowElement.className = "vd-launch-row";
			pathRowElement.appendChild(launchPathInputElement);
			pathRowElement.appendChild(launchBrowseButtonElement);

			launchArgumentsInputElement = document.createElement("input");
			launchArgumentsInputElement.type = "text";
			launchArgumentsInputElement.className = "vd-launch-input";
			launchArgumentsInputElement.placeholder = textOf("launchArgumentsPlaceholder");
			launchArgumentsInputElement.value = state.launchArgumentsText || "";
			launchArgumentsInputElement.setAttribute("autocomplete", "off");
			launchArgumentsInputElement.setAttribute("spellcheck", "false");
			launchArgumentsInputElement.addEventListener("input", saveLaunchInputs);

			var handleLaunchInputKeydown = function(event) {
				if (event.key === "Enter") {
					event.preventDefault();
					launchCustomApplication();
				} else if (event.key === "Escape") {
					event.preventDefault();
					toggleLaunchBar();
				}
			};
			launchPathInputElement.addEventListener("keydown", handleLaunchInputKeydown);
			launchArgumentsInputElement.addEventListener("keydown", handleLaunchInputKeydown);

			var actionsRowElement = document.createElement("div");
			actionsRowElement.className = "vd-launch-actions";

			launchConfirmButtonElement = document.createElement("button");
			launchConfirmButtonElement.type = "button";
			launchConfirmButtonElement.className = "vd-launch-confirm";
			launchConfirmButtonElement.textContent = textOf("launchConfirm");
			launchConfirmButtonElement.addEventListener("click", function(event) {
				event.stopPropagation();
				launchCustomApplication();
			});

			launchCancelButtonElement = document.createElement("button");
			launchCancelButtonElement.type = "button";
			launchCancelButtonElement.className = "vd-launch-cancel";
			launchCancelButtonElement.textContent = textOf("launchCancel");
			launchCancelButtonElement.addEventListener("click", function(event) {
				event.stopPropagation();
				toggleLaunchBar();
			});

			actionsRowElement.appendChild(launchCancelButtonElement);
			actionsRowElement.appendChild(launchConfirmButtonElement);

			launchBarElement.appendChild(presetRowElement);
			launchBarElement.appendChild(pathRowElement);
			launchBarElement.appendChild(launchArgumentsInputElement);
			launchBarElement.appendChild(actionsRowElement);

			stageElement = document.createElement("div");
			stageElement.className = "vd-stage";

			imageElement = document.createElement("img");
			imageElement.className = "vd-image";
			imageElement.alt = "";
			imageElement.draggable = false;

			placeholderElement = document.createElement("div");
			placeholderElement.className = "vd-placeholder";
			placeholderElement.textContent = textOf("waiting");

			keyboardElement = document.createElement("textarea");
			keyboardElement.className = "vd-keyboard";
			keyboardElement.setAttribute("autocomplete", "off");
			keyboardElement.setAttribute("autocorrect", "off");
			keyboardElement.setAttribute("autocapitalize", "off");
			keyboardElement.setAttribute("spellcheck", "false");
			keyboardElement.setAttribute("aria-label", textOf("takeoverActiveHint"));
			keyboardElement.disabled = true;

			stageElement.appendChild(imageElement);
			stageElement.appendChild(placeholderElement);
			stageElement.appendChild(keyboardElement);

			// 已最小化窗口恢复条(隐藏桌面没有任务栏, 最小化后的窗口从这里恢复)。
			minimizedElement = document.createElement("div");
			minimizedElement.className = "vd-minimized";

			// 客户区全黑窗口提示(如 OpenGL/硬件渲染窗口在隐藏桌面抓不到画面)。
			noticeElement = document.createElement("div");
			noticeElement.className = "vd-notice";

			statusElement = document.createElement("div");
			statusElement.className = "vd-foot";
			statusElement.textContent = textOf("capturing");

			resizeElement = document.createElement("div");
			resizeElement.className = "vd-resize";

			panelElement.appendChild(headElement);
			panelElement.appendChild(launchBarElement);
			panelElement.appendChild(stageElement);
			panelElement.appendChild(minimizedElement);
			panelElement.appendChild(noticeElement);
			panelElement.appendChild(statusElement);
			panelElement.appendChild(resizeElement);
			document.body.appendChild(panelElement);

			// 右下角常驻入口按钮: 短按手动打开预览(面板打开时隐藏), 按住可拖动位置。
			openButtonElement = document.createElement("button");
			openButtonElement.id = OPEN_BUTTON_ID;
			openButtonElement.type = "button";
			openButtonElement.textContent = textOf("manualButton");
			openButtonElement.title = textOf("manualButtonTitle");
			document.body.appendChild(openButtonElement);
			bindOpenButtonDrag();

			bindDragAndResize();
			bindStageInput();
			bindKeyboardInput();
			updateTakeoverUI();
			updateLaunchUI();
			updateOpenButton();
			renderMetaAndStatus();
		}

		function stopSnapshotLoop() {
			state.snapshotGeneration = state.snapshotGeneration + 1;
			if (state.snapshotTimer !== null) {
				clearTimeout(state.snapshotTimer);
				state.snapshotTimer = null;
			}
		}

		function startSnapshotLoop() {
			stopSnapshotLoop();
			if (document.visibilityState === "hidden") {
				return;
			}
			var generation = state.snapshotGeneration;
			void fetchSnapshotFrame(generation);
		}

		async function fetchSnapshotFrame(generation) {
			if (generation !== state.snapshotGeneration || !state.visible) {
				return;
			}
			try {
				var response = await fetch(API_SNAPSHOT, {
					headers: { [GUARD_HEADER]: "1" },
					cache: "no-store",
				});
				if (!response.ok) {
					throw new Error("HTTP " + response.status);
				}
				var payload = await response.json();
				if (generation !== state.snapshotGeneration) {
					return;
				}
				if (payload && payload.ok === true && typeof payload.data === "string" && payload.data.length > 0) {
					state.lastError = "";
					state.hasImage = true;
					state.windows = Array.isArray(payload.windows) ? payload.windows : [];
					state.minimizedWindows = Array.isArray(payload.minimizedWindows) ? payload.minimizedWindows : [];
					state.blankClientWindows = Array.isArray(payload.blankClientWindows) ? payload.blankClientWindows : [];
					state.snapshotScreenWidth = typeof payload.screenWidth === "number" ? payload.screenWidth : 0;
					state.snapshotScreenHeight = typeof payload.screenHeight === "number" ? payload.screenHeight : 0;
					state.snapshotScreenLeft = typeof payload.screenLeft === "number" ? payload.screenLeft : 0;
					state.snapshotScreenTop = typeof payload.screenTop === "number" ? payload.screenTop : 0;
					if (typeof payload.pixelWidth === "number" && payload.pixelWidth > 0
						&& typeof payload.pixelHeight === "number" && payload.pixelHeight > 0) {
						stageElement.style.aspectRatio = payload.pixelWidth + " / " + payload.pixelHeight;
					}
					imageElement.src = "data:" + (payload.mimeType || "image/png") + ";base64," + payload.data;
					renderMetaAndStatus();
				} else {
					throw new Error(payload && payload.error ? payload.error : textOf("unknownError"));
				}
			} catch (error) {
				if (generation !== state.snapshotGeneration) {
					return;
				}
				state.lastError = error && error.message ? error.message : String(error);
				renderMetaAndStatus();
				state.snapshotTimer = setTimeout(function() {
					state.snapshotTimer = null;
					void fetchSnapshotFrame(generation);
				}, SNAPSHOT_RETRY_INTERVAL_MS);
				return;
			}
			if (generation !== state.snapshotGeneration || !state.visible) {
				return;
			}
			state.snapshotTimer = setTimeout(function() {
				state.snapshotTimer = null;
				void fetchSnapshotFrame(generation);
			}, SNAPSHOT_INTERVAL_MS);
		}

		function openPanel() {
			if (!panelElement) {
				buildUI();
				applyGeometry();
			}
			if (state.visible) {
				return;
			}
			state.visible = true;
			state.lastError = "";
			state.minimizedWindows = [];
			state.blankClientWindows = [];
			renderMetaAndStatus();
			panelElement.style.display = "flex";
			applyGeometry();
			clampPanelIntoViewport();
			updateOpenButton();
			startSnapshotLoop();
		}

		function hidePanel() {
			if (!state.visible) {
				return;
			}
			state.visible = false;
			state.pointerDrag = null;
			if (state.launchBarOpen) {
				state.launchBarOpen = false;
				updateLaunchUI();
			}
			stopSnapshotLoop();
			if (panelElement) {
				panelElement.style.display = "none";
			}
			updateOpenButton();
		}

		// 向宿主发送接管开关请求。
		async function requestTakeoverState(active) {
			var response = await fetch(API_TAKEOVER, {
				method: "POST",
				headers: { [GUARD_HEADER]: "1", "content-type": "application/json" },
				body: JSON.stringify({ active: active === true }),
				cache: "no-store",
				keepalive: true,
			});
			var payload = await response.json().catch(function() { return null; });
			if (!response.ok || !payload || payload.ok !== true) {
				throw new Error(payload && payload.error ? payload.error : ("HTTP " + response.status));
			}
			return payload.takeoverActive === true;
		}

		// 应用本地接管状态(按钮高亮、鼠标/键盘捕获、焦点)。
		function applyTakeoverState(active) {
			var nextActive = active === true;
			state.takeoverActive = nextActive;
			if (nextActive) {
				state.takeoverSince = Date.now();
				state.manualOpen = true;
				state.suppressed = false;
				if (!state.visible) {
					openPanel();
				}
			} else {
				state.pointerDrag = null;
			}
			updateTakeoverUI();
			if (nextActive) {
				focusKeyboardSurface();
			}
			if (keyboardElement) {
				keyboardElement.setAttribute("aria-label", nextActive ? textOf("takeoverActiveHint") : textOf("takeoverOffTitle"));
			}
			renderMetaAndStatus();
		}

		function toggleTakeover() {
			if (state.takeoverBusy) return;
			var nextActive = !state.takeoverActive;
			state.takeoverBusy = true;
			if (takeoverButtonElement) {
				takeoverButtonElement.disabled = true;
			}
			requestTakeoverState(nextActive).then(function(serverActive) {
				applyTakeoverState(serverActive === true);
			}, function(error) {
				showInputError(textOf("takeoverFailed") + (error && error.message ? error.message : String(error)));
			}).then(function() {
				state.takeoverBusy = false;
				if (takeoverButtonElement) {
					takeoverButtonElement.disabled = false;
				}
			});
		}

		// 处理宿主返回的活动/接管状态: 活跃则自动弹出, 闲置时只收起自动打开的预览。
		function handleStatus(payload) {
			var nowActive = payload.active === true;
			state.active = nowActive;
			if (state.takeoverActive && payload.takeoverActive !== true
				&& (Date.now() - state.takeoverSince) > TAKEOVER_SYNC_GRACE_MS) {
				applyTakeoverState(false);
			}
			if (nowActive) {
				if (!state.suppressed && !state.visible) {
					state.manualOpen = false;
					openPanel();
				}
			} else {
				state.suppressed = false;
				if (state.visible && !state.manualOpen && !state.takeoverActive) {
					hidePanel();
				}
			}
			updateOpenButton();
		}

		async function requestStatus() {
			syncLanguageIfChanged();
			try {
				var statusUrl = state.takeoverActive ? (API_STATUS + "?takeover=1") : API_STATUS;
				var response = await fetch(statusUrl, {
					headers: { [GUARD_HEADER]: "1" },
					cache: "no-store",
				});
				if (!response.ok) {
					return;
				}
				var payload = await response.json();
				if (payload && payload.ok === true) {
					handleStatus(payload);
				}
			} catch (_error) {
				// 服务重启或页面切换期间忽略, 下次轮询自动恢复
			}
		}

		function apply() {
			// 仅本机回环页面启用预览(局域网设备页面不发起请求, 避免 403 空转)。
			if (!isLoopbackPage()) {
				return;
			}
			if (document.getElementById(PANEL_ID)) {
				return;
			}
			loadGeometry();
			loadLaunchInputs();
			buildUI();
			applyGeometry();
			state.appliedLanguage = readCurrentLanguage();
			if (!state.i18nBound) {
				state.i18nBound = true;
				document.addEventListener("dsh-i18n-change", function() {
					state.appliedLanguage = readCurrentLanguage();
					refreshTexts();
				});
				document.addEventListener("visibilitychange", function() {
					if (document.visibilityState === "hidden") {
						if (state.takeoverActive) {
							applyTakeoverState(false);
							requestTakeoverState(false).catch(function() {});
						}
						stopSnapshotLoop();
					} else if (state.visible) {
						startSnapshotLoop();
					}
				});
				var releaseTakeoverOnUnload = function() {
					if (state.takeoverActive) {
						requestTakeoverState(false).catch(function() {});
					}
				};
				window.addEventListener("pagehide", releaseTakeoverOnUnload);
				window.addEventListener("beforeunload", releaseTakeoverOnUnload);
			}
			state.statusTimer = setInterval(function() {
				void requestStatus();
			}, STATUS_POLL_INTERVAL_MS);
			void requestStatus();
		}

		exports.apply = apply;
		exports.inject = [];
		return module.exports;
	},
});
