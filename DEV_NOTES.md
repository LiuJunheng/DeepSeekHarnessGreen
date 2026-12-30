# DeepSeek Harness 绿色整合版启动器 · 开发纪要（维护向）

> 只记录对日后维护 / 更新 / 发布有复用价值的内容：避坑经验、约定规则、项目设计要求、当前状态与待办。不存档开发过程与时间线叙述。
> 文档分流：README = 使用者文档；本文档 = 开发者 / 发布者文档（打包命令、目录约定、发布流程、坑点、规范）。
> 经验沉淀：全套部署 / 维护 / 插件开发实测经验同步进 TRAE Skill `dsh-deploy-maintain`（SKILL.md + checklists/ + references/），本项目每处改动须同步回该 skill。**Skill 文档规范**：SKILL.md 只保留通用避坑点与要求规范（压缩精简、不写维护过程日志、不写一次性审计结论）；官方版本兼容性审计结论等一次性内容记在 DEV\_NOTES.md，skill 里最多留一行"审计模板见 DEV_NOTES"的提示。

## 一、项目定位与设计要求（改动前先对齐）

**一句话：把官方 dsh 封装成「双击即用、绿色便携、可持续更新」的整合版。**

* **双击即用**：不做"敲命令安装 + 手动开浏览器"；自动完成「便携 Node 准备 → dsh 安装 → 服务启动 → 自动打开界面」。形态 = Python(tkinter) GUI 启动器 + .bat 一键入口。

* **绿色便携**：所有运行时数据（Node / dsh / 会话 / 缓存 / TEMP）落本目录（`DSH_HOME=runtime/dsh-home`；npm 缓存、pnpm store、TEMP 重定向 `runtime/` 下），整目录拷走、免写系统、不自装 Python/Node。**零第三方 Python 依赖（仅标准库）**。

* **pip 缓存也留在绿色目录**：pip 默认把 wheel 缓存写到 `%LOCALAPPDATA%\pip\Cache`（C 盘）。所有 `pip install` 都显式带 `--cache-dir runtime/pip-cache`（`launcher.prepare_desktop_deps`、`desktop-shell.ensure_pywebview`），`build_exe.bat` 则设 `PIP_CACHE_DIR=%~dp0runtime\pip-cache`。注意 pip 解包用的临时目录仍是系统 `%TEMP%`，只保证**持久缓存**不落 C 盘；`proxy_tools` 等 wheel 是被缓存的正常产物，不是额外手动依赖。玩家不会主动清这些目录，所以启动器「清理更新缓存」按钮统一清理 `CLEANABLE_CACHE_DIRS` 五处：`runtime/update`（升级暂存）、`runtime/npm-cache`、`runtime/pnpm-home/store`（pnpm 真实内容寻址存储）、`runtime/pnpm-store`（v1.0.51 误配置留下的空目录，兜底清理）、`runtime/pip-cache`；被占用的文件跳过。刻意不包含：`runtime/backup`（有独立按钮）、`runtime/webview2_data`（登录态与站点数据）、`runtime/npm-userconfig`（配置）、`runtime/pnpm-home` 本体（只清其 `store` 子目录）、`runtime/tmp`（运行中进程正在使用的临时文件，强删可能打断 npm/pip/服务）。

* **npm / Node / pnpm 的 C 盘缓存边界（实测结论，改动前先读）**：npm 由 `npm_config_cache` + `npm_config_userconfig` + `npm_config_global=false` 全部重定向，新安装不写 `%LOCALAPPDATA%\npm-cache`、`~/.npm`、`~/.npmrc`；Node 本身没有持久缓存，本机 `%LOCALAPPDATA%\node\corepack`、`%LOCALAPPDATA%\node-gyp` 均不存在，`NODE_COMPILE_CACHE` 未启用。pnpm 只设 `PNPM_HOME` 时 store 落在 `runtime/pnpm-home/store`（绿色目录内，不写 C 盘）。**铁律：不要给 pnpm 另指 store 位置**——`npm_config_store_dir` 环境变量与 `.npmrc` 的 `store-dir` 对 pnpm 11 本来就被忽略；而写进 `pnpm-workspace.yaml` 的 `storeDir` 虽然生效，却会让 pnpm 认为"当前 store 与 node_modules 的 `.modules.yaml` 记录不一致"，直接抛 `ERR_PNPM_UNEXPECTED_STORE`，**拒绝一切安装/卸载**（v1.0.51 踩过：插件装不上、卸不掉，只能 `pnpm install` 重建依赖树才能恢复）。启动器由 `remove_profile_store_dir_override` 幂等删除这个旧覆盖，保持 store 与 node_modules 天然一致。

* **网络**：镜像自动检测（国内优先、失败回退官方）；更新检查优先 npm dist-tags，不畅再退 GitHub/Gitee。

* **自更新**：两套**完全独立**通道——官方核心（`runtime/dsh/`，GUI「检查更新」）+ 绿色版外围（程序根目录，GUI「检查绿色版更新」）；核心升级默认自动备份（配置项 `auto_backup_on_dsh_upgrade`，GUI「常规设置」可关闭），失败给出手动地址。**注意**：该开关只影响 dsh 核心升级备份，不影响绿色版外围更新自身的 `runtime/update/backup` 机制；所有"会自动备份"的提示文案（升级确认底部、完成弹窗）必须随开关切换，避免误导。

* **桌面壳**：默认独立桌面窗口（pywebview / WinForms / WebView2，标题「DeepSeek Harness 桌面版」），可一键切回网页窗口；桌面版固定单实例。

* **内置插件（14 款，纯插件不改官方文件）+ 可视化插件管理**：查已装 / 搜索（npm 注册表 + GitHub 官方 dsh-plugin 话题）/ 安装 / 移除 / 本地插件目录安装 / 加载推荐。已安装列表支持多选与右键菜单（更新插件 / 卸载 / 启用·停用 / npm 页面 / 复制包名，启用停用项按选中插件当前状态动态出现），并带「功能描述」列（读已装副本 package.json 的 description）；工具栏提示与 README 内置插件章节均注明「不需要时停用即可，停用后完全不加载、不影响其他插件与官方版本，无需特意卸载」；状态与启停按钮用红绿区分（绿=已启用，红=已停用）。含虚拟桌面 CUA（隐藏桌面接管自动电脑操作，试验测试版，默认停用，需在插件管理手动启用）。

* **数据维护**：官方"归档"只是隐藏（日志 + 注册表全保留）；提供可视化删会话 / 归档。

* **默认工作区不写死**：自动检测与 `runtime/tmp` 的冲突（`os.path.commonpath` 判冲突）并解析安全默认值；`config.json` 的 `default_workspace` 可覆盖（冲突则警告回退）。

## 二、当前状态（版本 / 发布 / 仓库）

* **版本唯一来源 = launcher.py** **`GREEN_VERSION`**；`GREEN_VERSION_DATE` 由 `release_upload.py` 打包当天自动回写（禁止预写未来日期）。zip 名与发布均以此为准。当前版本 **v1.0.55**（2026-12-27 发布）：虚拟桌面 CUA 插件（dsh-virtual-desktop，试验测试版）改为**默认停用**（源码 `package.json` 标 `launcher.defaultDisabled: true`，新装与老用户升级同步时由 `update_bundled_plugins()` 一次性移入停用列表，需要时在插件管理手动启用）；插件管理增强：已安装列表右键菜单支持「更新插件 / 启用·停用 / 卸载插件」，状态列与启停按钮红绿着色（绿=已启用、红=已停用），已安装与搜索列表新增「功能描述」列并支持悬停完整描述气泡；工具栏提示与中英文 README 补充「内置插件停用即可完全不加载、无需特意卸载」；核对修正 14 个内置插件 package.json 描述。上一版本 v1.0.54 的虚拟桌面 CUA 试验版能力（隐藏桌面运行 CUA、预览小窗、人工接管、手动启动与兼容配置、通用 Win32 原生菜单）保留，仅默认状态改为停用。

* **形态**：tkinter 启动器 + 便携 Node/Python + 绿色 zip 分发 + 内置桌面壳 + 双通道自更新。

* **仓库**：GitHub `LiuJunheng/DeepSeekHarnessGreen` + Gitee `liujunheng/DeepSeekHarnessGreen`。协议统一 Apache-2.0（外壳 + 全部内置插件）。

* **发布源平台 = Gitee**（当前）：代码/tag 只需 `git push gitee master --tags`，GitHub 自动同步 Gitee 的代码与 tag；**但 Release 资产不会自动同步，双平台各自单独上传绿色 zip**。源平台方向历史上多次反转，**每次发版前先确认当次源平台**。

* **Release 只传一个绿色 zip**（`plugins/`、`skills/` 已在 zip 内），不再单打 skill/插件 zip；打包排除 DEV\_NOTES.md 与 .gitignore，保证 zip 内容与仓库一致。

* **绿色版自更新升级为独立更新程序** **`DSH_Update.exe`**（内嵌 python，`build_exe.bat` 同时构建；更新时自我复制到 `runtime/tmp/<name>_worker.exe` 从副本覆盖自身）。

* **凭据**：GitHub Release 用 `GH_TOKEN` 环境变量（可自动建 Release/传资产）；Gitee 需用户 PAT（存 project memory，勿写死进代码/文档）。GitHub 上传前须确认 `GH_TOKEN` / gh CLI 就位。

* **官方 dsh 更新检测用双数据源合并候选**：`dsh_github_releases()`（分页拉全部 tag，`_dsh_tag_to_version()` 兼容 `dsh-v`/`v`/裸版本号）+ `dsh_npm_versions()`（npm 全量版本，用于判断某 tag 是否可安装）→ 合并（可安装优先、从新到旧）。因源码 tag 不一定在 npm（如 0.1.2-alpha.1 只发 GitHub）→ 详见坑 13。

## 三、约定 / 规范（本项目规则）

* `.bat` 一律纯 ASCII + CRLF；`.ps1` 里不写中文常量（PS 5.1 对无 BOM UTF-8 按系统 ANSI 解码），脚本保持纯 ASCII。

* 变量名英文全称不缩写；代码注释用中文；不用简写语法。C# 不用 `var`；Unity 用代码自动找组件赋值。

* Python 最少依赖、相对路径装环境、不动系统 python、不用 C 盘默认路径；Windows 提供 bat 一键运行 + GUI。

* 文案包装优先用三国历史典故（本站发布页 `pages/` 除外，站点文案已明确不用三国）。

* **发版纪律**：

  * 版本日期 = 制作当天真实日期（`release_upload.py` 自动回写 `GREEN_VERSION_DATE`）。

  * 上传 / 发布 / 推送前必须先经用户确认；`git push --force` 等改写操作尤其要先展示。

  * 中文 commit / Release 正文一律规避 PowerShell ANSI（见编码坑，用 UTF-8 消息文件）。

  * Gitee 同名附件上传不覆盖 → 先按 attachment id 删旧；建 Release 必带 `target_commitish=master`（否则 400）。

* **每次改动后同步更新项目 md**（README.md / DEV\_NOTES.md，及涉及插件的 plugins/\*/README.md）；通用类经验同步回 `dsh-deploy-maintain` skill。

* **所有 UI 多语言化必须遵循 `doc/I18N_SPEC.md`**：
  * Tkinter 控件三步走（赋值 + 布局分行 → 注册 `_i18n_widgets` → 加 locales key）。
  * `locales/zh.json` 和 `locales/en.json` 必须同步，每次改完跑对齐验证脚本。
  * 默认 / fallback 一律 `zh`，bridge `_dsht` 禁止跨语言兜底。
  * 插件 JS 必须有 `_dsht()` + `i18nTick` 监听 `dsh-i18n-change` 事件。
  * 插件 WebUI 侧完整规范已沉淀到 skill：`skills/dsh-deploy-maintain/references/i18n-webui-plugin.md` + `templates/i18n_client_template.js`；tkinter 通用规范：`skills/python-tkinter-desktop-dev/references/i18n_gui.md`。

## 四、核心架构（launcher.py）关键设定

* **零第三方依赖**（仅标准库）；`build_env()` 把 npm 缓存 / pnpm store / TEMP 全部重定向 `runtime/` 下。

* **dsh 启动**：`node <dsh>/node_modules/@deepseek-ai/dsh/lib/bin.js web --port 3080 --no-open`。**stdin 必须** **`PIPE`** **保持打开**，否则 dsh 读到 EOF 静默退出（"Failed to fetch"）。

* **便携 Node 版本自动升级（2026-11-22 更新）**：dsh `0.2.3-alpha.2` 起 `engines` 要求 Node **24.x ≥ 24.22.3**（26.x 需 ≥ 26.13.1），内置默认版本改为 **24.22.3 LTS**（`config.json` 会在启动时自动迁移）。`prepare_node()` 每次启动用 `node --version` 实测实际版本；低于 `config.node_version`（若配置值本身低于 `NODE_MIN_VERSION` 则改用默认版本）就自动下载升级；升级失败只记日志并继续用旧版，不阻断启动；升级成功后清理旧 `runtime/node/node-v*` 目录。`find_node_exe()` 按目录版本号取最高，防止旧目录残留导致回退。版本比较用数字元组而非字符串，26.x 不会被 24.x 下限误判。注意 dsh 的 engines 是 `^24.22.3 || >=26.13.1`（不包含 25.x）；启动器只会下载 24.22.3，若用户手工往 `runtime/node` 放 25.x 目录，`find_node_exe()` 会取它并放行，需手工移除。

* **关键补丁（全部幂等；install\_dsh 末尾 + start\_server 前各打一次，因 dsh 升级重装会还原 node\_modules 内文件）**：

  * `patch_web_startup()`：放开绑定 `0.0.0.0`（局域网）。新版 dsh 有两道 wildcard 守卫，都要放行：`dsh-web-app/lib/startup.js` 的 CLI 校验 + `dsh-host-webserver/lib/index.js` 的 Config schema 校验；只放行 `0.0.0.0`，其它 wildcard（如 `::`）仍拒绝。

  * `patch_lan_api_trust()`：信任围栏改 hostname 比较（Chrome 150+ 无端口 Origin 全 /api 403）。v4（dsh 0.2.1-rc.2+）只改 `isSameAuthorityOrigin()` 里的一行比较，不再注入 `trustedHosts`。

  * **局域网信任主机（2026-10-18）**：新版 dsh 已移除「绑定 0.0.0.0 时自动把 lanAddresses 并入 trustedHosts」，`dsh-web-app` 只透传显式 `--trusted-host`。因此 `build_server_command()` 在 `dsh_host=0.0.0.0` 且 `trusted_hosts` 为空时，自动把本机局域网 IPv4 逐个作为 `--trusted-host` 传入；显式填写则只信任填写的地址（保持原交互语义，且不再依赖运行时代码注入）。

  * `patch_frontend()`：注入心跳脚本 + `crypto.randomUUID` polyfill。

* **WebUI 单页面去重**：后台心跳 `127.0.0.1:3081`，窗口 180s；心跳 URL 用 `location.hostname` 适配局域网；**手动打开（force=True）不拦截，自动（force=False）排重**。

* **窗口尺寸记忆（2026-11-01）**：启动器主窗口在点「保存设置」时把当前尺寸写入 `launcher_window_width/height`（下限 1000×660，不限制上限，启动时恢复并夹到下限）；桌面窗口由 `desktop-shell.py` 在 `events.closing` 时写回 `desktop_window_width/height` 与 `desktop_window_maximized`（下限 900×600），启动时按记忆值 `create_window(maximized=...)`。桌面窗口是独立进程，启动器 `sync_gui` 保存前会先从 `config.json` 重新读取这三个桌面字段，避免内存里的启动旧值覆盖桌面窗口刚写的新值。pywebview 6.2.1 没有可查询的 maximized 属性，最大化状态用 `events.maximized` / `events.restored` 跟踪。

* **新版 dsh web 认证（0.1.2-alpha.2+）**：首次访问需打开带一次性 `?token=<launchToken>` 的认证地址换取 30 天 Cookie 才放行，裸地址 401。launcher 每次启动后从 server.log **最新启动块**解析 token（`_read_launch_token`）+ 拼认证地址（`_web_auth_url`，含"端口已就绪但 token 未打印"的竞态等待）→ `open_ui` / `wait_and_open` / `launch_desktop_shell` 统一使用；桌面壳经 `--url` 接收认证地址（详见坑48）。

* **防火墙**：`dsh_host=0.0.0.0` 时用 netsh 放行 3080 入站 TCP（须管理员，失败仅记日志）。

* **桌面壳**：`desktop-shell.py`（pywebview），`webview.start(on_ready, icon=...)`；用 PID 文件 + OpenProcess/GetExitCodeProcess 判存活排重（别用页面心跳）；服务未就绪先显示提示页、就绪后切真实界面。入口仅 GUI「桌面窗口」按钮（pythonw 直启无黑窗）。

* **命令行**：`--start`(守护) / `--stop` / `--purge-archived` / `--purge-session <ID>` / `--restore-session <ID>` / `--install-plugin` / `--remove-plugin`。

* **内置插件自动同步**：`update_bundled_plugins()` 把 `plugins/` 源码镜像进运行副本（逐文件 MD5 比对、只写变化、清理源码已删陈旧文件）；入口＝打开插件管理窗口 / 「一键安装内置插件」/ 绿色版更新后首启。首启同步的触发条件有两路（`bundled_sync_pending()`，2026-10-27 补第二路）：① 启动器内更新流程退出前写的 `runtime/pending_bundled_plugin_check` 标记；② `runtime/last_run_version.txt` 记录的版本号 ≠ 当前 `GREEN_VERSION`（没记录也视为不同）—— 覆盖「手动解压覆盖 zip」这类没有标记的更新。同步成功才写版本号+清标记，失败保留待下次重试；结果**只写启动器日志，不弹窗**（见插件开发坑 26）。

* **退役 bundle 自动清理（2026-10-29）**：官方 `@deepseek-ai/dsh-experimental-agent-team-web-profile` 在 0.1.6 后不再发布，Web UI 合并进 `dsh-experimental-agent-team-profile`；旧版 dsh 写进 profile 的 `dsh.profile.bundles` 会残留，启动时打印 `cannot resolve profile bundle ... skipping`（功能不受影响，但像插件损坏）。`_prune_retired_bundles()`（在 `_apply_all_patches` 内调用）按常量 `RETIRED_OFFICIAL_BUNDLES` 幂等移除，只改 bundles 列表、不动 dependencies、不删文件。2026-11-22 起该常量按官方 `@deepseek-ai/dsh-official-bundles` 的 `RETIRED_BUNDLES` 取**版本并集**：0.2.3-alpha.1 新增 `dsh-experimental-agent-team-profile` 与 `dsh-personalized-recommendations`（后者退役后推荐组件由 `dsh-web-app` 直接挂载，总开关在「设置 → 通用设置」），旧的 `dsh-experimental-agent-team-web-profile` 仍保留给停留旧版的环境。新版 dsh 自己也会清理，启动器这一层是旧版 profile 与手工解压覆盖场景的兜底。

* **pnpm 构建白名单已自动化**：`ensure_pnpm_native_allowbuilds`（装插件/环境时幂等补原生依赖 `false`）+ `auto_allow_git_build`（`ERR_PNPM_GIT_DEP_PREPARE_NOT_ALLOWED` 时从报错提取含完整 commit 的 allowBuilds key 写 `true` 并重试，幂等）。**绿色版 zip 不含 runtime/，此补丁必须在启动器内自动做**。

* **dsh 升级后自愈（`update_dsh`** **成功后自动执行** **`_heal_after_core_upgrade`，根治坑47）**，四步串联：① `_remove_incompatible_bundles` 移除黑名单 `UPGRADE_INCOMPATIBLE_BUNDLES`（dshmarket）＋历史启动日志（server.log 尾部 300 行）定位到的不兼容 bundle；定位判定 `_extract_bundle_from_log`＝日志含 `UPGRADE_INCOMPATIBLE_LOG_KEYWORDS` 关键字（`does not provide an export`/`is not in cache`/`ERR_MODULE_NOT_FOUND`/`Cannot find package`/`SyntaxError`）＋堆栈路径命中 profile 的 bundles **且** dependencies（内置 bundle 不在 dependencies 永不误删）→ ② `_heal_profile_dependencies` 补宿主核心声明的 peer 依赖（autoInstallPeers:false 不会自动装）＋把 profile 自身与 file: 本地插件的核心依赖版本同步到宿主已装版本 → ③ `_rebuild_dependency_tree` 便携 pnpm `install --force --no-frozen-lockfile` 强制重建（复用 BOM 清理＋allowBuilds 补丁）→ ④ `_smoke_verify_core_upgrade` 独立子进程冒烟启动验证端口监听；失败再从探针日志定位 1 个不兼容 bundle 移除重建重试（最多 2 轮，每轮只删 1 个避免误删）。服务运行中跳过冒烟。任一步失败只记警告不阻断「更新已成功」返回。

* **【关于】对话框**：右上角「关于」入口，含作者/版本/仓库/发布主页；GitHub 仓库 / Gitee 仓库 / 发布主页 / 官方仓库 以**可点击链接文字**呈现（蓝色 + 手型光标，`<Button-1>` 绑 `webbrowser.open`），底部仅留「关闭」按钮。链接项用 `(url, 显示文本)` 元组 + `isinstance(value, tuple)` 判断。发布主页常量 `GREEN_HOME_PAGE_URL`（GitHub Pages 地址）在信息表引用。

## 五、避坑经验（按主题聚合，均实证）

### 编码坑（最常见，必看）

1. **PowerShell 调 REST 发中文变** **`?`**：`Invoke-RestMethod -Body $str` 按本地 ANSI(GBK) 序列化。必须 `[System.Text.Encoding]::UTF8.GetBytes($json)` + `-ContentType "application/json; charset=utf-8"`。
2. `.ps1` 里写中文常量会被按 ANSI 读 → 脚本保持纯 ASCII；中文 body 拆独立 UTF-8 文件用 `ReadAllText(path,[Text.Encoding]::UTF8)` 读入；中文校验走 python，别在 PS 里 `-match "中文"`。
3. git commit 带中文经 PowerShell 变 `?` → 一律用 UTF-8 消息文件 `git commit -F <file>`，不用 `-m "中文"`。
4. `Compress-Archive -Path "plugins\dsh-xxx"` 会丢 `plugins/` 前缀 → 打 zip 传递目录名；最稳用 Python `zipfile` 打包并 `tar -tf` 复核根结构。
5. PowerShell 里 `"$uploadUrl?name=..."` 的 `?` 会被当变量名吞 → 用 `${uploadUrl}` 花括号界定。

### dsh 集成坑

1. dsh bin 入口是 `node_modules/@deepseek-ai/dsh/lib/bin.js`，别依赖 `node_modules/.bin/dsh.cmd`（会混系统 node）。
2. 不设 `DSH_HOME` 会写用户主目录；Windows 上定位 npm-cli 发行根用 `os.path.dirname(node_exe)`（Linux/Mac 多退一层）。
3. auto 镜像的 `npm install` 不会自动挂 `--registry`（`is_auto` 分支没加）→ 国内很慢甚至卡住。
4. 官方刻意拒绝 `--host 0.0.0.0` → 必须 `patch_web_startup()`；升级重装会还原，补丁幂等重打。
5. **Chrome 150+ 无端口 Origin 403**：官方 `new URL(origin).host === hostUrl.host` 精确比较，loopback 请求 Origin 不带端口 → 全 /api 403。补丁改 hostname 比较。排查"该放行却 403"→ 先给被拒出口加含 UA/Origin 的日志。
6. `crypto.randomUUID` 在 http + 非回环 IP 下用不了 → 注入基于 getRandomValues 的 polyfill。
7. node\_modules 内所有官方文件补丁都会被 dsh 升级重装还原 → 一律在 install\_dsh + start\_server 双点幂等重打。
8. **官方 dsh「npm 与 GitHub 不同步」，只查 npm dist-tags 会漏更新**：官方每个版本发 GitHub（tag `dsh-v<ver>`）但不一定同步 npm；源码 tag 无法直接安装（ETARGET）。检测必须同时拉 GitHub Releases 全 tag + npm 全版本（见第二节）。
9. **npm registry JSON 比 `npm view` 更全更快**：`GET https://registry.npmjs.org/<pkg>` 返回完整 `dist-tags` / `versions` / `time`（每个版本的发布时间戳），一次 HTTP GET 顶三次 node 子进程。`time` 里有三个特殊 key（`modified`=包最后更新 / `created`=首次发布 / 各版本号），解析时要把前两个跳过。2026-09-17 起 `dsh_latest_version` / `dsh_dist_tags` / `dsh_npm_versions` 全改用 `dsh_npm_registry_json()` helper，顺手解决了「npm dist-tags 行没发布时间」的老问题。镜像源自动跟随 resolve_mirror，npmmirror 与官方源都返回完整 time 数据。

10. **DeepSeek 官方模型 id 与定价会"静默换挡"，任何硬编码都会过期（2026-09-10 实证）**：官方 2026-08-17 起改峰谷定价，2026-09-10 12:00（北京时间）起再下调 Flash 系列——命中 0.10→**0.04** / 未命中 3.0→**2.0** / 输出 9.0→**8.0**（元 / 每百万 tokens，均为高峰价；空闲时段为表中一半，V4-Pro 本档未变：0.30 / 9.0 / 27.0）。同时**主力 id 换成 `deepseek-flash`（= DeepSeek-V4.1-Flash，1M 上下文 / 384K 最大输出 / 支持图片）**：`deepseek-v4-flash` 与 `deepseek-v4-flash-vision-exp` **已退役**（请求仍受理，由 V4.1-Flash 服务并按 Flash 计价），`deepseek-v4-pro` 自 **2026-09-14 12:00** 起也整批路由到 V4.1-Flash并按 Flash 计费。三类后果与处置：

   * ① **会话 `message.source.model` 记的是"当时"的 id** → 价格表键名对不上就静默掉进 `fallback` 算错钱。默认表必须把三个 Flash 系 id 并到同一单价、并保留 v4-pro 自身单价到退役完成。
   * ② **DSH 包内置目录仍公布退役 id**：`@deepseek-ai/dsh-llm-deepseek` 的 `DEFAULT_MODELS` 仍列 4 条（含 3 个退役 id），WebUI 模型选择器照旧展示，其中 v4-pro 的 description 还写着"更强、更贵"，9-14 之后属**误导**（9-10 实测 `latest` = `next` = 已装的 `0.1.5-rc.1`，无新版可升）。
   * ②的处置：**不要手改 node_modules**（升级重装必被覆盖，见坑 7）。当前默认模型 `deepseek-flash` 与官方一致，**不需要改**；如需屏蔽退役条目，正解是写 `$DSH_HOME/settings.yaml` 的 `llm-deepseek.models` 显式列表（settings 层热重载、随升级保留），但它会一并屏蔽官方未来新增模型，属"钉版本"，非必要不做。
   * ③ **`@deepseek-ai/dsh-acp-app/cordis.patch.yml` 仍硬编码 `model: deepseek-v4-flash`**（自动化 ACP 入口，非 WebUI）。同为 node_modules 内官方文件 → 只记录、不手改，随官方 dsh 版本跟进。
   * **内置插件里只允许 `plugins/dsh-usage-stats/lib/client.js` 一处持有价格表**。改价时必须**四件套一起改**：价格值 + 模型键名 + `PRICES_KEY` 版本号（`v3`→`v4`，否则老浏览器 localStorage 里的旧表继续盖住新默认值）+ 插件 README。**教训**：任何"默认值"若被持久化层（localStorage / settings）优先读取，改默认值必须同时升 key 版本，否则改了等于没改。

11. **官方 v0.1.6-alpha.1（2026-09-15 GitHub pre-release，npm 走 alpha tag）兼容性审计：无需改任何代码**。破坏性变更逐项核对：
   * **全不沾边**：项目无 PTC / workflow / E2B / Ralph 引用；插件无 `agent/session-start` 或 `agent/created` 钩子；无人调用被弃用的 `snapshotEvents` / `eventAt` / `ownEvents`（dsh-session-rewind 是直接读盘 session.jsonl 跨版本容错解码，dsh-usage-stats 走官方推荐的异步 `sessionQuery.readSurface`/`traceSession`）；无插件实现 `SandboxProvider.confine` / `ShellExecutor.start`；无插件清理被移动的 request-images 缓存；launcher.py 从不写 `llm-deepseek.api.baseURL`（只同步 settings.yaml 的 locale.preference）。
   * **文档提示级**：v0.1.6 起 DeepSeek 默认走 Messages 协议 + Files API 复用图片。若用户手动配过旧官方根地址（`llm-deepseek.api.baseURL = https://api.deepseek.com`），需删掉或改为 `https://api.deepseek.com/anthropic`。启动器与内置插件从未写过该配置，无需改代码，发版说明提示即可。
   * **观察项（本次不动作，后续版本再看）**：dsh-file-browser 客户端用的 `sessions.provideInfo` / `resolveAgentScope`（已有 0.1.1/0.1.2 兼容分支）；dsh-session-import 写 `attachments/v1/objects` 路径（Files API 复用是新增、不删旧路径）；dsh-archive-purge 与官方新增"设置→已归档会话列表"功能重叠（互补不冲突）；官方修复轮次分叉语义 → dsh-session-rewind 的 `sessions.fork` 行为更准（利好）。
   * **版本策略**：launcher 默认装 npm `latest`（仍 = 0.1.5-rc.1），0.1.6-alpha.1 在 `alpha` tag，升级检查不会推送；**等进 latest / 稳定版再升**，别主动装 alpha。

12. **v0.1.6-alpha.2 typert-loader 新增硬校验: 所有 invocation result codec 必须有 `.create()` 工厂**（2026-09-17 实测）。旧插件手写的纯配置对象 `{ mode: "strict", typeSymbol, schema }` 不再够用, 必须改成统一走 `strictCodec(name, schema) => ({ mode, typeSymbol, schema, create: () => schema })` 工厂。典型症状: 插件树加载阶段直接崩, 堆栈里不一定有 node_modules 路径 (typert-loader 在 import 后立即校验), 错误消息形态为 `typert-loader: <包名> invocation "<包名>#xxx" result codec has no create() factory`。实测案例: dsh-cost-meter v1.7.16 裸对象被拒, 作者当天连出 13 个版本, v1.7.28 补上 `create: () => schema` 工厂后过校验。这类错误 launcher 自愈的 `_extract_bundle_from_log` 已新增 typert 消息精确匹配模式 (\"<包> invocation\" / \"typert-loader: <包>\") 覆盖。**第三方插件在 profile 的 dependencies/bundles 里, launcher 升级 dsh 核心时不会自动更新它, 用户需点一次「安装环境」让 pnpm 重建 profile 依赖树同步兼容版本**。

13. **dsh 0.2.1-rc.2 的 trust / wildcard 结构大改（2026-10-18 实测，三处同时失效）**：
   * `dsh-client-connection` 重写为 `isTrustedApiRequest(request, trustedHosts, bindHost, protocol)` + `isBindAddressAuthority`，旧锚点 `original_trust` / `original_privileged` / `original_route` 等全部消失；`webRuntime.lanAddresses` 服务也不存在了。**症状**：启动日志「跳过 client-connection 段1/段2 补丁: 目标代码结构不匹配」+「局域网补丁未生效」。处置：v4 只补 `isSameAuthorityOrigin()` 的 `originUrl.host === hostUrl.host` → `hostname` 比较；局域网信任改由 `build_server_command` 追加 `--trusted-host`。
   * `dsh-web-app/lib/startup.js` 不再有 `options.host === "0.0.0.0"`，改成通用 `isWildcardHost(options.host)`；同时 `dsh-host-webserver` 的 Config schema 也用 `isWildcardAddress(parsed)` 抛错。**症状**：局域网模式启动直接报 `--host 0.0.0.0 is an unspecified (wildcard) address`（第一道）或 `webserver: host "0.0.0.0" is an unspecified (wildcard) address`（第二道）。处置：两道守卫都只放行字符串 `"0.0.0.0"`，其它 wildcard 继续拒绝。**只补一道不够**。
   * 认证补丁锚点也变了：`requestRejection()` 只剩 `admit(request)` 委托，`authorizeIndex(req, res)` 变成 `authorizeIndex(request, response)` 并委托给 `browserAuth.authorizeIndex`。关 auth（`dsh_require_auth=False`）时要改 `admit()` 里 `if (this.browserAuth.isAuthenticated(request, secure)) return { peer: this.browserPeer };` 为直接返回 `browserPeer`，并在 `authorizeIndex` 开头 `return true;`。旧锚点找不到会静默跳过 → 用户以为关了认证但裸地址仍 401。
   * **验证方法（无需浏览器）**：`curl -H "Host: 127.0.0.1:<port>" -H "Origin: http://127.0.0.1" http://127.0.0.1:<port>/api` → 401 表示 Origin 比较已放行（无 Cookie 才 401），403 表示围栏仍拒绝；再用 `Host: <局域网IP>:<port>` 验证 `--trusted-host` 是否生效（401=已信任，403=未信任）。**别用首页 `/` 判断**：index 路由不走 Host 围栏，403 问题只在 `/api` 暴露。

14. **局域网模式 dsh 会多打印一行 `dsh web: listening on 0.0.0.0 ...`（没有 token）**（2026-10-18 实证）。`_read_launch_token()` 原来用 `re.search(r"dsh web:\s*(\S+)")` 取**第一条**匹配，局域网模式下第一条是 `listening`，解析不到 token → `_web_auth_url()` 回退裸地址 → 界面 401、桌面窗口打不开，日志表现为「服务已就绪: http://127.0.0.1:3080」后面没有 `?token=`，且每条局域网地址都间隔 8 秒（等待 token 超时）。修复：用 `re.findall` 收集所有 `dsh web:` 后的 URL，**从后往前**找带 `token=` 的那条。本机模式不受影响，因为本机模式没有 `listening` 这一行，容易漏测。

15. **更新程序跳过 `config.json`，老用户会一直保留旧 `node_version`（2026-11-22 复核）**：`update_agent.py` 覆盖安装时明确跳过 config.json（保护用户配置），所以只改 `DEFAULT_CONFIG["node_version"]` 对已装用户无效。正解是做运行时检测：读实际 `node --version` 与 `NODE_MIN_VERSION`（24.22.3，dsh 0.2.3-alpha.2+ 对 24.x 的 engines 要求）比较，过低才自动升级；同时 `find_node_exe()` 在存在多个版本目录时必须按版本号取最高，否则旧目录先被遍历到会「升级后又用回旧版」。升级失败不要阻断启动（旧版 dsh 仍可运行）。

16. **dsh 0.2.3-alpha.1：认证层换血 + 客户端产物压缩（2026-11-22 实测）**：
   * 认证从 `BrowserAuth` 换成 `ConnectionAuthentication` 服务 + 新包 `@deepseek-ai/dsh-host-authentication-token`，`authorizeIndex()` 删除 → `patch_auth` 的 v2/v1 锚点全部失效。处置见第四节「web token 认证开关」的三代锚点说明（v3 两处 `this.authentication.authenticate(...)` 替换为 `{ peer: this.browserPeer }`）。
   * `dsh-client-ui-commands/lib/client.js` 等客户端产物改成**压缩单行**（无换行 / tab），`patch_commands_backoff` 的多行锚点永远匹配不到，只会打「文件结构不匹配」。处置：增加一段不含模板占位符的短锚点 `if(entry.state===\`failed\`)throw new Error(\`command directory warmup failed:`，在 `throw` 前插入 1.5s 退避（不改 throw 语义，避免依赖压缩后被改名的 `abortReason` 等标识符）；幂等标记用 `setTimeout(resolveDelay,1500)`。**教训**：凡是给 `lib/client.js` 打补丁，锚点必须同时覆盖可读多行与压缩单行两种产物。
   * **压缩产物里绝对不能把 `if` 包成花括号块（2026-11-23 实测踩坑）**：原文 `if(entry.state===\`failed\`)throw ...` 之后紧跟的两个 `}` 分别关闭 `while` 和 `ensureReady` 方法。替换成 `if(...){await 退避; throw ...}` 会多开一个 `{` 却吃掉方法的右括号，浏览器端报 `SyntaxError: Unexpected token '{'`，模块「loaded without registering」，连带 `dsh-client-ui-model-selection` / `-message-feedback` / `-permission-presets` / `dsh-session-log-export` 全部加载失败。正确写法是**两条并列 if、不新增花括号**：`if(failed)await new Promise(function(resolveDelay){setTimeout(resolveDelay,1500)});if(failed)throw new Error(...)`。已写坏的安装由 `minified_broken_replacement` 分支在下次启动时自动改回。
   * 退役 bundle 列表见第四节「退役 bundle 自动清理」注释（新增 `dsh-experimental-agent-team-profile`、`dsh-personalized-recommendations`）。
   * **工作目录边界改为跟随检出目录**：`sandboxPolicy.resolve({ session }).workspaceRoot` = `workingDirectory.get(session) ?? header.cwd`，`enter_worktree` / `exit_worktree` 会移动它，而 `session.header.cwd` 仍是原始项目。文件树、目录列举、目录监听都应读 `resolve()`，否则 worktree 会话会显示原始项目。已改 `dsh-file-browser`（`homeRootOf`）与 `dsh-sidebar-extend`（`sessionCwdOf`）：优先 `resolve()`，回退 `header.cwd`，旧版 dsh 无 `resolve` 自动兼容。
   * **API 稳定性复验（2026-11-22）**：`sessionProjections.cachedSnapshot` / `sessionProjectionCache.cachedSnapshot` / `cachedPredecessorTitle` 仍在（lan-visibility 取标题无需改）；`dsh-client-modules.resolveMeta()` 仍按 `dsh.client` + `exports["./client"]` 解析源码式客户端插件（`meta.stylesheets` 可选）；`tool/result.error` 为 `{ name, code }`（rewind 已补 `name` 兜底）。
   * 验证：用 `runtime\python\python\python.exe` 跑临时脚本，把 0.2.2-rc.1 与 0.2.3-alpha.1 的 `dsh-client-connection/lib/index.js`、`dsh-client-ui-commands/lib/client.js` 各拷一份到临时 `DSH_DIR`，用 `Launcher.patch_auth` / `Launcher.patch_commands_backoff` 实跑「关闭 → 幂等 → 还原」，两端都应逐字节回到原文。

17. **dsh 0.2.3-alpha.1 上游包版本自相矛盾，装完直接起不来（2026-11-22 实测）**：
   * 症状一：`dsh-app-boot@0.2.3-alpha.1` 从 `@deepseek-ai/cordis-plugin-loader` 导入 `EntryValidationError / formatIssues / relocate / validateOptions`，但它的 manifest 仍写 `~1.1.0`，npm 装到 1.1.0 → 启动即 `SyntaxError: The requested module '@deepseek-ai/cordis-plugin-loader' does not provide an export named 'EntryValidationError'`，进程退出码 1。
   * 症状二：把 loader 换成 `1.2.0-alpha.1` 后，启动报 `Cannot read properties of undefined (reading 'call')`（loader 内部 `Service.prototype[Service.resolveIntercept].call`）。cordis `4.1.0` 只有 `resolveConfig`，`resolveIntercept` 是 `4.2.0-alpha.1` 才有的。
   * 正解：把 `next` 频道整套换齐，**core（`runtime/dsh/node_modules`）与 shared（`runtime/dsh-home/profiles/node_modules`）两棵树都要换**：`@deepseek-ai/cordis@4.2.0-alpha.1`、`@deepseek-ai/cordis-plugin-loader@1.2.0-alpha.1`、`@deepseek-ai/cordis-plugin-include@1.2.0-alpha.1`、`@deepseek-ai/cosmokit@1.10.0-alpha.1`、`@deepseek-ai/schemastery@3.20.0-alpha.1`。这五个互相在 peer 里要求同一套 next 版本；`cordis@4.2.0-alpha.1` 保留 `resolveConfig`，对 4.1 的旧调用方向后兼容。
   * 验证：`node .../dsh/lib/bin.js --version` 输出 `0.2.3-alpha.1`；`node .../dsh/lib/bin.js web --port 3081 --no-open --host 127.0.0.1`（带 `DSH_HOME` 环境变量）25 秒内监听端口并打印 `dsh web: http://127.0.0.1:3081/?token=...`，带 token 的 GET 返回 303。
   * **注意**：这套手动替换会被「重新安装 / 升级 dsh」覆盖；若仍装 0.2.3-alpha.1，同版本重装会复发。稳妥做法是回 npm `latest`（0.2.2-rc.5，loader 1.1/cordis 4.1 自洽），或等 0.2.3 正式版修好 manifest。旧包已备份在 `%TEMP%\cordis_loader_backup_1.1.0` 与 `%TEMP%\cordis_next_backup`。

18. **dsh v0.3.0（alpha.1 源码审计 + rc.1（0.3.0-rc.1）npm 实测复核）兼容性结论：启动器与内置插件全部兼容，无需改代码**：
   * **方法**：先用 `api.github.com/contents` 读 alpha.1 源码（`raw.githubusercontent.com` 在本机 SSL 不可达），npm 发布 rc.1 后用便携 npm `npm pack` 解包核对压缩锚点，最后以**已安装树 + `runtime/server.log`** 为准做实证复核。**教训（两次误判的根因，务必记住）：① 按包找错范围——token 逻辑从来不在 `dsh-web-app`，而在 `dsh-host-authentication-token`（`src/browser-auth.ts` 的 `TOKEN_QUERY` + `src/index.ts` 的 `authenticatedUrl()`），只搜 web-app 自然看到 `token=` 为 0，误判「token 打印消失」；② 按文件名找错范围——`authenticate(` 的调用已从 `http-bridge.ts`/`peer.ts` 搬到 `src/rpc-host.ts`（2 处），只搜那两个文件就断言「锚点失效」。**规则：兼容性核查必须在整个包（乃至整个 `@deepseek-ai/*` 目录）范围内搜符号，不能预先假定"逻辑应该在某文件里"；结论必须落到 npm 包或已安装文件，源码只能用来判断方向。**
   * **启动器 4 个补丁在 rc.1 全部精确命中并生效**（已安装文件标记核对 + 日志佐证）：① `patch_auth` v3 两处锚点 `\t\t\tconst admission = this.authentication.authenticate(facts);` 与 `\t\treturn this.authentication.authenticate(request);` 缩进未变（`client-connection/lib/index.js`，`browserPeer` 服务仍在）；② `patch_lan_api_trust` v4 锚点 `const hostUrl = parseAuthority(host, scheme);` + `originUrl.host === hostUrl.host` 未变；③ `patch_web_startup` 两道 wildcard 守卫 `isWildcardHost(options.host)` / `isWildcardAddress(parsed)` 未变，实测日志出现 `dsh web: listening on 0.0.0.0`；④ `patch_commands_backoff` 的压缩短锚点 `if(entry.state===\`failed\`)throw new Error(\`command directory warmup failed:` 仍在 `client.js`（整包压缩成 4 行）。
   * **启动地址解析兼容**：web-app 仍是 `ctx.on('webserver/entry-url', (baseUrl, entries) => entries.push({label: "dsh web", url: auth.authenticatedUrl(baseUrl)}))` + `console.log(\`${entry.label}: ${entry.url}\`)`，`printUrl` 默认 `true` 且 `cordis.patch.yml` 显式写死 `printUrl: true`；`authenticatedUrl()` 用 `searchParams.set('token', ...)` 生成 `/?token=`。实测日志 `dsh web: http://127.0.0.1:3080/?token=...`，`_read_launch_token()`（只认带 `token=` 的那条、从后往前找、跳过 `listening on ...` 行）直接可用。
   * **Node 版本**：rc.1 `engines` 仍为 `^24.22.3 || >=26.13.1`，内置 24.22.3 满足；cordis 升到 `~4.2.0`，插件 `ctx.get("服务名")` / `ctx.on` 用法均不变（本工程未用 `ctx.emit`，不受"聚合抛错"影响）。
   * **内置插件依赖的宿主 API 全在**：`sessions.fork({sessionId, atSeq, increaseTitle})` → `Promise<SessionId>` 签名不变（session-rewind 可用）；`ctx.tools.register(definition)` 与 `defineTool()` 仍在（dsh-memory 工具注册可用）；`sandboxPolicy.resolve({session}).workspaceRoot` 与 `sandboxPolicy.workspaceRoot` 仍在（file-browser / sidebar-extend 的默认目录解析可用）；`workspaceRegistry`、`session-query` 的 `listSessions/traceSession/readSurface` 都在；客户端 `insertText` / `captureInsertion` / `useInput` / `inputActions` / `setDraft` 仍在 `dsh-client-ui-conversation`（skill-center 的"光标处插入不清空草稿"在 rc.1 有效）。
   * **前端加载契约兼容**：`window.__ModuleLoader__.load({id, factory})` 仍在（新增可选 `deps` / `provides`），`dsh.client` 声明仍是 `{platform, inject}` 对象形式；React 19 由官方 `@deepseek-ai/dsh-client-ui-react`（`immediately: true`）通过 `provides` 映射 `react` / `react/jsx-runtime` / `react-dom` / `react-dom/client` / `@tanstack/react-virtual`，故 sidebar-lite 的 `require("react-dom/client")` 仍可用；客户端服务名 `slots` / `sessions` / `locale` / `sidebarRightTabs` 均未改名（`dsh-client-ui-sidebar-right` 仍提供 `sidebarRightTabs`）。
   * **新增 `dsh-client-ui-session-status` 不影响本工程**：它用 `ctx.slots.provideRoot({hooks:{sessionStatus}})` 暴露会话状态，官方要求"读取会话状态的插件在 inject 声明"；本工程 13 个前端插件都不读 `sessionStatus`，`inject` 无需改动。
   * **仍需注意的三点（不阻塞）**：① `dsh-session-rewind/tools/apply-agentloop-guard.mjs` 是**手动诊断补丁脚本**，其锚点依赖的 `TOOL_RUNTIME_SCHEDULER` 在 rc.1 的 `dsh-agent-loop` 已不存在，脚本会以"锚点未找到"退出，属开发者工具失效、不影响插件运行，日后要诊断工具运行时需重新定位；② 升级时若 profile 残留旧版 `@deepseek-ai/cordis-plugin-loader`，启动会报 `does not provide an export named 'EntryValidationError'` —— 遇到该报错执行 `dsh plugin --profile web install` 重建依赖树即可；③ rc.1 支持"按包启用实验性 JS/CSS 隔离"，默认关闭；本工程插件依赖官方 DOM 层级的样式选择器，日后若开启隔离需实测。
   * **与本工程无关的官方变更**：代码审阅页、MCP/CLI 连接器、Web 远程连接、会话状态面板、已读未读、DeepSeek 会话导入、语音输入/朗读、时间线/侧栏对话/IM 插件、Office 桌面预览、SQLite 会话存储、`apply_patch` 替代编辑工具、`enter_worktree`/`exit_worktree` 取代 `working_directory` 工具（本工程只在注释里提到，代码未调用）、PTC Native/PTC 注册表重构（本工程只用 `ctx.tools.register`）等。
   * **复核流程（每次大版本升级照做）**：便携 npm `npm pack <pkg>@<version> --registry=https://registry.npmjs.org` 解包 → 用 Python 统计锚点字符串精确形态 → 再对**已安装树**核对补丁标记（`dsh-launcher auth patch` / `originUrl.hostname === hostUrl.hostname` / `options.host !== "0.0.0.0"` / `value !== "0.0.0.0"` / `resolveDelay`；core 与 profiles 两处副本都要看，`auth patch` 缺失是正常的——只有 `dsh_require_auth=False` 才打）→ 看 `runtime/server.log` 是否打印 `dsh web: <url>?token=` 与 `listening on 0.0.0.0` → **前端不用开浏览器也能验**：服务在跑时 `GET http://127.0.0.1:<port>/?token=<token>` 拿到的 HTML 里含 `window.__DSH_BOOT__` 清单（每个包一条 `{"id":"<包名>","url":"plugins/??<包名>/client.js&rev=...","inject":[...]}`），再抓该 `plugins/??<包名>/client.js` URL，返回 200 且内容含 `__ModuleLoader__.load` 即说明前端插件产物可正常加载；清单里缺某个包 name 就是 `dsh.profile.bundles` 没启用或 `dsh.client` 声明不被识别。
   * **rc.2（0.3.0-rc.2，2026-12-14，npm `latest`/`next`）同样复核通过**：`client-connection`（auth v3 两处 + LAN origin）、`web-app`（wildcard 守卫 + `--trusted-host`/`--no-open`）、`host-webserver`（wildcard schema）、`client-ui-commands`（退避压缩锚点）、`host-authentication-token`（`label: "dsh web"` + `authenticatedUrl`）五类锚点全部命中，可直接升级；rc.2 的新增功能是「Computer Use 可在插件页的内置插件配置中开启」+ CUA 辅助程序签名 + 旧 profile 弃用 `agents` 配置的启动失败修复，与本工程的 4 个补丁和 13 个插件均无交集。DeepSeek 模型侧 2026-12-14 的 V4.1-Flash-1214 只换权重、模型 id 仍为 `deepseek-flash`，价格与调用方式不变，绿色版无需任何配置改动。
   * **rc.3 / rc.4（0.3.0-rc.3 / rc.4，2026-12-16 / 12-17，npm `latest`/`next` 已指向 rc.4）复核通过，无需改启动器与插件代码**：
     * **rc.2 → rc.4 变化**：rc.3 默认启用自动电脑操作（CUA）——`dsh-web-app` 的 `dsh.bundle.patch` 从单值改为数组并加入 `./cua.patch.yml`（`ui-cua` + `cua-runtime` 组：`cua-provider-registry` / `cua-windows` / `frame-forwarding` / `app-cast` / `cua-animations`；Windows 用包内自带 `native/bin/win-x64/dsh-cua-windows.exe`，离线可用），`dsh-cua` Config `enabled` 默认 `true`、`blockSystemInput` 默认 `true`（「允许请求使用系统鼠标和键盘」默认关闭）、投屏预览新增虚拟指针；修复聊天模式多带工具、Windows CUA 失败/取消时释放按键、UWP 临时窗口等；rc.4 仅 Bash 工具 `description` 参数可省略。旧组合包 `@deepseek-ai/dsh-cua-bundle` 不再随包提供，官方 `dsh-app-boot` 的 `migrateCuaBundle` 会把曾选过它的 profile 迁移为 `cordis.patch.yml` 的 `ui-cua { enabled: true }` 并移除旧依赖（本机 profile 从未选过，不触发）。
     * **本机升级实测**（2026-12-19）：`runtime/dsh` 已到 0.3.0-rc.4，`cordis 4.2.1`、`dsh-client-connection / dsh-web-app / dsh-host-webserver / dsh-client-ui-commands / dsh-tools` 等全部 0.3.0-rc.4；`install_dsh()` 的 `_apply_all_patches()` 已自动重打全部补丁（core + profiles 双副本的 `originUrl.hostname === hostUrl.hostname`、`startup.js` 与 `host-webserver` 的 `!== "0.0.0.0"`、`resolveDelay`、`dsh-web-frontend/dist/index.html` 的 beacon + uuid 全部命中；`dsh_require_auth=True` 故 auth patch 未打属预期）；`runtime/tmp/boot_smoke.log` 冒烟通过（`[zuzong-bridge]` 已加载、无插件报错）；profile bundles 13 个内置插件与 `dsh-context` 全部保留，`dsh-sidebar-lite` 仍为 disabled。
     * **重启预期**：升级后 3080 未运行，下次启动会首次加载默认开启的 CUA（首次可能校验/准备 helper）。无需改任何配置；要关闭就在插件页 → 内置插件配置 → 自动电脑操作。
     * **仍存在但不影响**：profile 副本 `@deepseek-ai/cordis` 仍是 `4.2.0-alpha.1`（core 是 `4.2.1`），rc.1 起即如此，实测启动与插件运行正常；官方 `RETIRED_BUNDLES` 新增 `@deepseek-ai/dsh-deepseek-chat-import`，本机 profile 未引用，启动器 `RETIRED_OFFICIAL_BUNDLES` 暂不追加（避免误伤仍停留在旧版并启用了该 bundle 的用户）。
     * **审计节奏注意**：升级过程中 npm 解包与 pnpm 重建依赖树会陆续写文件（本次 14:36:49 ~ 14:37:16），期间核对会出现"补丁标记缺失/锚点尚在"的暂态假象；必须等"更新完成"或目标文件 mtime 稳定后再核对。
   * **v0.4.1-alpha.1（2026-12-29 审计，GitHub tag `dsh-v0.4.1-alpha.1` / commit `c66d095`）结论：启动器补丁源码层兼容；内置插件因 0.4.0 起「工作区环境 v3（移除 `Workspace.path`）」与 0.4.1「投影缓存 API 变更」存在**必须适配**项；其余 Cordis / 会话格式 / CUA / 账号 / fs / pi-ai 变更均兼容**：
     * **版本可获取性（2026-12-30 复核）**：npm `@deepseek-ai/dsh` 及全部子包已发布 `0.4.1-alpha.1`（`dist-tags.alpha=0.4.1-alpha.1`，`latest`/`next=0.4.0-rc.2`）；本机已于 2026-12-30 通过启动器升级到 `0.4.0-rc.2`（启动器更新通道取 `latest`/`next`，不是 `alpha` 的 `0.4.1-alpha.1`；`runtime/dsh` 与 profile 副本一致为 `0.4.0-rc.2`）。Node 要求同为 `^24.22.3 || >=26.13.1`，当前内置 Node 24.22.3 满足。
     * **启动器 4 补丁锚点（2026-12-30 全部用 0.4.1-alpha.1 实际编译产物复核通过，launcher.py 无需改动）**：① `patch_auth` v3 两处（`\t\t\tconst admission = this.authentication.authenticate(facts);` / `\t\treturn this.authentication.authenticate(request);`）在 `dsh-client-connection@0.4.1-alpha.1` 精确命中；② `patch_lan_api_trust` v4（`const hostUrl = parseAuthority(host, scheme);` + `return hostUrl !== void 0 && originUrl.host === hostUrl.host;`）在 `dsh-client-connection@0.4.1-alpha.1` 精确命中；③ `patch_web_startup` 守卫 2（`if (isWildcardAddress(parsed)) throw new Error(`）在 `dsh-host-webserver@0.4.1-alpha.1` 精确命中，守卫 1（`dsh-web-app/lib/startup.js` 第 48 行 `if (options.host !== void 0 && isWildcardHost(options.host)) program.error(`）在 `dsh-web-app@0.4.1-alpha.1` 精确命中；④ `patch_commands_backoff`（`dsh-client-ui-commands/lib/client.js` 压缩锚点 `if(entry.state===\`failed\`)throw new Error(\`command directory warmup failed:`）在 `dsh-client-ui-commands@0.4.1-alpha.1` 精确命中；⑤ `patch_frontend` / `patch_frontend_uuid`：`web-app` 仍 `resolveDistIndex()` 指向 `@deepseek-ai/dsh-web-frontend/dist/index.html`，`dsh-web-frontend@0.4.1-alpha.1` 的 `dist/index.html` 仍有 `</head>` 与 `</body>`；⑥ 认证 URL 打印仍经 `webserver/entry-url` 由 web-app 输出 `${label}: ${url}`（label=`dsh web`，url 为 `authenticatedUrl(baseUrl)` 带 `?token=`），与启动器 `_read_launch_token` 的 `dsh web:\s*(\S+)` + `[?&]token=` 解析兼容；CLI 参数 `--host` / `--port` / `--no-open` / `--trusted-host` 未变。**0.4.0-rc.2 实际升级后复核**：启动器已自动重打 startup/webserver wildcard、LAN trust v4、ui-commands 退避、前端 beacon+uuid（core 与 profile 双副本命中）；`dsh_require_auth=true` 故 auth 保持未打，两处锚点仍在（行 391/418）且精确可命中。
     * **退役 bundle**：0.4.1 官方 `RETIRED_BUNDLES` 在原有 3 项外新增 `dsh-experimental-ralph-bundle`、`dsh-deepseek-chat-import`；启动器 `RETIRED_OFFICIAL_BUNDLES` 沿用 0.3.0 策略不追加（官方 `dsh-app-boot` 启动时会自行清理，且避免误伤停留旧版并启用了该 bundle 的用户）。profile 现用的 `@deepseek-ai/dsh-experimental-auto-review`、`@deepseek-ai/dsh-experimental-inspector-profile` 在 0.4.1 仍属 `OPTIONAL_BUNDLES` 且包名 / bundle 声明未变；新增可选 `@deepseek-ai/dsh-experimental-session-search` 不默认启用。
     * **必须适配（0.4.x 破坏性变更）**：`workspace` 存储域升 v3 后 **`Workspace.path` / `Workspace.status()` 移除**，主目录改为 `ctx.workspaceRegistry.environments.mainDirectory(workspace.defaultEnvironmentId)`（`registry.resolveByPath(path)` 为异步）。受影响代码：`dsh-file-browser` / `dsh-sidebar-extend` / `dsh-sidebar-lite` 的 `workspaceRootOf()` 读 `workspace.path`（0.4.1 恒空：file-browser 仍可由 `sandboxPolicy.resolve` / 会话 `header.cwd` 兜底，侧栏默认根会退到 `process.cwd()` 即 `runtime\dsh`）；`dsh-session-import` 的 `w.path` / `workspace.path` 失效（另 `registry.create()` 在 0.3.0 与 0.4.1 均已是 async，现有代码未 `await`，属存量 bug）；`dsh-archive-purge` 的 `entity.path` 失效（归档列表 `workspacePath` 变空）；`dsh-usage-stats` 的 `workspaceOf()` 返回 `path: entity.path` 变空（仅展示字段）；`dsh-lan-visibility` 的 `record.path` 已无（列表 path 为空），但 `entity.record.sessionIds` 在编译产物中仍是普通实例字段、记录仍含 `sessionIds`，策略绑定不受影响。另 0.4.1 移除 `sessionProjectionCache.cachedSnapshot` / `cachedPredecessorTitle`（改为 `checkpointRowsForHeader` 等），`dsh-lan-visibility` 读持久化会话标题会退化为空串（存活会话走 `sessionProjections.snapshot(session, ['title'])` 仍可用）。
     * **0.4.x 兼容适配已完成（2026-12-30，新旧版本双路径，不改存储/配置/协议）**：统一在各插件内新增 `workspaceMainDirectoryOf(ctx, workspace)`——优先 `workspaceRegistry.environments.mainDirectory(workspace.defaultEnvironmentId)`（0.4.x 同步方法），取不到再回退旧版 `workspace.path`，故 0.3.0-rc.4 行为不变。已接入：`dsh-file-browser` / `dsh-sidebar-extend` / `dsh-sidebar-lite` 的 `workspaceRootOf()`；`dsh-archive-purge` 的 `listArchived()`（`workspacePath`）；`dsh-usage-stats` 的 `workspaceOf()`；`dsh-lan-visibility` 的 `buildListPayload()`（工作区 path、`record.sessionIds` 增加 `entity.sessionIds` 回退）与 `readSessionTitle()`（存活会话直接用两版都有的 `sessionProjections.snapshot(session, ['title'])`，持久化会话新增磁盘投影缓存回退 `storages/session_projcache/sessions/session-<uuid>.json` 的 `record.rows.title.val`，兼容旧单文件格式）；`dsh-session-import` 的 `attachSessionToWorkspace()`（优先 `await registry.resolveByPath(canonical)`，再按主目录遍历匹配，`await registry.create()` 修复旧版 async 漏 await，返回 path 用主目录兼容函数）。已通过 `node --check` 与 `dsh-lan-visibility/test/verify-visibility.mjs` 全部断言。另修复 `dsh-session-import` 存量文件名问题：新增 `detectSessionStorageLayout()` 自动探测现有会话版本后缀 `.vN` 与压缩编码（无历史会话时用导入 `header.version`，缺省 v4），`writeArtifact()` 写出 `session.v4.jsonl.zstd`（明文 `session.v4.jsonl`）；已用临时 DSH_HOME 验证已有 v4 会话与全新目录两种场景，写出路径与 header 行均正确，README 已同步。
     * **dsh-session-import 定位结论（2026-12-30）**：官方 0.4.1 只有会话日志导出（`@deepseek-ai/dsh-session-log-export` / `/export` 命令与下载对话框）与已退役的 DeepSeek 账号聊天记录导入（`dsh-deepseek-chat-import`，属账号历史导入，非会话日志导回），没有把导出 ZIP/JSONL 导回本地的官方能力；本插件为官方导出的逆操作，**不多余，保留**。其工作区适配与版本化文件名（`session.vN.jsonl(.zstd)` 自动探测）均已修复并验证。
     * **已核对兼容项**：① Cordis `4.3.1-alpha.1`：`ctx.effect` / `ctx.inject` / `ctx.get` / `ctx.on` 用法不变，`ctx.plugin` 仍保留为 `ctx.use` 别名；`FiberError`、`id/isLive/isReady/isDisposed`、`fiber.signal` 调整本工程未引用；`ctx.bail` 返回 `false` 提前终止——本工程仅在旧版 `slash/input-insert-reference` / `slash/input-insert-text` 兜底分发，0.4.1 handler 返回 `true`/`undefined`，兼容；`isBailed` 未引用。② 会话格式：0.3.0-rc.4 已在使用 v4（本机已有 `session.v4.jsonl.zstd`），0.4.1 仍 v4，`adoptPhysicalRow` 的 `surfaceOp` 处理兼容（v4 仅 `append` / `{op:'replace',startSeq,endSeq}`）。③ `deepseekAccount`：仅移除 `resolveRequestCredential` / `openChatHistoryExport` / 通知方法，`getBalance` 与服务名保留，`dsh-usage-stats` 兼容。④ `FsWriteOptions`：本工程插件只调用 `fs.resolve/processPath/stat/listDir/readBytes`，无 `writeText/writeBytes`。⑤ `agentPresets.recompose`→`select`：插件未调用 `agentPresets`。⑥ Computer Use 预设化：`cua.patch.yml` 的 `cua-runtime` 组与 `cua-windows` 行 id 未变，`dsh-virtual-desktop` 的 `cordis.patch.yml` 仍命中；`CuaConfigFields` 仍含 `agentPreset`（默认 `ptc`）、`installCua` / `CuaConfigFields` / `COMMON_GUIDANCE` / `PLATFORM_INPUT_NOTES` / `NativeError` 导出齐全，`CuaBackend` 必需字段与 `CAPABILITIES` 字段满足 `CuaStartupCapabilities`；`getGuidance(kind, systemInput)` 多传参无影响；0.4.1 起 CUA 工具由预设中的 `@deepseek-ai/dsh-tool-cua` 行挂载（`standard` / `ptc` 含、`minimal` / `chat` 不含），virtual-desktop 提供 `cuaTools` 即可在 `ptc` 生效，自定义预设需自行加该行。⑦ 客户端：`sessions.binding/retainAgentScope/list.getSnapshot/fork/scope`、`conversation.input.for/addReferences/canInsertReferences/focus`、`uiSession.current.value.key`、插槽 `conversation.input.left`（标准 props 经 `uiSession.provide` 注入 `useInput` / `inputActions`）、`conversation.chat.turnTail`、`settings.section`、`sidebar.workspaces.session.menu.item`、`shell.overlay`、`sidebar.panellist`、`sidebar.right.pane.tab(.title)`、`sidebarRightTabs`、DOM 标记 `data-sidebar-right-*` 与 `data-row-key="session:<id>"`、`window.__ModuleLoader__.load` 均保留；`InputActions` 仍含 `captureInsertion` / `insertText` / `setDraft`。⑧ 宿主服务：`system-prompt/assemble`（`PromptPresentation.contexts` 仍 `{name,text}`）、`session/event`、`tools.register` / `defineTool`、`skills.list/get`（`scope` 仍为 `ScopeKey`）、`agents.get`、`settings.describe({redactSecrets})` / `mutate`（`set`/`unset` 路径操作未变）、`webServer.register({kind,path,handler})`（默认 `auth: required` 与旧版一致）、`sessionQuery.readSurface/traceSession/listSessions`、`sessionProjections.snapshot`、`remoteAccess.registerPolicy/invalidate`、`typert.local.list()`（描述符仍有 `namespace` / `method`）均保留。⑨ `dsh-ollama`：`llm-pi-ai` 设置节 id 仍为 `llm-pi-ai`、`providers` 字段仍 volatile；`openai-completions` 兼容门仍提供 `supportsDeveloperRole` / `supportsReasoningEffort` / `maxTokensField` / `supportsStrictMode`，`max_tokens` 与 `reasoningEfforts` 档位（`off`/`minimal`/`low`/`medium`/`high`）合法；pi-ai 1.11/1.12 仅删减内置目录模型，不影响自定义 `providers.ollama`。⑩ 会话模式简化（默认 `ptc`、`standard` 更名传统并默认关闭、`minimal` 隐藏、移除 `cordis`）：本工程 profile 未覆盖 `preset-*` 行，插件不依赖这些预设名；侧栏文本预览改用代码查看器、自动审查升级、客户端 Remote 二进制改 `Blob`（本工程客户端插件不消费 Remote 二进制）均与本工程无交集。
     * **存量问题已修复（非 0.4.1 引入，2026-12-30 逐项处理）**：
       * ① `dsh-lan-visibility` 连接层分流：0.3.0-rc.4 与 0.4.x 的 WebServer 授权走 `webserver/authorize` bail，connection 监听器直接调 `this.authentication.authenticate(facts)`，不经过 `connection.admit`；两版均无 `connection.admitConnection` / `connection.browserAuth`。修复：`installLanPeerSplit()` 优先包装 `connection.authentication.authenticate`（非回环来源把返回的 admission 替换为共享 `principal.kind='lan'` Peer，回环来源原样返回；`admit` / `admitConnection` 仅在原函数存在时兼容包装），dispose 时恢复原方法并释放共享 Peer；`collectNetworkAccess()` 的 token 改由 `authenticatedUrlForOrigin()` 触发 `webserver/entry-url` 事件（`dsh-host-authentication-token` 监听并返回带 `?token=` 的认证 URL），取不到再回退旧版 `connection.browserAuth.launchToken`，最后才退回裸地址。测试 `test/verify-visibility.mjs` 已补 `authentication.authenticate` 与 `emit` mock，断言全过；并在 0.4.0-rc.2 实际启动的服务上验证 `GET /__dsh/lan-visibility/network` 返回 `lanMode=true`、`tokenIncluded=true` 且各网卡 URL 均带 `?token=`。
       * ② `dsh-session-rewind` 打开子会话：客户端 `sessions.open(childId)` 在 0.3.0-rc.4 与 0.4.x 均不存在，异常被 try/catch 吞掉，表现为派生成功但不自动打开。修复：`client.js` 注入 `getUiWorkspace = () => ctx.uiWorkspace || ctx.get("uiWorkspace")`，`rewindAt()` 优先调用 `uiWorkspace.openSession(childId)`（0.4.x 官方客户端导航服务），仅在旧版 `sessions.open` 为函数时回退。
       * ③ `dsh-session-import` 版本化文件名：已在前述适配中修复（自动探测 `.vN` 与压缩，写出 `session.v4.jsonl.zstd` / `session.v4.jsonl`）。
       * ④ 宿主端 `getSnapshot` 死路径：`dsh-usage-stats` / `dsh-archive-purge` / `dsh-memory` / `dsh-session-rewind` 原先调用 `ctx.sessions.list.getSnapshot()`，而宿主 `sessions.list` 是返回数组的函数（无 `getSnapshot`），被 try/catch 吞掉后一直走磁盘标题。修复：四个插件各自新增 `liveSessionTitleOf(ctx, sessionId)`，改用 `sessions.get(sessionId)` 取运行中会话对象，再调 `sessionProjections.getProjections(session, ["title"])` 读 `snapshot.values.title`（兼容旧 `snapshot` 别名），最后回退 `session.displayTitle` / `session.title`；`dsh-memory` 移除预取的 `liveSnap`，在分组循环内按会话读取。
     * **0.4.0-rc.2 实际升级验证（2026-12-30）**：用户通过启动器升级到 `0.4.0-rc.2`（非 `0.4.1-alpha.1`）。升级后 `runtime/dsh` 与 profile 副本均为 `0.4.0-rc.2`；启动器补丁已自动重打（startup/webserver wildcard、LAN trust v4、ui-commands 退避、前端 beacon+uuid 双副本命中；`dsh_require_auth=true` 故 auth 保持未打，锚点仍在）。0.4.0-rc.2 关键接口复核：`workspace.json` 已迁移到 v3（`defaultEnvironmentId` + `environments.resources[0].path`，与 `environments.mainDirectory()` 一致）、`sessionProjectionCache` 已无 `cachedSnapshot`（已由插件磁盘回退适配）、`deepseekAccount.getBalance` 仍在、`cua.patch.yml` 仍为 `agentPreset: ptc`、官方 `RETIRED_BUNDLES` 含 `dsh-experimental-ralph-bundle` / `dsh-deepseek-chat-import`（profile 未引用）。已用启动器无界面流程做启动冒烟：内置插件同步 14 个 up-to-date、服务就绪、`dsh web: ...?token=` 解析正常、server.log 无插件报错，随后正常停止。若后续升级到 `0.4.1-alpha.1`，再按同流程复核。

### Windows 文件权限 / 沙箱授权坑（2026-10-08 实证）

**症状**：会话里**任何** shell 命令都立刻失败，报 `Error: SetNamedSecurityInfoW failed (Win32 5): grantWrite(D:\DeepSeekHarnessLauncher\workspace)` —— 连 `Get-Location` 这种什么都不改的命令也一样；而 `read` / `glob` / `grep` 等走 DSH 文件后端、不需要工作区写授权的操作**一切正常**。极易误判成"命令写错 / 转义问题 / shell 坏了"。

**机制**：DSH 的 Windows 沙箱在起受限进程前，要在授权工作区根上**写一条 ACL**（grantWrite）来授予写权限；写 DACL 要求调用者对目标**同时**具备 `WRITE_DAC` 与 `WRITE_OWNER`。实测本机 `workspace`：owner 就是当前用户、`WRITE_DAC=true`，但 **`WRITE_OWNER=false`** —— ACE 表里只有 Administrators/SYSTEM 的 FullControl、Authenticated Users 的 Modify、Users 的 ReadAndExecute，**没有任何一条给出 WRITE_OWNER** → `SetNamedSecurityInfoW` 以 `ERROR_ACCESS_DENIED(5)` 失败 → 所有受限命令在起进程前就被挡掉（工作区权限从未被真正授予）。

**修复（一次一条命令，非受限运行）**：用本机 skill `diagnose-windows-sandbox-acl` 的脚本；它要写权限，**受限令牌做不了**（受限跑只会把沙箱自身的限制报成"缺权限"），所以必须按 skill 要求为这**一条**命令申请一次更宽权限：

```powershell
& '<skill目录>\scripts\diagnose-windows-sandbox-acl.ps1' -Path '<失败路径>' -AllowRoot '<授权根>' -Out '<持久化恢复目录>'
```

它把 `-Path` 及其每一层上级目录都读一遍，对缺 `WRITE_DAC`/`WRITE_OWNER` 的目录**先备份 DACL** 再补一条当前用户的 FullControl allow ACE（同时清理 `S-1-15-2-*` 应用包授权项），改完**重新读回校验**，最后打印逐条回滚命令。本次结果：`RECAP` 中 workspace 一条 `grant` 为 `verified`、`nextAction=verify_original_confined_operation`，重跑受限命令即恢复（`confined-ok`）。

**踩到的两个附加坑**：

1. **本机 Windows PowerShell 禁止运行脚本**（`& script.ps1` 报"在此系统上禁止运行脚本"）→ 正解是**同一进程内**临时放开：`Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force` 后再 `& 脚本`（Process 作用域随进程消失，不动机器/用户策略）。
2. **判断修复只看 `verification` 记录，不看 `completed` 动作**："操作完成了" ≠ "权限真的变了"；`RECAP` 行才是结论摘要（工具输出只保留尾部）。修完**必须重跑原来失败的那条受限命令**才算闭环。
3. **把程序根目录当会话工作区会让该会话所有 shell 命令失效（2026-10-27 实测）**：报错形态是 `Windows ACL temp root must be outside the workspace: workspace=E:\...\DeepSeekHarnessLauncher; temp=E:\...\DeepSeekHarnessLauncher\runtime\tmp` —— 因为 `build_env()` 把 dsh 进程的 `TEMP/TMP` 重定向到程序目录内的 `runtime/tmp`（绿色便携），而 DSH 的 Windows ACL 沙箱要求临时根**不能位于会话工作区内部**（`assertTempRootOutsideWorkspace`）。这不是权限问题，改 ACL 没用。**正解**：会话工作区别选程序根目录本身，用启动器自动解析出的 `BASE_DIR/workspace`（`resolve_default_workspace()`：`BASE_DIR` 与 tmp 冲突时自动回退到 `BASE_DIR/workspace`）或程序目录之外的任意目录。同一会话里 `read/glob/grep` 正常、只有 shell（pwsh/命令执行）全挂，就是这个坑的典型特征。

**别做的事**：手改 ACL / 改所有者 / 递归重置子项 / 用 UAC、runas 提权运行 —— 脚本已备份并给了回滚命令，手工介入会把"可回滚"状态破坏掉。**注意机制边界**：这是**环境层**（Windows 文件权限）问题，与"工作区内含 `runtime/tmp` 导致 ACL temp 冲突"是两个不同的坑（后者见 skill 2.5）。

### 系统托盘坑（tkinter + Win32，2026-08/09 实证）

1. **托盘右键菜单弹不出来，最常见根因不是 Win32 代码，而是"构建器忘了注入"**（2026-09-14 实测）：`SysTrayIcon.set_menu_builder(build_tray_menu)` 定义了 builder 却漏调用，`poll()` 里 `_menu_builder is None`，菜单永远弹不出。排查：先确认 `run_gui` 已调用 `set_menu_builder`、`_menu_builder` 非 None，再怀疑 Win32 层（`TrackPopupMenu` 的句柄 / 前台窗口）。**注：原先用于定位此问题的 `tray_menu.log` 诊断日志已于 2026-09-23 移除**（`_tray_log` 属托盘调试期临时产物，已一并删除）；需要时临时加 `append_log` 复现，别再找 `tray_menu.log`。
2. **托盘菜单不能用 Tk 的 `tk_popup`**：Tk::Popup 依赖 Tk 窗口状态，root 被隐藏/最小化时菜单弹不出或点外部关不掉。正解 = Win32 原生 `TrackPopupMenu`（`TPM_RIGHTBUTTON | TPM_RETURNCMD`），系统原生菜单点桌面/其他窗口/ESC 自动关闭并返回 0。
3. **64 位下 ctypes 调用 Win32 必须先设 `restype`/`argtypes`**：`CreatePopupMenu` 返回 HMENU 指针，默认按 32 位 `c_int` 截断 → 无效句柄菜单静默失败。HMENU/HWND 用 `c_void_p`（或 `c_ssize_t`），`AppendMenuW` 的 ID 用 `c_size_t`。
4. **`TrackPopupMenu` 要求进程有前台窗口**：先 `SetForegroundWindow(self.hwnd)` 再弹（pystray 同款做法），失败不阻断只是降低成功率。
5. **WndProc 回调里严禁碰 Tk**（`after`/`withdraw` 等会重入 Tcl 崩 GIL）：只置位标志 + 记录坐标，由 `poll_tray_loop()` 每 80ms 在正常 Tk 事件上下文执行；`poll()` 内部任一步异常都必须 try/except 兜住并续链 `root.after`，否则整条托盘轮询链断掉。
6. **窗口句柄必须 `GetAncestor(GA_ROOT)`**：`winfo_id()` 返回 Tk 内部子窗口，`WM_SYSCOMMAND`/托盘回调发到顶层窗口；且构造时先 `update_idletasks()` 强制 Tk 完成顶层窗口创建。
7. **对话框开着时最小化主窗口 → 点任务栏图标完全没反应（像卡死），点托盘却正常**（2026-09-25 用户实测 + 三组 Win32/Tk 探针定位）。这条踩过两轮：第一轮按"Windows 随 owner 隐藏子窗口"的错误假设去修（治好了"检查过程中最小化"那半），第二轮才用探针把真实机制拆开。**实测机制（Tk 8.6 + Windows，三条彼此独立）**：① `root.iconify()` 后，Tk **自己**会把 `transient(root)` 的子窗口状态改成 `withdrawn`（不是 Windows 干的），而 master 恢复时 Tk **不会**把子窗口一起还原 —— 对话框永久停在 withdrawn；② **只要子对话框握着 `grab_set()`，Tk 就会丢弃 Windows 发来的 `SC_RESTORE`** —— 主窗口永远停在 `iconic`，点任务栏图标彻底没反应（**这才是用户症状的主因**；对照组：释放 grab 后同一个 `SC_RESTORE` 立刻能把主窗口和子窗口都恢复）；③ 后台任务回调（如「检查更新」跑完弹「版本选择」）在窗口已最小化时弹框，该对话框一出生就是隐藏态且已抓走输入。**修复（四层，见 launcher.py 模块级 `_ACTIVE_MODAL_DIALOGS` 区块 + `SysTrayIcon` 窗口过程）**：① 弹框前 `_restore_owner_window()` 先恢复最小化/隐藏的 master；② `_register_modal_dialog()` 用 `after_idle` 显式 `deiconify + lift + focus_force`（放 idle 里避免"先显示空窗再被控件撑大"的闪烁）；③ **在 `SysTrayIcon` 的 WndProc 里拦截 `SC_RESTORE`，但加条件 `and _ACTIVE_MODAL_DIALOGS`** —— 有 grab 对话框时置 `_restore_pending` 交给 poll，由 Tk 侧 `deiconify()` 恢复（`deiconify` 不受 grab 影响，且会把 ① 造成的 withdrawn 一并带回 normal）；无对话框时**不拦截**，Tk 原生恢复行为完全不变；④ `_reshow_active_modal_dialogs()` 把登记表里所有非 `normal` 状态的对话框拉回 normal。恢复入口两处：`restore_from_tray`（托盘左键，有对话框时**必须先抬对话框再 return**，否则会去开桌面/网页窗口跟 grab 抢焦点）与 `root.bind("<Map>", ...)`（兜住未拦截的恢复路径）。
   **原生 messagebox 同理但处理方式不同**：`tk_messageBox` 内部自己建 Toplevel、弹完即销毁，没有可登记的窗口对象，而调用点散落在十几处后台回调（安装/启动/停止/清理/更新完成）→ 用 `_RestoringMessagebox` 在 `run_gui` 里把 `messagebox` 这个**局部名字**换成包装对象，`showinfo/showerror/showwarning/askyesno` 前自动恢复主窗口，其余属性由 `__getattr__` 透传（行为完全一致，也不漏将来新增的调用点）。注意 `run_gui` 里单实例检测分支那次 `showwarning` 发生在 `root` 创建之前、且显式传了 `parent=root_tmp`，不受替换影响。
   **方法论教训（比结论更值钱）**：① 不要凭"Windows 应该会怎样"猜窗口行为 —— 这次第一轮就是猜错方向白修一半；写个 30 行探针用 `IsIconic` / `IsWindowVisible` / `winfo_viewable` / `grab_current()` + `PostMessageW(WM_SYSCOMMAND, SC_RESTORE)` 直接问系统，一轮就定位到真因。② **探针里模拟系统消息必须用 `PostMessageW`（异步），绝不能用 `SendMessageW`（同步）** —— 后者会同步重入本线程窗口过程，在 Python 里直接崩 `PyEval_RestoreThread: the function must be called with the GIL held`（与避坑第 5 条同源）。③ `grab_current()` 是判断"谁握着本地 grab"最快的手段；`dialog.state()` 能看出 Tk 自说自话的 withdrawn，但看不出"被系统隐藏"，两者要配合 Win32 查询一起用。④ 实测 `withdraw/unmap` **不会**释放本地 grab（`grab_current()` 全程不变）。
8. **托盘左键/「显示启动器」先判服务再决定显示对象（2026-12-31 用户实测修复）**：旧 `restore_from_tray()` 不看服务状态，只要心跳 `ui_is_open()` 在 180 秒窗口内（服务停止后仍可能残留）就用 `webbrowser.open()` 开网页；服务没启动时打开的是不可用页面，且直接 `return` 导致启动器主窗口既没恢复也没置顶。修复：① 新增 `show_launcher_window()`：`deiconify + lift + focus_force`，短暂 `-topmost` 置顶 200ms 并调用 `_activate_existing_launcher(root.title())` 用 Win32 `ShowWindow(SW_RESTORE) + SetForegroundWindow + BringWindowToTop` 兜底，有模态对话框时一并 `_reshow_active_modal_dialogs()`；② 托盘左键 `restore_from_tray()` 先判 `app.is_server_running()`：服务运行中才按原逻辑聚焦桌面壳/复用已开网页，否则（或运行中但无界面窗口）显示启动器并置顶；③ 托盘菜单「显示启动器」直接绑定 `show_launcher_window`，保证点击它总是真的把启动器抬到最上层，不再被网页窗口逻辑截走。
9. **托盘左键恢复要先识别已打开的窗口并复用，不要必定新建页签/重复拉起桌面壳（2026-12-31 追加）**：`webbrowser.open(url)` 在 Windows 上对 Chrome/Edge 通常直接新建标签页，即使同一 DSH 页面已经打开；桌面壳启动瞬间还存在"进程 PID 已写盘但 WebView2 窗口尚未创建"的竞态，旧逻辑 `_focus_desktop_window()` 立即返回 False 后继续 `launch_desktop_shell()` 可能拉起第二个桌面壳。修复：① 新增模块级 `_enumerate_top_level_windows()`（Win32 `EnumWindows` + `GetWindowTextW` + `GetWindowThreadProcessId`）与 `_activate_window_handle()`（`ShowWindow(SW_RESTORE) + SetForegroundWindow + BringWindowToTop`），`_activate_existing_launcher()` 复用同一激活函数；② `Launcher._find_window_handle_by_title(title, wait_seconds)` 支持等待窗口出现（桌面壳启动竞态用 4 秒轮询）；`_find_browser_dsh_window_handle()` 按窗口标题包含 `DeepSeek Harness` 匹配官方前端 `document.title`（`DeepSeek Harness` 或 `会话标题 — DeepSeek Harness`），并排除当前启动器进程窗口与桌面窗口标题；③ `_focus_existing_ui_window()` 依次尝试：桌面壳进程在线则等待并聚焦桌面窗口 → 按标题兜底找桌面窗口 → 找并聚焦浏览器 DSH 窗口；`restore_from_tray()` 与 `open_ui()` 自动打开分支均优先复用；④ 桌面壳进程在线但等待后仍无窗口时托盘左键回到启动器主窗口，不再直接重复拉起桌面壳。

### 插件开发坑

1. `package.json` 双入口：`dsh.bundle.patch`(→cordis.patch.yml) + `dsh.client` 才双端加载；`exports` 必须含 `"./package.json"`；`files` 必须含 `cordis.patch.yml`；**纯客户端插件也必须有宿主端** **`lib/index.js`（哪怕空** **`export{}`），否则整个服务起不来**。

2. 宿主注册路由必须 `ctx.effect(() => ctx.webServer.register({...}), label)`（把返回值当清理函数）；写成"先 register 再 effect(disposer)"会注册即注销 → 非 GET 全 405。

3. 防御路由带自定义头防 CSRF；GET 媒体路由 `req.method !== "GET/HEAD"` 会 405 → 预览走 `fetch(url,{headers})→blob→objectURL`（`<img>`/`<iframe>` 带不了自定义头）。

4. **pnpm 对** **`file:`** **本地路径是拷贝非软链**：改 `plugins/` 源码必须同步运行副本 `runtime/dsh-home/profiles/web/node_modules/<name>/`（或重装）；服务端文件（index.js/cordis.patch.yml）改后**重启服务**、client.js 改后强刷；运行文件被锁先停服务。**这是最易"改了没生效还当已完成"的坑，验证用** **`Get-FileHash`** **比对 SAME。** 同步已自动化（见第四节）。

5. **pnpm 非 0 退出码 ≠ 失败**：`ERR_PNPM_IGNORED_BUILDS` 让 pnpm 以 1 结束但安装成功，官方 reconcile 只在 exit=0 时写 `dsh.profile.bundles`。launcher 用 `reconcile_bundles()` 兜底自动写编排层 + 启停开关（`dsh.profile.disabled` 由 launcher 自己维护，官方不识别）。

6. 官方客户端 store 的**当前会话字段是** **`snapshot.current`（不是 sessionId）**；"数据源在却取不到"先核对键名（`current`/`byId`/`jobsBySession`）。

7. **工作区根权威来源 =** **`workspaceRegistry`**（读 `storages/workspace.json`），不是 `sandboxPolicy.workspaceRoot`（后者未显式配置时 = `process.cwd()` = `runtime\dsh`，兜底必错）。

8. 主题自适应：插件颜色改用 `var(--dsw-alias-*)`（CSS 变量自动随主题，**别加 JS 主题监听**）；锚定在固定浅色框里的内容整组固定（浅框 + 深字），只有框外页面级文字随主题。

9. pywebview：**`webview.start()`** **之前绝不调** **`load_url()`**（打断原生窗口创建，静默回退浏览器）；换图标用 `webview.start(icon=)`（WinForms）；窗口就绪后的导航/初始化放 `webview.start(func)` 回调；打开去重手动/自动分开走。**WebView2 后端不支持 `window.open` 新窗口**——官方 DeepSeek 账号登录用 `window.open("about:blank", "_blank")` 预开标签页，再 `popup.location.replace(授权地址)` 跳扫码页，不处理会表现为"点登录没反应/无法跳转网页扫码"。正解：`create_window(js_api=DesktopShellApi())` 暴露 `open_external`，注入 `NEW_WINDOW_BRIDGE_JS` 覆盖 `window.open`（`about:blank` 返回带 `location.replace/assign` 的占位对象）并拦截 `<a target="_blank">`，把真实 URL 交系统默认浏览器；OAuth 回调地址是本机 `window.location.origin`（`/oauth/callback` 由 dsh webServer 注册，不走 BrowserAuth），扫码完成后登录态自动同步回 WebView。只放行 http/https，避免页面诱导打开 `file://`。

10. **`sctx.settings.mutate`** **只认** **`set`/`unset`，不认** **`remove`**：`op:"remove"` 抛 schema 校验错误、异常冒泡成运行失败。所有"删除字段"的写法统一用 `unset`。

11. **webServer.register 无** **`method`** **字段，同 path 只能注册一次**：想分 GET/POST 必须**在同一个 handler 里按** **`req.method`** **分流**；对同一 path 注册两条抛 "Duplicate (kind,path)"，整插件 fiber 回滚、所有路由失效 → 客户端全 404。排查 404：①先核对是否同 path 注册两条；②确认 `__DSH_BOOT__` 有该插件 client 条目、`/plugins/<id>/client.js` 能 200。

12. **给 DSH 加模型 / 新 Provider，正解是写 pi-ai 的** **`providers`** **配置，绝不自己调** **`ctx.llm.registerAdapter`/`registerModelDiscovery`**：`registerAdapter` 对 provider 路由是**排他**的、`registerModelDiscovery` 每 namespace 只能一个。正确姿势＝`sctx.settings.mutate("llm-pi-ai", ops)` 写 `providers.<id>`（displayName/api/baseURL/models/headers/compat），pi-ai 监听变更自动注册模型目录 + 对话路由 + 模型发现。

13. **OpenAI 兼容服务（Ollama / LM Studio / vLLM）必须配** **`compat`**：这类端点不认 OpenAI 官方方言（`developer` 角色 / `max_completion_tokens` / 工具 `strict` 字段），不配则工具 schema 到不了模型 → 模型接入后从不调工具。Ollama 用 `compat:{supportsDeveloperRole:false, supportsReasoningEffort:true, maxTokensField:"max_tokens", supportsStrictMode:false}`（`supportsReasoningEffort` 必须 `true`，否则无法关思考）。

14. **免鉴权服务须给 provider 补占位 Authorization 头，别写** **`apiKeyEnv`**：`openai-completions` 协议强制要求带 key 或头；`apiKeyEnv` 指向未设变量抛 `MISSING_CREDENTIAL`、指向已设又真解析不可控。正解 `headers:{Authorization:"Bearer ollama-local"}`（服务不校验该头）。

15. **`maxTokens`** **必须远小于** **`contextWindow`**（如 32768/8192），相等必截断。提升 Ollama 上下文别用 `OLLAMA_CONTEXT_LENGTH` 环境变量（桌面版 serve 不继承）也别用 `/v1` 的 num\_ctx（只原生 `/api/chat` 认）→ 正解用 Modelfile `PARAMETER num_ctx N` 建 `-32k` 变体，再装模型、DSH 指向该变体。

16. **Ollama 关 thinking 只认** **`reasoning_effort`，不认** **`think:false`**：新版 `/v1` 端点静默丢 think 字段。正解＝`compat.supportsReasoningEffort:true` + 每模型 `reasoningEfforts` 映射 `{off:"none",minimal:"none",low:"low",medium:"medium",high:"high"}`；DSH 思考档 off 时发 `reasoning_effort="none"` → 关思考。

17. **周期自动写入必须用** **`mergeModelParams`** **保留用户手改的"生效字段"**：自动同步 models 时若整体覆写 `profile.models`，Models 页手改的 contextWindow/maxTokens/name 会被下一轮探测覆盖（默认 60s）。面板数字框要绑**生效字段** `targetContextWindow/targetMaxTokens`（不是 `default*`——后者是回退值，`target*` 一设就盖掉它，改了不生效）。

18. **Ollama thinking 模型在 WebUI 长时间停在「Deep diving…」是正常**（先流 `reasoning-delta` 后出正文，本地 4B 冷启动+思考要十几秒到几十秒）。curl 直测 OpenAI 兼容端点注意 PowerShell 单引号 JSON 被吃 → JSON 写临时文件 `--data-binary "@file"`；`api/ps` 空 = 模型未加载（冷启动）。

19. **pnpm git 源插件** **`ERR_PNPM_GIT_DEP_PREPARE_NOT_ALLOWED`**：pnpm 11 strictDepBuilds 拦 git 源依赖（`github:owner/repo` → codeload tar.gz）的 prepare 脚本。正解＝profile 的 `pnpm-workspace.yaml` 的 `allowBuilds` 用**错误里含完整 commit hash 的 URL** 置 `true`（用包名/版本/分支都不匹配）；预构建原生依赖（cloudflared/cpu-features/node-pty/protobufjs/ssh2）显式 `false`，否则 `ERR_PNPM_IGNORED_BUILDS` 中断。改完无需删 node\_modules，直接重跑 add。launcher 已自动化（见第四节）。

20. **自建 WebUI 侧栏/悬浮件的开关按钮别钉官方右上角，也别叠在内容区中间高度**：官方右上角有「下载对话」等按钮，`position:fixed;top:right` 会盖住它们；而把折叠开关**垂直居中叠在面板（如文件列表）高度上会挡住列表点击**（两面都踩坑）。社区 better-sidebar 的 **toggle cluster**——开关**始终固定在面板顶部**：展开态折叠按钮在标题/tab 条右端（内容区之外），收起态开关在右上角/右缘圆形图标按钮；按钮用官方 icon-button 样式（圆形无边框 / hover 加深），图标复刻 `IconPanelRightOutline16` 而非字符箭头。重叠靠\*\*「展开时官方 header 已被 `#root` 的 `margin-right` 让位推到面板左侧」，官方按钮不在面板内右上角**来规避（`dsh-sidebar-extend`** **已如此实现）。多侧栏/浮动面板并存**时，额外面板（如独立文件预览框）用固定定位 + `right: 主面板宽`\*\* 叠在主面板左侧，并在 `#root` 的 `margin-right` 里**累加该面板宽度的让位 CSS 变量**（`calc(var(--dsh-sidebar-extend-width) + var(--dsh-sidebar-extend-extra))`），面板关闭时让位变量归零——否则主内容会被后开的浮动面板遮挡。
    * **（2026-09-29 更新）**：`dsh-sidebar-extend` 已并入官方右栏，上述自建外壳与 `--dsh-sidebar-extend-*` 变量**全部删除**。**浮动弹窗避让官方右栏的正解是直接量官方停靠面板**：`document.querySelectorAll("[data-sidebar-right-session]")` 取面板，只认同时满足「带 `data-sidebar-right-open`（**展开态才有**；折叠态面板被滑出框架、不占宽度）」「`data-sidebar-right-panel !== "fullscreen"`（全屏覆盖整个视口，弹窗无处可让）」「`checkVisibility()` 为真（后台会话的隐藏子树不算）」的那块，宽度取 `getBoundingClientRect().width`。重定位监听同样盯官方面板：`MutationObserver(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-sidebar-right-open", "data-sidebar-right-panel", "style"] })`——`style` 覆盖拖动分栏宽度、`childList` 覆盖切会话时面板重建。实作见 `dsh-file-browser` / `dsh-media-background` 的 `getSidebarRightOffset()`。

21. **React 函数组件里 const/let 变量的 TDZ（Temporal Dead Zone）坑**：任何被 `useCallback(fn, [scope])` / `useEffect(fn, [scope])` **依赖数组引用**的变量（包括从 useState 返回的值、从 store/getSnapshot 计算的局部变量、`const scope = {...}` 这类派生对象），**必须在这些 hooks 声明之前定义**。JavaScript 的 TDZ 规则：`const`/`let` 声明从代码执行流到达该行时才初始化，在此之前引用抛 `ReferenceError: Cannot access "xxx" before initialization`。典型场景：SidebarShell 组件里 `openPreview = useCallback(() => { setPreview({entry,scope}) }, [scope])` 写在 L1107，而 `const scope = {...}` 直到 L1201 才声明 → 组件渲染时 useCallback 初始化就炸。**修复方式**：要么把依赖变量的定义上移到所有 hooks 之前，要么把 useCallback/useEffect 下移到变量定义之后。注意：dsh 的插件 client.js 最终被合并打包（`/plugins/??...&rev=hash`），报错堆栈里的行号是 **sourcemap 映射后的原始文件行号**（不是 bundle 里的绝对行号），修完后须用**全新浏览器标签页**验证（旧标签页的 ModuleLoader 已缓存模块，刷新不会重新执行）。

22. **dsh-ollama 变体识别正则只匹配整数、漏了小数点 → 无限递归创建多层后缀垃圾模型**：`ensureContextVariants` 用 `/-\d+k$/` 判断模型名是否已带"上下文后缀"（如 `-32k` / `-64k`），以此过滤掉变体只让原始模型参与决策。但 `targetContextWindow` 除以 1024 后可能产出 **带小数的后缀**（64000 / 1024 = `62.5k`），而正则里的 `\d` 只匹配纯数字、不匹配小数点，导致 `gemma4:latest-62.5k` **不被当作变体**、被当作原始模型进入循环 → `variant = gemma4:latest-62.5k-62.5k` → 用 Modelfile `FROM gemma4:latest-62.5k` 创建（ollama create 幂等，变体已存在不会报错）→ 下一轮探测时旧正则仍漏判 `gemma4:latest-62.5k-62.5k` → 又创建 `-62.5k-62.5k-62.5k`……**每次探测循环加一层后缀**，几十轮后 Ollama 里堆出 11 层叠加的垃圾模型（全 9.6 GB 一个，白白占几十 GB 磁盘）。**修复**：三处正则统一从 `/-\d+k$/` 改为 `/-\d+(?:\.\d+)?k$/`（支持 `-32k` / `-62.5k` / `-3.1k`）；同时加两层防御纵深：① `probeOllamaModels` 源头用 `multiVariantRegex` 过滤掉含多层后缀的 Ollama 垃圾模型（防止 `ensureContextVariants` 被脏输入污染）；② `ensureContextVariants` 在 `ollama create` 前校验 variant 名不含多层后缀（兜住未来有人改了源头过滤又回归）。**教训**：`Math.round(target/1024)` 这种整数除法假设在工程里要小心——浮点除法可能产出小数后缀，正则、字符串拼接、Map key 匹配都要留余地。

23. **插件 client.js 的** **`__ModuleLoader__.load({id})`** **必须与** **`package.json`** **的** **`name`** **完全一致，否则浏览器端静默加载失败**：DSH 的 client bundle loader 按 `package.json` 的 `name` 去 bundle 里找对应的 `__ModuleLoader__.load` 注册项。如果 id 不匹配（如 package.json 叫 `dsh-session-import` 但 client.js 注册 id 写了 `dsh-session-transfer`），浏览器控制台报 `failed to import loader entry xxx (dsh-session-import): bundle ... loaded without registering "dsh-session-import" via __ModuleLoader__.load`，页面顶部出现 **"HARNESS Failed to load plugins"** 横幅。**排查方法**：浏览器 F12 看 Console → 搜 "failed to import loader entry" 或 "duplicate factory registration"；确认 package.json name、client.js `__ModuleLoader__.load({id})`、index.js `const name =` 三处完全一致。其他 9 个内置插件都是三者对齐的，唯独 dsh-session-import 改名为 "session-transfer" 时漏同步了这三处。**修复**：把三处 name 全部改回 `dsh-session-import`，重启 DSH 重新编译 bundle 生效。注意：路由 URL（如 `/__dsh/session-transfer/upload`）可以保持 session-transfer 不动——那只是 HTTP 路径，不影响 bundle 加载。

24. **官方「Session 日志」按钮的静默下载无法通过 hook** **`fetch`** **拦截，必须 hook** **`HTMLAnchorElement.prototype.click`**：官方 `@deepseek-ai/dsh-session-log-export` 的下载流程是：HEAD `/api/session.export` 检查 → 创建 `<a download href=url>` → `anchor.click()` → 浏览器下载管理器处理。**浏览器拿到** **`download`** **属性后直接走下载管理器，不经过 fetch/XHR**，所以 hook 全局 `fetch` 拦不住。**唯一拦截点**是 `HTMLAnchorElement.prototype.click` —— 在 prototype 层保存 original，替换成判断 `this.download && this.href && this.href.indexOf('/api/session.export') >= 0`，命中则 `fetch → blob → showSaveFilePicker`，不命中则走 `originalAnchorClick.call(this)`。dsh-session-import v0.3.0 已实现这个 hook。**回退**：`window.showSaveFilePicker` 不存在（纯浏览器环境）时，回退到原生 `<a download>` 行为。**幂等**：prototype.click 每次安装保存上一个 original，可重复覆盖不会链断。

25. **官方右侧栏（`dsh-client-ui-sidebar-right`）是「tab 容器 + 类型提供者」架构：自建第二列侧栏的正解是改成 tab 类型插件（2026-09-28，dsh-sidebar-extend 0.3.0 重构）**：

    * **动机**：官方右栏**已内置 `files` / `text` / `terminal` / `browser` 四个 tab 类型**，且折叠 / 分栏 / 浮窗 / 全屏 / 快捷键 / 按会话持久化（`dsh.sidebar-right.v1.<sessionId>`）**全由官方容器负责**。继续自建「`document.body` portal + `#root` margin-right 硬让位」的第二列侧栏等于重造官方容器，还必然与官方 header、下载按钮、分栏打架（旧坑见插件开发坑 20）。**结论：删掉自建侧栏，改为注册官方 tab 类型。**
    * **两阶段注册契约（缺一不可）**：① `ctx.sidebarRightTabs.register({ id, kind, priority, keepMounted?, patterns?, canOpen?, title, guide? })` 声明类型；② `ctx.slots.inject("sidebar.right.pane.tab", () => ctx.slots.register({ name: "sidebar.right.pane.tab", key, locale }, Body))` 注册正文（标题另走 `sidebar.right.pane.tab.title`）。**两处标识必须对齐**：slot 的 `key` 要等于类型的 `definition.id`，同时沿用旧坑 23 的「三处名字一致」（`package.json` 的 `name` / 客户端 `ModuleLoader.load({ id })` / 宿主端 `const name`）——任一处不一致**静默不渲染**（不报错、无日志）。
    * **档位与接管回滚**：`priority: "extension"` 的同类类型会**压过官方 `builtin`**（官方内置文件树被接管）；**禁用 / 卸载插件后官方 builtin 自动恢复**，不需要改任何官方文件 / 包。新增类型（官方无同 kind）不涉及让位。
    * **官方只持久化资源地址（`tab.contentId`），不持久化 `navigation.params`**（官方 README 明确「导航参数、资源内容和活动连接不属于布局状态」）：把需要跨刷新复原的 tab 身份放进 `navigation.params`（如 `params: { path }`），**刷新页面恢复布局后 params 丢失**，tab 会退化成「没有可编辑的文件」。正解＝**把身份编进资源地址本身**（如 `dsh-resource://edit/session/<sessionId>/<逐段编码的绝对路径>`），刷新后仍能定位同一文件，同址还能去重复用同一 tab。地址编解码与官方 `@deepseek-ai/dsh-util-workspace-path` 同逻辑但**必须内联实现**（客户端不能 `require` 官方包）：`encodeSegment` 保留盘符冒号 `:`，Windows 反斜杠归一为 `/`。
    * **文案与样式走官方契约**：多语言用 `ctx.locale.register(ns, { zh, en })` + `ctx.locale.bind(ns)` + 插槽注册的 `locale` 选项拿 `t()`（自研 `__DSH_I18N__` 脚本桥可整体删除）；样式只用官方主题 token（`--dsw-alias-*`、`--dsw-specific-input-major`、`--dsw-radius-*`、`--dsh-content-font-size-secondary`），**不写 JS 主题监听**（旧坑 8）。
    * **「接进官方容器 ≠ 套上官方沙箱」（必须写进插件 README）**：插件自家宿主路由的文件树浏览是**绝对路径、无工作区围栏**，允许上溯到工作区之外；但**单击预览走官方 Host 读取（`workspaceFiles`），受工作区围栏限制** → 工作区外文件预览会被官方预览器报 `outside-workspace`，此时改用右键「编辑」（走插件 `fs.read` / `fs.write`，无围栏）或「另存为」。同一个容器里并存两套边界，用户与维护者都容易误解，必须显式说明。
    * 插件经 `file:` 安装是**拷贝**，改完必须重装 + 重启服务（旧坑 4）。
    * **命名（2026-09-29）**：定位已从「轻量侧栏」变为「官方右栏增强」，故插件由 `dsh-sidebar-lite` 更名为 `dsh-sidebar-extend`。改名要同步的硬标识共 5 处：**目录名 / `package.json` 的 `name` / 客户端 `ModuleLoader.load({ id })` / 宿主端 `const name` / 类型 `definition.id` 与插槽 `key`**；另有 3 处内部标识建议一起改：locale 命名空间、防御头常量、宿主路由前缀。**换名安装必须先移除旧包再装新包**——新旧两份包同时在场会因同一个 `kind` 出现两份 `extension` 档注册而 **throw**（官方只允许一个 kind 带一份 builtin + 一份 extension）。
    * **独立的旧版已恢复在 `plugins/dsh-sidebar-lite/`（工作区未提交文件）**，留作与新版对比用：profile 里**已安装但列入 `dsh.profile.disabled`**（`bundles` 不含它，`reconcile_bundles` 会保持这个状态）→ 默认不加载，插件管理里切开关即可启用。它与新版**无任何标识冲突**（包名/路由前缀 `/__dsh/sidebar-lite` 与 `/__dsh/sidebar-extend`/防御头/类型 id 全不同，且旧版只自建外壳、不注册官方 tab 类型）。**验证"默认没加载"的手法**：探测插件自带路由的响应码 —— 有 handler 时缺防御头会返回 **403**，没加载则落到 DSH webserver 的通用 **405**（拿一个确定不存在的 `/__dsh/...` 路径对照即可确认基线）。注意旧版启用后，`dsh-file-browser` / `dsh-media-background` 的浮动弹窗**只避让官方右栏**、不再避让旧版自建面板（它们已改读官方 `data-sidebar-right-*` 标记）。
    * **插件 `launcher.defaultDisabled` 标记（2026-09-29 引入）**：若 `plugins/` 下某插件的 `package.json` 含 `"launcher": { "defaultDisabled": true }`，`install_bundled_plugins()` 安装成功后会自动调 `set_plugin_enabled(pkg, enabled=False)` 把它加进 `dsh.profile.disabled`。**新用户路径全覆盖**：绿色版第一次装环境调 `install_bundled_plugins` 时自动触发；若用预构建 runtime 模板则模板里已预设 disabled。**老用户迁移（2026-12-25 补，虚拟桌面插件改默认停用起生效）**：`update_bundled_plugins()` 在镜像更新每个已装插件前先读已装副本 `package.json`，若源码**新出现** `launcher.defaultDisabled: true` 而已装副本没有，则镜像更新后调用一次 `set_plugin_enabled(package_name, profile, enabled=False)` 移入停用列表并写日志；已装副本同步后也带上了该标记，所以之后用户手动启用不会被反复强制停用（注意：源码与运行副本若是硬链接，已装副本会立即同步，同步前的一次性判断必须靠"更新前读旧副本"保留）。

26. **"更新了绿色版，内置插件却像没更新、也没有任何提示" —— 自动同步只认更新标记，手动覆盖更新永远不触发（2026-10-27 用户反馈 + 修复）**：
    * **旧机制的两处缺口**：① 只有走启动器内「检查绿色版更新」才会在退出前写 `runtime/pending_bundled_plugin_check`，重启后首启消费它；**用户手动下载 zip 解压覆盖 / 直接替换程序文件时没有标记** → 首启什么也不做，新增的内置插件不会被补装（打开插件管理只跑 `update_bundled_plugins()`，不跑 `install_bundled_plugins()`）。② 即使同步真的跑了，结果只有一行日志，用户基本看不到 → 以为"没更新"。（② 的处置是**把日志写清楚、仍然不弹窗**，用户 2026-10-27 明确要求"放日志里写就好了"。）
    * **修复**：`bundled_sync_pending()` 增加第二触发条件 —— `runtime/last_run_version.txt` 里记录的版本号 ≠ 当前 `GREEN_VERSION`（没记录也算不同），覆盖手动覆盖更新；`run_post_update_bundled_sync()` 改为返回摘要字典 `{new, updated, up_to_date, failed, previous}`（供 GUI 与 `--start` 复用），**结果只写启动器日志、不弹窗**（2026-10-27 用户明确要求"放日志里写就好了"：每个插件明细 + 结尾一行 `… → 新装 N 个, 更新 N 个, 其余 N 个已是最新`）；**同步成功才写版本号 + 清标记**，失败保留待下次启动重试；同步期间置 busy 态禁用「启动服务」，避免文件镜像到一半服务就把插件加载走。
    * **跳过判定 = "真装好"，不只是清单里有（同批修复）**：旧 `install_bundled_plugins()` 只按 profile `dependencies` 判断"已装 → 跳过"，若用户手删了 `node_modules/<包名>` 或 pnpm 链接丢失，这台机器的该插件**永远修不回来**（装环境/更新首启都跳过，`update_bundled_plugins()` 也只记 `not_installed`）。现在额外用 `_installed_plugin_ready()` 确认副本存在（`node_modules/<包名>/package.json`，先 `realpath` 兼容 pnpm 符号链接布局），清单里有但副本缺失 → 自动补装并写日志。
    * **触发线程位置**：`run_gui()` 里必须在**所有按钮创建之后、`root.mainloop()` 之前**启动同步线程（放在函数中段会因 `refresh_status()` 引用尚未创建的按钮而报错）。
    * **验证口径**：`runtime/last_run_version.txt` 存在且等于 `GREEN_VERSION` = 本版本已同步过；文件缺失/不等 = 下次启动会再同步一次；`--start` 模式把结果直接打印到控制台（`内置插件同步: 新装 N 个, 更新 N 个, 失败 N 个`）。
    * **pnpm 布局实测（2026-10-27）**：`profiles/web/node_modules/<包名>` 是**符号链接**，真实副本在 `node_modules/.pnpm/<包名>@file+.../node_modules/<包名>` 下 —— 所以 `update_bundled_plugins()` 的 `realpath` + 逐文件镜像**确实在写真实文件**，不是空转（与 `_heal_profile_dependencies` 的拷贝假设一致）。
    * **`package.json` 的"假差异"坑（2026-10-27 实测 + 修复）**：`_heal_profile_dependencies()` 会把本地插件 `package.json` 里的 `@deepseek-ai/*` 核心依赖改写成**宿主已装版本**（如 `0.2.1-rc.3` → `0.2.1-rc.4`），而 `plugins/` 里随包分发的是发版时钉的旧版本号 → 这个文件**永远哈希不一致**：每次打开插件管理都"已自动更新"两个插件（噪音），并且把宿主版本改回旧版、反复重写文件。修复：① 比较前用 `_plugin_manifests_match_after_core_sync()` 把两侧核心依赖归一化到宿主版本，只差核心依赖就不算更新；② 真需要镜像 `package.json` 时，`_normalize_installed_plugin_manifest()` 在复制后立刻把核心依赖重新对齐到宿主版本。`_sync_manifest_core_deps()` 新增 `quiet=True` 供"只归一化不写日志"使用。
    * **（2026-11-04 修正）`peerDependencies` 不再参与版本同步**：上面这套"把核心依赖改写为宿主精确版本"只保留给 `dependencies`（npm/pnpm 真实解析的字段）；`peerDependencies` 一律不改写。原因见插件坑 27（dsh 是 prerelease 版本，任何范围写法都匹配不到下一个 rc，钉死精确版本会在宿主升级时触发 ERESOLVE/安装失败）。同时 `_plugin_manifests_match_after_core_sync()` 在比较前会把两侧 peer 的版本写法统一成 `"*"`，只比较"声明了哪些 peer"，避免源码 `*` 与副本旧精确版本被误判成"有更新"。

27. **插件 peerDependencies 绝不能钉死宿主 prerelease 版本（2026-11-04，dsh 0.2.2-rc.1 适配）**：
    * **表象**：`dsh-memory` 的 `peerDependencies` 写着 `@deepseek-ai/cordis: 4.0.5`、`dsh-session/dsh-system-prompt/dsh-tools: 0.2.1-rc.5`；`dsh-session-rewind` 甚至把 `@deepseek-ai/dsh-session: 0.2.1-rc.5` 写在 `dependencies`（而它代码里明确**不 import** 该包，纯属历史残留）。宿主升到 `cordis 4.1.0` + `dsh 0.2.2-rc.1` 后，npm/pnpm 解析 peer 会 ERESOLVE，表现为插件装不上或安装后启用失败。
    * **semver 的 prerelease 规则（关键坑）**：带 prerelease 的版本（`0.2.2-rc.1`）**只有在范围里出现同一 `major.minor.patch` 的 prerelease 比较器时才满足**。所以 `">=0.2.1-rc.5 <0.3.0"`、`"^0.2.1-rc.5"`、`">=0.2.1-rc.5"` **全部匹配不到 `0.2.2-rc.1`**——"写个诚实范围"这条路在 dsh 上走不通。
    * **正解**：宿主提供的 dsh 系列 peer 写 `"*"`（只表达"需要宿主提供"，版本交给运行时）；有正式版序列的依赖写正常范围：`@deepseek-ai/cordis: ^4.0.5`（4.1.0 满足）、`@deepseek-ai/schemastery: ^3.18.5`。确认不需要的依赖直接删（如 `dsh-session-rewind` 的 `@deepseek-ai/dsh-session`）。
    * **只改插件源码没用**：launcher 的 `_heal_profile_dependencies()` 会在启动时把插件源码 `package.json` 的核心依赖（含 peer）改写成宿主精确版本，等于每次启动都把范围覆盖回去。必须同时改 `_sync_manifest_core_deps()` 只遍历 `("dependencies",)`；否则"改了又被还原"。
    * **验证口径**（可重复）：构造含 `peerDependencies: {"@deepseek-ai/dsh-session": "*"}` 的 manifest 调 `_sync_manifest_core_deps(..., quiet=True)` → 返回 `False` 且 peer 原样不变；用临时目录造两份 manifest（源码 peer `*` / 副本 peer `0.2.1-rc.5`、dependencies 只差核心版本）调 `_plugin_manifests_match_after_core_sync()` → `True`（不再假更新）；把 `name` 改掉再比 → `False`（真实变化仍能识别）。
    * **新增插件自查**：`package.json` 的 `peerDependencies` 里出现任何 `0.2.x-rc.x` 精确版本 = 隐患；`dependencies` 里出现 `@deepseek-ai/dsh-*` = 必然会装出第二份宿主包，除非代码真的 import 它。

### 虚拟桌面 / 隐藏桌面坑（CUA）

1. **接管官方 CUA 不能只改 `cua-windows.helperPath`**：官方 runtime 用 `helperPath` 文件算 sha256 作 `--runtime-key`，真实 helper 启动时校验自身哈希，指向包装器必然 `NATIVE_STARTUP: The helper executable changed before startup`。正解是自建 provider 插件（`ComputerUseRegistry` 只允许一个提供方：bundle patch 把官方行 `disabled: true` 再插入自己一行），`--runtime-key` 一律用真实 helper 文件哈希。
   * **在线启用/热重载重复注册坑（dsh 0.4.x 实测，2026-12-31）**：启动器或插件管理在线启用 `dsh-virtual-desktop` 时，HMR 调 `recompose` 更新 `cua-runtime` 组；`Group.update` 对 `cua-windows`（改为 `disabled: true`）与新增 `cua-virtual-desktop` 并行执行，官方提供方的异步释放可能晚于本插件 `apply()`，直接 `installCua` 会报 `computer use provider "dsh-cua" is already registered`（表现为 `cua-virtual-desktop (dsh-virtual-desktop)` 未激活）。修复：`lib/index.js` 的 `apply()` 在 `installCua` 前调用 `waitForComputerUseProviderReleased(ctx, 15000)`，轮询 `ctx.computerUse.providerName` 直到旧提供方释放槽位（通常几十毫秒）；冷启动时槽位本就为空，不产生额外等待。
2. **跨桌面窗口 API 会报 1400**：主桌面进程对隐藏桌面窗口调 `IsWindow`/`GetWindowRect`/`PrintWindow` 报 `ERROR_INVALID_WINDOW_HANDLE(1400)`。必须在隐藏桌面上下文执行：包装器以 `STARTUPINFO.lpDesktop = "WinSta0\\<桌面名>"` 启动自身子进程（`--screenshot-here` / `--desktop-snapshot-here` / `--input-here`），结果经临时文件/stdout 回传。`CreateDesktopW` 在 `user32.dll`（不是 `kernel32.dll`），权限 `0x000F01FF`，已存在（183）时 `OpenDesktopW`。
3. **非活动桌面不能用 `SendInput`**：隐藏桌面操作不影响主桌面前台/光标，但依赖系统输入的路径会失败。官方 helper 在隐藏桌面可用的是 UIA + 部分窗口消息（`typeText`/`setValue`/`pressKey`/`click`/`invoke`）；`paste` 会永久阻塞（>15s）、`scroll` 无消息路径、`launchApp` 经 Explorer 可能落主桌面 → 通道层直接回 `UNSUPPORTED`。旧式 Win32 非空 EDIT 的 UIA TextPattern 代理内部用 `SendInput` 设焦点 → `getState` 抛 `NATIVE_OPERATION (0x80131509)`（Chrome 等自带 UIA 提供方的应用正常，空 EDIT 正常）。
4. **官方 `screenshot` 在隐藏桌面恒失败**（`WINDOW_CHANGED: The window has no usable capture size`）→ 通道层捕获错误，调包装器 `PrintWindow`（先 `PW_RENDERFULLCONTENT=2`，失败退 0）兜底并按 `NativeScreenshotResult` 回传。包装器须设 DPI 感知（`SetProcessDpiAwarenessContext(-4)`，兜底 `SetProcessDPIAware`）；`GetWindowRect` 与官方 DWM 扩展帧 bounds 有十几像素差，坐标映射以截图 `bounds` 为准；非 DPI-aware 应用的截图可能未按系统缩放（白边）。
5. **`getState` 必须由 Host 补 `maxElements` / `maxDepth`**：直连 helper 缺字段会报 `The request does not match the CUA operation schema`（随后请求全部超时）；自写 provider 按官方 `dsh-cua` 的 Host 逻辑补齐。
6. **子进程环境会清洗 `DSH_*`**：DSH 的 subprocess 会清掉 `DSH_` 前缀环境变量，spawn 包装器要在 `env` 显式传 `DSH_VD_*`；可用 Node inspector（`http://127.0.0.1:9230/json/list`）核对运行中 DSH 进程的 `process.env`。
7. **共享桌面服务 Job 冲突（Win32 error 5）**：官方 helper 的 `--serve` 以 `CREATE_BREAKAWAY_FROM_JOB` 启动共享 service 并加入 Host 生命周期 Job；若另一个 DSH 服务/宿主占用旧共享 service，或曾手动杀过 helper，新 helper 报 `The Windows desktop service could not join the Host lifetime Job (Win32 error 5)`。处置：用启动器停掉占用方 DSH 服务再启动，日常不要手动杀 helper。
8. **包装器编译与部署**：`VdHelperWrapper.exe` 被用户全局 `*.exe` 忽略，`.gitignore` 需有 `!plugins/dsh-virtual-desktop/bin/VdHelperWrapper.exe` 例外；用 `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe` 编译（`-codepage:65001` 正确处理 UTF-8 中文注释，无需装 SDK）。服务运行中 exe 被 helper 进程锁住（pnpm `file:` 副本可能与源码目录是同一硬链接），直接编译报 `CS0016` → 先 `launcher.py --stop` 再编译/覆盖，或先编译到 `runtime/tmp` 停服务后再复制；改完需同步运行副本并重启服务。
9. **隐藏桌面快照与合成**：① `PrintWindow` 不写 alpha 通道，合成画布与窗口位图必须用 `PixelFormat.Format32bppRgb`（`Format32bppArgb` 会导致全透明合成/透明 PNG）；② 隐藏桌面 `EnumWindows` 可能枚举到 `UAC_InputIndicatorOverlayWnd` / `UAC Input Indicator` 等系统叠加层，需按类名排除；`minimizedWindows` 收集可见 + `IsIconic` + 有标题窗口（不参与合成与裁剪）；③ 普通 `--launch` 单独调用时若没有常驻进程持有桌面句柄，包装器退出后桌面被销毁、应用跟着消失（真实运行靠 `--serve` 常驻 + 命名 Job 保活）；④ 预览/输入/启动路由必须校验守卫头 + 回环来源，避免局域网读到画面；⑤ 有可见窗口时画布裁剪到窗口并集包围盒，`screen*` 表示捕获区域且与 `pixelWidth/pixelHeight` 同比例（客户端坐标映射零改动），`virtualScreen*` 保留裁剪前虚拟屏幕范围；`monitors`/`sessionId`/`virtualDisplayLikely` 仅诊断；⑥ 抓图单飞（并发请求复用同一 Promise）。
10. **人工接管输入注入**：
    - 用 `PostMessageW` 而非 `SendInput`：`WindowFromPoint` 命中子窗口（Chrome 页面 `Chrome_RenderWidgetHostHWND`、地址栏 `Chrome_WidgetWin_1`）→ `GetAncestor(GA_ROOT)` 取顶层 → `ScreenToClient` 换算客户区坐标 → 发送消息。鼠标消息 lParam 用客户区坐标，**`WM_MOUSEWHEEL` 的 lParam 必须用屏幕坐标**；双击发 `WM_LBUTTONDBLCLK`；拖动分 12 步 `WM_MOUSEMOVE`。文本走 `WM_CHAR`（UTF-16，可发中文）；按键走 `WM_KEYDOWN/WM_KEYUP`（lParam 用 `MapVirtualKeyW` 生成扫描码）；`\n` 转 Enter、跳过 `\r`。**Chromium 的 `Ctrl+A` 等组合快捷键经 `PostMessage` 不生效**（检查异步键盘状态，实测变成插入字符），单字符与命名键正常，属已知限制。
    - 所有输入统一经 `PostInputMessageOrThrow` 检查 `PostMessageW` 返回值：失败时 `GetLastWin32Error()` 可能是 1816（消息队列已满/窗口卡死），不能静默回 `ok`；返回明确错误让预览底部显示，已卡死窗口需重新打开应用。
    - 输入进程：`lib/input-worker.js` 起 `VdHelperWrapper.exe --input-serve`，父进程以隐藏桌面 `lpDesktop` 起自身 `--input-here`（继承 stdio，制表符行协议 `id\taction\targs...` → `id\tok` / `id\terror\tmessage`，中文文本 base64），支持 `click`/`wheel`/`drag`/`text`/`key`/`restore`/`ping`；宿主侧串行队列、单条超时 15 秒、异常退出下次自动重启。
    - 坐标换算：客户端用快照 `screenLeft/screenTop/screenWidth/screenHeight` 把画布坐标换算为物理屏幕坐标；宿主校验范围 ±32768（支持多显示器负坐标）。测试/探针程序必须设 DPI 感知，否则高缩放下窗口 rect 与快照坐标对不上。
    - 活动标记与租约：`status` 活动记录必须排除 `getCapabilities`/`listApps`/`findApps`/`permissionStatus`/`getHeldInputs`/`releaseHeldInputs`（服务启动时 `permissionStatus` 必发一次，不排除会让预览误弹，`status.lastMethod` 便于排查）；接管用 10 秒租约（`TAKEOVER_LEASE_MS`），客户端轮询 `/status?takeover=1` 续租，页面隐藏/关闭面板/`pagehide`/`beforeunload` 主动释放；接管状态切换后约 2.5 秒（`TAKEOVER_SYNC_GRACE_MS`）忽略旧轮询结果。
    - 焦点：`GetForegroundWindow()` 在隐藏桌面上下文恒为 NULL，但 `GetGUIThreadInfo(目标窗口线程ID)` 可读到 `hwndActive/hwndFocus`。`FocusHiddenWindow` 先查目标线程 GUI 状态，目标窗口或根后代已激活/聚焦则直接跳过；只在操作前必要时切换一次焦点，操作后不要再次切换（重复 `SetForegroundWindow/SetFocus` 会导致标题栏激活态闪烁并抢走被点击控件的焦点）。
    - 标题栏系统按钮：非客户区按钮发客户区 `WM_LBUTTONDOWN/UP` 无效，`PostMessage WM_NCLBUTTONDOWN/UP` 也不生效（依赖真实鼠标状态）。正确做法：`SendMessageTimeoutW(WM_NCHITTEST)` 取命中码，`HTMINBUTTON(8)`/`HTMAXBUTTON(9)`/`HTCLOSE(20)`/`HTHELP(21)` 投递对应 `WM_SYSCOMMAND`（`SC_MINIMIZE`/`SC_MAXIMIZE`（`IsZoomed` 时改发 `SC_RESTORE`）/`SC_CLOSE`/`SC_CONTEXTHELP`）；`HTCAPTION(2)` 只激活窗口。命中区随 DPI/主题/窗口尺寸变化，始终用 `WM_NCHITTEST` 查询，不能硬编码像素偏移。
    - 最小化/最大化与恢复：点最小化（`SC_MINIMIZE`）后窗口 `IsIconic=true`，在隐藏桌面缩成角落小图标（进程仍存活），不能按 `IsIconic` 直接丢弃，否则会被误判「闪退」；快照收集到 `minimizedWindows`，预览 `.vd-minimized` 恢复条发 `{action:'restore', windowId}` → 包装器发 `WM_SYSCOMMAND/SC_RESTORE` 还原。最大化（`SC_MAXIMIZE`）与再点最大化按钮还原（`SC_RESTORE`）正常（PPSSPP v1.16.6 实测进程存活）。
    - 原生菜单（通用 Win32 菜单）：标准菜单栏命中 `HTMENU(5)`，`#32768` 弹出菜单不响应客户区鼠标消息。① 菜单栏：`GetMenu` + `GetMenuItemRect(root, mainMenu, index)` 定位点击项，`GetMenuStringW` 解析 `&` 助记字符；助记字符在所有顶级项中唯一时 `PostMessage(root, WM_SYSCOMMAND, SC_KEYMENU, 助记字符)` 打开（已开同项再点关闭、点另一项切换；`GetMenuState` 对带子菜单的顶级项会带高位标志如 `0x800`，禁用判断只看 `MF_GRAYED|MF_DISABLED`，不能套用 `MF_SEPARATOR`）；无 `&` 助记符或助记符重复时 `SC_KEYMENU` 无效（重复助记符完全不弹菜单），回退为键盘导航：`SC_KEYMENU` lParam=0 进入菜单栏模式 → 向主窗口投递 `VK_RIGHT` 并轮询顶级项 `GetMenuState(..., MF_BYPOSITION) & MFS_HILITE(0x80)` 到目标项 → `VK_DOWN` 展开；`WM_NCLBUTTONDOWN(wParam=HTMENU)` 投递无效不能替代。② 弹出菜单（含 `TrackPopupMenu` 弹出的右键上下文菜单）：`SendMessageTimeout(popup, MN_GETHMENU(0x01E1))` 取菜单句柄、`GetMenuItemRect(IntPtr.Zero, menu, index)` 命中项、`GetMenuState(..., MF_BYPOSITION)` 判断并忽略禁用(`0x3`)/分隔符(`0x800`)；向 `#32768` 投递带扫描码的 `VK_DOWN` 并轮询 `MFS_HILITE` 移到目标项（初始第一项隐式高亮、跨进程查不到，点第一项可直接 `VK_RETURN`；方向键会经过禁用项、只跳过分隔符，步数按全部非分隔符项计算并留回绕余量），再 `VK_RETURN` 激活普通项或 `VK_RIGHT` 展开子菜单。③ 关闭菜单不能对 `#32768` 发 ESC（会让所有者窗口菜单模态残留，之后 `SC_KEYMENU` 全失效），要向弹出菜单所有者（`GetWindow(popup, GW_OWNER)`）发 `WM_CANCELMODE(0x001F)`，取不到/未响应时向回退窗口补发。④ 菜单打开时 `#32768` 是可见顶层窗口，自动进入快照合成与裁剪。
11. **手动启动与文件选择**：① 浏览器必须带独立 `--user-data-dir`（`runtime/tmp/vd-browser-profile-*`），否则主桌面已有 Chrome 时新进程转发到已有实例、窗口落到主桌面；② Win11 新版记事本是单实例打包应用，重复 `--launch notepad.exe` 可能复用已有窗口或启动失败；③ `--launch` 依赖 `--serve` 常驻持有的桌面句柄与命名 Job（插件加载时即常驻，AI 尚未操作也能手动启动）；④ 浏览器 `<input type="file">` 拿不到完整路径，必须由宿主弹原生对话框：包装器 `--pick-exe` 在独立 STA 线程用 `System.Windows.Forms.OpenFileDialog`（1×1 透明置顶 `Form` 作 owner，编译加 `-r:System.Windows.Forms.dll`），路由 `/pick-executable` 单飞、超时 5 分钟；⑤ 启动路由与预览/输入路由一样校验守卫头 + 回环；⑥ 上次路径/参数存 `localStorage`（`dsh-vd-launch-v1`）。
12. **预览小窗语言竞态与样式**：`buildUI()` 可能早于宿主把 `<html lang>` 从 `en` 切到 `zh-CN`，`dsh-i18n-change` 事件监听会错过初始变化 → 标题/按钮停在英文而其他文案中文。修法：记录 `state.appliedLanguage`，在 `status` 轮询（约 1.2s）里比对 `<html lang>`，变化时 `refreshTexts()` 统一刷新；`readCurrentLanguage()` 用 `toLowerCase()` 兼容 `zh-Hans`/`zh-TW` 等。样式上接管激活/启动确认按钮不要用 `--dsw-alias-button-primary-fill` 配白字（部分主题该变量接近白色，文字不可见），用固定蓝底 `#2d6cdf` + 白字。
13. **PPSSPP / OpenGL 黑屏与兼容启动**：隐藏桌面非活动桌面，DWM 不为 OpenGL / Direct3D9 表面提供重定向内容：`PrintWindow`（flag 2/0）、`WM_PRINT`、DC `BitBlt` 客户区全黑；`Windows.Graphics.Capture` 的 `GraphicsCaptureItem` 尺寸 0×0、`CreateCaptureSession` 失败不可用；PPSSPP `GraphicsBackend=2 (DIRECT3D11)` 时 `PrintWindow(PW_RENDERFULLCONTENT=2)` 可抓完整界面（`SoftwareRenderer=True` 与 Direct3D9 仍全黑）。处置：不擅自改用户配置；快照检测客户区纯黑（≥64×64、RGB≤4）输出 `blankClientWindows`，预览显示 `.vd-notice` 琥珀色提示条；PPSSPP 便携版由宿主 `prepareCompatibilityLaunch()` 复制 `memstick/PSP/SYSTEM/ppsspp.ini` 到 `runtime/tmp/vd-compat/ppsspp-direct3d11.ini` 并追加 `--config=<副本> --graphics=directx11`（不修改原 ini）。**坑**：`--appendconfig=<file>` 与单独 `--graphics=directx11` 都会把覆盖后的 `GraphicsBackend=2` 写回原 `ppsspp.ini`，只有 `--config=<副本>` 能把读写都重定向到副本；测试改过用户 ini 必须还原。
14. **虚拟显示器与独立虚拟屏评估**：同会话虚拟显示器（IddCx / Parsec VDD 等）不破坏隐藏桌面 API，但 ① 不解决 OpenGL/D3D9 黑屏（隐藏桌面仍非活动，DWM/WGC 不可用）；② 共享会话显示拓扑，`SM_*VIRTUALSCREEN` 随虚拟显示器扩大，旧整屏缩放会把窗口缩很小、`screenLeft/Top/Width/Height` 坐标空间随之变化，`--pick-exe` 的 `Screen.PrimaryScreen` 也可能漂移（已改用 `Screen.FromPoint(Cursor.Position)`）；③ 把应用放到虚拟显示器所在活动桌面会共享焦点 / Alt+Tab / 剪贴板，`SendInput` 影响物理键鼠，违背隔离；④ IddCx 驱动需管理员安装签名，违背纯绿色。当前机器（Windows 10 家庭中文版）无 RDP 主机监听、无 Hyper-V/Sandbox、无 VirtualBox/VMware → 纯绿色无驱动前提下无法创建真正独立虚拟屏。处置：快照窗口并集包围盒裁剪、`--pick-exe` 跟随鼠标屏、`lib/backend.js` 预留 `DSH_VD_BACKEND`（`rdp-session`/`virtual-display` 回退并在 `/status` 上报 `backend`）。后续独立虚拟屏走 RDP 回环独立会话（Pro/Enterprise）或虚拟机。

### PyInstaller / 打包坑

1. `--onefile` 不带全运行库：**显式** **`--add-binary`** **打包 VC 运行库三件套** `vcruntime140.dll` / `vcruntime140_1.dll` / `vcruntime140_threads.dll`，否则目标机报 "Failed to load Python DLL"。
2. onefile 里程序根目录用 `sys.executable` 所在目录（`frozen` 判定），别用 `__file__`（指向 `_MEIPASS` 临时解压目录）。
3. 更新器自替换：运行中的 exe 不能覆盖自己 → 先把自己 `copy2` 到 `runtime/tmp/<name>_worker.exe`，从副本带原参数再 Popen、原进程退出；用 `normcase` 比较绝对路径避免无限自启。
4. 分离进程/无控制台的休眠用 `wscript.exe "%~dp0sleep_helper.vbs" <ms>`（WScript.Sleep），**别用 ping/timeout/choice**：ping 闪窗且依赖可能损坏的 ping.exe，timeout/choice 在 stdin 重定向时失效。

### i18n / 多语言坑（v1.0.31 引入）

1. **`__pycache__` 会缓存旧 pyc，改了代码却运行旧版**：
   Python 优先加载 `.pyc` 缓存，尤其是内置 Python（`runtime/python/python/`）可能不做时间戳检查。改了源码后 GUI 显示旧内容 → 第一件事清 `__pycache__`：
   ```powershell
   Get-ChildItem -Directory -Recurse __pycache__ | Remove-Item -Recurse -Force
   ```
   **打包前必须清**，否则 PyInstaller 会把旧 pyc 打进去。

2. **Combobox 国际化需要单独注册**：
   普通 Label/Button 走 `widget.config(text=...)` 刷新路径（refresh_all_text 第 3 步），但 Combobox 要刷新 `values` 列表 + 通过 internal 值映射显示值（第 4 步）。只设 `_i18n_internal` / `_i18n_key_map` / `_i18n_values_keys` 不够，**必须追加一行注册**：
   ```python
   _i18n_widgets.append((bind_combo, 'combobox', None))
   ```
   attr 必须是 `'combobox'`，不能是 `'text'`——否则被第 3 步误处理没效果，第 4 步又找不到。

3. **启动器用内置 Python（start.bat），shell 里直接 python 可能走系统 Python**：
   start.bat 调的是 `runtime\python\python\pythonw.exe`，而 PowerShell 里直接 `python launcher.py` 可能走系统 PATH 的 Python。改了代码后**一定要用 start.bat 验证真实效果**，不要假设 shell 里 import 对了就等于 exe 里也对了。

4. **Combobox 的 internal 值必须是英文，不能用中文做状态判断**：
   例如 bind 选项的 internal 值应该是 `"lan"` / `"local"` 而不是 `"局域网"` / `"本机"`。所有 `if combo.get() == "局域网":` 这种语言敏感逻辑都要改成 `if _combo_internal == "lan":`。i18n 改造时**先跑一次 grep 找语言敏感判断**：
   ```bash
   grep -n 'combo\.get() ==' launcher.py
   ```

5. **config.json 的 `language` 字段会持久化语言偏好**：
   测试时切到 EN 忘了切回来，下次启动默认全英文。**每次改完启动器先把 config.json 的 language 改成 `"zh"`**，免得界面混乱。

6. **release_upload.py 分阶段调用有新鲜度竞态**：
   `--pack-only` 内部会回写 `GREEN_VERSION_DATE`（等于改了 launcher.py mtime），紧接着 `--upload-only` 报 `exe 新鲜度校验失败`。**正确做法**：`build_exe.bat → python release_upload.py`（不带任何 flag，内部先 pack 再 upload 一口气跑完）。

7. **Tk 布局方法返回 None，连写 .pack()/.grid() 会导致注册失效**（v1.0.32 发现）：
   `bad = ttk.Button(frame, text="...").pack(side="left")` → `bad` 是 None，注册 `_i18n_widgets.append((bad, 'text', 'key'))` 存的也是 None，语言切换时 `None.config(text=...)` 静默失败。**铁律：赋值 + 布局分行写**，详见 `doc/I18N_SPEC.md` 第二节。

8. **硬编码中文漏替换 → 界面永远有一部分是中文**（v1.0.32 发现）：
   只 grep 替换 `text="..."` 里的字面量，手工构建的多行字符串（如 `text=("当前版本: %s\n\n将升级到..." % ...)`）容易漏。**每次改完跑终极扫描**：找 `text=...中文字符串 + 没有 i18n.t` 的行。

9. **zh.json 和 en.json key 数量不对齐 → 切到英文某处显示 key 本身**（v1.0.32 发现）：
   改了一个文件忘了改另一个。**每次加 key 后跑验证脚本**（见 `doc/I18N_SPEC.md` 第四节），必须 `zk == ek`。

10. **bridge `_dsht` 做了"另一种语言兜底"导致 fallback 方向错误**（v1.0.32 发现）：
    之前代码：当前语言没翻译 → 尝试另一语言（zh→en / en→zh）→ 再返回 fallback。结果：切到中文时某些插件文字还是英文。**正确做法：当前语言没翻译直接返回调用方传入的中文 fallback**，不做跨语言兜底。

11. **更新界面 / 确认升级对话框是 Toplevel 弹窗，语言切换后不重建**（v1.0.32 发现）：
    Treeview heading 和行内容是一次性 insert，语言切换不会自动刷新。策略：关掉重开对话框自然更新（当前够用）。详见 `doc/I18N_SPEC.md` 第三节。

12. **waitReady 注册严禁 setTimeout 强制注册 → slot 重复注册报错**（v1.0.32 发现，7 条 `list slot "settings.section" already has an entry with id "XXX"`）：
    轮询注册成功后 2 秒的 setTimeout 还会无条件再注册一次。正确写法只保留"立即 or 轮询"两分支，天然幂等。详见 `skills/dsh-deploy-maintain/references/i18n-webui-plugin.md` 第五节。

13. **原生 DOM 插件（如 dsh-media-background 观星）语言切换不会自动刷新**（v1.0.32 发现）：
    React 插件靠 `useEffect` 监听 `dsh-i18n-change` → `setI18nTick()` 自动 re-render；原生 DOM 插件的 `textContent` 一次性写死，必须手动两层修复：① `apply()` 等 `__DSH_I18N__._initialized`（100ms 轮询最多 5s）再 init；② 监听 `dsh-i18n-change` 销毁旧 rootEl + CSS 重建并恢复状态（`_i18nHandlerBound` 只绑一次）。判断依据：代码里有无 `react.createElement`。

14. **bridge 注入必须全局去重**（v1.0.32 发现）：
    10 个插件各注入一个 `<script src=...3081/__dsh_i18n_bridge.js>` 会发 10 个 114KB 重复请求。用 `window.__dsh_i18n_bridge_loaded` 全局标志，首个插件注入后后续跳过；桌面壳已预注入时直接 return。

15. **tkinter 插件管理窗口（launcher.py 的 `open_plugin_manager`）操作提示需走 i18n**（2026-09-18 发现）：
    此前想改语言/移除/启停的确认框、状态栏动态文本、右键菜单（"打开 npm 页面/复制包名"）全是硬编码中文，双语环境仍显示中文。改法：动态文本用 `i18n.t('plugin.<key>', **kwargs)` 配合**命名占位符**（语言表写 `{count}` / `{name}` 等，不写 `%s`）；动态 action（启用/停用）用 `plugin.action_enable` / `plugin.action_disable` 拼进 `toggle_*.` 各带 `{action}` 占位。**易错点**：① en.json 值内嵌英文引号必须转义 `\"`（zh 因用「」不触发）；② 语言表补充 key 后必须复查 zh/en `plugin` 区块 key 完全一致（用 `node` 比对 `Object.keys`）；③ 状态栏初值 `StringVar(value=i18n.t(...))` 与 `set_plugin_busy` 恢复态都要翻译。验收：`node` 交叉核对 launcher.py 全体 `i18n.t('plugin.*')` 引用均命中语言表。

16. **tkinter 插件管理列表：状态着色与右键快捷操作**（2026-12-25 新增）：
    - 已安装 Treeview 用行 tag 着色：`state_enabled` 绿色 `#15803d`、`state_disabled` 红色 `#dc2626`（`refresh_installed()` 插入时按 `get_plugin_state()` 打 tag；ttk.Treeview 的 tag 只能作用于整行文字，不能只给"状态"一列上色）；`_apply_update_check_results()` 的 `has_update` 红 tag 仍优先覆盖（刷新后恢复状态色）。
    - 启用/停用按钮改用 `tk.Button` 显式着色（绿底白字 `#16a34a` / 红底白字 `#dc2626`）：ttk.Button 在 Windows 默认 vista 主题下会忽略 background/foreground 配置，着色不生效。
    - 已安装列表右键菜单：右键点在多选中的某行时保留多选（批量操作作用于全部选中项），点未选中行则只选该行；按选中项状态动态出现「启用」（有 disabled 时）/「停用」（有 enabled 时），并新增「卸载」「更新插件」；npm 页面与复制包名作用于被右键的那一行。菜单文案 key：`plugin.menu_update` / `plugin.menu_enable` / `plugin.menu_disable` / `plugin.menu_remove`（zh/en 同步）。
    - 「更新插件」（`on_update_from_context`）按选中项来源分流：内置插件（包名在 `bundled_plugin_dirs()` 的 package.json 里）在后台线程调 `update_bundled_plugins(profile, package_names=[...])` 从 `plugins/` 源码同步，弹框给出"已更新 / 已是最新 / 更新失败"；第三方插件复用 `on_update_selected()`（未检查过会先自动跑 npm 更新检查再只更新带 ★ 的选中项）；混合选择时先同步内置插件，弹框确认后再继续第三方 npm 更新流程。后台线程错误回调把异常文本先绑定为默认参数（`except ... as error` 变量在 except 结束时被删除，lambda 直接捕获会 NameError）。
    - 已安装列表新增「功能描述」列（列 id `description`，表头复用 `plugin.column_desc`）：数据来自 `Launcher.get_installed_plugin_description()` 读已装副本 `node_modules/<包名>/package.json` 的 `description`（作用域包按 `/` 拆目录，纯本地无网络，读不到为空串）；左右面板权重改为 1:1 并收紧版本/兼容/状态列宽，给描述列留空间（列宽可由用户拖动表头调整）。
    - 悬停完整描述气泡（`attach_description_tooltip(treeview)`，已安装列表与搜索结果两个 Treeview 共用）：`<Motion>` 取 `identify_row`，行变化时取消旧定时并隐藏；停在某行约 450ms 后若该行 `description` 列非空，懒创建/复用 `tk.Toplevel(top)`（`overrideredirect(True)` + `-topmost`，`tk.Label` 浅黄底 `#ffffe1`、`wraplength=420`）显示全文，位置按光标 +14/+18 并按屏幕宽高夹回；`<Leave>`、点击（Button-1/Button-3）、滚轮（MouseWheel/Button-4/Button-5）时隐藏。**绑定顺序坑**：先绑右键菜单（无 `add`），再调 helper；helper 内部对 `<Button-3>` 用 `add="+"` 追加收起气泡，若重复无 `add` 重绑会把右键菜单覆盖掉。

### 发布 / 平台坑

1. **Gitee** **`/releases`** **按创建时间升序返回 + 默认每页 20**：取"最新"必须 `?per_page=100` 后再按 `created_at` 降序（否则首选到最旧 v1.0.9 → 误报"已是最新"）。凡依赖第三方列表接口取"最新"都要防顺序假设 + 分页截断。

2. Gitee 整仓 zip 接口是 `repository/archive/<branch>.zip` 且被 JS 挑战墙（纯 urllib 拿不到）→ 走 git 智能 HTTP 协议（`info/refs` + `git-upload-pack`，需处理 zlib 边界、REF/OFS delta、`bytes.fromhex`）。**手动上传的附件** `/releases/download/<tag>/<file>` 可直连；自动生成的 tag 源码包是挑战页 → 选 zip 必须 URL 含 `/releases/download/`，且 Gitee asset 无 `size`（用 `size:0` 跳过校验）。

3. 网络（本机常态）：常只有 `api.github.com` 可达、`github.com:443` 直连超时。git push 失败 → 用 GitHub API 建 ref/提交/传资产（uploads.github.com）；可临时全局代理 `-c http.proxy=...`。Gitee push 认 `https://oauth2:<token>@gitee.com`（`用户名:token` 会 403）。

4. Gitee 删附件：用 **curl.exe**（PowerShell `Invoke-RestMethod -Method Delete` 404），且**逐条删**（短时间批量循环命中限流返回假 404），删后 `attach_files?per_page=100` 复查。

5. **Git Data API 断点续推坑**：远端 master 会变成"本地没有的改写 SHA"，`rev-list <remote>..master` 报 `Invalid revision range`。正解（`runtime/tmp/git_push_github_api.py` 已实现）：①沿远端提交链向上找**第一个本地对象库存在的提交**作 rev-list 基准（**不能只取远端 master 的** **`parents[0]`**，父也可是改写版）；②用 **tree 相等**建立 `本地SHA→远端SHA` 映射；③待推列表 `rev-list --reverse local_base..master` 精确取（候选列表可能混入已推旧提交致基准不准）；④create\_commit 的 parents 用**远端父 SHA**、每次 commit 后回读远端 tree 作下个 base\_tree。改写提交**只在远端**，本地别 update-ref 到该 SHA（nonexistent object），本地 git status 显示 ahead 属预期。Gitee git data **只支持写**（POST blob/tree/commit、PATCH ref），GET commits 返回 405 → Gitee 直连可达时直接 `git push --force` 同步完整历史（改写链无 tag、是残缺中间态，force 安全；先 `git ls-remote` 核对）。

6. **绿色 zip 顶层清单要维护两处（打包** **`GREEN_TOP_FILES`** **+ verify 期望** **`expect_top`）**：漏一处（如 desktop-shell.py）会导致新机对应文件缺失但本地不报错。**教训：新增/同步顶层文件必须两处都改，verify 期望要和打包清单逐一对应；建议收敛为单一数据源**（verify 直接从 `GREEN_TOP_FILES`/`GREEN_TOP_DIRS` 派生期望，从根上消灭"清单不一致"）。

7. **pnpm 11+ strictDepBuilds（安全机制）**：① 已预构建的原生依赖（cloudflared/cpu-features/node-pty/protobufjs/ssh2）缺省会在安装时报 `ERR_PNPM_IGNORED_BUILDS` 且以非 0 退出 → `pnpm-workspace.yaml` 的 `allowBuilds` 显式写 `false` 跳过（launcher `ensure_pnpm_native_allowbuilds` 自动补）；② git 源插件的 `prepare` 脚本默认被拦（`ERR_PNPM_GIT_DEP_PREPARE_NOT_ALLOWED`）→ 需从报错建议块提取 `name@commit-url: true` 精确放行（launcher `auto_allow_git_build` 自动提取重试）。

8. **升级 DSH 核心后插件树起不来（服务秒退/退出码 1）必查两件事**：① **编排层 bundles 里残留不兼容插件**——新核心移除旧导出（如 `@deepseek-ai/dsh-settings` 的 `installSettingsSection`）时，内置 dsh-market 会报 `does not provide an export named ...`，从 `profiles/web/package.json` 的 `dsh.profile.bundles` + `dependencies` 移除并 `pnpm install --force --no-frozen-lockfile` 重建；② **peer 依赖缺失**——`pnpm-workspace.yaml` 配了 `autoInstallPeers: false`，新版 `@deepseek-ai/dsh-session` 的 peer 依赖 `@deepseek-ai/cordis`/`@deepseek-ai/dsh-scope`（其又依赖 `dsh-invariants`）不会自动安装，插件 import 时报 `request for '@deepseek-ai/cordis' is not in cache` / `ERR_VM_MODULE_LINK_FAILURE` → 在 profile `dependencies` 里**显式声明**这些 peer 依赖（版本与核心一致：`cordis@4.0.2`、`dsh-scope`/`dsh-invariants@0.1.2-alpha.2`）再重建。验证：`node_modules/@deepseek-ai/` 需含 cordis/cosmokit/dsh-scope/dsh-llm/dsh-brand/dsh-session 等；`curl http://127.0.0.1:3080` 返回 401（服务存活）而非进程退出。**launcher 已把整套修复自动化**：`update_dsh` 成功后自动执行自愈流程（移除不兼容 bundle → 补 peer 依赖/同步核心版本 → 强制重建依赖树 → 冒烟启动验证），升级后起不来的情况不再需要手动改 profile（见第四节）。

9. **新版 dsh 的 web 认证（401 "dsh web authentication required"）**：0.1.2-alpha.2+ 的 client-connection 在首次访问前要求认证——启动时打印的 URL 带一次性 `?token=<launchToken>`（**每次进程启动都重新生成**），打开它才签发 30 天浏览器 Cookie（签名 secret 跨进程持久），此后请求放行；直接打开裸地址返回 401 且显示 "dsh web authentication required; reopen the URL printed by dsh web."。launcher 已处理：`_read_launch_token()` 从 server.log **最新一个启动块**解析 `dsh web: ...?token=` → `_web_auth_url()` 拼认证地址（**`/`** **不能省**，统一 `http://host:port/?token=...` 与 dsh 打印一致）→ `open_ui`/`wait_and_open`/`launch_desktop_shell`（经 `--url` 传给桌面壳）统一用它打开。**竞态**：dsh 先绑定端口、插件树加载完成才打印带 token 的 URL，故"端口已就绪但 token 未落盘"是常见窗口期 → `_web_auth_url` 在端口已监听的前提下最多短等 8s 等 token 打印（服务未启动端口未开则不白等，兼容旧版无认证）；`wait_and_open` 必须在 `wait_ready` **之后**再解析地址，否则过早拿到空 token 退回裸地址。**改 launcher.py 后必须重打包 exe**：旧 exe 打开裸地址必然 401，界面显示 "dsh web authentication required"（曾误判为"启动失败"）。桌面壳 WebView2 每次经 `--url` 拿到全新认证地址，Cookie 每次都能签发，无持久化阻塞。

10. **0.1.2 客户端快照重构：`useSession`** **不再含聊天数据，改用** **`useChat`（2026-08 实测，dsh-usage-stats 消息行修复）**：

* **官方 0.1.2+ 把会话数据拆成两层**：`useSession`（standard kit）返回 **SessionSnapshot**（仅生命周期：queue/running/openState/hasMore/blank…），聊天内容改由新的 standard-kit hook **`useChat`** 提供（`SnapshotSelectorHook<ChatSnapshot>`，`chat.legacy.nodes` = ConversationNode\[]、`chat.nodes` = ChatNodeStore）。旧版（rc.6）`useSession` 直接返回含顶层 `nodes`/`chat` 的 ConversationSnapshot——**读** **`snapshot.nodes`** **的插件在 0.1.2 会静默拿不到数据（消息行消失）**。兼容写法：`const data = useChat ? useChat(s=>s) : useSession(s=>s)`，再统一从 `data.nodes`（数组，rc.6 legacy）/ `data.legacy.nodes`（0.1.2）/ `data.nodes.values()` 或 `data.chat.nodes.values()`（store 兜底）取节点。官方 StatsLine 即 `useChat(s => s.legacy.nodes)`。

* **聊天 UI 包迁移**：`turnTail` / `assistant-actions` / `conversation.chat.node` 等插槽从 `dsh-client-ui-conversation` 迁至新包 **`dsh-client-ui-chat`**（契约不变：turnTail 仍 chain/session/TurnTailOwnerProps{turn,seq,openFile}、assistant-actions 仍 list/session/{messageId}；旧 conversation 包仍在但只含会话层）。

* **官方 0.1.2 新增逐回合精确记账**：turn-tail 节点 `data.tokenUsage`（`TurnTokenUsage`：uncachedInputTokens/outputTokens/totalTokens/cacheRead/cacheWrite/reasoningTokens + routes 按 provider/model 归属，窗口证据不全时缺省）——消息行"实际消耗"的最权威来源（插件当前仍用 legacy 求和，二者对完整回合一致；后续可切换为官方记账）。

* **官方 ContextMeter（输入框右侧环形仪表）与用量统计不冲突**：ContextMeter 显示当前会话**上下文窗口占用**（\~已用/窗口 + 系统/工具/消息三段，估算值，无费用）；本插件显示**实际计费 token + 费用估算 + 账户余额**（账单视角）。互补关系，见插件 README「与官方功能的区别」。

* **余额来源优先级（2026-10-09，dsh 0.2.1+ 账号登录）**：`dsh-usage-stats` 余额查询为 **API Key 优先、账号登录兜底**——先 `readApiKey()` 调 `/user/balance`；**没有 API Key** 时再 `ctx.get("deepseekAccount")?.getBalance(clientMetadata)`（由 `dsh-base` 的 `deepseek-account` 提供）。API Key 存在但查询失败时**不回退账号登录**（避免把另一个账户的余额显示给用户）。`deepseekAccount` **不要写进 `inject`**——旧版 dsh 没有该服务，声明会让插件加载失败；改为请求时按需 `ctx.get`。前端按响应里的 `source: "account" | "apiKey"` 切换余额卡标题（「账号登录」/「DeepSeek 实时」）。

1. **web token 认证开关（2026-08-31，需求 #49）**：DSH 0.1.2-alpha.2+ 的 BrowserAuth 是强制开启的（官方 Config 里没有 enableAuth 开关），关掉只能 patch。绿色版实现：`launcher.py` 加 `dsh_require_auth` config 字段（默认 True）+ GUI 网络设置区复选框（动态安全警告：0.0.0.0+关auth 时红框、127.0.0.1+关auth 时橙框提示风险极低）+ `patch_auth(require_auth=True/False)` 条件式补丁函数（双副本覆盖 core+shared、幂等、支持正向关闭+反向还原）。patch **只关 token/Cookie 层**（BrowserAuth.isAuthenticated 跳过），**保留 Host/Origin 围栏**（isTrustedApiRequest → 403）。所以 "关 token" ≠ 回到旧版 0.1.1-rc.2 裸奔（旧版两层都没），而是 401 那层的安全门拆了但 403 Host 防火墙还在。127.0.0.1 下 loopback 自动放行 403，实际差异为零；0.0.0.0 下等于"局域网任何人靠 Host header 就能直接访问界面"。patch 锚点按官方结构分**三代**，`patch_auth` 按 v3 → v2 → v1 顺序匹配，命中即停，双版本兼容：① **v3（0.2.3+，ConnectionAuthentication 代）**：官方删除 `BrowserAuth` / `authorizeIndex()`，页面与 `/api` 统一走 `this.authentication.authenticate(...)`，两个独立锚点——`webserver/authorize` 监听器里的 `const admission = this.authentication.authenticate(facts);` 与 `admit(request)` 里的 `return this.authentication.authenticate(request);`，都替换为共享的 `this.browserPeer`（`principal: { kind: "owner" }`，0.2.3 仍由构造函数创建）；② **v2（0.2.1-rc.2 ~ 0.2.2）**：`admit()` 的 `if (this.browserAuth.isAuthenticated(request, secure)) return { peer: this.browserPeer };` 早退 + `authorizeIndex(request, response)` 开头 `return true;`；③ **v1（更旧）**：`requestRejection()` 的 `isAuthenticated(request) ? void 0 : 401` + `authorizeIndex(req, res)` 开头 `return true;`。v3 两个锚点相互独立（命中其一也写回），v2/v1 保持原「两处成对」语义。启动前 patch 链（两处：install\_dsh 安装后 + 启动服务前）根据 config 决定 patch 方向；`_web_auth_url()` 在 auth 关闭时直接返回裸地址短路，省掉 8s token 竞态等待。**还原方向**（用户改回 require\_auth=True）会把两处 patch 还原回官方原始代码，不留残留。dsh 升级重装会清除所有 patch，启动前自动重新应用。

2. **dsh-sidebar-extend rail 开关位置 + 初始宽度最小化（2026-09-01）**：

* **rail 位置**：从
  ight:10px;top:50%（右侧垂直居中）→
  ight:16px;top:56px（右上角 header 下方）。避开官方「下载日志」按钮（\~top:48px right:8px）。Rail 从「仅收起态显示」改为「始终显示」——展开态用 Fragment 包装 host + rail，rail fixed 定位独立于 host 不占内部空间。onClick 从 ()=>setOpen(true) 改为 ()=>setOpen(o=>!o) toggle，title/aria-label 随状态切换。展开态侧栏内部 collapse 按钮保留作为次级关闭入口。

* **初始宽度**：useState(PANEL\_WIDTH=320) → useState(MIN\_PANEL\_WIDTH=200)。新增常量 MIN\_PANEL\_WIDTH=200 统一所有硬编码 200px（主面板拖拽最小值、预览框拖拽最小值、lastWidthRef 初始值、挂载 setPanelWidth）。首次打开 200px 不挡太多主内容，用户按需拖宽。收起/展开记忆的 lastWidthRef 同样从 200 起步（用户拖宽后再收起会记住更宽的值）。

* **Fragment 双元素返回**：原来 SidebarShell 要么返回 rail（!open），要么返回 host（open）。现在 open=true 时返回
  eact.createElement(react.Fragment, null, \[host, rail])——React 16+ Fragment 允许返回数组，且 rail fixed 定位不依赖 host DOM 层级。

1. **发布规范：绿色 zip 不含 runtime/（2026-09-01，v1.0.24 重打包发现之前没记录）**：

* **绿色 zip 目的**：启动器 exe 自身无能力下载 runtime，首次运行后才下载 DSH 核心（Node.js + 插件树）。zip 只携带**启动器层**文件，用户双击 exe 启动，联网后自动拉取 runtime。

* **zip 内容清单**（由 `runtime/tmp/release_upload.py` 的 `GREEN_TOP_FILES` + `GREEN_TOP_DIRS` 定义）：

* 顶层文件：`launcher.py`、`desktop-shell.py`、`update_agent.py`、`start.bat`、`stop.bat`、`build_exe.bat`、`DSH_Launcher.exe`、`DSH_Update.exe`、`DSH_Launcher.ico`、`config.json`、`README.md`、`README_EN.md`、`LICENSE`

* 顶层目录：`plugins/`（全量）、`skills/dsh-deploy-maintain/`

* **绝不含**：`runtime/`、`build/`、`dist/`、`.git/`、`DEV_NOTES.md`、config.json 运行时用户配置

* **发布流程 checklist**（每次发版必走）：

1. 更新 launcher.py 的 GREEN\_VERSION（唯一版本来源，不要硬编码版本号到 zip 名里）
2. 改了 launcher.py 或 update\_agent.py → **必须**先跑 build\_exe.bat 重打包两个 exe
3. 运行 python runtime/tmp/release\_upload.py（**自动校验 exe 新鲜度：exe 比 launcher.py 旧会直接 exit(2) 阻断打包，输出明确提示**；校验通过后自动回写 GREEN\_VERSION\_DATE 为构建当天日期 → 打 zip → verify 根目录齐全）
4. `git add launcher.py DSH_Launcher.exe DSH_Update.exe` → commit → push
5. `git tag -a v{version} -m "v{version}: 版本说明"` → push --tags
6. **Gitee Release 上传**：`set GITEE_TOKEN=xxx` + `python runtime/tmp/gitee_upload_release.py --zip <zip_path> --tag v{version} --name "v{version}: 版本说明" --body "<release_body>"`（脚本自动查已有 release，有则直接传附件，无则先建 release 再传）
7. **GitHub Release 上传**：MCP 工具只有 `create_release` 没有 `upload_asset` → 用临时 Python 脚本直接调 GitHub REST API（标准库 urllib 即可，不需要 requests）：先 POST `/releases` 建 release，再 POST `uploads.github.com/repos/{owner}/{repo}/releases/{id}/assets?name={filename}` 以 `application/octet-stream` 传 body。脚本可以存 `runtime/tmp/github_upload_release.py` 以后复用。
8. **清理**：删除本地构建产物 zip（已上传到 Release 的 zip 不在 gitignore 里，别 commit）

* **zip 文件名**：`DSH_Launcher_GreenPortable_Online_<YYYYMMDD>_v<version>.zip`（日期=构建当天，版本号=GREEN\_VERSION）。`release_upload.py` 自动生成，不要手写。

* **双平台 token**：Gitee 在网页「个人设置 → 安全 → 私人令牌」勾 `projects`；GitHub 在网页「Settings → Developer settings → Personal access tokens → Tokens (classic)」勾 `repo`（完整 repo 访问，需 upload asset）。命令行临时 `set GITEE_TOKEN=xxx` / `set GITHUB_TOKEN=xxx` 用完即弃，别写入任何文件。

* **为什么不用 gh CLI / hub CLI**：新环境默认没装，临时装浪费时间。Python 标准库 urllib + multipart 手写足够（两个脚本都已实现）。

1. **DSH 0.1.2-alpha.3+ 框架契约变化：profile.bundles 必须显式声明 core bundles（2026-09-01，v1.0.25 自愈升级）**：

* **现象**：升级到 0.1.2-alpha.3 后启动报 plugin tree failed to load: dsh: 8 entries did not activate，所有插件等待 webServer / llm 等核心服务。

* **根因**：旧版本框架自动注入 @deepseek-ai/dsh-base + 对应 profile 层（dsh-web-app / dsh-headless 等），新版本不再自动注入，**必须显式声明在 dsh.profile.bundles 数组里**。launcher 从第一个版本就没写过这些，升级后 bundle 栈底层 = 空，所有插件依赖的核心服务不存在。

* **自愈体系 4 个盲区**（为什么之前的逻辑兜不住）：

* ① 移除不兼容 bundle：黑名单只覆盖"已知插件不兼容"，处理不了"框架改了行为"；

* ② 补 peer 依赖 + 同步版本：只碰 dependencies，**从不碰 dsh.profile.bundles 数组**；

* ③ 重建依赖树：pnpm install 按 package.json 声明装，core bundles 不在声明里；

* ④ 冒烟验证：日志解析器只认 5 种关键字（ERR\_MODULE\_NOT\_FOUND 等），waiting for services 一个都没命中。

* **升级后自愈体系（3 层防护）**：

* Layer 1 - 写入时兜底：
  econcile\_bundles() 前置调 \_ensure\_core\_bundles()，每次任何 bundle 操作都先确保 core 存在；

* Layer 2 - 安装时同步检查：
  erify\_environment\_integrity() 新增"检查 1.5: core bundles 存在性"；

* Layer 3 - 冒烟时框架级故障诊断（新增）：\_diagnose\_framework\_failure() 识别日志特征，自动调 \_ensure\_core\_bundles() 修复并重试（最多 3 轮）。

* **自适应探测**：\_detect\_runtime\_profile\_core\_bundles() 扫描 runtime @deepseek-ai/ 包的 cordis.patch.yml 和 description，自动识别 profile 级 core bundle。探测失败才用硬编码常量兜底。

* **关键认知**：core bundles 只需要在 dsh.profile.bundles 数组里出现即可，**不需要写入 dependencies** - 它们在 runtime 的 node\_modules 里已经装好了，DSH 框架加载 bundle 时直接按名字在 runtime/@deepseek-ai/ 下找对应的包。

1. **profile package.json 依赖污染根因：\_host\_peer\_dependencies() 扫描范围过广（2026-09-01，v1.0.25 修复）**：

* **现象**：插件管理界面显示大量 runtime 内部包（96 个 @deepseek-ai/\*），正常电脑只有 8 个本地插件。

* **根因**：\_host\_peer\_dependencies() 原逻辑收集**所有** runtime @deepseek-ai/\* 包声明的 peerDependencies -> runtime 内部 peer 互相引用被当作"profile 需要补的"写入 dependencies -> 污染累积。

* **修复**：

* \_host\_peer\_dependencies() 加 2 条过滤：peer 是 @deepseek-ai/\* 跳过（runtime 内部闭环）、peer 在 runtime node\_modules 里已存在跳过；

* 新增 \_clean\_profile\_manifest() 清洗污染依赖，删除黑名单前缀（@deepseek-ai/\* / cordis\* / schemastery / 顶层 dsh-\* 包），保留例外名单（cordis / cordis-plugin-\* / schemastery 被 cordis.yml 直接 import）；

* \_heal\_profile\_dependencies() 和 \_rebuild\_dependency\_tree() 前置调用清洗。

1. **改了 launcher.py / GREEN\_VERSION 但忘了重打包 exe — 运行时版本比 Release tag 低一级（2026-09-02，v1.0.27）**：

* **现象**：另一台电脑的 AI 改了 `GREEN_VERSION = "1.0.27"`，打了 v1.0.27 tag、上传了 Release zip，但没跑 `build_exe.bat`。zip 内嵌的 `DSH_Launcher.exe` 仍是 v1.0.26 构建的。用户运行 exe 后 GUI 右上角显示 v1.0.26，点「检查绿色版更新」提示有 v1.0.27 更新。

* **根因**：exe 是被 git 跟踪的文件（`git ls-files *.exe` 显示 DSH\_Launcher.exe / DSH\_Update.exe），git pull 只会拉仓库里已有的版本。另一台电脑只 commit 了改 GREEN\_VERSION 的 launcher.py 变更、没 commit 新 exe。

* **根治**：根目录 `release_upload.py`（v3.0，已入 git）**打包前强制校验 exe 新鲜度** —— 先比 mtime（exe 必须 >= launcher.py 构建时间），再运行 `DSH_Launcher.exe --print-green-version` 和源码版本对比。任一失败直接 `sys.exit(2)` 阻断打包，输出明确提示「请先执行 build\_exe.bat 重打包两个 exe」。

* **校验必须在** **`sync_launcher_version_date`** **之前执行**：sync 会重写 launcher.py（改 GREEN\_VERSION\_DATE），会让 launcher.py mtime 变新 → 校验误判。

1. **update\_agent.py 缺失** **`--print-green-version`** **导致 verify\_exe\_freshness 卡死（2026-09-02，v1.0.27 覆盖上传时发现）**：

   * **现象**：release\_upload.py 执行到 `verify_exe_freshness` 步骤（DSH\_Launcher.exe 校验通过后），在对 DSH\_Update.exe 跑 `subprocess.run([exe, "--print-green-version"], capture_output=True)` 时**永远卡住不超时**（脚本没任何输出，Ctrl+C 也杀不掉子进程）。

   * **根因**：update\_agent.py 的 `main()` 只处理 `--apply`，没有 `--print-green-version` 的隐藏 flag。当传入未知参数时，它掉进了 `show_manual_tip()`（弹 tkinter messagebox 等待用户点关闭）。因为 exe 是 PyInstaller 打出来的 runw\.exe bootloader（无控制台窗口），这个 messagebox 在后台看不见，subprocess 就一直 capture\_output 等用户关闭 → **永远不退出**，且不受 `timeout=5` 保护（messagebox 阻塞在主循环里，不是在 subprocess.run 的 timeout 能打断的位置）。

   * **根治**：update\_agent.py 的 `main()` 最前面加：

     ```python
     if "--print-green-version" in arguments:
         print(GREEN_VERSION)
         return 0
     ```

     GREEN\_VERSION 在文件顶部硬编码（与 launcher.py 保持一致，release\_upload.py 的版本号比对会兜住不一致）。

   * **教训**：任何打包成独立 exe 的源文件，**都必须考虑 release\_upload.py 的 exe 新鲜度校验机制**。新增 exe 源文件后，记得在里面也加 `--print-green-version` flag，否则 verify\_exe\_freshness 会卡死。

2. **Gitee 上传同名资产不删除 → 无限堆积（2026-09-02）**：

   * **现象**：Gitee Release 的 assets 列表出现 4 份同名 `DSH_Launcher_GreenPortable_Online_20260902_v1.0.27.zip`，每次覆盖上传都多一份。

   * **根因**：GitHub API 给每个 asset 分配独立 id，可以先 DELETE 旧资产再 POST 新资产。**Gitee API 的 assets 列表只有 name + browser\_download\_url，没有 id/size 字段，也不支持删除单个 asset 的端点**。`github_upload_asset` 有"先删同名旧资产"逻辑，`gitee_upload_asset` 没有。

   * **修复**：`gitee_upload_asset` 加前置检查 —— list releases → 检查目标 release 的 assets 里是否已有同名文件 → 有则跳过上传（`skip_upload = True`）。虽然没法删旧的，但能防止继续堆积。

   * **当前状态**：Gitee v1.0.27 残留 4 份同名 zip（功能不受影响，下载 URL 唯一）。后续版本只会保留 1 份。如果想手动清理，得去 Gitee 网页 Release 详情页手动删。

3. **release\_upload.py v3.0 完整流程 + 版本整合（2026-09-02）**：

   * **整合背景**：原来有 `release_upload.py`（已入 git）和 `build_release_zip.py`（未入 git，放在 `runtime/tmp/`）两个发布相关脚本。前者缺 exe 新鲜度校验，后者没上传功能。本次合并为**根目录唯一权威入口** `release_upload.py`（已入 git），覆盖打包→校验→上传全流程。

   * **main() 调用顺序（铁律）**：

     ```
     verify_exe_freshness → sync_launcher_version_date → pack_online_zip → verify_zip → upload GitHub → upload Gitee
     ```

     verify\_exe\_freshness 必须在 sync 之前（sync 会改 launcher.py mtime）。

   * **INCLUDE\_ITEMS 规范**：绿色 zip 只含启动器层（exe / py / bat / 顶层文件 / plugins / skills），**绝不含** runtime/、build/、dist/、.git/、DEV\_NOTES.md、config.json 用户配置。新增顶层文件（如 desktop-shell.py）必须同时改打包清单和 verify 期望列表（建议后续收敛为单一数据源）。

   * **token 安全**：`set GITHUB_TOKEN=xxx` / `set GITEE_TOKEN=xxx`（PowerShell 用 `$env:GITHUB_TOKEN='xxx'`），用完即弃，别写入任何文件或 .env。脚本运行时会自动读取环境变量，不设置 token 则跳过上传。

4. **版本比较的 semver 陷阱 + 更新检查界面重构（2026-09-03，v1.0.28）**：

   * **现象**：用户当前 alpha.5，npm next 通道已有 rc.1 发布，但更新检查日志显示"跳过 0.1.2-rc.1 (当前: 0.1.2-alpha.5)"——rc.1 被判为比 alpha.5 旧。

   * **根因**：`_green_version_tuple()` 原实现用 `re.split(r"[^\d]+", ...)` 把所有非数字当分隔符丢掉语义：`0.1.2-alpha.5 → (0,1,2,5)`，`0.1.2-rc.1 → (0,1,2,1)`，只比数字大小 → rc.1 反而 < alpha.5。**semver 规范里 pre-release 标签有严格优先级：alpha < beta < rc < 无标记(正式版)**，不能纯拆数字。

   * **修复**：重写 `_green_version_tuple()` 为正确的 semver 五元组 `(major, minor, patch, pre_rank, pre_number)`，pre\_rank 映射：alpha=0, beta=1, rc=2, 无标记(正式版)=3。Python tuple 比较天然正确。新增 `_VERSION_PRECEDENCE` 常量（alpha/a, beta/b, pre/preview, rc/c）。同时升级 `_green_version_greater()` 调用新 tuple。

   * **反模式：替用户做"跳过更旧版本"的决策**：旧代码在收集候选时只保留 `_green_version_greater(candidate, current)` 为真的版本。这本质是**替用户决策**——用户可能想降级、想从 stable 切到 next、想锁定某个已知稳定的旧版。全部过滤掉了就"没版本可选"。**正确做法**：不过滤新旧，只去重。

   * **npm dist-tag 的两条独立通道**：npm 官方定义了两条独立的版本通道——`latest`（稳定正式版）和 `next`（预发布/rc/alpha）。不应该把两条通道的版本混在一起比"谁更新"。**独立通道、各自最新**才是用户期望：

     * stable 通道用户看 latest，prerelease 通道用户看 next，互不干扰

     * 同一大版本号下，rc.1 不一定比 alpha.5 更早发，但它属于不同通道

   * **重构后的 ask\_update 展示**：

     * Treeview 按通道分组：① stable（npm latest）→ ② prerelease（npm next + GitHub prerelease）→ ③ history（GitHub 正式历史版）

     * 每个通道内版本号从新到旧排序

     * 标记当前已安装版本（绿色 + "(当前)"）

     * 灰色标记"未发布到 npm，无法自动安装"

     * 按钮文案从「确认升级」改为「安装选中版本」（可能是降级或切换通道）

     * 底部说明："可以选择任何版本（包括更旧的），用于降级或切换通道"

   * **新增字段**：candidate dict 加 `channel`（stable/prerelease/history）+ `is_current`（bool）。

   * **教训**：

     * 版本比较不能用"纯拆数字"——pre-release 标签有严格优先级，必须按 semver 规范实现

     * 更新检查不要替用户过滤"旧版本"——降级/切通道/锁旧版都是合法需求

     * npm dist-tag 的 latest 和 next 是两条独立通道，展示时应该分组、各自选最新

     * 标记当前已安装版本，让用户清楚自己在哪

* **镜像源 dist-tags 滞后 + GitHub 拉取失败 = 更新检查"看不见新版本"（2026-12-09 实测）**：npmmirror 的 `dist-tags.next` 会滞后（实测 `latest` = `next` = 已装的 `0.2.2-rc.5`，而同一份 registry 的 `time` 里已有 `0.2.3-alpha.4`），此时若 `GitHub Releases` 又因网络 `IncompleteRead` 整体失败，候选去重后只剩 latest 一条，界面看起来"只有当前稳定版"。**修复**：`on_check_update()` 在 dist-tags 与 GitHub 之后增加第三路兜底——用 `dsh_npm_versions()` 的全量版本补齐"比现有候选都新"的版本（通道按版本号是否带 `-` 预发布后缀判定为 prerelease/stable，`installable=True`，tag 显示「npm 已发布版本 (dist-tag 滞后兜底)」）。**约束**：这条兜底只能补"更新的版本"，否则会把几十个历史版本全塞进列表；`latest/next` 都正常时它不会补充任何条目。

* **Gitee 创建 Release 的 `target_commitish` 必须传分支名/commit sha，不能传尚不存在的 tag 名**：release_upload.py 的 `gitee_create_release` 原逻辑 `target_commitish=tag`，首次发新 tag 时 Gitee 自动打 tag 报 `创建标签失败：<tag>`（HTTP 400）——因为该 tag 在远端分支上还不存在，无法作为 commit 目标。改为 `target_commitish="master"` 让 Gitee 从 master 最新提交自动建 tag。**教训**：Gitee 的 tag 引用不像 GitHub 自动创建，发布新 tag 前要么先手动 push tag（`git push <url> vX.Y.Z`），要么 target 指向存在的分支。

* **GitHub API 创建 Release 默认是 draft（草稿）**：release_upload.py 用 `POST /releases` 时若无 `make_latest`/`draft=false`，创建的 release 是草稿态（`draft=True`）→ `GET /releases/tags/<tag>` 查不到（404）、用户也看不到，但 asset 已上传。**必须再 PATCH `draft=false` 才正式发布**。同时 GitHub 创建 release 时若 tag 不存在会自动建 tag（指向 target_commitish 对应 commit），与 Gitee 行为不同。

* **Gitee release 的 name/body 接口用 `application/x-www-form-urlencoded`，不是 JSON**：`http_request`（urllib）把 dict 默认按 JSON 编码发送，Gitee 的 `/releases` PATCH/POST 不解析 JSON body → name 乱码/body 丢失。**Gitee 的 release 接口（含 `access_token`）必须用 `urllib.parse.urlencode(...).encode("utf-8")` 作为表单 body + `Content-Type: application/x-www-form-urlencoded; charset=utf-8`**。GitHub 对应接口则要 JSON。**已固化**：release_upload.py 新增 `http_request_form()`（表单编码通道），`gitee_create_release`/`gitee_edit_release` 已改走它；`gitee_upload_asset` 本来就手写 multipart，无需改。**release 双语 body（`[中文](#cn-...)/[English](#en-...)` + `<a id=cn/en>`）由 load_release_notes 自动生成，依赖 cn + `_en.md` 两个独立文件**（第1行=标题、第2行起=body）；把英文段写进中文文件用 `---` 分隔不会识别出 en 段。

* **release_upload.py 的 write 顺序**：`verify_exe_freshness` 必须在 `sync_launcher_version_date` 之前（sync 回写 launcher.py 会改 mtime 造成误判）。**改 `update_agent.py` 未重打包会以"exe 内嵌版本 != launcher.py"阻断（exit 2）**——`update_agent.py` 里也有独立 `GREEN_VERSION` 常量需与 launcher.py 同步，两处 exe 都要重打。

* **删除旧版 zip 经验（2026-08 实测）**：删除云端 1.0.33 的损坏 zip——GitHub 用 `DELETE /repos/.../releases/assets/<id>`（幂等、返回 204）；Gitee 用 curl.exe `DELETE /releases/<id>/attach_files/<attch_id>`（Invoke-RestMethod Delete 会 404），删后 `attach_files?per_page=100` 复查为空。release 本体/tag 保留即可，用户不再下载到损坏包。

* **正在运行的 exe 无法覆盖，但能改名（2026-09-10 实测）**：启动器在跑时 `build_exe.bat` 的 `copy /Y "dist\DSH_Launcher.exe" "DSH_Launcher.exe"` 报 `The process cannot access the file because it is being used by another process.`；而脚本末尾用 `if exist "DSH_Launcher.exe"` 判定，旧文件仍在 → **照样打印 `[OK] Build complete`（假成功！只能靠那行 copy 错误识别）**。Windows 禁止对运行中的 exe delete/overwrite，但**允许同目录 rename**，故可 `Rename-Item → Copy-Item dist\... → 把 .old 挪出仓库根目录`（占用中删不掉，留在根目录会变成未跟踪文件、可能被误提交；挪到 `runtime\tmp\` 最干净）。最省事仍是在 build 前先关掉启动器。换完务必 `Get-FileHash` 比对 root 与 dist 是同一份。

* **`release_upload.py` 跑前必须设 UTF-8 IO**：`check_python()` 打印 `[✓]`(U+2713)，在 GBK 控制台或 stdout 被管道捕获时抛 `UnicodeEncodeError: 'gbk' codec can't encode character '\u2713'`，**第一步即退出**（此时尚未改动任何文件，可安全重跑）。正解：`$env:PYTHONIOENCODING='utf-8'`（可加 `$env:PYTHONUTF8='1'`）再跑。

* **`github.com:443` 被阻断 ≠ 发不了 GitHub Release（2026-09-10 实测）**：`git push/fetch github` 报 `Recv failure: Connection was reset` / `Couldn't connect to server`，但 `api.github.com`(HTTP 200) 与 `uploads.github.com`(HTTP 302) 正常 → Release 创建 + 17.5MB 资产上传全部成功。**推 Gitee 后 GitHub 的 master 与 tag 会自动镜像同步**（实测 1 分钟内到位），所以发版只推 Gitee，**先确认 GitHub 同步完成再发 Release**（否则 GitHub 按 `target_commitish=master` 在旧提交上建 v 标签，双平台 tag 指向不一致）。本机代理 `127.0.0.1:7890` 可用：`git -c http.proxy=http://127.0.0.1:7890 ls-remote github`。

* **`DSH_Launcher.exe --print-green-version` 在仓库根目录返回 -1 且无输出**（同一 exe 在 `dist/` 下正常打印 `1.0.36` 且退出码 0，只多一条 locale 警告）→ `verify_exe_freshness` 的"次级版本校验"要求 `returncode == 0`，在根目录不成立 → **被静默跳过，实际只剩 mtime 把关**。要真正验版本号：去 `dist/` 跑一次，或比对 root/dist 的 `Get-FileHash`。v1.0.35/v1.0.36 均如此，属既有行为。

* **`config.json` 会被启动器按 `DEFAULT_CONFIG` 归一化回写**：实测 `open_method: browser → desktop`（README 明确"默认以独立桌面窗口打开"，desktop 才是正确默认）。该文件既是运行时配置、又是 zip 内的默认配置模板 → 这类回写要跟着一起提交，否则 zip 里的默认模板与代码默认值长期不一致。

* **GitHub Release 标题用中文**：`load_release_notes()` 只返回中文文件首行当标题（`en_title_tmpl` 解析了但从未使用），正文是 cn+en 双语锚点。v1.0.34/35/36 一致，属既有行为，不要去"修"成英文。

* **内置便携 Python 下载源 = 4 级回退**（2026-11-12，其他机器一直下载失败）：`prepare_python()` 的源顺序固定为 `cn(南京大学 GitHub Release 镜像) → proxy1(gh-proxy.com) → proxy2(ghproxy.net) → official(GitHub)`，任一失败即换下一个、最后才整体失败。**不要删掉后面的代理源**：python-build-standalone 只发 GitHub Release，NJU 在部分网络下会 SSL 握手失败或 0 字节卡死，只留"国内镜像+官方"等于没有回退。三个可用源的 `Content-Length` 均为 `39634596`，可用来判断"下到的是不是完整包"。若全部失败，用户仍可继续用系统 Python 跑 `start.bat`（dsh 服务本身由 Node 运行，缺内置 Python 不影响服务）。

## 六、维护提醒

* 跨机 / 整包覆盖会吞掉本地未提交改动（实测覆盖过）→ 发布前先 `git diff` / `git log` 核对，或先把改动 commit。

* **彻底删除会话必须清三处, 投影缓存有新旧两种格式**（2026-10-27 修复"会话管理幻影会话"）: `sessions/<编码>/<sid>/` 日志目录、`storages/workspace.json`（sessionIds/archivedSessionIds）、`storages/session_projcache.json`（旧单文件）+ `storages/session_projcache/sessions/session-{sid}.json`（0.1.2-rc.1 起按会话分文件, 写盘中断还会留 `.json.tmp`）。只清旧缓存 → 列表里出现"无日志+无工作区"的**幻影会话**, 勾选删除后刷新依旧存在（删不掉的样子）; 无标题的残留此前还会被静默跳过、连勾选都勾不到。修复后 `purge_session` 同时清两种缓存, 无标题残留也纳入列表, 状态列显示「缓存残留」、底部计数提示可删数量。
* 排查"会话管理有没来源的会话": 按上面三处逐一核对——有日志=真会话; 无日志无工作区但 projcache 有文件=缓存残留（可删）; 判定代码见 `list_sessions()` 的 `orphan` 标记（无日志+无工作区+未归档）。

* 改内置插件源码后必须同步运行副本并**在运行端目验**（见坑 17）。同步已自动化：打开插件管理窗口即同步 / 「一键安装内置插件」/ 绿色版更新后首启（标记、`runtime/last_run_version.txt` 版本号变化、**或 `plugins/` 源码指纹变化**三条任一成立即触发，见插件开发坑 26）。第三条是 2026-11-06 补的：只改插件源码、不动 `GREEN_VERSION` 时，前两条都不成立，运行副本会永远停在旧版本（本次"观星插件改动桌面端不生效"的排查中确认过源码与副本哈希一致，说明同步确实跑过；但机制上这个缺口必须堵）。
* 排查"更新了绿色版但插件没更新"：先看 `runtime/last_run_version.txt` 是否等于当前 `GREEN_VERSION`、`runtime/pending_bundled_plugin_check` 是否残留；再看启动器日志里 "自动同步内置插件 → ..." 那行（同步结果只写日志、不弹窗）。手动覆盖更新的机器上，首次启动新启动器会自动补一次同步。

* 改 `launcher.py` 后须重打包 `DSH_Launcher.exe`（build\_exe.bat）；改更新程序 / 其它 exe 同理各自重打包。

* **观星插件的「循环」已升级为「播放模式」**（2026-11-06）：旧布尔 `loop` 字段废弃，现用 `playMode`（`sequential` 不循环（播完即止）/ `repeat-one` 单曲循环 / `repeat-all` 顺序循环 / `shuffle` 随机播放），随清单一起存 `localStorage`（`dsw-mbg-v1`）；`loadStore` 会把旧配置自动迁移（`loop=true` → `repeat-all`，`false` → `sequential`）。播放推进统一收敛在 `lib/client.js` 的 `playNextAfterEnded()`，**试播（preview，清单外的临时单曲）与清单项共用同一套模式**；手动 ⏮/⏭ 也读同一份 `S.playMode`。新增模式只需加一个 `<option>` 并在该函数里补分支，不要另写一套 `onEnded` 判断。

* **观星插件里原生 `video.loop` 必须保持 `false`**：一旦打开原生循环，`ended` 事件不再触发，`playNextAfterEnded()` 就永远收不到"本曲播完"信号，单曲循环/顺序循环/随机全部失效。单曲循环一律用"播完重新设置 `src` 从头播"（`repeat-one` 分支）实现。

* **观星面板布局约定（2026-11-06）**：`#dsw-mbg-panel` 是固定高度的纵向 flex（高度由 `defaultWin()` 写入），子项顺序为 `head / dirRow / #dsw-mbg-body / #dsw-mbg-ctl / #dsw-mbg-status`。`head`、`dirRow`、`#dsw-mbg-ctl`、`#dsw-mbg-status` 一律 `flex:0 0 auto`（不被压缩），两个列表块统一放进 `#dsw-mbg-body`（`flex:1 1 auto;min-height:0;overflow-y:auto`），面板变矮时只滚中区，底部「音量 / 浓度 / 播放模式」三行永远不会掉出圆角背景板。`MIN_H` 取 320（旧值 220 会让设置区溢出），`defaultWin()` 高度用 `Math.min(Math.max(vh-92,MIN_H),560)` 兜底。左侧标签 `.dsw-mbg-lab` 用 `flex:0 0 48px;width:48px` 定宽（不能用 `min-width`，4 字「播放模式」会撑宽导致右侧控件起点错位）。**`#dsw-mbg-panel` 与 `#dsw-mbg-ctl` 不要加 `overflow:hidden`**：加了会把「播放模式」`<select>` 展开的原生浮层裁掉；裁切只能发生在中区滚动容器上，且 `<select>` 只放在底部固定区、不进滚动容器。

* **观星插件自动恢复与默认选中约定（2026-11-06）**：默认播放项收敛在 `resolveResumeIndex()` 一处＝「`S.lastItem` 仍能在 `S.list` 里按 url 找到 → 该下标；否则清单第一首；清单为空 → -1（不可播）」。`S.lastItem`（`{name,url,kind}`，含试播项）随 `dsw-mbg-v1` 持久化，在 `playListIndex()` / `playPreview()` 每次起播时更新。**启动自动恢复不依赖播放模式**（旧版 `S.playMode !== "sequential"` 才恢复的写法已删除，那正是"启动不自动播"的回归源）；`togglePause()` 在无已加载音源时要先用 `resolveResumeIndex()` 兜底起播，不能再直接 `return`（那正是"点播放没反应"的回归源）。不要为这两处再加按模式/按 index 的特例判断，统一走 `resolveResumeIndex()`；`playListIndex()` 内部已有下标夹取，删除/清空清单后也不会取到不存在的项。

* **观星插件桌面端（WebView2）自动播放策略（2026-11-06）**：桌面壳是 pywebview + WebView2，对"没有用户手势的未静音自动播放"一律拒绝（`NotAllowedError`）；网页端浏览器因长期交互已拿到播放许可，同一份 `client.js` 在浏览器里能自动播、在桌面端不能，属于**宿主差异而非代码缺陷**。处理已收敛在 `startPlayback(video)`：先按 `S.volume` 正常 `play()`，被拒则 `muted=true` 重试（静音播放一定被允许）并挂一次性 `pointerdown`/`keydown` 手势监听，手势后 `muted=false` **再 `play()` 一次**——实测 WebView2 里直接取消静音会让正在播放的视频暂停，只改 `muted` 会表现为"点一下就停"。状态栏提示文案在 `updateStatus()` 里做后缀拼接（`status_autoplay_muted_short`），因为启动时的提示会被随后的目录扫描结果覆盖。清单播放与试播都走 `startPlayback()`，不要再写 `video.play().catch(() => {})` 这种静默吞错。

* **桌面端 localStorage 与浏览器 profile 是两份独立数据**：桌面壳 `private_mode=False` + `storage_path=runtime/webview2_data`，清单/音量/播放模式/`lastItem` 存在 `runtime/webview2_data/EBWebView/Default/Local Storage/leveldb/`（值以 UTF-16LE 编码，排查时需自写解码，`Grep` 对二进制无效）。因此"网页端好好的"不代表桌面端清单也是好的：本次桌面端 9 首全指向已被移动/改名的文件，`/__dsh/media-bg/stream` 返回 404，旧代码 `.catch(()=>{})` 把失败吞掉 → 用户看到的就是"不自动播 + 点清单项没反应"。现在 `videoEl` 增加 `error` 监听：状态栏明确提示"无法播放: 名称"、该行加 `.bad` 类（降透明度 + 删除线）、「播放清单」标题右侧出现「清理失效项 (N)」按钮（只在有失效项时显示，用户点击才真正改清单）。失效集合 `invalidUrls` 只存内存，能播时 `play` 事件自动清除标记（文件放回原处即可恢复）。

* **bundle 缓存不是桌面端"跑旧代码"的原因**：`/plugins/??<ids>/client.js&rev=<hash>` 的 `rev` 由文件 mtime/ctime/size 计算，文件一变 URL 就变，WebView2 磁盘缓存不会命中旧内容。排查"改动不生效"应先比对 `plugins/<插件>/lib/client.js` 与 `runtime/dsh-home/profiles/web/node_modules/<插件>/lib/client.js` 的 MD5/大小，再查行为证据（例如新版才会写入的 `lastItem` 字段是否已出现在 leveldb 里）。

* **观星插件失效项懒重定位（2026-11-07）**：清单存的是媒体根目录内的相对路径，换根目录或挪子文件夹后必然 404。修复只做"失败时的一次性找回"，**绝不做启动/打开面板时的全量重定位**——全量比对要读全库（还要 `stat` 每个文件）才能确认失效，大曲库下会明显拖慢启动，且用户可能只是暂时没接移动硬盘。实现分两端：宿主 `lib/index.js` 的 `POST /__dsh/media-bg/relocate`（`findRelocatedMedia()`：BFS 递归、文件名 `toLowerCase()` 比较、`expectedSize` 有值时必须同体积、命中 `relParent(relName) === relParent(oldPath)` 即同级提前返回；旧清单没有 `size` 字段时退化为只看同名）；客户端 `tryRelocateListIndex()` 由 `onVideoError` 里"仅清单项"触发。**扫描范围只有一处来源**：`resolveDir()` 返回的单一媒体根目录（`DSH_HOME/media-background-dir.json` 里面板选定的 `dir`，回退环境变量 `DSH_MEDIA_BG_DIR`），BFS 起点就是它，`oldPath` 只用于比较同父目录、**绝不作为扫描起点或向上回溯**；根目录外一概判未命中，`listDrives()` 仅供目录浏览弹窗、与重定位无关。**拒绝规则**：`shouldSkipRelocateDir()` 跳过 `$Recycle.Bin` / `System Volume Information` / `$WinREAgent` / `Config.Msi` / `Windows` / `Program Files` / `ProgramData` / `AppData` 等系统或维护目录与以 `.` 开头的隐藏目录；`entry.isSymbolicLink()` 先于目录判断直接 `continue`，junction/符号链接不跟随（Dirent 对链接本就不报 `isDirectory()`，这里是显式兜底）。**四项硬上限**：`RELOCATE_MAX_DEPTH=5` / `RELOCATE_MAX_DIRS=300` / `RELOCATE_MAX_FILES=3000` / `RELOCATE_TIME_BUDGET_MS=800`，任一超限即返回已找到的最佳结果或 null，保证一次请求的 IO 量有界（`await` 异步遍历，不阻塞其它请求与播放）。**只重试一次**：失败地址与重定位后的新地址都写入 `relocateTried`，`onVideoError` 再次触发时直接走原有灰行/清理反馈；**新加清单项必须写 `size`**（`addToList()` 里 `typeof file.size === "number"` 才存），否则"同体积"匹配失效——旧版持久化清单没有该字段属于预期，服务端会按同名降级。`removeInvalidItems()` 移除条目时必须同步 `delete relocateTried[url]` 与 `delete invalidUrls[url]`，否则用户把文件修好重新加回清单后会被误判为"已扫描过"而不再重定位。

* **观星入口按钮不要贴在右下角最外侧（2026-12-13）**：官方 WebUI 在窗口右下角本身就有浮动控件（实测被本插件按钮盖住后只露出一个 `#f25a5a` 的实心圆点——该色是官方深色主题的 danger / `state-error-primary` 色，**不是本插件绘制的元素**）。插件按钮原先固定 `right:14px; bottom:14px` 且 `z-index:2147483000`（接近上限），会把官方控件整块压住。现在默认位置改为 `right:14px; bottom:56px`；凡是自研浮动按钮，**不要用「右下角 14px + 最大 z-index」这种组合**，至少给官方控件留出 40px 以上净空，或改成可拖动。拖动实现约定：Pointer Events（`pointerdown/move/up/cancel`）+ `setPointerCapture`（指针移出按钮后仍能继续拖动）+ `touch-action:none`（触屏不被浏览器手势抢走）；**按下超过 200ms 才进入拖动**（2026-12-13 按用户反馈由 400ms 调短；再短会与普通点击/双击习惯冲突，不建议低于 150ms），未满 200ms 松开=短按开关面板（原 click 行为），长按生效前位移超过 4px 视为滑动并取消长按；拖动坐标切换为 `left/top` 并清空 `right/bottom`，落库前用 `getBoundingClientRect()` 实测尺寸夹取到视口内（保留 4px 边距，防止拖出屏幕找不回），窗口 `resize` 后重新夹取；位置存在 `dsw-mbg-v1` 的 `btnPos`（`{left, top}`，非数字/非有限值一律丢弃回落默认）。语言切换会重建 UI，`resize` 监听只绑一次（模块级 `buttonResizeBound`），`applyButtonPosition()` 读模块级 `btn` 自动指向新节点；`togglePanel` 定义在 `buildUI()` 内部，模块级拖动函数通过参数 `onShortPress` 接收它，不要直接引用（会 ReferenceError）。键盘可达性用 `keydown` 补回 Enter / 空格，不要再加 `click` 监听（会与 `pointerup` 双触发）。

* **官方 @ 引用插入的客户端 API 在 DSH 0.3.x 整体换了一套（2026-12-13，修复「Cannot get session scope」）**：0.3.0 起 `sessions.resolveAgentScope` 已被移除；`sessions.scope(id)` 只"借用已保留的作用域"，会话未被保留时直接返回 `undefined`；`sessions.list` 快照也**不再有 `current` 字段**（旧代码用它取当前会话，恒为空）；`conversation.input.left` 插槽现在传**空 props**（`inputActions` / `input` 都拿不到）。新的官方正确姿势（与 `dsh-client-ui-reference/src/client/context-menu.ts` 完全一致）：① 会话绑定 `const binding = ctx.sessions.binding(sessionId)`；未保留时用 `ctx.sessions.retainAgentScope(sessionId)` **同步物化**并取 `.binding`，**必须 `finally { reference.release() }`**，否则该会话作用域无法回收；② 输入机 `const input = ctx.get('conversation').input.for(binding.ctx)`——`for()` 内部要求 binding 仍是当前保留代，抛 `requires a retained Session scope` 就是没绑定；③ `input.canInsertReferences()` 为 true 时 `input.addReferences([{ source:'reference', ref:'@相对路径', label, appearance:'file', clipboardText }])`，再 `input.focus()`；④ 旧版兜底才是 `actx.bail(actx,'slash/input-insert-reference',{reference,span})`，最后才 DOM `execCommand`。**当前会话 id** 在 0.3.x 要读 `ctx.get('uiSession').current.value.key`（BindingSource），不要再读会话列表快照。服务一律用 `ctx.get('服务名')` 取，不要依赖 `inject` 列表里的属性访问，便于缺服务时安全降级。涉及文件：`plugins/dsh-sidebar-extend/lib/client.js`（`insertReferenceByOfficialApi` / `resolveSessionBinding`）、`plugins/dsh-file-browser/lib/client.js`（同名函数 + `getCurrentSessionId`）。

## 七、待办 / 后续建议

* **dsh 0.2.2-rc.2 适配三项**（侧栏文件树搜索被接管、归档会话工作树残留、工具错误码影响回退统计）已记录在 `TODO_OPTIMIZE.md`，各含背景/方案/验证口径；当前决策是暂不升级、先观察 rc 稳定性。
* auto 镜像"国内优先、失败回退"扩到 npm install 阶段（坑 8）。

* README\_EN 随中文 README 每次发布一次性翻译对齐。

* 桌面壳真机冒烟：start.bat 首启全流程、默认桌面窗 + 图标 + 无 cmd 闪窗 + 未启动提示页、局域网防火墙放行。

* 观星背景影画：mkv/avi/hevc 等浏览器不原生支持的编码需转 mp4/webm；不进三级以上深层大目录（扫描深度限 6）；待机轮播 / 时段 / 遮挡门帘等高级特性未做。

* dsh-ollama「一键接入」已拆独立路由 `POST /__dsh/ollama/reconnect`（规避坑 24）复用 `runDetection(force:true)`，待实机验证在线/离线两分支。

* 插件管理「加载推荐」`RECOMMENDED_PLUGINS`（launcher.py 顶部，约 26 款）：生态情报只记目录站与口径、不逐版本记 star；扩充推荐时 `modlens` 装须**锁版本勿用 @latest**（pnpm 11 拦 <24h 版本），涉及内置插件安装须走插件管理。

* **虚拟桌面插件（dsh-virtual-desktop）**：核心功能已落地（隐藏桌面 CUA、WebUI 预览小窗、人工接管与原生菜单、手动启动与兼容配置，详见「九、内置插件 → 虚拟桌面 CUA 插件」与插件 README）；不可用子集（`paste` / `scroll` / 直接 `launchApp`）如需补齐，需另行设计窗口消息级滚动/粘贴与隐藏桌面应用发现路径。

* **模型目录时效性待官方发版（2026-09-10）**：官方 dsh 0.1.5-rc.1 内置 `DEFAULT_MODELS` 仍列 3 个退役 id（`deepseek-v4-flash` / `deepseek-v4-flash-vision-exp` / `deepseek-v4-pro`），WebUI 模型选择器照旧展示，v4-pro 的描述（"更强、更贵"）自 2026-09-14 12:00 起失真（官方整批路由到 V4.1-Flash 并按 Flash 计价）。当前默认 `deepseek-flash` 正确、**不需要动**；选择用 settings.yaml 的 `llm-deepseek.models` 覆盖会屏蔽官方未来新增模型，暂不做。发版说明里加一句"选择器只选 `deepseek-flash`"即可，等官方更新目录。

## 八、GitHub Pages 在线发布页

* **源码位置与托管**：发布页在 `pages/`（`index.html` + `assets/style.css` + `assets/app.js`，零第三方依赖）；托管于 GitHub Pages，URL `https://liujunheng.github.io/DeepSeekHarnessGreen/`；资源用相对路径 `./assets/...`。内容结构：Hero + 快速上手 + 核心特性 + 双平台下载 + 内置插件 + 常见问题 + 页脚协议。

* **版本通用方案**：页面**不写死**版本号/日期；`app.js` 运行时读 `https://api.github.com/repos/LiuJunheng/DeepSeekHarnessGreen/releases/latest` 的 `tag_name` 回填 3 处版本芯片（`hero-version`/`dl-version`/`footer-version`），失败保留 HTML 通用提示；下载按钮均指向 `/releases/latest`。**发版零改动页面**。

* **部署**：`.github/workflows/pages.yml` 用 `actions/upload-pages-artifact` + `actions/deploy-pages` 发布 `pages/`；push 到 master 或手动 `workflow_dispatch` 触发；需 `permissions: pages: write, id-token: write` + `environment: github-pages`；仓库需先开启 Pages（Source = **GitHub Actions**）。

* **水纹动效**：`#water-background` Canvas 2D 绘制（三段流动水波带：青/蓝/紫、`lighter` 加法混合 alpha≈0.24\~0.26、波幅≈8% 屏高、每条波峰加 2px 亮光边突出"流动"感；+ 自动与指针涟漪 0.55 起始对比）；`prefers-reduced-motion` 时停用；**必须先同步调用一次** **`drawWaves(time)`** **画首帧，再** **`animate()`**——否则靠 rAF 首帧可能在后台/节流下迟滞，出现过 canvas 全空白、水纹完全不可见；调参集中在 `startWaterRipples` 的 `waveBands`/`maxRipples`/`autoSpawnGap`；`main,.footer` 抬升 `z-index:5` 于画布（`z-index:0`）之上保证可读。

* **避坑**：纯静态、不引第三方字体/统计/CDN；`index.html` 大小写敏感、须在发布根目录；Pages 不支持动态后端；Pages 若 404 先确认 Source=GitHub Actions 且 artifact 路径正确；仓库 Gitee↔GitHub 自动同步（代码/tag 主推 Gitee），但 Pages 的 workflow 触发与站点启用都在 GitHub 侧，须保证 GitHub master 上有 `pages.yml` 且能跑 Actions。

* **`pages/`** **不进绿色 zip**：`release_upload.py` 的 `GREEN_TOP_FILES` 不含 pages/，打包清单保持不变。

## 九、内置插件

全部 14 款内置插件的功能说明、配置、安装方法等已统一在插件自身 README 里维护：`plugins/<插件名>/README.md`。各插件 `package.json` 的 `description` 会作为「功能描述」列显示在启动器插件管理的已安装列表中（读已装副本，同步源码后生效），**功能变更时须同步核对描述**，避免与实际行为不符（2026-12-25 审计修正：`dsh-archive-purge` 的 WebUI 页实为只读、删除/恢复在启动器 GUI；`dsh-rules` 补 WebUI 编辑与默认关闭；`dsh-sidebar-lite` 补旧版默认停用；其余补齐关键能力/默认状态）。全部内置插件的 `license` 统一为 Apache-2.0（2026-12-27 已将 `dsh-rules/package.json` 原误写的 MIT 更正为 Apache-2.0）。

launcher.py 侧注意事项（插件集成相关）：

* `_bundled_plugin_dirs()` 自动扫描 `plugins/` 下含 `package.json` 的子目录，无需手动注册。首次启动时 `install_bundled_plugins()` 自动装进 profile node\_modules，后续 `update_bundled_plugins()` 自动同步源码更新。

* launcher 启动时会对 node\_modules 里的插件做完整性校验（hash 比对），发现"被污染"会删掉从 `file:plugins/<插件名>` 重新 `dsh plugin add` 安装。修改插件源码后**直接重启 launcher 即可**，不用手动 copy。

* 插件文件必须**无 BOM UTF-8**。launcher 跑 pnpm install 时如果 JSON/YAML 有 BOM 会报 `SyntaxError: Unexpected token '\uFEFF'`。

* **非内置第三方插件**（npm 源装进 profile、不在 `plugins/`、不进绿色 zip）单独建档，不计入上面的「14 款内置插件」清单：`doc/dsh-context-plugin.md`（dsh-context v0.65.0，上下文洞察与管理）。维护要点：重装绿色版环境后需重新 `dsh plugin add`；launcher 的 `_bundled_plugin_dirs` 只扫 `plugins/`，不会碰它。

### 虚拟桌面 CUA 插件（dsh-virtual-desktop，试验测试版，默认停用）

**设计目的**：官方 0.3.0-rc.3 起默认启用「自动电脑操作（CUA）」，Windows 下操作的应用直接出现在用户主桌面，会弹窗、抢焦点甚至使用系统输入。本插件把官方 CUA helper 放入独立隐藏桌面（默认 `WinSta0\DSH-VirtualDesktop`），主桌面应用、前台焦点与物理键鼠不受影响，同时保留「截图 + UIA + 点击/按键/输入 + 启动应用」的可用子集（人工接管另补鼠标拖动、滚轮、原生菜单点击等）。

**开关语义**：`cordis.patch.yml` 只在插件启用时参与配置组合——官方 `cua-windows` 设 `disabled: true`，在官方 `cua-runtime` 组 `insert` 一行 `cua-virtual-desktop`（`inject: [cuaEnabled]`、`config.agentPreset: ptc`，受 `ui-cua` 总开关控制）；插件停用时 patch 不生效，官方行原样恢复。**默认停用**：插件 `package.json` 写 `"launcher": { "defaultDisabled": true }`（版本 `0.1.1`），新装由 `install_bundled_plugins()` 自动加入 `dsh.profile.disabled`，老用户升级同步 `package.json` 时由 `update_bundled_plugins()` 一次性停用；不写该标记的插件才默认启用。需在插件管理手动启用并重启服务后生效（运行中修改 profile `package.json` 后也要重启服务才生效）。可用 `dsh --profile web --dump-config` 核对启用/停用两种配置组合。

**预览小窗（双端能力）**：`package.json` 增加 `exports["./client"]` 与 `dsh.client: {inject: [], platform: "web"}`，`lib/client.js` 用原生 DOM 实现，不依赖 React、仅回环页面启用。
- **入口与交互**：WebUI 右下角常驻「虚拟桌面」胶囊按钮（`#dsh-vd-preview-open`，面板打开时隐藏），短按打开可拖动/可缩放（260–760px）/可关闭的浮动小窗（`#dsh-vd-preview-panel`）；按钮支持按住约 200 ms 进入拖动（移动超过 4px 视为滑动取消点击），位置/宽度/按钮位置记忆在 `localStorage`（`dsh-vd-preview-v1`），窗口缩放时夹回视口。
- **自动弹出 / 收起**：任意 CUA 操作调用刷新 `lastActivityAt`（排除探测类方法 `ACTIVITY_IGNORED_METHODS`，含 `status.lastMethod` 便于排查），最近 60 秒有活动自动弹出并抓图，超过 60 秒自动收起；手动打开/接管中不自动收起；用户点 `×` 后本轮活动不再自动弹出（`suppressed = (active === true)`），下一轮恢复；页面隐藏（`visibilitychange`）暂停抓图。
- **快照抓图**：包装器 `--desktop-snapshot 1280`（隐藏桌面子进程 `--desktop-snapshot-here`），`EnumWindows` 枚举隐藏桌面可见顶层窗口（宽高 ≥48，排除 `Progman`/`WorkerW`/`Shell_TrayWnd`/`SysShadow`/`UAC_InputIndicatorOverlayWnd` 等），按 z 序反向 `PrintWindow` 合成到 `Format32bppRgb` 画布，有可见窗口时裁剪为窗口并集包围盒（无窗口或宽/高 <16 回退整张虚拟屏幕），输出 PNG base64 与 `windows` / `minimizedWindows` / `blankClientWindows` / `captureRegion` / `screen*` / `virtualScreen*` / `monitors` / `sessionId` / `virtualDisplayLikely`（2560×1600 屏输出 1280×800，单帧约 0.5s）；抓图单飞（并发复用同一 Promise）。官方 `dsh-app-cast` 依赖 DSH Desktop 的 `frameForwarding` + WGC（普通浏览器/pywebview 不可用，隐藏桌面窗口也无法被主桌面 WGC 采集），故自研。
- **路由安全**：六条预览/输入/启动路由全部要求守卫头 `x-dsh-virtual-desktop: 1` + TCP 回环来源（`127.0.0.1`/`::1`/`::ffff:127.0.0.1`），局域网设备页面不启用客户端，避免虚拟桌面画面泄漏。
- **黑屏提示与最小化恢复条**：`blankClientWindows` 非空时在画面与底栏之间显示 `.vd-notice` 琥珀色提示条（中英双语），建议改用 Direct3D 11 渲染或关闭硬件加速；`minimizedWindows` 非空时在画面下方显示 `.vd-minimized` 恢复条（纯 DOM `textContent` 构建，多个窗口逐个列出，非接管点击提示先开启接管）。
- **多语言与样式**：文案跟随 `<html lang>` 实时切换（`dsh-i18n-change` + 轮询时比对 `state.appliedLanguage` 兜底，避免 `buildUI` 早于宿主设 `lang` 时错过事件）；接管激活/启动确认按钮用固定蓝底 `#2d6cdf` + 白字（不用部分主题下接近白色的 `--dsw-alias-button-primary-fill`）。

**人工接管**：预览标题栏「接管/退出接管」按钮（`.vd-takeover`），`POST /takeover {active:true}` 进入，10 秒租约（`TAKEOVER_LEASE_MS = 10000`），客户端轮询 `/status?takeover=1` 续租，退出/关闭面板/页面隐藏/`pagehide`/`beforeunload`/租约过期自动释放；接管状态切换后约 2.5 秒（`TAKEOVER_SYNC_GRACE_MS`）忽略旧轮询结果。接管期间 `WindowsVirtualDesktopChannel.handleClientLine` 对非探测类 CUA 请求本地回 `PERMISSION_DENIED` 暂停 AI，探测类放行。
- **输入转发**：客户端在画面捕获 `pointerdown/move/up`（移动超过 5px 判拖动）、`contextmenu`、`wheel`（`deltaY>0 → delta=-120`），用 1×1 透明 `textarea` 捕获文本/输入法合成（`compositionend` 整段转发）与按键，按快照 `screenLeft/screenTop/screenWidth/screenHeight` 换算物理屏幕坐标，经 `POST /input`（白名单校验：按钮、修饰键、键名、文本 ≤10000、坐标 ±32768）进入宿主串行队列；失败原因在面板底部显示数秒。
- **输入进程**：`lib/input-worker.js` 起 `VdHelperWrapper.exe --input-serve`，父进程以隐藏桌面 `lpDesktop` 起自身 `--input-here`（继承 stdio），制表符行协议 `id\taction\targs...` → `id\tok` / `id\terror\tmessage`（中文文本 base64），支持 `click`/`wheel`/`drag`/`text`/`key`/`restore`/`ping`，单条超时 15 秒，异常退出下次自动重启，插件卸载时 `ctx.effect` 退出接管并 `dispose()`。
- **注入实现**：在隐藏桌面上下文 `WindowFromPoint` → `GetAncestor(GA_ROOT)` → `ScreenToClient` → `PostMessageW`；`WM_MOUSEWHEEL` lParam 用屏幕坐标，文本 `WM_CHAR`，按键 `WM_KEYDOWN/WM_KEYUP`（`MapVirtualKeyW` 扫描码），`restore` 发 `WM_SYSCOMMAND/SC_RESTORE`；所有输入经 `PostInputMessageOrThrow` 检查返回值（失败返回明确错误，错误 1816 提示窗口消息队列已满/卡死）。
- **焦点与系统按钮**：`FocusHiddenWindow` 先用 `GetGUIThreadInfo(目标线程)` 判断目标窗口或根后代是否已激活/聚焦，已激活跳过（隐藏桌面 `GetForegroundWindow()` 恒 NULL），只在操作前必要时切换一次，操作后不重复切换；点击前用 `WM_NCHITTEST` 分流：`HTMINBUTTON`/`HTMAXBUTTON`/`HTCLOSE`/`HTHELP` 投递对应 `WM_SYSCOMMAND`（已最大化时最大化按钮发 `SC_RESTORE`），`HTCAPTION` 只激活窗口，其余走客户区消息。

- **原生菜单（通用 Win32 菜单，非 PPSSPP 专用）**：在 `DoInputClick` 非客户区命中测试之后、标题栏按钮分支之前分流。① 菜单栏命中 `HTMENU(5)`：`GetMenu` + `GetMenuItemRect(root, mainMenu, index)` 定位点击的顶级项，`GetMenuStringW` 解析 `&` 助记字符；助记字符在所有顶级项中唯一时 `WM_SYSCOMMAND / SC_KEYMENU` + 助记字符打开下拉菜单（`WaitForPopupMenuHandle` 轮询 `GetSubMenu` 对应 `#32768` 出现）；无 `&` 助记符、助记符重复或打开失败时回退 `OpenMenuBarByNavigation`（`SC_KEYMENU` lParam=0 进入菜单栏键盘模式 → `VK_RIGHT` 轮询顶级项 `GetMenuState(..., MF_BYPOSITION) & MFS_HILITE` 移到目标项 → `VK_DOWN` 展开）。已打开的同一顶级项再点关闭，点另一顶级项直接切换，点菜单外区域收起菜单并消耗本次点击。② 弹出菜单（`#32768`，含 `TrackPopupMenu` 右键上下文菜单）：`SendMessageTimeout(popup, MN_GETHMENU)` 取菜单句柄，`GetMenuItemRect(IntPtr.Zero, ...)` 命中项，禁用项/分隔符（`GetMenuState` 标志 `0x3`/`0x800`）忽略且保持菜单打开；向 `#32768` 投递带扫描码的 `VK_DOWN` 并轮询 `MFS_HILITE(0x80)` 把高亮移到目标项（初始第一项隐式高亮、跨进程查不到，点第一项可直接发 `VK_RETURN`；方向键会高亮经过禁用项、只跳过分隔符，步数按全部非分隔符项计算并留回绕余量），再 `VK_RETURN` 激活普通项或 `VK_RIGHT` 展开子菜单。③ 关闭旧菜单向 `#32768` 所有者（`GetWindow(popup, GW_OWNER)`）投递 `WM_CANCELMODE(0x001F)`，取不到/未响应时向回退窗口补发（**不能对 `#32768` 发 ESC**，会导致菜单模态残留、后续 `SC_KEYMENU` 失效）。菜单弹出后 `#32768` 自动纳入快照合成与裁剪。避坑：`GetMenuState` 对带子菜单的顶级项会带高位标志（如 `0x800`），顶级项禁用判断只看 `MF_GRAYED|MF_DISABLED`，别套 `MF_SEPARATOR`。

**手动启动应用与选择 exe**：
- `POST /launch`：body 为 `{preset:'chrome'|'edge'|'notepad'}` 或 `{executablePath, arguments:string[]}`；预设由宿主通过 `ProgramFiles`/`ProgramFiles(x86)`/`LOCALAPPDATA`/`SystemRoot` 解析本机路径，浏览器预设追加独立 `--user-data-dir=<runtime/tmp/vd-browser-profile-chrome|edge>`、`--no-first-run`、`--no-default-browser-check`、`--new-window`；自定义路径去掉包裹引号后要求 `isAbsolute`，参数最多 64 个、单个 ≤4096 字符；最终调用 `launchVirtualDesktopApplication()` → 包装器 `--launch`（命名 Job 保活）。
- `POST /pick-executable`：调包装器 `--pick-exe`（独立 STA 线程 `System.Windows.Forms.OpenFileDialog`，1×1 透明置顶 `Form` 作 owner，owner 优先鼠标所在显示器 `Screen.FromPoint(Cursor.Position)`，输出 `{ok:true,path}` / `{ok:false,cancelled:true}`），单飞、超时 5 分钟；浏览器 `<input type=file>` 拿不到完整路径，必须走宿主原生对话框。
- 客户端：标题栏「启动」按钮（`.vd-launch`）展开 `.vd-launch-bar`（三个快捷预设 + 路径/参数输入框 + 「浏览…」+ 取消/启动，Enter 提交、Esc 取消，参数支持引号包裹空格）；路径与参数存 `localStorage`（`dsh-vd-launch-v1`），启动成功提示「已启动: 名称」（`compatibilityProfile` 非空追加「（已附加 Direct3D 11 兼容配置）」）并收起启动栏，失败保留并显示原因；空桌面显示可手动启动的提示。

**PPSSPP / OpenGL 兼容启动**：`launchVirtualDesktopApplication()` 内先调用 `prepareCompatibilityLaunch()`：识别 PPSSPP 便携版（`PPSSPPWindows64.exe`/`PPSSPPWindows.exe`/`PPSSPPWindowsARM64.exe`），把同目录 `memstick/PSP/SYSTEM/ppsspp.ini` 复制到 `runtime/tmp/vd-compat/ppsspp-direct3d11.ini` 并追加 `--config=<副本> --graphics=directx11`，响应带 `compatibilityProfile:'ppsspp-direct3d11'`；原配置已是 Direct3D 11 或用户显式传 `--graphics`/`--config`/`--appendconfig` 时不覆盖；原 `ppsspp.ini` 保持原样不被改写（只有 `--config=<副本>` 能把读写重定向到副本，`--appendconfig`/单独 `--graphics` 会把 `GraphicsBackend=2` 写回原 ini）。

**虚拟显示器兼容与后端接口预留**：快照有可见窗口时裁剪为窗口并集包围盒（`captureRegion`/`screen*`/`virtualScreen*`），`--pick-exe` owner 跟随鼠标所在屏；`lib/backend.js` 定义 `HIDDEN_DESKTOP_BACKEND_ID`、`RESERVED_BACKENDS`（`rdp-session`/`virtual-display`）、`HIDDEN_DESKTOP_CAPABILITIES`、`resolveBackend()`（配置 `backend` > 环境变量 `DSH_VD_BACKEND` > `hidden-desktop`，未实现回退并 warn），`/status` 返回 `backend:{id,requestedId,fallback,reason,capabilities:{gpuCapture,virtualDisplay,snapshotRegionCropping,isolatedInput}}`。同会话虚拟显示器不解决黑屏且共享焦点/拓扑，后续独立虚拟屏路线为 RDP 回环独立会话（Pro/Enterprise）或虚拟机，本轮仅预留接口。

**实现（`plugins/dsh-virtual-desktop/`）**：

* `lib/index.js`：用官方 `installCua(ctx, config, backend)` 自建 provider（非包装官方 runtime），capabilities 去掉 `paste/scroll/launchApp`、`systemInput: false`；`ctx.tools.register` 注册 `virtual_desktop_launch` 工具；`system-prompt/assemble` 注入使用说明（隐藏桌面无窗口、用工具启动、三项不可用方法与旧式 EDIT 限制）；`desktopName`/`wrapperPath` 可配，`resolveWrapperPath` 依次取配置 → `DSH_VD_HELPER_WRAPPER` → 插件 `bin/VdHelperWrapper.exe` → 向上查找 `plugins/dsh-virtual-desktop/bin/`，找不到显式抛错；`installPreviewRoutes` 注册六条路由（`status` / `snapshot` / `takeover` / `input` / `launch` / `pick-executable`，全部守卫头 + 回环，`snapshot`/`pick-executable` 单飞，`snapshot`/`input` 失败以 HTTP 200 + `{ok:false,error}` 返回，`MAX_INPUT_BODY_BYTES = 64 * 1024`）；`apply` 解析后端描述符、创建 `VirtualDesktopInputWorker`，`ctx.effect` 卸载时退出接管并 `dispose()`；`launchVirtualDesktopApplication()` 内先调 `prepareCompatibilityLaunch()`；`resolveVirtualDesktopTemporaryRoot()` 统一提供 `runtime/tmp` 路径。
* `lib/windows-runtime.js`：改写自官方编译产物（MIT），保留相同 JSONL 协议与握手校验。差异：spawn `VdHelperWrapper.exe --serve --instance-id ... --runtime-key <sha256(真实 helper)> ...`；`--runtime-key` 必须用真实 helper 文件哈希；`paste/scroll/launchApp` 本地回 `UNSUPPORTED`；`screenshot` 失败调包装器 `--screenshot` 兜底并转为官方 `NativeScreenshotResult`（`mimeType/data/pixelWidth/pixelHeight/windowId/bounds/coordinateSpace`）；显式 env 传 `DSH_VD_REAL_HELPER`/`DSH_VD_DESKTOP_NAME`；记录活动（`markActivity`，排除探测类）与接管状态（`setTakeover/touchTakeover/isTakeoverActive`，10 秒租约，接管时对非探测请求回 `PERMISSION_DENIED`）；导出 `captureDesktopSnapshot(wrapperPath, desktopName, maxWidth)`。
* `lib/backend.js`：后端描述符与接口预留（含未来独立虚拟屏后端契约注释：运行上下文创建/销毁、快照采集、输入转发、应用启动）；当前仅 `hidden-desktop` 实现。
* `lib/input-worker.js`：输入进程管理与串行队列（`--input-serve` 子进程、制表符行协议含 `restore`、15 秒超时、异常退出自动重启、`dispose()` 清理）。
* `lib/client.js`：浮动预览小窗 + 入口按钮 + 接管界面 + 启动栏；`window.__ModuleLoader__.load` 契约，`exports.apply` 立即建 UI 并轮询状态；接管时捕获鼠标/滚轮并用隐藏 `textarea` 捕获文本/按键/输入法合成；样式与多语言要点见上文。
* `src/VdHelperWrapper.cs` → `bin/VdHelperWrapper.exe`（.NET Framework 4.8，无 `var`，中文注释，`EnableDpiAwareness()`）：`--serve` 创建/打开桌面（`CreateDesktopW` / `ERROR_ALREADY_EXISTS(183)` 时 `OpenDesktopW`）+ 命名 Job `Local\DSH-VirtualDesktop-<名称>`（`KILL_ON_JOB_CLOSE | BREAKAWAY_OK`）绑定真实 helper，以 `lpDesktop=WinSta0\<名称>` + 继承标准流启动并镜像退出码；`--launch` `CREATE_SUSPENDED` 启动后加入已存在命名 Job 再 `ResumeThread`；`--screenshot`/`--desktop-snapshot` 通过隐藏桌面子进程（`--screenshot-here`/`--desktop-snapshot-here`）执行 `PrintWindow` 并回传 JSON/PNG；`--desktop-snapshot` 还输出 `minimizedWindows`、`blankClientWindows`、`captureRegion`/`virtualScreen*`/`monitors`/`sessionId`/`virtualDisplayLikely`；`--input-serve`/`--input-here` 人工接管输入转发与窗口消息注入（含标题栏 `WM_NCHITTEST` 分流、`WM_SYSCOMMAND` 恢复、原生菜单通用点击）；`--pick-exe` 独立 STA 线程弹 `OpenFileDialog`；环境变量 `DSH_VD_REAL_HELPER`/`DSH_VD_DESKTOP_NAME`（宿主另读 `DSH_VD_BACKEND`）。
* `build_helper.bat`（ASCII + CRLF）：定位 `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe`（回退 Framework），`-platform:x64 -optimize+ -codepage:65001 -r:System.Drawing.dll -r:System.Windows.Forms.dll` 编译到 `bin/VdHelperWrapper.exe`。
* `launcher.py`：`virtual_desktop_env()` 在 `build_env()` 末尾注入 `DSH_VD_HELPER_WRAPPER`（优先 profile 运行副本，回退 `plugins/` 源码目录）、`DSH_VD_REAL_HELPER`（`runtime/dsh/node_modules/@deepseek-ai/dsh-cua-windows/native/bin/win-x64/dsh-cua-windows.exe`）、`DSH_VD_DESKTOP_NAME`（默认 `DSH-VirtualDesktop`）；缺文件只警告、不注入，不静默退回主桌面。
* `.gitignore`：用户全局忽略 `*.exe`，已加 `!plugins/dsh-virtual-desktop/bin/VdHelperWrapper.exe` 例外随仓库提交包装器。

**官方 helper 行为结论**：隐藏桌面内 `getCapabilities` / `listWindows` / `getApp` / `getState` / `setValue` / `invoke` / `pressKey` / `typeText` / 坐标点击可用（Chrome 验证）；`screenshot` 恒失败由 `PrintWindow` 兜底；`paste` 阻塞、`scroll` 无路径、`launchApp` 可能落主桌面；桌面无窗口时 `listApps` 报 `APP_DISCOVERY_FAILED`；非空旧式 EDIT 的 `getState` 报 `NATIVE_OPERATION (0x80131509)`；`getState` 请求需 Host 补 `maxElements`/`maxDepth`；应用随命名 Job 绑定 helper 生命周期，服务停止即回收，每次重启隐藏桌面全新；helper 在真实 helper 同目录写 `dsh-cua-windows.log`。

**维护与升级核查点**：改 C# 后先**停止服务**（运行中 helper 锁住 exe，直接编译报 `CS0016`），再跑 `build_helper.bat` 重建 exe 并同步运行副本，重启服务生效；官方升级时核对 `dsh-cua-windows.exe` 路径与 `native/bin/win-x64/` 布局、helper 协议（hello config 字段、方法表、截图 schema）、`ComputerUseRegistry` 单提供方约束是否变化；插件细节与限制清单见 `plugins/dsh-virtual-desktop/README.md`。

## 十、profile package.json 与 cordis hoisting

### 1. 三层 node\_modules 结构（pnpm hoisted 模式）

```
runtime/dsh/node_modules/@deepseek-ai/cordis   ← DSH 框架自带 (唯一物理源)
runtime/dsh-home/profiles/node_modules/…       ← hoist 硬链接到上面
runtime/dsh-home/profiles/web/node_modules/…   ← hoist 硬链接到上面
```

pnpm hoisting 把三层 node\_modules 都指向同一份物理目录，不是三份拷贝。`os.path.islink()` 在 Windows hoisted 模式下返回 False（用的是 junction/硬链接不是 symlink）。

### 2. 插件管理里看到 cordis 不是"重复安装"

插件管理读 `list_installed_plugins()` → 扫 profile/package.json 的 dependencies → 无差别显示。cordis 家族恰好在 dependencies 里（hoisted 残留），所以被误显示为"已装插件"。

**不是真的装了两份**，是显示逻辑没过滤内部包。

### 3. profile/cordis.yml 不 import cordis

v1.0.25 自愈系统里 `_clean_profile_manifest` 的 `_EXCEPTIONAL_PROFILE_DEPS` 注释写的"profile 的 cordis.yml 直接 import cordis"——**实测 cordis.yml 只是 bundle 加载说明，没有任何** **`import cordis`**。例外名单是保守过度设计。

### 4. 例外名单已移除（v1.0.25 hotfix）

验证方法：

* 手动在插件管理里移除 cordis → 重启 DSH → 服务正常（pnpm hoisting 残留 + Node.js 模块解析自动向上回溯 → 不崩）

* 移除后 profile dependencies 变干净：只剩 file: 本地插件 + 用户主动安装的外部插件

**结论**：cordis 家族、schemastery 等内部包**应该全被** **`_clean_profile_manifest`** **洗掉**。例外名单已删除（-18 行）。如果未来 DSH 升级后发现某些内部包真的被 profile 代码 import 了，**届时再加精确例外**，而不是先留着所有内部包污染 dependencies。

### 5. 清掉内部包后的好处

* profile/package.json dependencies 干净（只有真正的插件）

* 插件管理列表不再误显示 cordis / schemastery 等内部包

* 依赖溯源清晰：装了什么插件 → package.json 里就看到什么

## 十一、system-prompt/assemble 插件注入机制

### 1. 事件签名

import '@deepseek-ai/dsh-system-prompt';

ctx.on('system-prompt/assemble', async (assembly, context, next) => {
// waterfall 模式: 可以修改 assembly, 然后调 next() 继续链
assembly.contexts.push({
name: 'unique-context-name',  // 必填, 全局唯一, 不能重复
text: '注入的纯文本内容',       // 必填, 必须是字符串
weight: 0.9,                  // 可选, 权重越高越优先
});
return next();  // 必须继续传下去
});

### 2. assembly 对象结构

* assembly.sections\[] — 官方预设的 section (persona, tools, 等)

* assembly.contexts\[] — 插件追加的 contexts (唯一可扩展的点)

* contexts 里的 name 必须全局唯一 (invariant.js 校验, 重复会 fail)

### 3. 已有使用者 (两个, 不冲突)

| 插件         | context name       | 内容          |
| ---------- | ------------------ | ----------- |
| dsh-memory | zuzong:auto-recall | 祖宗记忆库最近 4 条 |
| dsh-rules  | user-rules         | 用户手写的规则文件   |

### 4. 实现注意事项

* 必须 import @deepseek-ai/dsh-system-prompt — 否则事件没注册

* 钩子失败要静默 — 读文件失败/bridge 断开时别 throw, 用 try-catch 吞掉

* context name 全局唯一 — 两个插件用同一个 name 会报 invariant 错

* hook 是 async 的 — 可以 await bridge.callTool() 异步取数据

* 缓存策略 — 规则/记忆这种"读多写少"的内容应该本地缓存 (2s TTL), 避免每次请求磁盘 IO

### 5. 参考实现

* plugins/dsh-rules/lib/hooks.js — 纯文件读取注入, 带 fs.watch autoReload + BOM 清洗 + maxLength 截断

* plugins/dsh-memory/lib/hooks.js — 异步 bridge 取记忆 + 脱敏

### 6. dsh-rules 插件备忘

* 规则文件位置: DSH\_HOME/rules/user-rules.md (绿色版 = runtime/dsh-home/rules/)

* 规则存 DSH\_HOME 而非插件目录 — 插件升级不覆盖用户数据

* 自动创建: 首次启动时 ensureRulesFile() 从 default-rules.md 拷贝

* autoReload: fs.watch 监听目录 + 清缓存 — 下次请求生效

### 7. dsh-memory v2 记忆引擎升级 (2026-09-02)

#### 7.1 核心改动

* **数据库 schema 升级** — 新增 summary TEXT (AI 精简概要) + 	ype TEXT (记忆分类: user/assistant/decision/preference/fact) + 索引 idx\_memories\_type。旧库 ALTER TABLE 增量迁移, 向后兼容。

* **规则提炼引擎 (ruleSummarize)** — 零 LLM 成本, 纯正则规则生成精简概要 (60-120 字):

  * 用户消息: 去掉 "帮我/请/请问" 等寒暄 + 第二人称 "你", 取第一句核心 query, 去句尾标点, 最多 80 字

  * AI 回复: 跳过 "好的/明白了/收到" 等寒暄 + "这是/下面是" 等套话, 按信息量评分 (含数字 +10, 技术关键词 +15), 取 top 1-2 句, 最多 120 字

  * 日志噪音检测: 以 \[HH:MM:SS] 开头的行占比 > 50% → 从最后一行抽提示或返回 null (跳过写入)

  * 纯寒暄的 AI 回复 (只剩 "好的") → 返回 null 跳过写入

* **assistantMessage 默认开启** — v1 默认 false, v2 默认 true, 让 AI 回复也沉淀进记忆库 (importance × 0.8)

* **autoRecall 按 type 分组注入** — v1 是一个大文本块塞 4 条原文, v2 分三部分:

  * 【用户提问】· bullet 列表, 用 summary 而非原文

  * 【AI 回答】· bullet 列表

  * 【其他记忆】· bullet 列表

  * 引擎 recall 空 query 时自动优先有 summary 的条目 (ORDER BY CASE WHEN summary IS NOT NULL THEN 1 ELSE 0 END DESC)

#### 7.2 配置项变化

* ssistantMessage: false → true (默认开启)

* utoRecallLimit: 4 → 6 (按 type 分组后更紧凑, 可以多放)

* **新增** useSummarize: true — 规则提炼开关, 关掉就退回 v1 原文模式

#### 7.3 修改文件清单

* plugins/dsh-memory/engine/zuzong\_memory.py — 版本 1.0.0 → 2.0.0

  * \_init\_db() — 加 ALTER TABLE 增量迁移 + type 索引

  * \_tool\_remember() — 接受 summary + type 可选参数, 白名单校验 type

  * \_tool\_recall() — 空 query 时优先有 summary 的, 有 query 时同时搜 content + summary, 返回 display 字段 (优先 summary)

  * \_tool\_timeline() — 同样优先有 summary 的

  * \_tool\_search() — 同时搜 content + summary, 返回新字段

  * \_tool\_service\_info() — 版本号 + summarized\_count 统计

  * \_tool\_list\_all() — 返回 summary + type

* plugins/dsh-memory/lib/hooks.js

  * 新增
    uleSummarize(text, kind) 规则提炼函数 (\~60 行)

  * session/event 三个分支都加 summary + type 写入, 根据 opts.useSummarize 开关

  * autoRecall 改为解析 recall JSON → 按 type 分组 → 用 display 优先 summary → 结构化注入

* plugins/dsh-memory/lib/index.js — Config 默认值 + useSummarize 新配置

#### 7.4 关键坑

* **pnpm workspace 硬链接** — 改源码 plugins/dsh-memory/ 下的文件, 运行时 node\_modules/ 里自动同步 (MD5 一致), 不需要手动复制。这是 pnpm 的特性, 不是 bug。

* **旧数据库增量迁移** — 不要 DROP TABLE 重建, 用 ALTER TABLE ADD COLUMN, 旧数据 type='raw' + summary=null 保持可用。引擎层 \_init\_db 每次启动都会检查列是否存在并自动迁移。

* **纯寒暄 AI 回复跳过写入** — 用户发 "好的" 或 AI 回 "好的" 这种没实质内容的, ruleSummarize 返回 null, hooks.js 检测到后 return, 不进数据库。

* **recall 空 query 的排序逻辑** — 引擎层用 CASE WHEN summary IS NOT NULL AND summary != '' THEN 1 ELSE 0 END DESC, 再按 importance DESC, 再按 created\_at DESC。保证有摘要的 > 重要的 > 新的。

***

### 8. 记忆库 + 规则插件 v3 — 默认关闭 + WebUI 开关 + 持久化配置

**日期:** 2026-09-02

**需求:**

1. 记忆功能会消耗 token, 改为默认关闭, WebUI 设置面板里加启用开关 + 【测试】标签
2. dsh-rules 插件没有 WebUI 设置入口, 需要补上

**改动:**

#### 8.1 dsh-memory v3

* **Config 加总开关 enabled (默认 false)** — 用户手动开。bridge/tool/路由始终注册, 只有自动记忆 hooks 和 autoRecall 在 enabled=false 时跳过安装 (用户仍可手动调用 remember/recall)。

* **持久化 json 文件** — ${DSH\_HOME}/memory/memory-config.json, 存 WebUI 覆盖的 enabled 值。apply() 启动时读它合并进 Config (最高优先)。

* **新增 host 路由** — GET /\_\_dsh/memory/config 读生效配置; POST /\_\_dsh/memory/config 写 json (当前只支持 enabled 字段)。

* **client.js 改 label** — 从 "祖宗记忆库" 改为 "【测试】祖宗记忆库" (橙色标签)。

* **client.js 加开关 UI** — 标题栏右侧 checkbox, 勾上后调 POST /config → 写 json → 提示 "下次启动生效"。

* **ruleSummarize 第四轮调优** — 长句逗号二次拆分 (修复核心信息被 80 字上限滤掉的 bug)、列举词前缀清理 ("例如"/"其中"/"包括")、"我检索" 精准过滤 (有版本号的不砍)、评分 < 10 跳过写入过渡废话。

#### 8.2 dsh-rules v3

* **Config 改 enabled 默认值** — 从 true 改为 false (规则占 system prompt token)。

* **新增 inject: \['webServer']** — 之前是空数组, 现在需要注册 host 路由。

* **持久化 json 文件** — ${DSH\_HOME}/rules/rules-config.json。

* **新增 host 路由** — GET /\_\_dsh/rules/config 读 enabled + rulesPath + 文件状态; POST /\_\_dsh/rules/config 写 enabled。

* **新增 lib/client.js** — DSH 插件客户端格式 (window\.__ModuleLoader__.load), 注册到 settings.section slot (id=dsh-rules, order=540, label="用户规则"), UI 含: 启用开关 + 文件路径/存在性/大小 + 自动重载状态 + 保存/刷新按钮。

**关键技术点:**

* **DSH WebUI 插件面板注册机制** — 每个插件放 lib/client.js, 格式 window\.__ModuleLoader__.load({ id, factory }), factory 返回 { apply(ctx), inject: \["slots"] }, apply 里调 ctx.slots.inject("settings.section", () => ctx.slots.register({ name, id, order, label }, Component))。DSH runtime 自动加载。

* **开关持久化策略** — 不用 cordis.yml 改来改去 (用户可能手动编辑覆盖), 用独立 json 文件存在 DSH\_HOME 下, 插件 apply() 时读它 merge。WebUI POST → 写 json → 提示重启。这样 cordis.yml 是开发态默认值, json 是用户态覆盖, 层级清晰。

* **registerMemoryRoutes / config 路由** — 新增了可选字段 effectiveConfig, 让 config GET 能读到当前生效配置 (dbPath 等)。

**坑:**

* **PowerShell && 语法** — PowerShell 5 不支持 && 只有 ;, 命令里要用分号或 cmd /c "a && b" 格式。

* **Node 语法检查** — 用
  ode --check <file> 验证 JS 语法, exit 0 = 通过。

* **pnpm workspace 硬链接** — 改 plugins/dsh-memory/lib/index.js → runtime 的 node\_modules 自动同步, 重启 DSH 就生效。

#### 8.3 Files Changed

| 文件                               | 改动                                                                                                                                 |
| -------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| plugins/dsh-memory/lib/index.js  | Config 加 enabled 默认 false; 加 \_loadPersist/\_savePersist; apply() 合并持久化 + enabled 控制 hooks; registerMemoryRoutes 加 config GET/POST |
| plugins/dsh-memory/lib/client.js | label 加【测试】; 加 enabled 开关状态 + config 读写接口 + UI                                                                                     |
| plugins/dsh-memory/lib/hooks.js  | ruleSummarize 加列举词清理、评分阈值过滤、长句逗号拆分                                                                                                 |
| plugins/dsh-rules/lib/index.js   | Config enabled 默认 false; inject 加 webServer; 加持久化函数 + sendJson; apply() 合并持久化 + config 路由 + enabled 判断                             |
| plugins/dsh-rules/lib/client.js  | **新建** — WebUI 设置面板 (开关 + 文件状态 + 保存)                                                                                               |

#### 8.4 Skill 文档同步更新

**原因**：dsh-rules 从 Type B（纯 hook）升级到 Type A（双端）时发现 package.json 漏了两个关键声明（exports\["./client"] + dsh.client 块）——如果不补，ClientModuleRegistry.resolveMeta() 会找不到 ./client export → WebUI 入口不出现甚至服务崩溃。这是通用坑，需要沉淀进 skill。

**更新内容**:

| 文件                                                            | 补充内容                                                                                                                                                                       |
| ------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| skills/dsh-deploy-maintain/references/plugin-skeleton.md      | 新增「类型 B → 类型 A 升级路径」完整章节（package.json 改什么 + lib/index.js 改什么 + 路由注册踩坑提醒）+ 「持久化配置 + WebUI 开关」完整章节（架构图 + 宿主端骨架 + 客户端骨架 + 设计决策表）                                              |
| skills/dsh-deploy-maintain/checklists/plugin-dev-checklist.md | 新增「类型 B → 类型 A 升级」9 条检查项 + 新增「持久化 config + enabled 开关」8 条检查项 + 排查速查表新增 6 条症状根因（纯 hook 加了 client.js 但 WebUI 不出现、开关改了但 hooks 没生效、Config 路由 404、Duplicate kind/path、json 不生成） |
| skills/dsh-deploy-maintain/SKILL.md                           | 新增 5.9.1 章节「类型 B → 类型 A 升级路径」——三段式升级步骤 + 四个关键设计决策（enabled 默认 false / json 独立于 cordis.yml / 路由始终注册 / 下次启动生效）                                                                |

**关键发现**: 原来的 plugin-skeleton.md 和 plugin-dev-checklist.md 里没有覆盖「从纯 hook 插件升级成带 WebUI 的双端插件」这个场景——只描述了从零开始创建 Type A 或 Type B。这次 dsh-rules 的实践暴露了这个缺口，补完后以后任何纯 hook 插件想加 WebUI 开关都有明确的 checklist 跟。

#### 8.5 dsh-rules v4 — WebUI 内编辑规则 + v4 新路由

**需求**: 用户希望在 WebUI 设置页里直接编辑规则内容 (不要每次下载文件 → 本地改 → 上传回来), 如果不行至少要有下载/打开文件的按钮。

**最终方案**: **WebUI 内编辑 + 下载 .md 双保险**。浏览器安全限制无法从 WebUI 直接"打开本地文件", 所以走 textarea 编辑 + 文件下载两条路。

**改动**:

| 文件                              | 改动                                                                                                          |
| ------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| plugins/dsh-rules/lib/index.js  | +2 路由: GET /\_\_dsh/rules/content (读规则文件) + POST /\_\_dsh/rules/content (写规则文件)。写路由带 maxLength 检查 + 目录自动创建。 |
| plugins/dsh-rules/lib/client.js | **v4 重写**: 新增规则内容卡片 (预览 <pre> + 编辑 <textarea>)、编辑/保存/取消三按钮、下载 .md 按钮、字符数统计、错误/提示状态管理。                       |

**路由设计**:

* GET /\_\_dsh/rules/content — 返回 { ok, content, path, size }, 首次访问自动 ensureRulesFile()

* POST /\_\_dsh/rules/content — 接受 { content: string }, 返回 { ok, size, note } (note 提示 autoReload 是否生效)

* 长度上限: 用 config.maxLength (默认 16000), 超上限返回 413

**编辑模式交互**:

* 预览态: <pre> 只读展示 + 「编辑规则」(主按钮) + 「下载 .md」(幽灵按钮, title 提示)

* 编辑态: <textarea> 可编辑, 实时字符数统计, 「保存规则」(绿色主按钮) + 「取消」(幽灵按钮, 重新拉服务器)

* 保存后自动退出编辑模式, 同步刷新 ruleSize

**为什么没有"打开本地文件/文件夹"按钮**:

* 浏览器安全限制: fetch API 调不到本地文件系统, 也没有办法让浏览器触发 explorer 或系统文件关联

* 替代方案: 下载 .md 按钮 → 浏览器下载到用户下载目录 → 用户右键用编辑器打开 → 修改后再粘贴回 WebUI textarea

* 未来可能: 绿色版启动器 (Python tkinter) 里加"打开规则文件夹"按钮, 调 os.startfile(dir) 直接打开资源管理器。需要启动器和 DSH 服务之间额外的 IPC 通道。

**坑**:

* extarea value 受 React 控制, onChange 回调里要同时 setContentTip(null) 和 setContentError(null) 清掉旧提示

* 保存成功后要退出编辑模式 + 刷新 config 里的 ruleSize (两个 state 对象, 别忘了同步)

* 首次加载要同时拉 config 和 content (两次 fetch), 用两个独立的 state + 两个独立的 useCallback

#### 8.6 config.json dsh\_host 改 127.0.0.1

之前 dsh\_host 一直是 �.0.0.0 (允许局域网访问), 这次会话里改成了 127.0.0.1 (仅本地). 原因: 官方新版 dsh 自带 PRIVILEGED\_METHODS 安全保护, 回环地址外的改配置请求 403。绿色版默认更安全。

#### 8.7 会话标题 + 对话事件获取 (DSH 0.1.2-rc.1 适配)

**根因**: DSH 0.1.2-rc.1 重构了会话投影缓存 (session\_projcache) 的存储格式, 从单文件改成按 session 分文件, 路径和结构都变了。

**旧格式** (已废弃):
`storages/session_projcache.json
  -> { tables: { sessions: { "{uuid}": { rows: { title: { val: "..." } } } } } }`

**新格式** (DSH 0.1.2-rc.1):
`storages/session_projcache/sessions/session-{uuid}.json
  -> { version: 5, record: { rows: { title: { ver: 1, seq: N, val: "..." } } } }`

**注意**: 文件名是 session-{uuid}.json, 不是 {uuid}.json! 少了 session- 前缀会导致 s.existsSync 返回 false。

**readSessionTitle 三级 fallback 链路**:

1. projcache 分文件 session-{uuid}.json ->
   ecord.rows.title.val (新格式)
2. 旧单文件 session\_projcache.json -> 	ables.sessions\[id].rows.title.val (兼容旧版)
3. 从 session.jsonl.zstd 解压后找最后一个 session/title 事件的 data.title (终极 fallback, 最可靠)

**对话事件获取 (已验证正常)**:

* 事件源: DSH\_HOME/sessions/{workspace}/session-{uuid}/session.jsonl.zstd

* 解压: Node 22 内置 zlib.zstdDecompressSync, 多帧文件按 zstd magic �x28b52ffd 切分后逐帧解压再 concat

* 解码: @deepseek-ai/dsh-session 的 decodeStorageRecord (返回事件数组)

* 折叠: 遍历事件流, 按 	urn/start/	urn/end 分回合, 统计 ssistant/message 数量和模型

**zstd 多帧切分原理**: session.jsonl.zstd 可能是多个 zstd 帧拼接, 每帧都有自己的 magic number。正确做法: 按 �x28b52ffd (小端序 magic) 切分 Buffer, 每段单独 zstdDecompressSync, 再 Buffer.concat。

**改了哪些文件**:

* plugins/dsh-session-rewind/lib/index.js - readSessionTitle 重写 + session.jsonl fallback

* plugins/dsh-usage-stats/lib/index.js - readSessionTitle 重写 + session.jsonl fallback

* plugins/dsh-archive-purge/lib/index.js - readSessionTitle 重写 + session.jsonl fallback (archive-purge 之前就有 zlib 依赖, 直接复用)

* plugins/dsh-file-browser/lib/client.js - @ 引用插入 fallback (resolveAgentScope + DOM execCommand)

* plugins/dsh-sidebar-extend/lib/client.js - @ 引用插入 fallback (同上)

**避坑清单**:

1. projcache 文件名有 session- 前缀, 不要只拼 uuid
2. zstd 压缩不是 Python zlib 的格式, 要用 Node 22 内置 zlib.zstdDecompressSync
3. session.jsonl.zstd 是多帧拼接, 不能整文件一次性解压
4. displayTitle 来自实时 sessions API, 进程重启后新会话可能还没来得及写 projcache, 需要文件 fallback
5. 空会话 (还没对话的) 不会生成 title 事件, readSessionTitle 返回 null 是正常的

**验证结果**:

* 有对话的会话: 2/2 成功读到标题 (projection cache + session.jsonl 双验证)

* 空会话: 正常返回 null (预期行为)

* 事件解析: 3 个会话全部正确提取 turns/messages/models

#### 8.8 插件 inject 依赖必须声明完整

**错误**: `cannot get property "sessions" without inject`

**原因**: 插件代码里用了 `ctx.sessions` (获取实时会话状态、displayTitle、live 标记), 但 `inject` 数组里没声明 `"sessions"`。DSH 的依赖注入框架严格按 inject 数组懒加载服务, 不声明就是 undefined。

**修复**: 给 dsh-session-rewind 和 dsh-archive-purge 的 inject 补上 `"sessions"`。

**踩坑记录**:

* 改了代码逻辑加了新的 ctx.xxx 调用, 一定要同步更新 inject 数组

* 容易漏的: liveSessions(ctx) 函数内部用 ctx.sessions 但看起来像普通函数

* DSH 插件框架: inject 声明是契约, 不声明 = 运行时注入 undefined, 访问属性直接报错

#### 8.9 ESM 插件里不能用 CommonJS require + sessionId 带前缀

坑 1: 插件是 ESM 模块 (import zlib from "node:zlib"), 函数体内再写 require("zlib") 会抛 ReferenceError: require is not defined.
外层 try { ... } catch { return null; } 把错误吞掉, readSessionTitle 直接返回 null.
解决: 删掉所有 inline require, 用顶部已 import 的模块.

坑 2: entry.id 从 DSH 磁盘扫描返回时已经带 session- 前缀:

* entry.id = "session-766ef65b-...." (带前缀)

* projcache 文件名 = "session-{uuid}.json" (uuid 不带前缀)

* session.jsonl.zstd 目录名 = "session-{uuid}"

readSessionTitle 里拼路径时直接 "session-" + sessionId 就变成了 "session-session-xxx", 找不到文件!
解决: 加 normalizeSessionId() 函数去掉可能存在的 "session-" 前缀.

本次适配 DSH 0.1.2-rc.1 改动总结:

1. readSessionTitle 三级 fallback: 新版 projcache 分文件 / 旧单文件 / session.jsonl.zstd 事件
2. inject 数组补全 "sessions" 依赖 (session-rewind, archive-purge)
3. 删掉所有 inline require("zlib") (ESM 不兼容)
4. 加 normalizeSessionId() 处理 "session-" 前缀
5. dsh-file-browser / dsh-sidebar-extend @ 引用插入: resolveAgentScope + DOM fallback

#### 8.10 usage-stats 事件加载: sessionQuery.readSurface 不返回 turn 事件

DSH 0.1.2-rc.1 的 sessionQuery.readSurface() 返回的 events 里不包含 turn/start, turn/end, step/start 等回合结构事件, 只有 message 类事件.
导致 foldEvents() 里 turn/start case 永远不会触发, turns 数组为空, 前端显示不出回合.

解决: usage-stats 和 session-rewind 一样, 直接用 loadSession() 从磁盘 JSONL.zstd 文件解析.
文件解析能拿到完整事件序列 (包括 turn/start/end/step/tool/call 等).

注意: loadSessionFromDshApi 函数保留在代码里但不再使用, 未来 DSH 升级可能恢复可用.

## 附录：DSH 版本适配 Checklist（从本次踩坑提炼）

当 DSH 升级后插件出现异常时，按这个顺序排查：

### 第一步：启动即崩 / 报错

* `invalid plugin, expect function or object with an "apply" method` → 检查导出函数名是不是 `apply`

* `ERR_MODULE_NOT_FOUND: lib/index.js` → 纯客户端插件缺宿主端 index.js

* `cannot get property "XXX" without inject` → `inject` 数组缺依赖（加 `"XXX"`）

* `client-modules declares dsh.client but exports no "./client"` → 纯 hook 插件误写了 `dsh.client` 块

### 第二步：标题 / sessionQuery / 文件读取类错误

| 症状                         | 可能原因                          | 快速检查                                         |
| -------------------------- | ----------------------------- | -------------------------------------------- |
| readSessionTitle 永远返回 null | ESM 里用了 CJS require 被 catch 吞 | Grep `require(` 看宿主端有没有非法 require            |
| 文件名拼错找不到                   | sessionId 带 `session-` 前缀重复   | `entry.id` vs `normalizeSessionId(entry.id)` |
| projcache 文件结构变了           | 单文件改分文件、tables 改 record       | 看磁盘上实际 JSON 结构                               |
| session.jsonl.zstd 解压失败    | 多帧文件没切分就整文件解压                 | 按 zstd magic 切分                              |

### 第三步：事件数据异常

| 症状                      | 可能原因                                 | 快速检查                         |
| ----------------------- | ------------------------------------ | ---------------------------- |
| turnCount=0 / turns 数组空 | sessionQuery.readSurface 不返回 turn 事件 | 改用 `loadSession()` 直接解文件     |
| message 数不对             | readSurface 可能丢事件                    | 对比文件解析结果                     |
| 标题取最后一个才对               | projcache 还没写入、或写的是中间态               | session.jsonl 事件 fallback 兜底 |

### 第四步：必改的基础设施代码

1. **读 session 标题**：projcache 新格式 → 旧格式 → session.jsonl.zstd 事件（三级 fallback）
2. **读完整事件**：直接 `loadSession(file, "zstd")` → `decodeLog(text)` → `decodeStorageRecord`
3. **读实时 session 状态**：`ctx.sessions`（必须 inject 声明）
4. **ESM 里绝对不能写** **`require()`**：顶部 import 好所有依赖再用

## 十、绿色版多源 Release 合并机制（2026-09-12 新增 + 修复）

### 背景

绿色版更新通道需要同时查询 GitHub Releases + Gitee Releases，按版本号合并后统一展示，同一版本的 GitHub 和 Gitee 作为并列安装源让用户选择。

### 数据结构

`launcher.Launcher.green_all_releases()` 返回 `list[dict]`，每项结构：

```python
{
    "version": "1.0.37",                     # 语义版本号 (str)
    "prerelease": False,                     # 是否预发布
    "published_at": "2026-09-10 12:00",      # 发布时间 (ISO)
    "sources": {                             # 按源分组的 release 信息
        "github": { ... release dict ... },
        "gitee_release": { ... release dict ... },
    },
    "tag_name": "v1.0.37",                   # 主源 tag (优先 github)
    "name": "DSH-GreenPortable-v1.0.37",
    "body": "...",                           # 发布说明 (4000 字截断)
    "assets": [ ... ],                       # 主源 assets
    "source": "github",                      # 主源标识
}
```

### 合并流程

1. GitHub releases (API 37 条) → `_github_to_item()` 转换（保留所有 assets）
2. Gitee releases (API 29 条) → `_gitee_to_item()` 转换（**只保留 `/releases/download/` 直链 zip**，过滤自动生成的 archive）
3. 按 `version` 字段用 `bucket[ver][source] = item` 分桶
4. 构建 merged 列表，每项取 GitHub 为主源（无 GitHub 则 Gitee 兜底），sources dict 保留所有源
5. 按版本号降序排序返回

### 避坑经验

**坑 1: "查询完 Release 但界面卡住" —— 后台线程异常静默吞噬**

- **现象**: 日志显示 `GitHub Releases 拉到 37 条` + `Gitee Releases 拉到 29 条`，之后没有 "按版本分桶" 也没有弹窗，UI 永远卡在"正在检查"
- **根因**: `green_all_releases()` 函数中间的 **合并逻辑块缺失**（`bucket` 初始化、`_add()` 调用、`merged` 构建），直接从 `_github_to_item` / `_gitee_to_item` 两个转换函数跳到 `merged.sort()`，导致 `UnboundLocalError: local variable 'merged' referenced before assignment`
- **为什么不崩**: 调用方 `on_check_green_update()` 的 worker 线程是 `try-finally`（没有 `except`），Python 编译阶段只检查语法不检查变量赋值 → 运行时异常在 daemon 线程里抛到顶层被静默吞掉 → finally 恢复 busy 状态但没有弹窗
- **修复**: 补全合并逻辑 + 给 worker 加 `except Exception` 捕获异常并弹窗报错

**坑 2: Gitee 自动 archive zip 无法下载**

- Gitee `/releases` API 返回的 assets 里包含两种 zip：手动上传的（`browser_download_url` 含 `/releases/download/`）和自动生成的 archive（URL 是 JS 挑战页）
- `_gitee_to_item()` 必须过滤只保留 `/releases/download/` 路径的 zip，否则 green_find_zip_asset 虽能匹配到但实际下载会 403

**坑 3: 代码编辑时中间块丢失**

- 本次修复就是因为之前某次 Edit 操作在替换代码块时范围覆盖不当，把中间几十行合并逻辑删掉了
- **验证方法**: 改完函数后用 `inspect.getsource()` 打印完整源码确认变量赋值链完整，或用测试脚本跑真实 API 数据验证

### 测试命令

```bash
# 验证合并逻辑（真实 GitHub + Gitee API 数据）
python -c "
import launcher
app = launcher.Launcher.__new__(launcher.Launcher)
app.log = lambda m: None
app.resolve_mirror = lambda: ('auto', True)
result = app.green_all_releases()
print(len(result), 'releases')
for r in result[:5]:
    print(r['version'], list(r['sources'].keys()))
"
```

### 已发布版本的源覆盖情况（2026-09-12 实测）

| 版本范围 | GitHub zip | Gitee zip |
|---------|-----------|----------|
| v1.0.39 - v1.0.34 | ✅ | ✅ |
| v1.0.33 | ✅ | ❌ (未上传) |
| v1.0.31 - v1.0.30 | ✅ | 部分 |
| v1.0.29 及更早 | 多数无 zip | 部分有 |

→ 用户选择更新时，对话框会自动根据 sources 显示可用源标签和安装按钮

## 十二、死代码清理审计（2026-09-23）

> 背景：绿色版长期"做加法"迭代，积累了一批零引用代码。本次做了一次全量静态审计并清理，**行为零变化**（只删零引用符号，不动任何逻辑）。审计方法已同步进 skill `dsh-deploy-maintain` 的速查表。

### 审计方法（可复用）

用 Python `ast` 收集全部 `def` / `class` 及行号，再逐行正则统计引用次数，**排除定义行本身与注释行**（`line.split('#')[0]` 去掉行内注释）。计数为 0 的即死代码候选。

```python
import ast, re
src = open('launcher.py', encoding='utf-8').read()
tree = ast.parse(src)
defs = {}
for node in ast.walk(tree):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        defs.setdefault(node.name, []).append(node.lineno)
lines = src.splitlines()
for name, def_lines in defs.items():
    count = 0
    for index, line in enumerate(lines, start=1):
        if index in def_lines:            # 跳过定义行
            continue
        if line.strip().startswith('#'):  # 跳过整行注释
            continue
        if re.search(r'\b' + re.escape(name) + r'\b', line.split('#')[0]):
            count += 1
    if count == 0 and not name.startswith('__'):
        print(def_lines[0], name)         # 死代码候选
```

**误报白名单（必须排除，否则会误删活代码）**：
- `BaseHTTPRequestHandler.do_GET` / `log_message` —— 由 `http.server` 框架回调，代码里搜不到调用点；
- `__del__` / `__enter__` / `__exit__` 等 dunder —— 由 GC / `with` 语句调用；
- Tkinter 的 `command=` / `bind()` / `after()` 目标 —— 以引用形式传递，无文本调用点。

**易漏点**：删掉某函数的唯一调用者后，被调用者可能变成新的死代码，删完必须重跑一遍扫描。

### 本次清理清单（共 76 行）

| 文件 | 符号 / 键 | 行数 | 说明 |
|------|-----------|------|------|
| launcher.py | `_npm_view` | 27 | 已被 `dsh_npm_registry_json`（HTTP GET）取代；docstring 还自称"供 dsh_latest_version / dsh_dist_tags 复用"，但两者早已不调用它 |
| launcher.py | `_write_i18n_bridge_to_plugins` | 17 | 函数体首行即 `return`，其后代码永不执行；唯一调用点也是空操作。`.gitignore` 早已标注"已废弃" |
| launcher.py | `switch_src`（`confirm_green_upgrade` 内嵌套函数） | 14 | 版本选择弹窗里的"下载源切换"回调，含 `nonlocal` 说明本意是回调，但从未接线到任何按钮 |
| launcher.py | `_tray_log` + 11 处调用 | 12 | 托盘调试期临时诊断日志（往程序根目录追加写 `tray_menu.log`，无开关无上限）。**经确认已无用途**，整体删除；原异常兜底改为 `except Exception: pass`（与文件内既有风格一致，行为不变） |
| i18n.py | `off_change` | 4 | `on_change` 的注销配对，但全项目无人注销回调 |
| i18n.py | `available_languages` | 10 | 零调用 |
| locales/zh.json + en.json | `green_update.detected_title` / `detected_msg` / `failed_title` | 3 键 ×2 | 绿色版更新提示已改走 `green_version_select.*` 弹窗，旧词条无消费者 |
| config.json | `dsh_heap_limit_mb` | 1 | 全仓零引用，且不在 `DEFAULT_CONFIG` 里（16 键 vs 17 键的唯一差集） |

> `_tray_log` 的删除连带更新了两处文档：本文件「五、避坑经验 · 系统托盘坑」第 1 条（原排查步骤依赖 `tray_menu.log`，已改为不依赖日志的排查顺序），以及 `run_gui` 内 `poll_tray_loop` 的 docstring（去掉"日志完全不生成"的表述）。

### 验证结果

- `ast.parse` 语法通过；`json.load` 三个 JSON 均合法（locales 各 33 键、zh/en 对称；config 16 键）
- 运行时导入测试通过：`import launcher` / `import i18n` 成功，`hasattr(SysTrayIcon, '_tray_log') == False`
- 复查扫描：`launcher.py` 剩 2 个"疑似死代码"（`do_GET` / `log_message`），确认为 `http.server` 框架回调，**保留**；`i18n.py` 归零
- 残留检查：上述已删符号/键在全仓均为 0 次引用

### 结构性重构（2026-09-23，第二轮）

按 `.trae/documents/launcher-refactor-plan.md` 的方案执行了两项（均为**纯结构搬迁，行为不变**）：

| 项 | 内容 | 验证 |
|---|---|---|
| 重构一 | 两处重复的 7 个 `patch_*` 调用合并为 `Launcher._apply_all_patches()`（L4992-L5017）。`install_dsh` 与 `start_server` 改为调用它，各自保留原有告警文案 | AST 提取调用序列与改前**逐项一致**（7 个调用、参数全同）；两处调用点残留 `patch_` 调用数 = 0 |
| 重构二阶段1 | `show_about` → 模块级 `_show_about_dialog(root, tk, ttk)`；`ask_close_choice` → `_ask_close_choice_dialog(root, tk, ttk)` | 作用域校验：两函数未解析名均为空 |
| 重构二阶段2 | `open_plugin_manager`（769 行）→ 模块级 `_open_plugin_manager_dialog(app, root, tk, ttk, messagebox, filedialog)` | 作用域校验：未解析名为空；签名与 AST 预测的 6 个自由名完全吻合 |

`run_gui` 行数：**2790 → 1910**（减 880 行）；`launcher.py` 总行数 9597。

**方法论（可复用）**：

- 搬迁前用 AST 算出目标函数的「自由名」= `Load 的 Name` − (`Store 的 Name` ∪ 全部 `ast.arg` ∪ 子 `FunctionDef`/`ClassDef` 名 ∪ `ExceptHandler.name` ∪ 模块级名 ∪ builtins)，这就是必须显式传入的参数表。**三个假阳性源必须处理**，否则误报一堆"未解析名"：① lambda 默认参数（`lambda _event, u=url:` 的 `u`）；② 嵌套 `def` 的参数名（`choose(value)` 的 `value`）；③ `except Exception as error` 的 `error`（`ExceptHandler.name` 是 `str`，不是 `Name` 节点）。
- 45KB 级的大函数用脚本按 AST 边界机械搬迁（整体去 4 空格缩进 + 换新签名），**比手工 Edit 可靠**；脚本先备份到 `runtime/tmp/` 便于回滚，搬完立刻跑作用域校验 + 导入测试。
- **`_i18n_widgets` 是模块级列表**，所以抽出去的弹窗照旧 `append` 即可，语言切换仍能刷新——这是能安全搬迁的关键前提。`refresh_all_text` 对每个 `widget.config()` 都包了 try/except，已销毁控件不会报错。
- **`refresh_all_text` 依赖后置定义的 `_refresh_auth_warning`**（靠闭包延迟解析）。将来若搬 `refresh_all_text`，漏传该依赖**不会报错**（被 try/except 吞掉），只会"切语言后 auth 警告行不刷新"——属静默失效，需特别留意。

### 顺带修正的文档不准确（2026-09-24）

- **`_heal_after_core_upgrade` 的 docstring 与代码不符**：原写「依赖树重建失败会直接抛异常 (3 失败则 4 无意义); 其余步骤内部已吞异常防阻断。」但实测步骤 1/2/4 的异常保护**都只是局部的**（步骤 1 读日志 try、步骤 2 文件读写 try、步骤 4 单轮验证 try），并无整体兜底 —— 它们抛出未预期异常时会中断自愈流程并上抛给调用方。已改为准确表述（docstring 末段「异常语义」）。
  **教训**：不要据注释推断异常语义，要看实际 try/except 的覆盖范围。"注释比代码乐观"这类表述会误导后续维护者去依赖并不存在的保护。

### 插件代码与文档审计（2026-09-24）

对 `plugins/` 下 10 个内置插件（共 16839 行）做了一次全量审计，**结果：代码卫生明显好于 launcher.py**（无"两处复制同一段逻辑"的问题），但清出 7 处死代码、3 份 README 与代码脱节。

**一、死代码清理（7 处，248 行）** —— 全部零调用、无 export：

| 插件 | 位置 | 符号 | 行数 |
|---|---|---|---|
| dsh-file-browser | `lib/client.js` | `formatMention` | 3 |
| dsh-file-browser | `lib/client.js` | `insertReferenceIntoInputCompat`（含前置 JSDoc） | 107 |
| dsh-sidebar-extend | `lib/client.js` | `joinPath`（含注释） | 6 |
| dsh-sidebar-extend | `lib/client.js` | `formatMention` | 3 |
| dsh-sidebar-extend | `lib/client.js` | `insertReferenceIntoInputCompat`（含前置 JSDoc） | 115 |
| dsh-sidebar-extend | `lib/index.js` | `fail`（含注释） | 7 |
| dsh-usage-stats | `lib/index.js` | `decompressZstdHeader`（含注释） | 7 |

**它们为什么死了（有价值的历史线索）**：`insertReferenceIntoInputCompat` 的注释写着它是"**0.1.1-rc.x 旧版** `sessions.provideInfo` → 手动 setDraft → bail"的兼容实现 + DOM fallback；现在代码走的是 `actx.bail(actx, "slash/input-insert-reference", {reference, span})` 官方事件管线。**即：@ 引用功能已迁移到官方 API，旧兼容函数废弃但没删**。`formatMention` 是同批残留；`decompressZstdHeader`（usage-stats）是从 session-rewind 复制过来、但只用了另一个函数。

**二、README 核对（10 份，3 份需修）**：

| 插件 | 不一致点 | 处理 |
|---|---|---|
| **dsh-session-import** | README 写路由 `/__dsh/session-import/*` + 守卫头 `X-DSH-Session-Import`，代码实际是 **`session-transfer`** 前缀 + `X-DSH-Session-Transfer: 1` | 已改 README |
| **dsh-rules** | README 写 `enabled: true`（且排查步骤说"确认 enabled: true"），代码是 `default(false)`（注释明确"v3 默认关闭"）；配置文件写成 `cordis.yml`，实际是 `cordis.patch.yml` | 已改 README |
| **dsh-memory** | ① 说"每次请求前自动注入最近 **4** 条"+"autoRecall: **true**"，代码默认 `autoRecall: false`、`autoRecallLimit: **6**`；② 说注册 **5** 个路由，实际 **6** 个（缺 `/__dsh/memory/config`）；③ WebUI 描述漏了**三个开关**（autoRemember / autoRecall / crossSessionRecall，见 client.js）；④ 配置块漏了 v3.1/v4 新增字段（autoRemember / crossSessionRecall / assistantMessage / toolResult / useSummarize） | 已改 README（4 处） |
| 其余 7 个（archive-purge / file-browser / media-background / ollama / session-rewind / sidebar-extend / usage-stats） | 无 | 抽查路由表、配置默认值、工具清单、tools/ 脚本，均与代码一致 |

**三、跨插件重复（存在但**不建议动**）**：`sendJson` 在 9 个插件各一份；`splitFrames` + `adoptPhysicalRow` 在 3 处（session-rewind 的 lib + tools + usage-stats）；`relSegments`/`fmtSize`/`fmtTime` 各 2 份。**理由**：插件是独立分发的 npm 包（`file:` 安装、各自进 profile 的 node_modules），共享代码必须抽成额外公共包并让每个插件声明依赖，会引入插件间耦合，与"零依赖、单目录可独立搬走"的定位冲突 —— **重复是有意的隔离成本**。

**方法论（可复用）**：

- **JS 死代码扫描**（Python 正则 + 全目录引用计数）：收集 `^\s*function\s+(\w+)\s*\(` 与 `^\s*const\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)\s*=>|function)` 两类定义，在全插件目录文本里数 `\b名字\b` 出现次数，**≤1 即候选**（只出现定义处）。**误报源**：通过对象属性 / 字符串 / 配置引用的名字（如 `slots.register` 的回调）—— 必须人工确认后再删。
- **删除方法**：用脚本按**括号深度**算函数起止（先 `re.sub` 剥离字符串字面量再统计，避免字符串里的 `{}` 干扰），**连带删除紧邻的前置注释块与上方空行**，**从后往前删**避免行号漂移；删前备份、删后 `node --check` 验证 + 重跑扫描复检。
- **README 核对的四个高发点**（按命中率排序）：① **默认值漂移**（代码改默认、README 示例没跟）—— 本次 2/3 份都栽在这；② **路由前缀 / 守卫头改名**（插件改名或重构后 README 没同步）；③ **新增的 UI 开关没写进 README**；④ **接口/工具清单数量与代码不符**。
- 插件改源码后要**重装 + 重启服务**才生效（pnpm 对 `file:` 是拷贝）。

### 本次未处理（保留，供后续判断）

- **重复实现（未合并）**："补 peer 依赖 + 同步核心版本 + file: 插件版本"逻辑在 `_heal_profile_dependencies`（L1474-L1531）与 `verify_environment_integrity`（L1875-L2047）各写一份（后者注释自称"复用"实为复制），可抽 `_sync_profile_peer_deps()` 共用。**2026-09-24 评估：暂不做** —— 收益仅为"防未来漏改"（两块逻辑已稳定、无已知 bug），却要在无自动化测试的前提下动 dsh 依赖修复这个核心功能（出错后果是 dsh 装不上 / 插件激活失败），风险收益不对等。**将来若因官方 peer 机制变更而必须改这两处逻辑时，顺手合并才有实际价值**；日志文案届时按"统一带前缀 + 后缀"方案处理（已确认）。
- **超长函数（可维护性）**：`run_gui` 1910 行（已从 2790 降下来）、`patch_lan_api_trust` 205 行（L4651-L4855）、`verify_environment_integrity` 173 行（L1875-L2047）、`green_all_releases` 142 行（L2220-L2361）。
- **重构二后续阶段（未做）**：`open_purge_dialog`（230 行）、更新链 `ask_update` + `confirm_upgrade`、绿色版更新链 4 个函数。完整方案与分阶段风险见 `.trae/documents/launcher-refactor-plan.md`。**不建议**把 run_gui 改成 `GuiApp` 类——要全量改写 100 处 `root.` + 95 处 `app.`，diff 巨大且收益更低。**2026-09-24 评估：暂不做** —— 收益最大的部分（768 行插件管理窗口）已在阶段 2 拿走，剩余属边际收益递减（纯可维护性、零功能收益），把握度仅 75-90% 且对话框类错误"只有点到才暴露"、最难静态发现。3 小步方案存档于 `.trae/documents/launcher-refactor-round3-plan.md`（含 7 小步顺序、各函数参数表、i18n `append` 计数不变量）。
- **已评估为"不必做"的其他项（2026-09-24）**：① `_sync_manifest_core_deps` 的日志无前缀（与两处的 `[自愈]/[环境检查]` 风格不一致）—— 纯日志美观，改它需动 4 处调用点；② `status_text.set() + status_indicator.itemconfig(dot, ...)` 这个两行模式在 run_gui 里重复 11 次 —— 可抽 `set_status(key, color)` 闭包，但需改 11 个调用点。两者投入产出比均为负。
- **`_i18n_widgets` 无界增长**：每次打开弹窗都 `append` 且销毁后不清理（既有行为，非本次引入）。`refresh_all_text` 有 try/except 兜底所以不报错，只是列表无限增长；若修需在弹窗销毁时移除注册项，属独立改动。
- **保留不删**：`_gitee_*` 家族约 300 行手写 git smart-HTTP 协议（pkt-line / pack 解析 / delta 应用），复杂度高但**仍在用**（Gitee archive 有 JS 挑战页，必须走 git 协议）；`_NoTray` 是 pystray 初始化失败时的正常空对象兜底。

## 九、局域网可见性权限（dsh-lan-visibility，2026-10-27）

**需求**：局域网模式（`dsh_host=0.0.0.0`）下，给每个工作区/对话单独设置「仅本机可见」或「局域网可见」。
**用户决策**（2026-10-27）：① 默认「仅本机可见」（隐私优先）；② 共享项局域网用户「可看可管理」；③ 暂不对自有插件路由（文件浏览器等）加回环闸；④ 按方案实施。

**研究结论**：DSH Web 是单用户、无账号体系——本机与局域网浏览器全部是同一个 `owner` Peer。但官方 `@deepseek-ai/dsh-api-remote-access` 内置了完整的「非 owner 访问者」控制骨架（按 principal.kind 注册策略；网关对非 owner 调用/事件做 decide()；会话列表/搜索/事件流/工作区流用 allows() 过滤），当前无任何策略注册所以「休眠」。内部研究文档见 `doc/RESEARCH-lan-visibility.md`（doc/ 已加入 .gitignore，仅本地保留、不提交仓库）；对外用户文档见 `plugins/dsh-lan-visibility/README.md`。

**实现**（新内置插件 `plugins/dsh-lan-visibility/`，纯插件、不改官方文件）：
- **连接层分流**：插件 apply 时包装 `connection.admit` / `connection.admitConnection`——认证（Host/Origin 围栏 + token/Cookie）通过后，非回环来源（`request.socket.remoteAddress` 非 127.0.0.1/::1/::ffff:127.0.0.1）改发 `principal.kind='lan'` 的 Peer；回环来源保持官方 owner 浏览器 Peer。WS 连接每连接独占一个 lan Peer，socket 关闭由网关调 release() 释放；POST /api 走共享 lan Peer。
- **访问策略**：`remoteAccess.registerPolicy('lan', policy)`：
  - `global` 资源只放行 `session/list`、`session/search`、`session/modelCatalog`、`workspace/follow`（其它全局动作——建会话/改设置/终端/文件/目录选择等——全拒）；
  - 已共享工作区放行 workspace 命名空间全部动作；已共享会话（或所属工作区已共享）放行 session + workspace 命名空间全部动作（会话绑定需含 `workspace/follow` 动作，否则工作区流的 allows() 过滤会把会话剔掉）。
  - 动作串从 `ctx.typert.local.list()` 动态枚举（`${namespace}/${method}`，与网关 decide() 的 action 一致），typert 不可用时用兜底表。
- **侧车存储**：`$DSH_HOME/storages/lan_visibility.json`（原子写），`{ version:1, sessions:{id:"lan"|"local"}, workspaces:{id:"lan"|"local"} }`；未记录=仅本机；会话未记录时跟随所属工作区；会话显式 `local` 覆盖工作区共享。
- **管理路由**（仅回环 + 自定义头 `x-dsh-lan-visibility: 1`）：`GET /__dsh/lan-visibility/list`（工作区/会话清单+可见性，含工作区记录里的非存活会话）、`POST /__dsh/lan-visibility/set`。改动后调 `remoteAccess.invalidate()` 刷新快照。
- **客户端**：设置页「局域网可见性」分区（settings.section 插槽，仿 dsh-usage-stats 注入模式）：工作区/会话各一个「局域网可见」复选框；勾选即 POST 保存；中英双语标签。

**关键避坑（已实证/已按此实现）**：
1. **默认可见性在侧车文件缺失时必须是「仅本机」**——不能反着来，否则升级后旧数据全部对局域网可见（隐私回退）。
2. **事件流的资源是 GLOBAL**：`api-session/added/removed/activity/status/error` 等转发事件没有声明会话资源读取器 → `eventResources` 返回 GLOBAL → 策略只能按 `event:*` 放行/拒绝。**当前实现：不把 `event:*` 放进 global 白名单**（局域网客户端收不到会话列表实时事件，列表刷新后更新；已共享会话内的 `session/follow` 聊天流不受影响——它按会话资源判权）。放行 `event:*` 会泄漏隐藏会话的标题/cwd 元数据，故不放。
3. **`allows()` 用的是「当前调用的动作」**：例如 `session/list` 内部的 `allows(session)` 动作是 `session/list`；`workspace/follow` 内部对会话的 `allows(session)` 动作是 `workspace/follow`。因此**会话绑定的动作集必须是 session ∪ workspace ∪ global 白名单的并集**，否则工作区流里的会话会被误剔。
4. **`/api/file` 等精确 Fetch 路由对非 owner 已 403**（官方 `createSharedFetchHandler` 行为），无需额外处理；但**自有插件路由（文件浏览器等）不在本插件的访问控制范围内**（用户决策：暂不处理）——这是已知绕过面，README 已注明。
5. **本机语义**：回环来源=本机。从本机浏览器用局域网 IP 打开会被判为局域网来源（预期行为）；绿色版默认用 127.0.0.1 打开。
6. **认证与可见性正交**：局域网设备仍需带 token 的访问地址换 Cookie（或 `dsh_require_auth=false` 关认证），这是既有行为。
7. 调试开关：`DSH_LAN_VISIBILITY_SIMULATE_LAN=1` 时请求带 `x-dsh-simulate-lan: 1` 头即模拟局域网来源（仅测试，默认关闭）。
8. **会话标题**：管理路由把会话标题一并返回，取法与官方 `session/list` 一致——存活会话用 `sessionProjections.cachedSnapshot(session)` 的 `title` 投影，持久化会话用 `sessionProjectionCache.cachedSnapshot(header)`/`cachedPredecessorTitle(header)`；只有全新空会话没有标题，前端回退显示短 id。
9. **可见性优先级（覆盖规则）**：会话显式设置 > 所属工作区设置 > 默认（仅本机）。`isSessionShared()` 先查显式记录，未记录才跟随工作区——因此「工作区=局域网、会话=仅本机」时该会话仍只本机可见，反之「工作区=仅本机、会话=局域网」时该会话可被局域网看到。
10. **右键菜单入口**：官方侧栏提供 list 插槽 `sidebar.workspaces.session.menu.item`（ownerProps `{sessionId, displayTitle}`，标准 props 含 `useMenuOpenState()` 钩子；shipped 行 order：pin 100 / rename 200 / fork 300 / archive 400 / session-id 450），插件注册 `id: lan-visibility, order: 430` 的「共享给局域网 / 取消共享给局域网」行。**工作区右键「...」菜单没有插槽**（`ProjectRowItem` 里写死 rename/delete，`workspaceMenuItems` 固定数组），工作区共享只能走设置页卡片；若未来官方开放工作区菜单插槽再迁移。**管理入口仅对本机页面注册**：客户端 `apply()` 里用 `window.location.hostname` 判断回环（127.0.0.1/localhost/::1），局域网设备打开的页面不注册设置页卡片与右键菜单项（否则其 fetch 管理路由会 403，空转报错）。
11. **会话列表行可见性标签（DOM 注入）**：官方侧栏**没有「标题后」插槽**（`sidebar.session.row.leading` 是标题前的 16px 状态点格，且 running 时会被状态点替换；hover/row.action 只在悬停时出现），因此标签用客户端 DOM 注入：会话行元素 `[data-row-key="session:<id>"]`，行内结构 `[0]=状态点/leading 槽 span、[1]=标题 span、[2]=时间 span、…、[n]=动作 span`，把 `<span data-dsh-lan-visibility-chip>` 插到标题与时间之间（无时间时 append）；已存在则只更新文案/颜色。React 重建行时由 `MutationObserver(document.body,{childList,subtree})` + 150ms 防抖补回；可见性快照来自管理路由 `GET /__dsh/lan-visibility/list`（右键菜单/设置页切换后立即刷新，另每 30s 周期刷新；快照里缺失的新会话按默认「仅本机」并触发节流刷新）。标签文案/颜色：局域网=强调色（`var(--dsw-alias-accent)`），本机=弱化色（`var(--dsw-alias-fg-secondary)`），10px 圆角小标签。**仅局域网模式（`dsh_host=0.0.0.0`）下才注入标签**：客户端 `installSessionRowBadges()` 先请求 `/__dsh/lan-visibility/network`，`lanMode` 不为 true 时不启动（并清除残留标签），避免只用本机模式的人看到会话列表观感变化；设置页加载网络信息时也会同步 `lanModeActive` 并触发一次行装饰。
12. **局域网地址探测/一键打开链接**：宿主路由 `GET /__dsh/lan-visibility/network`（仅回环+自定义头）返回 `{ lanMode, bindHost, protocol, port, tokenIncluded, addresses, urls }`——绑定地址/端口/协议取自 `ctx.get('webServer').host/port/protocol`（dsh-host-webserver 的 getter，`port` 是实际监听端口），网卡 IPv4 取自 `os.networkInterfaces()`（只取非 internal），launch token 取自 `ctx.get('connection').browserAuth.launchToken`（认证开启时局域网设备必须用它换 Cookie；取不到则退回裸地址）。URL 形如 `http://<ip>:<port>/?token=<token>`，客户端卡片提供「复制链接」（Clipboard API + execCommand 回退）。**注意**：仅当 `webServer.host === '0.0.0.0'`（局域网模式）时客户端展示链接，否则提示去启动器打开局域网模式并重启——不要把 loopback 绑定下的链接发给别人（对方打不开）。
13. **插件源码改动不会自动热加载**：dsh web 只在插件树变化时（`dsh plugin add` / 插件管理器启停）才重载插件；直接改 `plugins/` 源码后需把文件同步进 profile 的运行副本（`runtime/dsh-home/profiles/web/node_modules/<插件>`），再触发重载。实测可用的重载入口：插件管理器 RPC `pluginManager/setPluginEnabled`（先 `enabled:false` 再 `enabled:true`，entryId 形如 `include:lan-visibility`）——宿主与客户端 bundle 都会重载，**客户端还需刷新浏览器**。本会话实测：`POST /api/pluginManager/setPluginEnabled`，body `{type:"client-request",rpcId:"...",method:"pluginManager/setPluginEnabled",payload:{args:{id:"include:lan-visibility",enabled:false/true}}}`，需带登录 Cookie；注意运行中的 dsh 进程会锁住 `lib/index.js`（Copy-Item 报“being used by another process”），正确顺序是：先停用插件（释放锁）→ 复制文件 → 再启用（重载新代码）。
14. **客户端脚本顶层 `var LABELS` / `function textOf` 会与其他插件全局冲突（2026-12-31 实测）**：dsh 把多个插件的 `lib/client.js` 直接拼接进同一个脚本作用域（不是各自独立模块作用域），顶层 `var` / `function` 全部共享。启用 `dsh-virtual-desktop` 后，它的顶层 `var LABELS` 覆盖了 `dsh-lan-visibility` 的同名变量，导致 `textOf("menuUnshare")` / `textOf("chipLan")` 查不到键而直接把原始 key 渲染到界面上（菜单显示 `menuUnshare`、会话行标签显示 `chipLan`）；即使之后停用虚拟桌面，已执行过的顶层赋值仍残留在页面全局作用域，刷新后才消失。**规范**：客户端插件里的文案表与辅助函数一律写在 `window.__ModuleLoader__.load({ factory })` 的 factory 函数作用域内，不要在文件顶层声明 `var/const/let/function`（只保留 `window.__ModuleLoader__.load(...)` 调用）。已同步修复 `dsh-lan-visibility` 与 `dsh-virtual-desktop` 两个客户端脚本。

**验证**：
- 离线逻辑验证脚本：`plugins/dsh-lan-visibility/test/verify-visibility.mjs`（mock 上下文，覆盖路由注册/连接分流/策略绑定/跟随工作区/显式覆盖/侧车落盘/路由 403，共 31 项全过）。
- 在线验证（需重启服务后）：设置页勾选 → 用局域网设备（或 curl 带 `x-dsh-simulate-lan: 1`）验证列表/打开/403 行为。

**当前状态**：插件已通过 `launcher.py --install-plugin` 装进 web profile，**重启服务后生效**（本会话的 GUI 服务未重启）。

## 十四、dsh 0.2.2 settings API 变更导致插件路由 400（坑 48，2026-11-03）

### 现象

WebUI 里点「一键接入」（Ollama）提示 **`一键接入失败: HTTP 400`**。同期 Ollama 设置面板可能整个空白/不可用。

- 服务本身正常：端口监听、13 个插件全部激活、`GET /` 返回 200
- `GET /__dsh/ollama/config`（不带自定义头）= **403**（说明路由确实注册了）
- `GET /__dsh/ollama/config`（带 `x-dsh-ollama: 1`）= **400 且响应体为空**
- `POST /__dsh/ollama/reconnect` = **400 且响应体为空**
- `server.log` 里**没有任何异常记录**

### 根因

**dsh 0.2.2-alpha.2 起 `settings` 服务的读取 API 变更，`get()` 方法被移除**：

| 版本 | 读取方式 |
|------|---------|
| ≤ 0.2.1 | `settings.get(namespace)` → 直接返回配置对象 |
| ≥ 0.2.2 | `settings.describe({ redactSecrets: true })` → `[{ ns, value, schema, revision, ... }]`，**无 `get`** |

官方依据：`dsh-api-settings-controller/lib/index.js` 用的是 `settings.describe(...)` / `settings.mutate(...)` / `settings.update(...)` / `settings.replace(...)`，`dsh-settings` 的导出里也只有 `SettingsConflictError / SettingsForms / redactSecrets`——**`get` 确实不存在了**。

老代码 `sctx.settings.get(PI_AI_NAMESPACE)` 因此抛：

```
TypeError: sctx.settings.get is not a function
```

### 为什么表现成"空白 400"而不是明确报错

`dsh-host-webserver/lib/index.js` L473-486 的兜底逻辑：

```js
const next = () => {
    handle(req, res).catch((err) => {
        this.ctx.logger.warn(err instanceof Error ? err : new Error(String(err)));
        if (res.headersSent) { res.destroy(); return; }
        res.writeHead(400);   // ← 无 body、无 content-type
        res.end();
    });
};
```

即 **handler 里任何未捕获异常都会被转成一个既没有 body、也看不出原因的 400**。

三个连锁细节：

1. `GET /config` 的 GET 分支直接调 `configPayload()` → 抛 → 400
2. `POST /reconnect` 的 `runDetection()` 内部也会调 `settings.get` → 抛 → 进入 catch
3. **但 catch 块里又调了 `configPayload()`** → 再抛 → 逃出 handler → 最终同样是空白 400

所以前端拿到的只有 `response.status = 400`，客户端的
`throw new Error(payload?.error || "HTTP " + response.status)` 只能显示 `HTTP 400`——真实原因完全被吞掉。

### 修复（plugins/dsh-ollama/lib/index.js）

1. 新增 `readSettingsNamespace(sctx, namespace)`：**新旧 API 双兼容**
   - 优先 `settings.get(ns)`（≤0.2.1）
   - 回退 `settings.describe({redactSecrets:true})` → `find(item => item.ns === ns)` → 取 `.value`
   - 两者都不可用 / 抛异常时返回 `undefined`（按"无配置"处理），**绝不向上抛**
2. 替换 3 处调用：`applyOllamaProfile()` 与 `configPayload()` 里的 `sctx.settings.get(...)`
3. `configPayload()` 整体包 try/catch：构造失败时返回 `ok:false` + `error` 文案，**路由本身始终 200**，把真实错误暴露给前端
4. `settings.mutate()` 不变——写入 API 没有变

### 验证

```
修复前: GET  /__dsh/ollama/config   +guard => 400 (空 body)
        POST /__dsh/ollama/reconnect       => 400 "一键接入失败: HTTP 400"

修复后: GET  /__dsh/ollama/config   +guard => 200 完整 JSON
        POST /__dsh/ollama/reconnect       => 200
        {"ok":true, ..., "providerWritten":true, "reconnected":true}
```

`providerWritten: true` + `reconnected: true` 表示 provider 真正写入成功、模型同步完成。

### 教训 / 通用规则

1. **插件路由 handler 必须自己兜住所有异常**：dsh 对未捕获异常的处理是"空白 400"，不告诉你任何信息，排查成本极高。凡是读服务、读文件、解析配置的代码都要包 try/catch 并把错误写进响应体。
2. **catch 块里不能再调用可能抛异常的函数**：本项目里 catch 调 `configPayload()` 再次抛，直接让原本"200 + error"的友好降级变成"400 空白"，这是最隐蔽的一环。
3. **调用宿主服务前先做能力检测**：`typeof service.method === "function"`，不要假设 API 永远存在。dsh 在 alpha 阶段 API 变动频繁（0.2.2 删 `settings.get`、0.2.2 前删 `installSettingsSection`、0.1.2 改 `useSession`→`useChat`）。
4. **升级大版本后要主动核查"读配置"这条路**：写配置（`mutate`）往往稳定，读配置容易被重构。
5. **排查"空白 400"的第一步**：去 `dsh-host-webserver/lib/index.js` 看兜底 catch——它意味着 handler 抛了异常；然后给 handler 加诊断，把 `error.message` 塞进响应体。
