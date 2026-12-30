# -*- coding: utf-8 -*-
"""
DeepSeek Harness 桌面绿色整合版启动器 (Python 标准库实现, 无第三方依赖)

作用:
    1. 自动检测 / 下载便携版 Node.js 到 runtime/node
    2. 自动在 runtime/dsh 下本地安装 @deepseek-ai/dsh 包
    3. 启动 dsh web 本地服务, 并按默认打开方式打开界面 (独立桌面窗口/网页窗口)
    4. 提供 tkinter 图形界面 (启动 / 停止 / 桌面窗口 / 网页窗口 / 日志)
    5. 所有数据 (Node, dsh, DSH_HOME) 都放在本目录 runtime 下, 完全绿色便携
    6. WebUI 单页面去重: 向前端注入心跳脚本, 自动打开时检测到界面已打开就不再重复
       打开新页面; 手动点「打开界面」不受此限制, 必定打开新页面

用法:
    python launcher.py           # 启动图形界面 (默认)
    python launcher.py --start   # 无界面模式: 准备环境 + 启动服务
    python launcher.py --stop    # 停止服务
    python launcher.py --purge-session <会话ID>   # 永久删除一个会话 (需先停止服务)
    python launcher.py --purge-archived           # 永久删除所有已归档会话 (需先停止服务)
    python launcher.py --restore-session <会话ID> # 复原(取消归档)一个会话 (需先停止服务)
    python launcher.py --install-plugin <本地插件目录或npm包名>  # 安装插件 (重启服务后生效)
    python launcher.py --remove-plugin <包名>     # 移除插件 (重启服务后生效)
"""

import os
import sys
import json
import time
import re
import shutil
import socket
import struct
import hashlib
import zlib
import webbrowser
import threading
import subprocess
# Windows 下所有子进程统一隐藏控制台窗口, 避免启动/停止时 cmd 黑框闪关
# (subprocess.run / call / Popen 均接受 creationflags, 非 Windows 自动为 0)
_SUBPROC_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
import urllib.request
import urllib.parse
import zipfile
import tarfile
import ssl
import http.server
import secrets
import ctypes
from ctypes import wintypes
import i18n

# ---------------------------------------------------------------------------
# 常量与路径
# ---------------------------------------------------------------------------
def get_base_dir():
    """程序根目录: 源码模式取脚本所在目录, 打包为 exe 后取 exe 所在目录
    (PyInstaller 的 onefile 模式下 __file__ 指向临时解压目录 _MEIPASS, 不能作为基准)"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


BASE_DIR = get_base_dir()                              # 程序根目录
RUNTIME_DIR = os.path.join(BASE_DIR, "runtime")        # 运行时目录
NODE_DIR = os.path.join(RUNTIME_DIR, "node")           # 便携 Node 目录
PYTHON_DIR = os.path.join(RUNTIME_DIR, "python")       # 内置便携 Python 目录
DSH_DIR = os.path.join(RUNTIME_DIR, "dsh")             # dsh 本地安装目录
DSH_HOME_DIR = os.path.join(RUNTIME_DIR, "dsh-home")   # dsh 数据目录(会话/配置)
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")    # 配置文件
PID_FILE = os.path.join(RUNTIME_DIR, "server.pid")     # 服务进程号文件
LOG_FILE = os.path.join(RUNTIME_DIR, "server.log")     # 服务运行日志
# pip 下载缓存目录: 默认 pip 会写到 %LOCALAPPDATA%\pip\Cache (C 盘), 与"整目录便携"冲突;
# 给所有 pip install 显式带 --cache-dir, 缓存留在绿色目录内, 拷走/删除都不影响系统盘。
PIP_CACHE_DIR = os.path.join(RUNTIME_DIR, "pip-cache")  # pip 下载缓存目录


def get_icon_path():
    """图标文件路径 (DSH_Launcher.ico, 绿色小鲸鱼):
    打包为 exe 后图标经 --add-data 打进临时解压目录 _MEIPASS, 源码模式在程序根目录。
    找不到时返回 None, 由调用方优雅降级到默认图标。"""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidate = os.path.join(meipass, "DSH_Launcher.ico")
            if os.path.exists(candidate):
                return candidate
    candidate = os.path.join(BASE_DIR, "DSH_Launcher.ico")
    return candidate if os.path.exists(candidate) else None


# 主窗口标题 (单实例检测时按此标题查找已运行窗口, 与 run_gui 中 root.title 保持一致)
WINDOW_TITLE = "DeepSeek Harness 桌面绿色整合版启动器"
# 单实例互斥量名称 (exe 版与源码版共用同名, 保证全局只允许一个启动器实例)
SINGLE_INSTANCE_MUTEX = "DSH_Launcher_GreenPortable_SingleInstance"
ERROR_ALREADY_EXISTS = 183              # CreateMutexW 返回该错误码表示互斥量已存在
_SINGLE_INSTANCE_MUTEX_HANDLE = None    # 模块级持有互斥量句柄, 防止被 GC 提前释放

# 桌面版 (desktop-shell.py) 是"固定单实例程序"的身份标记常量:
# 它启动时把自身 PID 写入 desktop_shell.pid, launcher 读该文件 + 校验进程存活即判定其在线,
# 用于排重, 不再依赖 WebUI 心跳 (网页版才需要心跳)。窗口标题与 desktop-shell.py 保持一致。
DESKTOP_WINDOW_TITLE = "DeepSeek Harness 桌面版"
DESKTOP_SHELL_PID_FILE = os.path.join(RUNTIME_DIR, "desktop_shell.pid")
STILL_ACTIVE = 259          # GetExitCodeProcess 返回该值表示进程仍在运行
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _acquire_single_instance(mutex_name=SINGLE_INSTANCE_MUTEX):
    """创建命名互斥量实现单实例 (2026-08-16):
    返回 (句柄, is_new_instance)。
    - is_new_instance=True  : 本实例是第一个, 应继续正常启动;
    - is_new_instance=False : 已有实例在运行, 调用方应激活旧窗口后退出。
    句柄必须由调用方在程序整个生命周期内持有 (存到模块级
    _SINGLE_INSTANCE_MUTEX_HANDLE), 否则 Python 释放句柄后互斥量对象
    消失, 之后再开的实例会误判为第一个, 单实例形同虚设。
    创建失败(句柄为 0, 极罕见)时降级放行, 仅失去单实例保证, 不影响启动。"""
    kernel32 = ctypes.windll.kernel32
    # 显式设置函数签名, 避免 64 位系统下句柄/返回值被 ctypes 截断
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.GetLastError.restype = ctypes.c_ulong
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.CreateMutexW(None, False, mutex_name)   # 默认安全属性 + 不初始占有
    if not handle:
        return None, True   # 创建失败(罕见), 降级放行
    error_code = kernel32.GetLastError()
    if error_code == ERROR_ALREADY_EXISTS:
        return handle, False   # 已有实例在运行
    return handle, True        # 本实例是第一个


def _activate_window_handle(window_handle):
    """把指定顶层窗口恢复显示并推到前台 (最小化/隐藏状态一并还原)。"""
    if not window_handle:
        return False
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.restype = wintypes.BOOL
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.ShowWindow(window_handle, 9)   # SW_RESTORE=9: 同时恢复最小化与隐藏(withdraw)状态
        user32.SetForegroundWindow(window_handle)
        user32.BringWindowToTop(window_handle)
        return True
    except Exception:
        return False


def _enumerate_top_level_windows():
    """枚举当前桌面所有带标题的顶层窗口, 返回 [(窗口句柄, 标题, 进程号)]。

    托盘左键恢复需要先判断"是否已经打开着 DSH 页面/桌面窗口", 找到后直接置前,
    避免每次都用 webbrowser.open 新建页签或重复拉起桌面窗口。
    """
    if sys.platform != "win32":
        return []
    try:
        user32 = ctypes.windll.user32
        user32.EnumWindows.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        windows = []

        def collect_window(window_handle, _lparam):
            try:
                title_length = user32.GetWindowTextLengthW(window_handle)
                if title_length <= 0:
                    return True
                title_buffer = ctypes.create_unicode_buffer(title_length + 1)
                user32.GetWindowTextW(window_handle, title_buffer, title_length + 1)
                window_title = title_buffer.value.strip()
                if not window_title:
                    return True
                process_id = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(window_handle, ctypes.byref(process_id))
                windows.append((window_handle, window_title, int(process_id.value)))
            except Exception:
                pass
            return True

        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        callback = callback_type(collect_window)
        user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
        user32.EnumWindows(callback, 0)
        return windows
    except Exception:
        return []


def _activate_existing_launcher(window_title=WINDOW_TITLE):
    """把已运行的启动器窗口调到前台并恢复显示 (2026-08-16):
    覆盖两种状态: 正常显示 (被遮挡/最小化到任务栏/托盘图标在但窗口最小化)。
    新实例是当前前台进程, 可合法将前台让给旧窗口,
    故 SetForegroundWindow 通常有效, 再以 BringWindowToTop 兜底。"""
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = wintypes.HWND
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    window_handle = user32.FindWindowW(None, window_title)
    if not window_handle:
        return False
    return _activate_window_handle(window_handle)

# 启动器主窗口尺寸 (2026-11-01):
# 默认值只用于首次启动; 用户点「保存设置」时会把当时窗口尺寸记进 config.json,
# 保存时下限固定为主窗口最小尺寸 (避免窗口小到看不清内容), 不限制最大值。
LAUNCHER_WINDOW_DEFAULT_WIDTH = 1160
LAUNCHER_WINDOW_DEFAULT_HEIGHT = 780
LAUNCHER_WINDOW_MIN_WIDTH = 1000
LAUNCHER_WINDOW_MIN_HEIGHT = 660
# 桌面窗口默认尺寸 (desktop-shell.py 读取同名字段; 同样只限制下限, 不限制上限)
DESKTOP_WINDOW_DEFAULT_WIDTH = 1200
DESKTOP_WINDOW_DEFAULT_HEIGHT = 800

# 默认配置 (用户可在 config.json 中覆盖)
DEFAULT_CONFIG = {
    "mirror": "auto",            # 镜像: auto=自动检测 / cn=国内 / official=官方
    "node_version": "24.22.3",   # 便携 Node 版本号 (24.x LTS; dsh 0.2.3-alpha.2+ 要求 >= 24.22.3)
    "python_version": "3.10.20", # 内置便携 Python 版本号 (python-build-standalone)
    "python_release": "20260807",# python-build-standalone 发布标签(日期)
    "dsh_port": 3080,            # dsh web 服务端口
    "dsh_host": "127.0.0.1",     # dsh web 服务绑定地址: "127.0.0.1"=仅本机 / "0.0.0.0"=局域网可访问
    "dsh_require_auth": True,   # dsh web 认证开关: True=首次访问需 ?token=<launchToken> 换 Cookie (安全默认);
                                # False=关闭 token 认证, 直接裸地址即可打开 (仅保留 Host/Origin 围栏).
                                # 注意: 关闭后若绑定 0.0.0.0 局域网模式, 局域网内任何人可直接访问界面.
                                # 127.0.0.1 本机模式下关闭几乎无额外风险 (外部请求打不到 loopback).
    "trusted_hosts": [],         # 受信任主机列表 (host 或 host:port); 空=局域网模式自动信任全部局域网, 非空=只信任填写的
    "dsh_package": "@deepseek-ai/dsh",   # dsh 包名
    # 启动服务后是否自动打开 WebUI 页面 (False 则只启动服务, 需手动点「桌面窗口/网页窗口」)
    "auto_open_browser": True,
    # 打开界面的默认方式: "desktop"=独立桌面窗口(内嵌 WebView2, 完全脱离浏览器) /
    # "browser"=系统浏览器网页窗口。自动打开与「桌面窗口/网页窗口」都沿用该默认, 也可单独指定。
    "open_method": "desktop",
    # WebUI 页面心跳上报端口: 页面打开后会定期向该端口上报心跳,
    # 启动器据此判断"界面已打开"并避免重复打开新页面 (详见 UI_ALIVE_WINDOW)
    "ui_beacon_port": 3081,
    # 临时目录: 空=默认(runtime/tmp, 绿色便携); 高级用户可自定义为任意绝对路径
    # (注意: 若某会话的工作区包含该路径, dsh 的 Windows ACL 沙箱会拒绝)
    "tmp_dir": "",
    # 默认工作区: 空=自动解析(见 resolve_default_workspace, 不写死);
    # 高级用户可自定义为任意绝对路径, 若与临时目录冲突会自动回退并警告
    "default_workspace": "",
    # 多语言设置: "zh"=简体中文 / "en"=英文。启动时从 config.json 读取, 切换语言按钮会自动保存
    "language": "zh",
    # 最小化到任务栏时是否保留任务栏图标 (True=保留 / False=隐藏)。
    # 托盘图标始终常驻 (不受此开关影响); 只控制启动器主窗口最小化后的行为。
    # desktop-shell.py 的桌面窗口图标独立存在, 也不受此开关影响。
    "show_taskbar_on_minimize": True,
    # 升级 dsh 核心前是否自动备份当前版本到 runtime/backup (默认开启)。
    # 关闭后改为"直接覆盖安装": 升级更快、不额外占用磁盘, 但出问题时无法回退旧版。
    "auto_backup_on_dsh_upgrade": True,
    # 启动器主窗口尺寸 (点「保存设置」时记录当前尺寸; 下限=最小尺寸, 不限上限)
    "launcher_window_width": LAUNCHER_WINDOW_DEFAULT_WIDTH,
    "launcher_window_height": LAUNCHER_WINDOW_DEFAULT_HEIGHT,
    # 桌面窗口尺寸与最大化状态 (由 desktop-shell.py 在关闭窗口时写回;
    # 同样只限制下限, 不限制上限)
    "desktop_window_width": DESKTOP_WINDOW_DEFAULT_WIDTH,
    "desktop_window_height": DESKTOP_WINDOW_DEFAULT_HEIGHT,
    "desktop_window_maximized": False,
    # 注: 绿色版版本号统一以 GREEN_VERSION 常量为准 (唯一来源, 见 green_local_version)。
    # 曾把 "green_version" 默认值写在这里, 发布新版本时与常量不同步,
    # 导致本地一直显示旧版本号并反复提示更新 (见 DEV_NOTES 需求 #20)。
    # 用户如需特殊覆盖, 可直接在 config.json 里显式写 "green_version" 字段。
}

# 各平台 Node 压缩包的文件名规则 (node-v{version}-{platform}-{arch}.{ext})
NODE_PLATFORM = {
    "win32": "win-x64",
    "darwin": "darwin-x64",
    "linux": "linux-x64",
}[sys.platform if sys.platform in ("win32", "darwin", "linux") else "linux"]
NODE_ARCHIVE_EXT = ".zip" if sys.platform == "win32" else ".tar.gz"

# 下载源 (国内镜像 / 官方源)
NODE_URL_TEMPLATE = {
    "cn": "https://registry.npmmirror.com/-/binary/node/v{version}/node-v{version}-{platform}{ext}",
    "official": "https://nodejs.org/dist/v{version}/node-v{version}-{platform}{ext}",
}
NPM_REGISTRY = {
    "cn": "https://registry.npmmirror.com",
    "official": "https://registry.npmjs.org",
}

# 内置便携 Node 的最低版本 (2026-11-22): dsh 0.2.3-alpha.2 的 engines 要求 24.x 系列 >= 24.22.3
# (26.x 系列要求 >= 26.13.1; 版本比较按数字元组, 26.x 天然高于此下限, 不会被误判)。
# 启动时 prepare_node 会读取实际 node --version, 低于该版本就自动升级到 config.node_version。
# 老用户的 config.json 会被更新程序保留 (不覆盖), 所以不能只靠改默认值让老用户升级。
NODE_MIN_VERSION = "24.22.3"


def parse_version_tuple(version_text):
    """把 "24.22.1" / "v24.22.1" 这类版本号转成 (24, 22, 1) 整数元组, 无法解析返回 None。
    只取前三段数字, 便于不同长度版本号比较; 用于 Node 版本判断, 不做通用 semver 解析。"""
    text = str(version_text or "").strip()
    if text.startswith("v"):
        text = text[1:]
    parts = text.split(".")
    if len(parts) < 2:
        return None
    numbers = []
    for part in parts[:3]:
        digits = ""
        for character in part:
            if character.isdigit():
                digits += character
            else:
                break
        if digits == "":
            return None
        numbers.append(int(digits))
    while len(numbers) < 3:
        numbers.append(0)
    return tuple(numbers)

# 内置便携 Python 下载源 (python-build-standalone, 完整发行自带 tkinter)
# 文件名规则: cpython-{version}+{release}-x86_64-pc-windows-msvc-install_only.tar.gz
# 2026-11-12: 由"单一国内镜像 + GitHub"扩为"国内镜像 + 两个 GitHub 加速代理 + 官方",
# 因为 python-build-standalone 的产物只发布在 GitHub Release, 国内直连/单镜像在部分
# 网络下会 SSL 握手失败或长时间 0 字节 (用户反馈其他机器一直下载失败)。
# 三个国内可用源的 Content-Length 均为 39634596 字节, 内容一致, 可互为备份。
PYTHON_ARCHIVE_TEMPLATE = "cpython-{version}+{release}-x86_64-pc-windows-msvc-install_only.tar.gz"
PYTHON_URL_TEMPLATE = {
    # 南京大学 GitHub Release 镜像 (整包同步, 速度最快, 但个别网络会 SSL 握手失败)
    "cn": "https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone/{release}/{archive}",
    # GitHub 加速代理: 直接把原始 GitHub 下载地址拼在域名后面, 支持 Range/断点
    "proxy1": "https://gh-proxy.com/https://github.com/astral-sh/python-build-standalone/releases/download/{release}/{archive}",
    "proxy2": "https://ghproxy.net/https://github.com/astral-sh/python-build-standalone/releases/download/{release}/{archive}",
    # 官方源最后兜底 (海外网络/代理环境可用)
    "official": "https://github.com/astral-sh/python-build-standalone/releases/download/{release}/{archive}",
}

# dsh 包的 bin 入口文件 (相对 DSH_DIR)
DSH_BIN_JS = os.path.join("node_modules", "@deepseek-ai", "dsh", "lib", "bin.js")

# 服务就绪检查的超时时间 (秒)
SERVER_READY_TIMEOUT = 120

# 默认 profile (插件管理的目标 profile, 对应 dsh --profile web)
DEFAULT_PROFILE = "web"

# 升级 dsh 后与新版核心不兼容的 bundle 插件黑名单 (自愈逻辑在 update_dsh 后自动移除):
# dshmarket 依赖已被新版 @deepseek-ai/dsh-settings 移除的 installSettingsSection 导出,
# 保留会拖垮整个插件树导致服务起不来 (2026-08-31 实测, 见 DEV_NOTES 避坑 45)。
# 其余未知的不兼容插件由冒烟启动验证 + 启动日志模式匹配自动定位移除。
UPGRADE_INCOMPATIBLE_BUNDLES = ["dshmarket"]

# ---- core bundles 常量 ----
# DSH v0.1.2-alpha.3 开始, profile 的 dsh.profile.bundles 必须显式列出
# 核心 bundle (不再由框架自动注入)。每个 profile 类型有固定的 core 组合:
#   - 所有 profile 都需要 @deepseek-ai/dsh-base (提供 timer/llm/session 等基础服务)
#   - web profile 需额外 @deepseek-ai/dsh-web-app (提供 webserver/webStartup 服务)
#   - headless profile 需额外 @deepseek-ai/dsh-headless (提供 headless runner)
#   - sdk profile 需额外 @deepseek-ai/dsh-sdk-app (提供 SDK 入口)
# core bundle 在 runtime 的 node_modules/@deepseek-ai/ 下, 不在 profile
# 的 dependencies 中 (属于框架内部包), reconcile_bundles 不会自动补它们,
# 必须由 _ensure_core_bundles 主动注入 bundles 列表最前端 (patch 栈底层)。
REQUIRED_CORE_BUNDLES_BY_PROFILE = {
    "web": ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-web-app"],
    "headless": ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-headless"],
    "sdk": ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-sdk-app"],
}
# 任何 profile 都至少需要的基础 core bundle (兜底)
_MINIMUM_CORE_BUNDLES = ["@deepseek-ai/dsh-base"]

# 官方已退役 / 已合并的 bundle (2026-10-29 建立, 2026-11-22 按 0.2.3-alpha.1 补齐):
# 旧版 dsh 会把它们写进 profile 的 dsh.profile.bundles, 新版安装里已不再提供,
# 启动时只会打印 "cannot resolve profile bundle ... skipping" 然后继续, 属无害噪音,
# 但会让用户误以为插件损坏。启动前由 _prune_retired_bundles 幂等清理。
# 来源: 官方 @deepseek-ai/dsh-official-bundles 的 RETIRED_BUNDLES 常量, 按版本取并集
# (新版 dsh 自己也会清理, 这里兜底旧版 profile 与手工解压覆盖的场景)。
#   dsh-experimental-agent-team-web-profile: 0.1.6 之前的旧名, Web UI 已合并进
#     dsh-experimental-agent-team-profile; 旧版环境仍需清理, 故保留。
#   dsh-experimental-agent-team-profile: 0.2.3-alpha.1 起进入官方 RETIRED_BUNDLES。
#   dsh-personalized-recommendations: 0.2.3-alpha.1 起退役, 推荐组件由 dsh-web-app
#     直接挂载, 总开关移到「设置 → 通用设置」。
#   dsh-experimental-schedule-bundle: 与官方 dsh-official-bundles 的 RETIRED_BUNDLES 保持一致。
RETIRED_OFFICIAL_BUNDLES = [
    "@deepseek-ai/dsh-experimental-agent-team-web-profile",
    "@deepseek-ai/dsh-experimental-agent-team-profile",
    "@deepseek-ai/dsh-personalized-recommendations",
    "@deepseek-ai/dsh-experimental-schedule-bundle",
]

# 服务启动失败日志里代表"插件与核心不兼容"的关键字 (冒烟验证/历史日志匹配用)。
# 匹配到任意关键字 + 日志堆栈里出现 profile 的 bundle 插件路径, 即判定该插件不兼容。
# 新核心版本常新增的硬校验 (如 v0.1.6 的 typert result codec 必须有 create() 工厂),
# 第三方旧插件过不了校验, 会直接让插件树崩。
UPGRADE_INCOMPATIBLE_LOG_KEYWORDS = [
    "does not provide an export", "is not in cache",
    "ERR_MODULE_NOT_FOUND", "Cannot find package", "SyntaxError",
    "codec has no create", "codec must use a strict codec",
    "typert contributor", "invocation result codec",
]

# ---------------------------------------------------------------------------
# WebUI 单页面去重 (检测"界面已在浏览器中打开"则不再重复打开新页面)
# 原理: 启动器向 WebUI 前端 index.html 注入一小段心跳脚本, 页面打开后每
# UI_BEACON_PING_INTERVAL 秒向启动器的本地心跳服务上报一次; 启动器在自动打开
# 浏览器前检查: 若最近 UI_ALIVE_WINDOW 秒内收到过心跳, 说明界面已打开, 跳过。
# 该去重只按"同一种方式"进行: 若当前默认打开方式(桌面窗/网页窗)已有页面在运行,
# 则跳转/复用该页面, 绝不另开; 另一种方式不自动打开 (open_ui 内部统一拦截)。
# dsh 升级重装后由 patch_frontend() 自动重新注入 (见 install_dsh 末尾)。
# ---------------------------------------------------------------------------
UI_BEACON_PORT = 3081            # 心跳上报端口 (config.json 的 ui_beacon_port 可覆盖)
UI_BEACON_PING_INTERVAL = 15     # 页面心跳上报间隔 (秒)
UI_ALIVE_WINDOW = 180            # 最近 N 秒内有心跳即视为界面已打开 (容忍后台标签页定时器节流)
UI_BEACON_PATH = "/__dsh_ui_alive"            # 心跳上报路径
UI_BEACON_TOKEN_FILE = os.path.join(RUNTIME_DIR, "ui-beacon.token")   # 心跳令牌文件 (防伪造上报)
UI_BEACON_MARKER_START = "<!-- dsh-launcher-ui-beacon:start -->"     # 注入标记(起)
UI_BEACON_MARKER_END = "<!-- dsh-launcher-ui-beacon:end -->"         # 注入标记(止)
# i18n bridge 路径 (由同一个心跳 server 3081 端口服务, 供浏览器直接访问时动态加载)
I18N_BRIDGE_PATH = "/__dsh_i18n_bridge.js"
I18N_ZH_PATH = "/__dsh_locales/zh.json"
I18N_EN_PATH = "/__dsh_locales/en.json"
# crypto.randomUUID polyfill 注入标记 (局域网 http 访问不是 secure context, 该 API 缺失,
# 见 2026-08-18 需求 #47; 用 getRandomValues 兜底实现 RFC4122 v4, 幂等可重复)
UI_UUID_MARKER_START = "<!-- dsh-launcher-uuid-polyfill:start -->"   # 注入标记(起)
UI_UUID_MARKER_END = "<!-- dsh-launcher-uuid-polyfill:end -->"       # 注入标记(止)

# GitHub 官方 dsh 插件话题页 (插件发现入口, 仅作辅助来源; 国内网络可能无法直连)
GITHUB_TOPIC_URL = "https://github.com/topics/dsh-plugin"

# ---------------------------------------------------------------------------
# 绿色版外围更新通道 (本项目自己的 GitHub Release)
# 与官方核心更新(update_dsh, 动 runtime/dsh)完全独立: 本通道只更新项目根目录的外围文件,
# 绝不触碰 runtime/(用户数据与已装环境), 也不替换用户自定义的 config.json。
# 发布流程: 打 tag v{GREEN_VERSION} + Release 资产 DSH-GreenPortable-v{tag}.zip
# ---------------------------------------------------------------------------
GITHUB_REPO = "LiuJunheng/DeepSeekHarnessGreen"    # 本绿色版仓库 (owner/repo)
GREEN_VERSION = "1.0.56"                           # 绿色版版本号 (与 Release tag 一致, 不含 v 前缀)
GREEN_VERSION_DATE = "2026年12月31日"               # 绿色版版本日期 (release_upload.py 会按构建当天回写)
GREEN_RELEASE_API = ("https://api.github.com/repos/%s/releases/latest"
                     % GITHUB_REPO)                # GitHub 官方 Releases API
GREEN_RELEASE_MIRROR = ("https://mirror.nju.edu.cn/github-release/%s/latest"
                        % GITHUB_REPO)             # 国内镜像 (与其它下载源镜像一致)
GREEN_ZIP_PREFIX = "DSH-GreenPortable-v"           # Release 分发 zip 资产名前缀 (新命名规范: DSH-GreenPortable-v{ver}.zip)

# Gitee 镜像兜底通道 (GitHub Release / 国内镜像都连不通时, 自动转 Gitee), 两级策略:
#   1. Gitee Release 优先: 查 GITEE_RELEASES_API 找"最新且带手动上传 zip 附件"的发布版,
#      附件下载走 releases/download/<tag>/<file> 直连 (2026-08-18 实测返回真实 zip, 不走挑战页),
#      来源标记 source="gitee_release"。注意附件必须 URL 含 /releases/download/, 否则会误选
#      Gitee 自动生成的 tag 源码包 (archive/refs/tags/...zip, 仍是 JS 挑战页) —— 见避坑 #71。
#   2. 无 Release/无附件回退整仓快照: 版本号从 master 分支 launcher.py 源码提取 GREEN_VERSION,
#      下载 = git 智能 HTTP 协议克隆整仓 (见 green_gitee_clone_tree):
#      Gitee 的 archive zip 地址 (repository/archive/master.zip) 会返回带 JS 轮询
#      的挑战页, 纯 urllib 拿不到真实 zip; 改用 /info/refs + /git-upload-pack
#      拉取 pack 并解析对象, 等价拿到整仓文件 (2026-08-18 已验证)
#   - 整仓内容会比 GitHub 发货清单多出 DEV_NOTES.md / .gitignore,
#     由 update_agent.py 的 overlay_copy 统一排除 (与 GitHub 通道一致)
GITEE_REPO = "liujunheng/DeepSeekHarnessGreen"     # Gitee 仓库 (owner/repo, Gitee 全小写)
GITEE_BRANCH = "master"                            # Gitee 仓库默认分支
GITEE_ARCHIVE_URL = ("https://gitee.com/%s/repository/archive/%s.zip"
                     % (GITEE_REPO, GITEE_BRANCH))  # 整仓 zip (仅供界面展示/手动提示, 下载不走它)
GITEE_RAW_LAUNCHER_URL = ("https://gitee.com/%s/raw/%s/launcher.py"
                          % (GITEE_REPO, GITEE_BRANCH))  # 读取 GREEN_VERSION
GITEE_RELEASES_API = ("https://gitee.com/api/v5/repos/%s/releases"
                      % GITEE_REPO)  # Gitee 发布版列表 (公开读无需令牌)
GITEE_REPO_PAGE_URL = "https://gitee.com/%s" % GITEE_REPO  # Gitee 仓库主页 (失败手动提示)
GREEN_HOME_PAGE_URL = "https://dsh-green.website/"  # 发布主页 (独立站点, About 里跳转)

# 「加载推荐」一键展示的 dsh 插件列表 (2026-09-10 精简为只保留"插件市场类"插件:
# 这类插件本身就是一个可浏览/搜索/一键安装社区插件的「应用商店」入口,
# 其他工具/界面/视觉类插件全部移除, 由市场插件自己去发现, 避免列表又杂又过时)
# 字段说明: name=展示名; category=分类(显示在「分类」列); source=来源平台(github/npm, 与搜索项统一, 显示在「来源」列);
#   description=一句话功能; spec=真实安装标识(以 github: 开头走 GitHub 仓库安装, 否则按 npm 包名装);
#   version 统一填显示值 "latest", 表示安装时自动取最新版
# 提示: 第三方插件即以本机身份运行, 装前请先看源码
RECOMMENDED_PLUGINS = [
    # 推荐项优先给 dsh market 的 npm 版 (包名 dshmarket), 装起来更快更稳 (2026-09-10)
    {"name": "dsh-market", "category": "商店", "source": "npm", "version": "latest",
     "spec": "dshmarket",
     "description": "可视化插件市场(应用商店): 浏览 / 搜索 / 按已装项推荐 / 一键安装 (建议第一个装)"},
    {"name": "dsh-plugin-hub", "category": "商店", "source": "github", "version": "latest",
     "spec": "github:dshplugin/dsh-plugin-hub",
     "description": "DSH Plugin Hub 社区插件市场: 人工精选收录, 一键安装/升级/卸载, 内置「设置→插件市场」 (npm 名 dsh-plugin)"},
    {"name": "dsh-usage-stats", "category": "统计", "source": "npm", "version": "latest",
     "spec": "dsh-usage-stats",
     "description": "WebUI 用量统计: 扫描会话日志按模型汇总 token 用量与费用估算, 消息行常驻显示本次 token (价格表可编辑)"},
    {"name": "dsh-context", "category": "上下文", "source": "npm", "version": "latest",
     "spec": "dsh-context",
     "description": "上下文洞察与管理: WebUI 面板实时查看当前会话上下文的 token 构成与历史演变, 理解 context 是怎么拼出来和怎么变化的"},
]

# ---------------------------------------------------------------------------
# npm 插件「核心兼容」best-effort 判定 (2026-09-10, 用于 npm 搜索结果)
# ---------------------------------------------------------------------------
# 语义: 插件 manifest 的 dependencies/peerDependencies 里声明依赖哪些 @deepseek-ai/*
# 核心子包及版本区间, 与本地已装核心子包版本做区间匹配。兼容性无官方统一字段, 只做启发式:
# 全部声明区间被满足=_兼容; 有区间不满足=_可能不兼容; 无核心依赖=_一般兼容;
# 拉取失败/无法解析=_无法验证。

def _version_tuple(version_text):
    """把 'x.y.z' 或 'x.y.z-pre' 解析成可比较的 (major, minor, patch, prerelease); 失败返回 None。"""
    if version_text is None:
        return None
    text = str(version_text).strip().lstrip("v").strip()
    if not text:
        return None
    parts = [item for item in text.split(".")[:3]]
    if len(parts) < 2:
        return None
    try:
        major = int(parts[0])
        minor = int(parts[1])
        patch = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
    except (ValueError, TypeError):
        return None
    prerelease = None
    if len(parts) > 2 and not parts[2].isdigit():
        prerelease = parts[2]
    return (major, minor, patch, prerelease)

def _version_after(ver_tuple, spec_tuple):
    """判断 (major, minor, patch, pre) 是否 >= 规格的下界元组 (含预发布比较)"""
    if ver_tuple is None or spec_tuple is None:
        return False
    for index in range(3):
        if ver_tuple[index] != spec_tuple[index]:
            return ver_tuple[index] > spec_tuple[index]
    ver_pre = ver_tuple[3]
    spec_pre = spec_tuple[3]
    if spec_pre is None:
        return ver_pre is None
    if ver_pre is None:
        return True
    return ver_pre >= spec_pre

def _satisfies_range(version_text, range_text):
    """best-effort 判断本地核心包版本是否满足声明区间。支持:
    精确 x.y.z / ^x.y.z / ~x.y.z / >= < <= > 单比较器 / 多比较器空格 AND。
    遇到 || 组合或无法解析时返回 None (表示"无法判定", 不据此断言兼容)。"""
    if version_text is None or not range_text:
        return None
    spec = str(range_text).strip()
    if not spec or "||" in spec:
        return None
    ver = _version_tuple(version_text)
    if ver is None:
        return None
    tokens = spec.split()
    def compare(operator, target):
        target_tuple = _version_tuple(target)
        if target_tuple is None:
            return None
        if operator in (">=", ">", "<", "<="):
            if operator == ">=":
                return _version_after(ver, target_tuple)
            if operator == ">":
                return _version_after(ver, target_tuple) and not (ver[:3] == target_tuple[:3])
            if operator == "<":
                return not _version_after(ver, target_tuple)
            if operator == "<=":
                return ver[:3] <= target_tuple[:3]
        if operator in ("=", ""):
            return ver[:3] == target_tuple[:3]
        if operator == "^":
            return _version_after(ver, target_tuple) and _before_major_bump(ver, target_tuple)
        if operator == "~":
            return _version_after(ver, target_tuple) and ver[0:2] == target_tuple[0:2]
        return None
    operators = (">=", "<=", ">", "<", "=", "^", "~", "")
    result_any_failed = False
    result_any_unknown = False
    for token in tokens:
        chosen_operator = ""
        rest = token
        for op in operators:
            if token.startswith(op) and op != "":
                chosen_operator = op
                rest = token[len(op):]
                break
        decided = compare(chosen_operator, rest)
        if decided is None:
            result_any_unknown = True
        elif not decided:
            result_any_failed = True
    if result_any_failed:
        return False
    if result_any_unknown:
        return None
    return True

def _before_major_bump(ver, target):
    """ver < (target.major+1).0.0; target.major==0 时按 <(0.minor+1) 处理 (npm ^ 语义)"""
    if target[0] > 0:
        return ver[0] < target[0] + 1
    return ver[0] == 0 and ver[1] < target[1] + 1

def _classify_core_compat(manifest, host_versions):
    """根据插件 manifest 声明的 @deepseek-ai/* 依赖区间与本地核心子包版本, 返回兼容状态
    status: "ok" / "warn" / "unknown"; detail: 人类可读的差异说明
    无核心依赖(=empty) 也判为 "ok": 插件不依赖任何 @deepseek-ai/* 核心包,
    天然不受官方核心版本变化影响, 兼容性更稳, 语义上等同"预估兼容" (2026-09-10)"""
    if manifest is None or not isinstance(manifest, dict):
        return {"status": "unknown", "detail": ""}
    declared = dict(manifest.get("dependencies") or {})
    for key_name, value_range in (manifest.get("peerDependencies") or {}).items():
        declared.setdefault(key_name, value_range)
    core_declarations = {
        key_name: value_range
        for key_name, value_range in declared.items()
        if key_name.startswith("@deepseek-ai/") and value_range
    }
    if not core_declarations:
        # 无核心依赖: 与核心无版本冲突面, 等同 null(空) 安全, 判为 ok/预估兼容
        return {"status": "ok", "detail": "无核心依赖, 不受核心版本变化影响"}
    mismatched = []
    uncheckable = []
    checked_count = 0
    for key_name, value_range in core_declarations.items():
        host_version = host_versions.get(key_name)
        if host_version is None:
            uncheckable.append("%s@%s(未随核心安装)" % (key_name, value_range))
            continue
        checked_count += 1
        decided = _satisfies_range(host_version, value_range)
        if decided is False:
            mismatched.append("%s: 需%s, 已装%s" % (key_name, value_range, host_version))
        elif decided is None:
            uncheckable.append("%s: 区间无法解析(%s)" % (key_name, value_range))
    if mismatched:
        return {"status": "warn", "detail": "；".join(mismatched)}
    if uncheckable and checked_count == 0:
        return {"status": "unknown", "detail": "；".join(uncheckable)}
    return {"status": "ok", "detail": "；".join(uncheckable) if uncheckable else ""}

# ---------------------------------------------------------------------------
# 绿色便携: 所有缓存/配置/临时目录全部重定向到本程序 runtime 下,
# 避免 npm/pnpm/临时文件写到用户主目录 (~/.npm, ~/.pnpm-store 等)
# ---------------------------------------------------------------------------
NPM_CACHE_DIR = os.path.join(RUNTIME_DIR, "npm-cache")      # npm 下载缓存
NPM_USER_CONFIG = os.path.join(RUNTIME_DIR, "npm-userconfig")  # npm 用户配置文件(本地空文件)
PNPM_HOME_DIR = os.path.join(RUNTIME_DIR, "pnpm-home")      # pnpm 全局 home (插件管理)
# pnpm 11 的内容寻址存储实际落在 <PNPM_HOME>\store (设置 PNPM_HOME 后不再写用户主目录)。
# 【重要】不要用 pnpm-workspace.yaml 的 storeDir / 环境变量另指位置:
# 已装 node_modules 的 .modules.yaml 记录了安装时的 store 绝对路径, 一旦指向别处,
# pnpm 会以 ERR_PNPM_UNEXPECTED_STORE 拒绝一切安装/卸载, 只能 pnpm install 重建才能恢复
# (v1.0.51 踩过此坑: 插件装不上、卸不掉)。
PNPM_STORE_DIR = os.path.join(PNPM_HOME_DIR, "store")       # pnpm 内容寻址存储 (真实落点)
# v1.0.51 曾错误地把 storeDir 覆盖到该位置; 保留常量用于识别并移除该覆盖配置。
PNPM_STORE_OVERRIDE_DIR = os.path.join(RUNTIME_DIR, "pnpm-store")
TMP_DIR = os.path.join(RUNTIME_DIR, "tmp")
GREEN_UPDATE_DIR = os.path.join(RUNTIME_DIR, "update")      # 绿色版更新暂存目录 (zip/解压/job/备份)
# 上次启动时记录的本体版本号 (检测"用户更新了绿色版本体", 触发内置插件自动同步)
LAST_RUN_VERSION_FILE = os.path.join(RUNTIME_DIR, "last_run_version.txt")
# 上次成功同步时 plugins/ 源码的指纹 (13 个内置插件合计约 1MB, 哈希耗时几十毫秒)。
# 用途: 本体版本号没变、但插件源码被改动 (开发/热修/替换单个文件) 时也能在下次
# 启动时自动把已装副本同步成最新, 避免"桌面端仍在跑旧插件"的隐性分叉。
PLUGIN_SOURCE_FINGERPRINT_FILE = os.path.join(RUNTIME_DIR, "bundled_plugins_fingerprint.txt")
BACKUP_DIR = os.path.join(RUNTIME_DIR, "backup")            # 统一备份目录 (dsh 旧版本备份等)

# 「清理更新缓存」按钮统一清理的本地缓存目录 (标签只用于日志)。
# 只收"可安全重建的下载缓存/升级暂存": 删了不影响已装版本、插件、会话与登录状态。
# 刻意不收: runtime/backup (有独立按钮)、runtime/webview2_data (登录与站点数据)、
# runtime/npm-userconfig (配置)、runtime/pnpm-home (pnpm 程序本体)、runtime/tmp
# (运行中进程正在用的临时文件, 强删可能打断 npm/pip/服务)。
CLEANABLE_CACHE_DIRS = [
    (GREEN_UPDATE_DIR, "更新暂存"),
    (NPM_CACHE_DIR, "npm 下载缓存"),
    (PNPM_STORE_DIR, "pnpm 内容寻址存储"),
    (PNPM_STORE_OVERRIDE_DIR, "pnpm 旧版误配置存储"),
    (PIP_CACHE_DIR, "pip 下载缓存"),
]

# 默认工作区子目录名: 仅在"程序根目录包含临时目录"(绿色便携默认形态)冲突时,
# 才把它作为默认工作区使用; 不冲突时默认工作区直接用程序根目录本身,
# 由 resolve_default_workspace() 自动判定, 不再写死完整路径。
DEFAULT_WORKSPACE_SUBDIR = "workspace"


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------
class UiBeaconHandler(http.server.BaseHTTPRequestHandler):
    """WebUI 本地服务: 心跳上报 + i18n bridge + locales JSON.
    同一个 3081 端口同时服务三类请求 (共用 server 减少资源占用 + 避免端口冲突):
      - /__dsh_ui_alive?=<令牌>         → 心跳上报 (原有)
      - /__dsh_i18n_bridge.js          → i18n bridge 脚本 (浏览器访问时动态加载)
      - /__dsh_locales/zh.json          → 中文翻译字典
      - /__dsh_locales/en.json          → 英文翻译字典"""

    token = ""              # 由 _ensure_ui_beacon_server 注入心跳令牌
    on_ping = None          # 回调: on_ping(unix_timestamp)
    bridge_js = ""          # 由 _ensure_ui_beacon_server 注入完整 bridge 脚本
    zh_json = "{}"          # 中文翻译 JSON
    en_json = "{}"          # 英文翻译 JSON

    def do_GET(self):
        try:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path

            # --- 心跳上报 ---
            if path == UI_BEACON_PATH:
                query = urllib.parse.parse_qs(parsed.query)
                if query.get("t") == [self.token] and self.on_ping is not None:
                    self.on_ping(time.time())
                self.send_response(204)
                self.end_headers()
                return

            # --- i18n bridge 脚本 (供浏览器访问时动态加载) ---
            if path == I18N_BRIDGE_PATH:
                self._serve_text("application/javascript", self.bridge_js or "console.log('[DSH-i18n] bridge empty');")
                return

            # --- locales JSON ---
            if path == I18N_ZH_PATH:
                self._serve_text("application/json; charset=utf-8", self.zh_json or "{}")
                return
            if path == I18N_EN_PATH:
                self._serve_text("application/json; charset=utf-8", self.en_json or "{}")
                return

            # 未知路径 → 404 (静默, 不影响)
            self.send_response(404)
            self.end_headers()
        except Exception:
            try:
                self.send_response(204)
                self.end_headers()
            except Exception:
                pass

    def _serve_text(self, content_type, body):
        """返回 UTF-8 编码的文本响应"""
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache, must-revalidate")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, _format, *args):
        """关闭默认访问日志 (心跳每 15 秒一次, 避免刷屏)"""
        pass


class Launcher:
    """封装所有业务逻辑, 界面与命令行模式共用"""

    def __init__(self, on_log=None):
        self.config = self.load_config()
        self.on_log = on_log or (lambda message: None)
        self.server_process = None      # 当前管理的服务进程
        self.server_stdin = None        # 服务进程的 stdin 管道 (保持打开, 防止 dsh 因 EOF 退出)
        self.server_thread = None       # 服务输出读取线程
        self._stopping_server = False   # 标记"正在主动停止", 用于区分意外退出
        self._beacon_server = None      # WebUI 心跳接收服务 (http.server 实例)
        self._last_ui_ping = None       # 最近一次收到 WebUI 心跳的时间戳 (None=从未收到)

    # ---------- 日志 ----------
    def log(self, message):
        """输出日志 (带时间戳), 交给界面显示"""
        line = "[%s] %s" % (time.strftime("%H:%M:%S"), message)
        self.on_log(line)

    # ---------- 配置 ----------
    def load_config(self):
        """读取 config.json, 不存在则使用默认配置. 同时根据 language 字段初始化 i18n translator"""
        config = dict(DEFAULT_CONFIG)
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as file_handle:
                    saved = json.load(file_handle)
                config.update(saved)
            except Exception as error:
                self.log("读取配置失败, 使用默认配置: %s" % error)
        # 根据 config 里的 language 字段初始化多语言翻译器
        lang_code = config.get("language", "zh")
        i18n.translator.switch(lang_code)
        return config

    def save_config(self):
        """保存配置到 config.json"""
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as file_handle:
                json.dump(self.config, file_handle, ensure_ascii=False, indent=2)
        except Exception as error:
            self.log("保存配置失败: %s" % error)

    # ---------- 镜像选择 ----------
    def resolve_mirror(self):
        """根据配置决定使用哪个镜像, 返回 (name, 是否自动检测)"""
        mirror = self.config.get("mirror", "auto")
        if mirror in ("cn", "official"):
            return mirror, False
        return "cn", True     # auto 默认先试国内

    # ---------- 路径查找 ----------
    def find_node_exe(self):
        """在 runtime/node 下查找便携版 node 可执行文件, 找不到返回 None。
        同时存在多个版本目录时 (升级后旧目录被占用删除失败), 优先返回版本号最高的那个,
        避免启动时又切回旧版 Node。"""
        if not os.path.isdir(NODE_DIR):
            return None
        best_node_exe = None
        best_version = None
        for entry_name in sorted(os.listdir(NODE_DIR)):
            entry_path = os.path.join(NODE_DIR, entry_name)
            if not os.path.isdir(entry_path):
                continue
            if sys.platform == "win32":
                candidate = os.path.join(entry_path, "node.exe")
            else:
                candidate = os.path.join(entry_path, "bin", "node")
            if not os.path.isfile(candidate):
                continue
            # 目录名形如 node-v24.22.1-win-x64, 取 node-v 之后、第一个 "-" 之前的版本号
            entry_version = parse_version_tuple(entry_name.replace("node-v", "").split("-")[0])
            if best_node_exe is None:
                best_node_exe = candidate
                best_version = entry_version
                continue
            if entry_version is not None and (best_version is None or entry_version > best_version):
                best_node_exe = candidate
                best_version = entry_version
        return best_node_exe

    def find_python_exe(self):
        """在 runtime/python 下查找内置便携版 python 可执行文件, 找不到返回 None
        兼容两种布局: 顶层直接是 python.exe, 或顶层有子目录(如 python/ / cpython-xxx/) 内含 python.exe"""
        if not os.path.isdir(PYTHON_DIR):
            return None
        top_exe = os.path.join(PYTHON_DIR, "python.exe")
        if os.path.isfile(top_exe):
            return top_exe
        for entry_name in sorted(os.listdir(PYTHON_DIR)):
            entry_path = os.path.join(PYTHON_DIR, entry_name)
            if os.path.isdir(entry_path):
                candidate = os.path.join(entry_path, "python.exe")
                if os.path.isfile(candidate):
                    return candidate
        return None

    def find_npm_cli(self):
        """在便携 Node 目录下查找 npm-cli.js, 找不到返回 None
        注意: Linux/Mac 的 tar.gz 里 node 在 bin/ 下、npm 在 lib/node_modules/npm;
              Windows 的 zip 里 node.exe 在顶层、npm 在 node_modules/npm,
              两者的 node 发行根目录取法不同, 需要按平台区分"""
        node_exe = self.find_node_exe()
        if node_exe is None:
            return None
        # Windows: node.exe 直接位于发行根目录, 根目录 = node.exe 所在目录
        # Linux/Mac: node 位于 bin/ 子目录, 根目录 = node.exe 上两级目录
        if sys.platform == "win32":
            node_root = os.path.dirname(node_exe)
        else:
            node_root = os.path.dirname(os.path.dirname(node_exe))
        candidates = [
            os.path.join(node_root, "lib", "node_modules", "npm", "bin", "npm-cli.js"),
            os.path.join(node_root, "node_modules", "npm", "bin", "npm-cli.js"),
        ]
        for candidate in candidates:
            if os.path.isfile(candidate):
                return candidate
        return None

    def node_bin_dir(self):
        """返回便携 Node 的 bin 目录 (用于加入 PATH 环境变量)"""
        node_exe = self.find_node_exe()
        if node_exe is None:
            return None
        return os.path.dirname(node_exe)

    def dsh_installed(self):
        """判断 dsh 是否已本地安装"""
        return os.path.isfile(os.path.join(DSH_DIR, DSH_BIN_JS))

    # ---------- 环境准备 ----------
    def prepare_python(self):
        """确保内置便携 Python 就绪, 缺失则自动下载 (供 start.bat 下次优先使用)
        返回 True 表示内置 Python 已就绪, False 表示下载失败(此时只做日志警示,
        不抛异常, 因为 dsh 服务本身由 Node 运行, 缺失内置 Python 不影响启动服务)。
        注意: 当前进程可能正由系统 Python 运行, 这里补齐的是"下次启动"用的内置解释器"""
        if self.find_python_exe() is not None:
            return True
        python_version = self.config.get("python_version", "3.10.20")
        python_release = self.config.get("python_release", "20260807")
        self.log("未检测到内置便携 Python, 开始自动下载 (版本 %s, 完整版自带 tkinter) ..."
                 % python_version)
        os.makedirs(PYTHON_DIR, exist_ok=True)
        archive_name = PYTHON_ARCHIVE_TEMPLATE.format(
            version=python_version, release=python_release)
        archive_path = os.path.join(RUNTIME_DIR, archive_name)
        # 依次尝试 国内镜像 -> GitHub 加速代理 -> 官方 (自动模式), 或仅尝试指定源。
        # 重点避坑 (2026-08-17): python 的国内源是 mirror.nju.edu.cn, 在部分机器/网络上
        # 会 SSL 握手失败 (实测 curl 退出码 35 / urllib 报 Errno 2), 而 Node/npm 的国内源
        # registry.npmmirror.com 是正常的。2026-11-12 补充: 用户反馈部分机器连 NJU 也一直
        # 失败 (0 字节/超时), 因此增加两个 GitHub 加速代理, 并**无条件**把官方 GitHub 源
        # 作为最后兜底 —— 即使 config.mirror="cn" 也要试 official, 避免"国内源失败就整体
        # 失败且无任何回退"。去重后确定源顺序。
        resolved_mirror, mirror_is_auto = self.resolve_mirror()
        if mirror_is_auto or resolved_mirror == "cn":
            source_order = ["cn", "proxy1", "proxy2", "official"]
        else:
            source_order = ["official"]
        source_order = list(dict.fromkeys(source_order))   # 去重, 保留顺序
        last_error = None
        for source in source_order:
            url = PYTHON_URL_TEMPLATE[source].format(
                release=python_release,
                archive=urllib.parse.quote(archive_name, safe=""))
            self.log("正在从 [%s] 下载便携 Python: %s" % (source, url))
            try:
                self.download_with_progress(url, archive_path)
                self.log("下载完成, 正在解压 ...")
                # python-build-standalone 的压缩包是 .tar.gz, 与 Node 的 zip 不同, 需用 tarfile
                with tarfile.open(archive_path, "r:gz") as tar_handle:
                    # Python >= 3.12 的 tarfile 才支持 filter 参数(默认 data, 防路径逃逸/净化元数据);
                    # 内置便携 Python 是 3.10 (不支持 filter), 而 start.bat 可能用系统 python 兜底。
                    # 按版本判断: 高版本显式传 filter 消除 3.14 的 DeprecationWarning, 低版本则省略,
                    # 避免在 3.10 上传 filter 报 TypeError。
                    if sys.version_info >= (3, 12):
                        tar_handle.extractall(PYTHON_DIR, filter="data")
                    else:
                        tar_handle.extractall(PYTHON_DIR)
                if os.path.exists(archive_path):
                    os.remove(archive_path)      # 清理压缩包
                python_exe = self.find_python_exe()
                if python_exe is not None:
                    self.log("内置便携 Python 就绪: %s" % python_exe)
                    return True
                raise RuntimeError("解压后未找到 python.exe")
            except Exception as error:
                last_error = error
                self.log("从 [%s] 下载失败: %s" % (source, error))
                if os.path.exists(archive_path):
                    os.remove(archive_path)
        self.log("便携 Python 自动下载失败: %s (可在 start.bat 里仍使用系统 Python, 或手动放入 runtime/python)"
                 % last_error)
        return False

    def detect_node_version(self, node_exe):
        """运行 node --version 读取实际版本号 (如 "24.22.1"), 读取失败返回 None"""
        try:
            completed = subprocess.run(
                [node_exe, "--version"],
                capture_output=True,
                text=True,
                timeout=20,
                creationflags=_SUBPROC_NO_WINDOW,
            )
        except Exception as error:
            self.log("读取 Node 版本失败: %s" % error)
            return None
        version_text = (completed.stdout or "").strip()
        if version_text.startswith("v"):
            version_text = version_text[1:]
        return version_text or None

    def cleanup_old_node_dirs(self, keep_version):
        """升级后清理 runtime/node 下其它版本的 Node 目录, 释放磁盘空间。
        只处理 node-v* 目录; 旧版本可能仍被占用 (删除失败), 此时只记日志, 不影响启动
        (find_node_exe 会优先选择版本号最高的目录)。"""
        keep_prefix = "node-v" + keep_version + "-"
        if not os.path.isdir(NODE_DIR):
            return
        for entry_name in os.listdir(NODE_DIR):
            if not entry_name.startswith("node-v"):
                continue
            if entry_name.startswith(keep_prefix):
                continue
            entry_path = os.path.join(NODE_DIR, entry_name)
            if not os.path.isdir(entry_path):
                continue
            try:
                shutil.rmtree(entry_path)
                self.log("已清理旧版 Node 目录: %s" % entry_name)
            except Exception as error:
                self.log("清理旧版 Node 目录失败 (可能被占用), 可稍后手动删除 %s: %s"
                         % (entry_name, error))

    def download_node(self, version):
        """下载并解压指定版本的便携 Node, 返回解压后的 node 可执行文件路径。
        解压目标是带版本号的子目录, 下载/解压失败不会破坏已有的可用 Node。"""
        os.makedirs(NODE_DIR, exist_ok=True)
        archive_name = "node-v%s-%s%s" % (version, NODE_PLATFORM, NODE_ARCHIVE_EXT)
        archive_path = os.path.join(NODE_DIR, archive_name)

        # 依次尝试 国内 -> 官方 (自动模式), 或仅尝试指定源
        source_order = ["cn", "official"] if self.resolve_mirror()[1] else [self.resolve_mirror()[0]]
        last_error = None
        for source in source_order:
            url = NODE_URL_TEMPLATE[source].format(
                version=version, platform=NODE_PLATFORM, ext=NODE_ARCHIVE_EXT)
            self.log("正在从 [%s] 下载 Node v%s: %s" % (source, version, url))
            try:
                self.download_with_progress(url, archive_path)
                self.log("下载完成, 正在解压 ...")
                self.extract_archive(archive_path, NODE_DIR)
                if os.path.exists(archive_path):
                    os.remove(archive_path)      # 清理压缩包
                node_exe = self.find_node_exe()
                if node_exe is None:
                    raise RuntimeError("解压后未找到 node 可执行文件")
                installed_version = self.detect_node_version(node_exe)
                if parse_version_tuple(installed_version) != parse_version_tuple(version):
                    raise RuntimeError("解压后的 Node 版本 v%s 与目标 v%s 不一致"
                                       % (installed_version, version))
                self.log("Node v%s 就绪: %s" % (installed_version, node_exe))
                return node_exe
            except Exception as error:
                last_error = error
                self.log("从 [%s] 下载失败: %s" % (source, error))
                if os.path.exists(archive_path):
                    os.remove(archive_path)

        raise RuntimeError("Node 下载失败: %s" % last_error)

    def prepare_node(self):
        """确保便携版 Node 就绪, 且版本不低于 config.node_version 与 dsh 的最低要求。
        dsh 0.2.3-alpha.2+ 的 engines 要求 Node 24.x >= 24.22.3 (26.x >= 26.13.1),
        旧绿色包里的 Node 24.22.1 / 22.x 会在启动时自动升级;
        升级失败只记日志并继续使用旧版本, 不阻断启动 (旧版 dsh 仍可运行)。"""
        node_exe = self.find_node_exe()
        configured_version_text = str(
            self.config.get("node_version", DEFAULT_CONFIG["node_version"])).strip()
        target_version_text = configured_version_text
        configured_version = parse_version_tuple(configured_version_text)
        minimum_version = parse_version_tuple(NODE_MIN_VERSION)
        # 老用户的 config.json 被更新程序保留 (不覆盖), 会一直写着 22.20.0;
        # 低于 dsh 最低要求时改用当前默认版本, 才能升级到本版本推荐的 Node。
        if configured_version is not None and minimum_version is not None \
                and configured_version < minimum_version:
            target_version_text = DEFAULT_CONFIG["node_version"]
            self.log("配置的 Node v%s 低于 dsh 要求 (>= v%s), 改用内置版本 v%s"
                     % (configured_version_text, NODE_MIN_VERSION, target_version_text))
            # 顺手把配置迁移到新版本, 避免每次启动都重复判断 (配置写盘失败只影响下次判断)
            self.config["node_version"] = target_version_text
            self.save_config()
        target_version = parse_version_tuple(target_version_text)

        if node_exe is not None:
            installed_version_text = self.detect_node_version(node_exe)
            installed_version = parse_version_tuple(installed_version_text)
            if installed_version is None or target_version is None:
                self.log("Node 已就绪: %s (版本识别失败, 跳过自动升级)" % node_exe)
                return node_exe
            if installed_version >= target_version:
                self.log("Node 已就绪: v%s (%s)" % (installed_version_text, node_exe))
                return node_exe
            self.log("内置 Node v%s 低于要求的 v%s, 开始自动升级 ..."
                     % (installed_version_text, target_version_text))
            try:
                upgraded_node_exe = self.download_node(target_version_text)
            except Exception as error:
                self.log("Node 自动升级失败, 继续使用旧版本 v%s: %s"
                         % (installed_version_text, error))
                return node_exe
            self.cleanup_old_node_dirs(target_version_text)
            return upgraded_node_exe

        self.log("未检测到便携版 Node, 开始自动下载 (版本 v%s) ..." % target_version_text)
        return self.download_node(target_version_text)

    def download_with_progress(self, url, target_path):
        """带进度提示的下载 (使用 urllib, 无第三方依赖)"""
        # 宽松 SSL 上下文, 避免个别镜像证书问题
        ssl_context = ssl.create_default_context()
        request = urllib.request.Request(url, headers={"User-Agent": "DSH-Launcher/1.0"})
        with urllib.request.urlopen(request, context=ssl_context, timeout=60) as response:
            total_size = int(response.headers.get("Content-Length", 0))
            downloaded = 0
            with open(target_path, "wb") as file_handle:
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    file_handle.write(chunk)
                    downloaded += len(chunk)
                    if total_size > 0:
                        percent = int(downloaded * 100 / total_size)
                        self.log("下载进度: %d%% (%d / %d KB)" % (
                            percent, downloaded // 1024, total_size // 1024))

    def extract_archive(self, archive_path, target_dir):
        """解压 zip 或 tar.gz 到目标目录"""
        if sys.platform == "win32":
            with zipfile.ZipFile(archive_path, "r") as zip_handle:
                zip_handle.extractall(target_dir)
        else:
            with tarfile.open(archive_path, "r:gz") as tar_handle:
                tar_handle.extractall(target_dir)

    def _stream_subprocess(self, command, cwd, env, timeout=None, log_prefix="",
                           heartbeat_interval=None):
        """以"实时逐行输出"方式运行子进程, 避免长时间无提示被误认为卡死.

        相比 subprocess.run 的一次性捕获 (装完才显示最后几行), 本方法在子进程
        运行时逐行把输出打到日志 (GUI 日志框 / 命令行终端), 让 npm/pnpm 安装
        与插件命令执行的进度实时可见, 也便于确认进程没有卡住或报错。
        返回 (退出码, 完整输出文本);
        timeout 超时则终止进程并抛 subprocess.TimeoutExpired (与 subprocess.run 一致)。
        log_prefix: 每行日志前附加的来源前缀, 如 "npm: " / "plugin: "。

        heartbeat_interval: 可选, 秒数 (如 15)。某些阶段子进程长时间只做本地 I/O
        (如 npm 抓完元数据后的 reify/安装链接阶段, http 日志级别没有任何网络请求
        输出), 日志会长时间静默、看着像卡死。开启后, 只要子进程仍在运行、且太久
        没有新输出, 就由本方法定时打一条"已运行 N 秒, 仍在执行"的心跳日志, 让用户
        确认没有卡住。默认 None = 不开启。
        """
        process = subprocess.Popen(
            command, cwd=cwd, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            creationflags=_SUBPROC_NO_WINDOW)
        collected_lines = []
        read_errors = []
        started_time = time.time()
        last_output_time = [started_time]
        alive_flag = [True]

        def read_output():
            """后台线程持续读取子进程输出: 逐行写日志并收集, 防止管道写满阻塞"""
            try:
                for line in process.stdout:
                    text = line.rstrip("\r\n")
                    if text.strip():
                        collected_lines.append(text)
                        self.log("%s%s" % (log_prefix, text))
                        last_output_time[0] = time.time()
            except Exception as error:
                read_errors.append(error)

        def heartbeat():
            """子进程仍在运行但长时间无新输出时, 定时打心跳, 避免被误判为卡死"""
            if not heartbeat_interval or heartbeat_interval <= 0:
                return
            while alive_flag[0] and process.poll() is None:
                time.sleep(max(1.0, float(heartbeat_interval)))
                if not alive_flag[0] or process.poll() is not None:
                    break
                # 仅在"确实静默超过间隔"时才打一条, 正常有输出时不打扰
                if time.time() - last_output_time[0] >= heartbeat_interval:
                    self.log("%s[进度] 已运行 %d 秒, 命令仍在执行 (暂无新输出, 请继续等待) ..."
                             % (log_prefix, int(time.time() - started_time)))
                    last_output_time[0] = time.time()   # 重置, 避免每轮重复刷屏

        reader_thread = threading.Thread(target=read_output, daemon=True)
        reader_thread.start()
        if heartbeat_interval and heartbeat_interval > 0:
            heartbeat_thread = threading.Thread(target=heartbeat, daemon=True)
            heartbeat_thread.start()
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise
        finally:
            alive_flag[0] = False   # 结束心跳线程
        # 极少数情况: 子进程派生的孙进程仍持有输出管道句柄, 导致管道未到 EOF,
        # 读取线程会一直阻塞; 这里限时等待, 不阻塞主流程 (输出内容已完整收集)。
        reader_thread.join(timeout=5)
        return process.returncode, "\n".join(collected_lines)

    def install_dsh(self, package_spec=None):
        """执行 dsh 的 npm 安装 (仅负责安装, 不判断是否已存在)
        package_spec: 默认为 self.config["dsh_package"] (即装 latest);
                     可传 "@deepseek-ai/dsh@<版本>" 或 "@deepseek-ai/dsh@next" 指定版本/标签。
        返回 True 表示安装成功; 供 prepare_dsh 首次安装与 update_dsh 更新时复用"""
        if package_spec is None:
            package_spec = self.config["dsh_package"]
        self.log("开始安装 %s ..." % package_spec)
        os.makedirs(DSH_DIR, exist_ok=True)
        self.ensure_runtime_dirs()

        # 优先用便携 Node 自带的 npm; 否则退回系统 node/npm
        npm_cli = self.find_npm_cli()
        node_exe = self.find_node_exe()
        # 通用安装参数: 所有缓存/配置都落在本地 runtime, 不写用户主目录
        install_options = [
            "--prefix", DSH_DIR,
            "--cache", NPM_CACHE_DIR,
            "--userconfig", NPM_USER_CONFIG,
            "--no-audit", "--no-fund",
            # 关键: 我们以"管道方式"运行 npm (非 TTY)。此时 npm 默认日志级别的下载
            # 过程输出会被抑制, 装完才丢一行汇总, 导致安装期间日志框毫无动静、像卡死。
            # http 级别会让每个包的 HTTP 下载完成时实时吐一行, 让进度可见; 又不会像
            # verbose 那样刷爆日志框/拖卡 GUI (下载并行, 每秒约几行, 平滑可控)。
            "--loglevel=http",
        ]
        # 组装一条 npm install 命令的小辅助 (registry 传 None 表示不带 --registry 参数)
        def build_install_command(registry=None):
            registry_args = ["--registry=%s" % registry] if registry else []
            if npm_cli is not None and node_exe is not None:
                self.log("使用便携 Node 自带的 npm 进行安装")
                return [node_exe, npm_cli, "install"] + install_options + registry_args + [package_spec]
            self.log("使用系统 npm 进行安装 (请确保已安装 Node.js)")
            return ["npm", "install"] + install_options + registry_args + [package_spec]

        # 根据镜像配置选择主源注册表 (cn=npmmirror / official=npmjs; auto 默认国内)。
        # auto 模式同样固定到主源, 保证走的源确定、且能对"国内镜像滞后"做官方源兜底
        # (与 Python 下载路径"国内源失败就到官方源, 绝不整体失败"同一理念)。
        mirror, _is_auto = self.resolve_mirror()
        primary_registry = NPM_REGISTRY[mirror]
        self.log("使用镜像源: %s" % primary_registry)
        command = build_install_command(primary_registry)

        env = self.build_env()
        self.log("正在安装 dsh (首次安装可能需要几分钟, 请耐心等待; npm 输出会实时显示, 请留意进度) ...")
        return_code, output_text = self._stream_subprocess(
            command, cwd=DSH_DIR, env=env, log_prefix="npm: ",
            # 60s 空闲心跳: npm 抓完元数据后的 reify/安装链接阶段是纯本地 I/O,
            # http 日志无网络输出会长时间静默, 心跳可让用户确认没卡死 (@see 需求 #59)。
            # 默认 60 秒一次即可, 太频繁会刷屏 (2026-08-20 用户: 15s 改 60s)。
            heartbeat_interval=60)

        # ---- 国内镜像滞后兜底 (2026-09-09, 优化源问题) ----
        # 若主源是 cn 且报"版本不存在 / 域名解析失败"类错误 (ETARGET / E404 /
        # ENOTFOUND / No matching version), 大概率是 npmmirror 未同步到目标 alpha
        # (prerelease 走得快, 镜像常滞后, 实测 0.1.5-alpha.2 就缺 dsh-base 版本),
        # 自动切官方源 https://registry.npmjs.org 重试一次, 再把失败抛给用户。
        need_fallback = (
            return_code != 0
            and primary_registry != NPM_REGISTRY["official"]
            and any(marker in output_text for marker in (
                "ETARGET", "E404", "ENOTFOUND", "No matching version")))
        if need_fallback:
            self.log("[提示] 主源 %s 未找到目标版本 (疑似镜像未同步, 改用官方源重试一次)" % primary_registry)
            command = build_install_command(NPM_REGISTRY["official"])
            return_code, output_text = self._stream_subprocess(
                command, cwd=DSH_DIR, env=env, log_prefix="npm: ", heartbeat_interval=60)

        if return_code != 0 or not self.dsh_installed():
            raise RuntimeError("dsh 安装失败, 请检查网络后重试 (详见上方 npm 输出)")

        self.log("dsh 安装成功 (版本: %s)" % self.dsh_version())
        # 统一重打全部官方文件补丁: dsh 重装会还原 node_modules 内文件, 补丁必须重打。
        # 7 个补丁各自幂等, 调用序列与说明见 _apply_all_patches。
        lan_api_patched = self._apply_all_patches()
        # Origin 兼容补丁 (Chrome 150+ 无端口 Origin 会让 /api 全 403) 失败时给出醒目提示,
        # 不让用户"装上才发现用不了" (2026-08-17, 避坑 #56)。
        if not lan_api_patched:
            self.log(i18n.t('warn.lan_api_not_patched'))
        return True

    def prepare_dsh(self, force=False, package_spec=None):
        """确保 dsh 已本地安装, 缺失则自动 npm install
        参数 force: True 时即使已安装也强制重装 (用于「更新」场景)
        参数 package_spec: 传给 install_dsh 的包规格 (默认 None 装 latest)"""
        if not force and self.dsh_installed():
            self.log("dsh 已就绪: %s" % os.path.join(DSH_DIR, DSH_BIN_JS))
            return True
        if force:
            self.log("检测到强制更新, 开始重装 dsh ...")
        else:
            self.log("未检测到 dsh, 开始自动安装 %s ..." % self.config["dsh_package"])
        return self.install_dsh(package_spec=package_spec)

    def dsh_latest_version(self):
        """查询 npm 上 @deepseek-ai/dsh 的 latest 标签版本号 (只读, 不改动本地)。
        用 dsh_npm_registry_json() 直接 HTTP GET, 比 node 子进程更轻更快。
        查询失败返回 None。"""
        registry_data = self.dsh_npm_registry_json()
        if not registry_data:
            return None
        latest = (registry_data.get("dist-tags") or {}).get("latest")
        if latest:
            self.log("npm 上最新版本 (latest): %s" % latest)
        else:
            self.log("npm registry 未找到 latest 标签")
        return latest

    def dsh_dist_tags(self):
        """查询 npm 上 @deepseek-ai/dsh 的 latest / next 两个 dist-tag, 同时带发布时间。
        返回 dict: {"latest": {"version": str, "published_at": "YYYY-MM-DD HH:MM"},
                    "next":   {"version": str, "published_at": "YYYY-MM-DD HH:MM"}};
        整体失败返回 None。(官方发布策略: 一般正式在 latest, 预发布在 next)"""
        registry_data = self.dsh_npm_registry_json()
        if not registry_data:
            return None
        tags = registry_data.get("dist-tags") or {}
        time_map = registry_data.get("time") or {}
        result = {}
        for tag_name in ("latest", "next"):
            version = tags.get(tag_name)
            if not version:
                continue
            published_iso = time_map.get(version, "")
            published_at = published_iso.replace("T", " ")[:16] if published_iso else ""
            result[tag_name] = {
                "version": version,
                "published_at": published_at,
            }
        self.log("npm dist-tags: latest=%s next=%s"
                 % (result.get("latest", {}).get("version"),
                    result.get("next", {}).get("version")))
        return result

    def dsh_npm_registry_json(self):
        """直接 HTTP GET npm registry JSON (不走 node 子进程, 更轻更快)。
        返回完整 dict (含 dist-tags / versions / time 等) 或 None。
        用于 dsh_dist_tags / dsh_npm_versions / dsh_latest_version 复用。
        自动跟随镜像配置 (auto 模式下走 cn 镜像, 官方源兜底)。"""
        package_name = self.config["dsh_package"]
        mirror, _is_auto = self.resolve_mirror()
        registry_root = NPM_REGISTRY[mirror]
        url = "%s/%s" % (registry_root, package_name)
        fallback_url = NPM_REGISTRY["official"] + "/" + package_name \
            if mirror != "official" else None
        last_error = None
        for try_url in (url, fallback_url):
            if not try_url:
                continue
            try:
                self.log("正在查询 npm registry: %s" % try_url)
                request = urllib.request.Request(
                    try_url,
                    headers={"User-Agent": "DSH-Launcher/%s" % GREEN_VERSION})
                with urllib.request.urlopen(request, timeout=30) as response:
                    data = json.loads(response.read().decode("utf-8"))
                if data.get("dist-tags") or data.get("time"):
                    return data
                self.log("npm registry 返回数据缺少 dist-tags/time, 尝试下一个源")
            except Exception as error:
                last_error = error
                self.log("npm registry 查询失败 [%s]: %s" % (try_url, error))
        self.log("npm registry 查询全部失败: %s" % last_error)
        return None

    def _dsh_tag_to_version(self, tag_name):
        """把官方 GitHub release tag 解析成版本号 (动态, 不写死标签)。
        兼容形态: dsh-v0.1.2-alpha.1 / v0.1.2-alpha.1 / 0.1.2-alpha.1;
        解析不出合法版本号返回 None (如 release 名字非版本形态)"""
        tag = (tag_name or "").strip()
        if not tag:
            return None
        lowered = tag.lower()
        if lowered.startswith("dsh-v"):
            tag = tag[5:]
        elif lowered.startswith("dsh"):
            tag = tag[3:]
        if tag.startswith("v"):
            tag = tag[1:]
        if not tag or not re.match(r"^[\w.+-]+$", tag):
            return None
        return tag

    def dsh_github_releases(self, max_pages=5):
        """动态拉取官方 GitHub Releases 的**所有 tag** (分页, 不写死 latest/next)。
        官方发布策略: 正式/预发布都发在 GitHub Releases (tag 形如 dsh-v<version>),
        但**不一定同步发布到 npm** —— 本函数只负责列出所有 tag 及其发布说明,
        该版本是否已在 npm 可安装由 dsh_npm_versions() 另行判断。
        返回 list[dict] (按发布时间倒序, 最新在前):
        [{version, tag_name, prerelease, published_at, body}, ...];
        整体失败 (网络/解析) 返回 None"""
        owner = "deepseek-ai"
        repo = "deepseek-harness"
        all_releases = []
        page = 1
        try:
            while page <= max_pages:
                api_url = ("https://api.github.com/repos/%s/%s/releases"
                           "?per_page=100&page=%d" % (owner, repo, page))
                request = urllib.request.Request(
                    api_url, headers={"User-Agent": "DSH-Launcher/%s" % GREEN_VERSION})
                with urllib.request.urlopen(request, timeout=25) as response:
                    batch = json.loads(response.read().decode("utf-8"))
                if not batch:
                    break
                all_releases.extend(batch)
                if len(batch) < 100:
                    break
                page += 1
        except Exception as error:
            self.log("GitHub Releases 拉取失败: %s" % error)
            return None
        results = []
        for release in all_releases:
            tag_name = release.get("tag_name") or ""
            version = self._dsh_tag_to_version(tag_name)
            if not version:
                continue
            body = (release.get("body") or "").strip()
            max_len = 4000
            if len(body) > max_len:
                body = body[:max_len] + "\n...(发布说明过长已省略)"
            results.append({
                "version": version,
                "tag_name": tag_name,
                "prerelease": bool(release.get("prerelease")),
                "published_at": (release.get("published_at") or "").replace("T", " ")[:16],
                "body": body,
            })
        self.log("GitHub Releases 动态检测到 %d 个 tag, 最新: %s"
                 % (len(results), results[0]["version"] if results else "无"))
        return results

    def dsh_npm_versions(self):
        """查询 npm 上 @deepseek-ai/dsh 的**全部已发布版本 + 发布时间**。
        用 dsh_npm_registry_json() 一次拿到 dist-tags/versions/time,
        比起 node 子进程跑 npm view 更轻更快。
        返回 dict: {version_str: "YYYY-MM-DD HH:MM"} (只含真实版本号, 不含 modified);
        失败返回 None。调用方用 version in result 即可判断可安装,
        result.get(version) 可拿发布时间。"""
        registry_data = self.dsh_npm_registry_json()
        if not registry_data:
            return None
        time_map = registry_data.get("time") or {}
        result = {}
        # "time" 字段里除了各版本号, 还有 modified (包最后更新) 与 created (首次发布) 两个特殊 key
        for skip_key in ("modified", "created"):
            time_map.pop(skip_key, None)
        for version_key, iso_ts in time_map.items():
            if not isinstance(version_key, str) or not version_key.strip():
                continue
            published_at = iso_ts.replace("T", " ")[:16] if iso_ts else ""
            result[version_key] = published_at
        latest = sorted(result.keys())[-1] if result else "无"
        self.log("npm 已发布版本 %d 个, 最新: %s" % (len(result), latest))
        return result

    def dsh_version_notes(self, version):
        """获取 @deepseek-ai/dsh@<version> 的更新说明, 供「确认升级」对话框展示
        (需求 #57)。
        官方在 GitHub Releases 发布每个版本并带发布说明 (release note body,
        tag 形如 dsh-v0.1.0-rc.X), 这是**更新描述的正确来源**; 而 npm readme 为空。
        因此: 1) 优先从 GitHub Releases 拉该版本的发布说明;
        2) 网络失败时才回退到 npm registry 元数据拼装 (描述/发布时间/主页)。
        返回 str; 两个来源均失败返回 None"""
        package_name = self.config["dsh_package"]
        self.log("正在获取 %s@%s 的更新说明 ..." % (package_name, version))

        # 1) 优先: GitHub Releases 的发布说明 (官方带 body)
        github_notes = self.dsh_version_notes_from_github(version)
        if github_notes:
            return github_notes
        self.log("GitHub 未取到 %s 的发布说明, 回退 npm 元数据" % version)

        # 2) 回退: npm registry 元数据拼装
        mirror, _is_auto = self.resolve_mirror()
        registry_root = NPM_REGISTRY[mirror]
        metadata_url = "%s/%s" % (registry_root, package_name)
        try:
            request = urllib.request.Request(
                metadata_url, headers={"User-Agent": "DSH-Launcher/%s" % GREEN_VERSION})
            with urllib.request.urlopen(request, timeout=30) as response:
                data = json.loads(response.read().decode("utf-8"))
        except Exception as error:
            self.log("获取版本元数据失败: %s" % error)
            return None
        description = data.get("description") or ""
        homepage = data.get("homepage") or ""
        publish_time = (data.get("time") or {}).get(version) or ""
        readme = data.get("readme") or ""
        lines = []
        if description:
            lines.append("描述: %s" % description)
        if publish_time:
            lines.append("发布时间: %s" % publish_time)
        if homepage:
            lines.append("主页: %s" % homepage)
        if readme:
            lines.append("说明:")
            max_len = 2000
            if len(readme) > max_len:
                readme = readme[:max_len] + "\n...(README 过长已省略)"
            lines.append(readme)
        else:
            lines.append("(未能获取该版本的发布说明, 可到主页查看官方文档。)")
        return "\n".join(lines)

    def dsh_version_notes_from_github(self, version):
        """从官方 GitHub Releases 读取指定版本 (tag 形如 dsh-v<version>) 的
        发布说明 (release body)。批量拉最近 Releases 再按 tag/name 匹配 version,
        避免硬编码 tag 前缀导致误判; 返回 str 或 None (含无权限/网络失败)"""
        owner = "deepseek-ai"
        repo = "deepseek-harness"
        api_url = ("https://api.github.com/repos/%s/%s/releases?per_page=30"
                   % (owner, repo))
        try:
            request = urllib.request.Request(
                api_url, headers={"User-Agent": "DSH-Launcher/%s" % GREEN_VERSION})
            with urllib.request.urlopen(request, timeout=25) as response:
                releases = json.loads(response.read().decode("utf-8"))
        except Exception as error:
            self.log("GitHub Releases 访问失败: %s" % error)
            return None
        target = version.lstrip("v")
        for release in releases:
            tag = self._dsh_tag_to_version(release.get("tag_name") or "")
            name = (release.get("name") or "").lstrip("v")
            if target in (tag, name):
                body = release.get("body") or ""
                if not body.strip():
                    self.log("版本 %s 的 GitHub Release body 为空" % version)
                    return None
                # 发布说明只取前段, 避免弹窗过长
                max_len = 6000
                if len(body) > max_len:
                    body = body[:max_len] + "\n...(正文过长已省略)"
                return body.strip()
        self.log("GitHub Releases 中未找到版本 %s" % version)
        return None

    def backup_dsh(self):
        """把当前已安装的 dsh 目录备份到统一备份目录 BACKUP_DIR/dsh-<版本> 下
        (不再散落在 runtime 根目录, 便于集中管理/一键清理)。
        返回备份目录绝对路径; 若当前未安装 dsh 返回 None"""
        if not self.dsh_installed():
            return None
        version = self.dsh_version()
        os.makedirs(BACKUP_DIR, exist_ok=True)
        backup_dir = os.path.join(BACKUP_DIR, "dsh-%s" % version)
        if os.path.exists(backup_dir):
            backup_dir = os.path.join(
                BACKUP_DIR, "dsh-%s-%s" % (version,
                                           time.strftime("%Y%m%d%H%M%S")))
        self.log("正在备份旧版本 dsh (%s) ..." % version)
        try:
            shutil.copytree(DSH_DIR, backup_dir)
            self.log("备份完成: %s" % backup_dir)
            return backup_dir
        except Exception as error:
            self.log("备份失败: %s" % error)
            return None

    def update_dsh(self, target_version=None):
        """更新 dsh 到目标版本: 按配置先备份旧版 (默认开启), 再强制重装指定版本
        target_version: None 时装 latest (与旧行为一致); 否则装 target_version 对应版本。
        返回更新后的版本号; 失败抛出异常"""
        if target_version is None:
            latest = self.dsh_latest_version()
            if latest is None:
                raise RuntimeError("无法获取最新版本号, 更新已取消")
            package_spec = self.config["dsh_package"]
            self.log("当前版本: %s, 将更新到 latest: %s"
                     % (self.dsh_version(), latest))
        else:
            package_spec = "%s@%s" % (self.config["dsh_package"], target_version)
            self.log("当前版本: %s, 将更新到指定版本: %s"
                     % (self.dsh_version(), target_version))
        # 升级前自动备份 (可在「常规设置」关闭)。
        # 开启时: 备份失败会取消更新, 避免无备份状态下覆盖导致无法回退;
        # 关闭时: 直接覆盖安装, 出问题将无法回退旧版 (由用户自行承担)。
        auto_backup = bool(self.config.get("auto_backup_on_dsh_upgrade", True))
        backup_dir = None
        if auto_backup:
            backup_dir = self.backup_dsh()
            if backup_dir is None:
                raise RuntimeError(
                    "备份旧版本失败, 已取消更新 (避免数据丢失)。"
                    "如确认不需要备份, 可在「常规设置」取消勾选"
                    "「升级 DSH 前自动备份」后重试")
        else:
            self.log("[提示] 已关闭升级前自动备份, 直接覆盖安装 (出问题将无法回退旧版)")
        # 备份完成 (或已关闭备份) 后, 强制重装目标版本 (prepare_dsh 的 force 会跳过已存在检查)
        if not self.prepare_dsh(force=True, package_spec=package_spec):
            raise RuntimeError("dsh 重装失败, 更新已取消")
        # ---- 升级后自愈 (2026-08-31, 需求): 新核心可能与旧插件/依赖不兼容, 自动修复 ----
        # 先清理不兼容 bundle, 再补齐/同步依赖, 最后重建依赖树并冒烟验证启动;
        # 任一步失败只记警告, 不阻断"更新已成功"的返回 (用户仍可手动重启服务排查)。
        try:
            self._heal_after_core_upgrade()
        except Exception as error:
            self.log("[警告] dsh 升级后自愈失败 (可手动重启服务或重新安装环境): %s" % error)
        self.log("更新完成, 当前版本: %s" % self.dsh_version())
        if backup_dir is not None:
            self.log("旧版本备份在: %s (可手动删除)" % backup_dir)
        return self.dsh_version()

    # ---------- 升级后自愈 (dsh 核心升级 -> profile 依赖/插件兼容性自动修复) ----------
    # 背景: dsh 升级后旧插件可能与新版核心不兼容 (模块导出被删、peer 依赖因
    # pnpm-workspace.yaml 的 autoInstallPeers: false 未自动安装等), 任一关键插件
    # 加载失败会让整个插件树起不来 (2026-08-31 实测 0.1.2-alpha.2, 见 DEV_NOTES 避坑 45)。
    # 以下是根治项: update_dsh 成功后自动走一遍"移除不兼容 -> 修复依赖 -> 重建 -> 冒烟验证"。
    def _heal_after_core_upgrade(self, profile=DEFAULT_PROFILE):
        """dsh 核心升级后的整体自愈流程 (按顺序执行):
        1) _remove_incompatible_bundles   移除已知黑名单/历史启动日志定位到的不兼容 bundle;
        2) _heal_profile_dependencies     补齐宿主核心的 peer 依赖 + 把插件声明的核心依赖
                                          同步到宿主已装版本;
        3) _rebuild_dependency_tree       用便携 pnpm 强制重建 profile 依赖树 (联网下载);
        4) _smoke_verify_core_upgrade     独立子进程冒烟启动验证; 起不来则从日志定位不兼容
                                          bundle 移除后重建重试 (最多 2 轮)。
        异常语义: 步骤 3 (依赖树重建) 失败会直接抛异常 (3 失败则 4 已无意义)。步骤 1/2/4
        的异常保护均只是局部的 (读日志 / 文件读写 / 单轮验证各自 try), 并非整体兜底 ——
        它们抛出未预期异常时会中断自愈流程并上抛给调用方。"""
        self.log("--- dsh 升级后自愈开始 (profile: %s) ---" % profile)
        removed = self._remove_incompatible_bundles(profile)
        if removed:
            self.log("已自动移除与新版核心不兼容的 bundle: %s" % ", ".join(removed))
        changed = self._heal_profile_dependencies(profile)
        if changed:
            self.log("已把 profile 及其插件依赖同步到新版核心 (需重建依赖树生效)")
        # 无论是否有改动都强制重建一次, 保证 node_modules 与新版核心完全一致
        self._rebuild_dependency_tree(profile)
        boot_ok = self._smoke_verify_core_upgrade(profile)
        if boot_ok:
            self.log("--- dsh 升级后自愈完成: 冒烟启动验证通过 ---")
        else:
            self.log("[警告] 升级后冒烟启动仍失败, 请查看 %s 日志或点击「重新安装环境」手动修复"
                     % LOG_FILE)

    def _host_core_versions(self):
        """扫描宿主核心 runtime/dsh/node_modules 下已安装包的版本, 返回 {包名: 版本}。
        同时覆盖 @deepseek-ai 作用域包与顶层非作用域包 (如 dsh-invariants)。
        供自愈逻辑把 profile 及其插件依赖同步到新版核心的版本。"""
        version_map = {}
        modules_root = os.path.join(DSH_DIR, "node_modules")
        if not os.path.isdir(modules_root):
            return version_map
        # 非作用域包 (顶层目录本身就是一个包)
        for entry_name in os.listdir(modules_root):
            if entry_name.startswith("@"):
                continue
            package_json = os.path.join(modules_root, entry_name, "package.json")
            if os.path.isfile(package_json):
                try:
                    with open(package_json, "r", encoding="utf-8") as file_handle:
                        manifest = json.load(file_handle)
                    version_map[entry_name] = manifest.get("version", "")
                except Exception:
                    continue
        # 作用域包 @deepseek-ai/*
        scoped_root = os.path.join(modules_root, "@deepseek-ai")
        if os.path.isdir(scoped_root):
            for entry_name in os.listdir(scoped_root):
                package_json = os.path.join(scoped_root, entry_name, "package.json")
                if os.path.isfile(package_json):
                    try:
                        with open(package_json, "r", encoding="utf-8") as file_handle:
                            manifest = json.load(file_handle)
                        version_map["@deepseek-ai/%s" % entry_name] = manifest.get("version", "")
                    except Exception:
                        continue
        return version_map

    def _host_peer_dependencies(self):
        """收集宿主核心需要 profile 补装的 peerDependencies 包名集合。
        只收集「宿主核心所有 @deepseek-ai 包都依赖、且宿主自身无法闭环提供」的 peer。
        排除规则:
        1) peer 本身也是 @deepseek-ai/* — runtime 内部 peer 互相引用, 由 runtime 自己
           闭环解决, 不应泄漏到 profile (这是之前 package.json 被污染的根因之一);
        2) peer 在宿主 node_modules 里已存在 — runtime 自己能解决;
        3) peer 在宿主 dependencies / bundledDependencies 里声明 — runtime 自己装了。
        这些情况下 profile 都不需要管。"""
        peer_names = set()
        scoped_root = os.path.join(DSH_DIR, "node_modules", "@deepseek-ai")
        runtime_modules_root = os.path.join(DSH_DIR, "node_modules")
        if not os.path.isdir(scoped_root):
            return peer_names
        # 先扫 runtime node_modules 里实际存在的包 (含作用域和非作用域)
        runtime_present = set()
        if os.path.isdir(runtime_modules_root):
            for entry_name in os.listdir(runtime_modules_root):
                runtime_present.add(entry_name)
        for entry_name in os.listdir(scoped_root):
            package_json = os.path.join(scoped_root, entry_name, "package.json")
            if not os.path.isfile(package_json):
                continue
            try:
                with open(package_json, "r", encoding="utf-8") as file_handle:
                    manifest = json.load(file_handle)
            except Exception:
                continue
            peers = manifest.get("peerDependencies") or {}
            for peer_name in peers:
                # 过滤规则 1: peer 是 @deepseek-ai/* — runtime 内部闭环, 跳过
                if peer_name.startswith("@deepseek-ai/"):
                    continue
                # 过滤规则 2: peer 在 runtime node_modules 里已存在 — runtime 自己解决
                if peer_name in runtime_present:
                    continue
                # 通过所有过滤, 这才是 profile 需要补的
                peer_names.add(peer_name)
        return peer_names

    @staticmethod
    def _strip_version_spec(spec):
        """去掉依赖版本说明里的范围操作符 (^ ~ > < = 及空格), 返回裸版本号。
        仅用于自愈时判断"声明的版本是否与宿主版本一致", 不参与真实解析。"""
        return re.sub(r"[^0-9A-Za-z.+-]", "", str(spec or "").strip())

    def _sync_manifest_core_deps(self, manifest, version_map, package_label, quiet=False):
        """把单个 package.json 里 dependencies 的 @deepseek-ai/* (及 dsh-invariants 等核心)
        依赖同步到宿主已装版本。声明版本与宿主一致时跳过; 不一致则改写成宿主精确版本。
        返回是否发生了改动。package_label 仅用于日志描述。
        quiet=True 时只做归一化不写日志 (给"比较两侧清单是否等价"用, 避免刷日志)。

        2026-11-04 (dsh 0.2.2-rc.1 适配): **peerDependencies 不再同步**。原因:
          - 宿主 dsh 系列是 prerelease 版本 (0.2.1-rc.5 / 0.2.2-rc.1 ...), semver
            规定 "带 prerelease 的版本只在范围里出现同一 major.minor.patch 的
            prerelease 比较器时才满足" —— 也就是说 `>=0.2.1-rc.5 <0.3.0`、`^0.2.1-rc.5`
            这些范围**都不能**匹配下一个 `0.2.2-rc.1`, 任何"诚实写范围"的写法都会被判不满足;
          - 若这里继续把 peer 改写为宿主精确版本, 插件源码会被永久钉死在当前宿主版本,
            宿主一升级就触发 ERESOLVE / 安装失败, 而且本函数会把我们改回的范围又覆盖成
            精确版本 (等于白改)。
          - 结论: 插件 peer 统一写 `"*"` (cordis/schemastery 这类有正式版的依赖写 `^x.y.z`),
            版本兼容交给宿主运行时; 这里只同步 dependencies (npm/pnpm 真实解析的字段)。"""
        changed = False
        for section_name in ("dependencies",):
            dependencies = manifest.get(section_name) or {}
            for package_name in list(dependencies.keys()):
                if package_name not in version_map:
                    continue
                host_version = version_map[package_name]
                if not host_version:
                    continue
                declared_spec = dependencies[package_name]
                if self._strip_version_spec(declared_spec) == self._strip_version_spec(host_version):
                    continue
                dependencies[package_name] = host_version
                if not quiet:
                    self.log("同步 %s 的核心依赖 %s: %s -> %s"
                             % (package_label, package_name, declared_spec, host_version))
                changed = True
        return changed

    def _clean_profile_manifest(self, profile=DEFAULT_PROFILE):
        """清洗 profile package.json 里被污染的依赖 (防线):
        自愈逻辑的副作用: runtime 内部的 @deepseek-ai/* 包被错误地写入 profile 的
        dependencies, 导致 package.json 膨胀到 100+ 个依赖 (96 个都是不该在这的
        内部包)。本方法在其他自愈步骤之前执行, 把污染依赖删掉, 只保留真正的
        本地插件 (file:) 和用户主动通过 pnpm add 安装的外部插件。
        删除判定 (同时满足):
        1) 名字是黑名单前缀 (@deepseek-ai/* / cordis* / schemastery / node-addon*)
           或 是 dsh-* 前缀的顶层包 (runtime 的 dsh-xxx 内部模块, 不是插件);
        2) 不是 file: 本地插件 (本地插件在 plugins/ 目录下, 以 file: 协议声明)。
        其他名字不在这个黑名单里的依赖 (如 dsh-ollama, dsh-archive-purge 等) 一律保留,
        即使它们碰巧也在 runtime 里有同名——因为可能是用户装了不同版本的。"""
        manifest = self.read_profile_manifest(profile)
        if manifest is None:
            return False
        dependencies = manifest.get("dependencies") or {}
        if not dependencies:
            return False
        version_map = self._host_core_versions()
        removed_packages = []
        for package_name in list(dependencies.keys()):
            spec = str(dependencies[package_name] or "")
            # file: 本地插件永远保留
            if spec.startswith("file:"):
                continue
            # 清洗判定: 属于黑名单前缀之一
            # 对于 dsh-* 非 scoped 顶层包, 还要额外检查:
            #   runtime 里是否有对应的 scoped 版 (@deepseek-ai/dsh-*)
            #   或 version_map 里有精确名
            is_runtime_internal = (
                package_name.startswith("@deepseek-ai/")
                or package_name.startswith("cordis")
                or package_name.startswith("schemastery")
                or package_name.startswith("node-addon-")
                or (
                    package_name.startswith("dsh-")
                    and (
                        package_name in version_map
                        or "@deepseek-ai/%s" % package_name in version_map
                    )
                )
            )
            if not is_runtime_internal:
                continue
            del dependencies[package_name]
            removed_packages.append(package_name)
        if removed_packages:
            self.log("[清洗] 发现并移除 %d 个被污染的 runtime 内部依赖: %s"
                     % (len(removed_packages), ", ".join(removed_packages[:10])
                        + (" ..." if len(removed_packages) > 10 else "")))
            self.write_profile_manifest(profile, manifest)
            return True
        return False

    def _heal_profile_dependencies(self, profile=DEFAULT_PROFILE):
        """升级 dsh 后自动修复 profile 依赖 (自愈第二步):
        0) 先清洗 package.json 里被污染的 runtime 内部依赖 (防线, 必须最先执行);
        1) 补充宿主核心声明的 peer 依赖到 profile 的 dependencies (autoInstallPeers: false
           下 pnpm 不会自动装, 缺了会导致插件 import 宿主核心时报 not in cache);
        2) 把 profile 自身及 file: 本地插件 package.json 里的 @deepseek-ai/* 核心依赖
           同步到宿主已装版本 (避免插件钉在旧版核心上导致模块导出不匹配)。
        返回是否发生了改动 (改动后调用方需重建依赖树)。"""
        # ---- 0) 先清洗污染的 runtime 内部依赖 ----
        # 这是最关键的防线: 如果 package.json 已被污染 (96 个 @deepseek-ai/* 内部包),
        # 必须在做任何"补 peer"之前先清掉, 否则补 peer 会叠加在污染之上越补越多。
        self._clean_profile_manifest(profile)
        manifest = self.read_profile_manifest(profile)
        if manifest is None:
            self.log("[自愈] 未找到 profile 配置, 跳过依赖修复: %s" % profile)
            return False
        version_map = self._host_core_versions()
        changed = False
        # 1) 补 peer 依赖: 宿主核心声明了、但 profile 没显式声明的, 一律补成宿主精确版本
        dependencies = manifest.setdefault("dependencies", {})
        for peer_name in self._host_peer_dependencies():
            if peer_name in dependencies:
                continue
            if peer_name not in version_map:
                continue
            dependencies[peer_name] = version_map[peer_name]
            self.log("补充缺失的 peer 依赖 %s: %s (宿主核心自动安装依赖链)"
                     % (peer_name, version_map[peer_name]))
            changed = True
        # 2) 同步 profile 自身的核心依赖版本到宿主
        if self._sync_manifest_core_deps(manifest, version_map, "profile %s" % profile):
            changed = True
        # 3) 同步 file: 本地插件声明的核心依赖版本到宿主
        for package_spec in list(dependencies.values()):
            plugin_dir = self._resolve_file_dependency_dir(package_spec)
            if plugin_dir is None:
                continue
            plugin_package_json = os.path.join(plugin_dir, "package.json")
            if not os.path.isfile(plugin_package_json):
                continue
            try:
                with open(plugin_package_json, "r", encoding="utf-8") as file_handle:
                    plugin_manifest = json.load(file_handle)
            except Exception as error:
                self.log("[自愈] 读取插件配置失败, 跳过: %s (%s)" % (plugin_dir, error))
                continue
            plugin_name = plugin_manifest.get("name") or os.path.basename(plugin_dir)
            if self._sync_manifest_core_deps(plugin_manifest, version_map, "插件 %s" % plugin_name):
                changed = True
                try:
                    with open(plugin_package_json, "w", encoding="utf-8") as file_handle:
                        json.dump(plugin_manifest, file_handle, ensure_ascii=False, indent=2)
                        file_handle.write("\n")
                except Exception as error:
                    self.log("[自愈] 写回插件配置失败: %s (%s)" % (plugin_dir, error))
        if changed:
            self.write_profile_manifest(profile, manifest)
        return changed

    @staticmethod
    def _resolve_file_dependency_dir(package_spec):
        """解析 profile 依赖里 file: 本地依赖指向的目录; 非 file: 依赖返回 None。
        仅用于定位绿色版自带插件源码目录 (更新其 package.json 里的核心依赖版本)。"""
        spec = str(package_spec or "").strip()
        if not spec.startswith("file:"):
            return None
        plugin_dir = spec[len("file:"):].strip()
        if not plugin_dir:
            return None
        # Windows 下 "file:D:/..." 或 "file:/D:/..." 都能被 os.path 归一化
        plugin_dir = os.path.normpath(plugin_dir)
        return plugin_dir if os.path.isdir(plugin_dir) else None

    def _extract_bundle_from_log(self, log_text, profile=DEFAULT_PROFILE):
        """从启动失败日志里定位"与核心不兼容的 bundle 插件"包名。
        判定条件 (都满足才算): 日志含不兼容关键字 (UPGRADE_INCOMPATIBLE_LOG_KEYWORDS);
        且该包当前在 profile 的 bundles 列表里、且是 dependencies 里声明的插件
        (内置 bundle 如 @deepseek-ai/dsh-base 不在 dependencies 中, 永不误删)。

        候选提取分两级, 精确匹配优先 (避免误伤 import 语句里的包名):
          1) 精确模式: typert-loader 错误消息里直接写的触发插件名
             - "<包> invocation" / "typert-loader: <包>"
             - 这是 v0.1.6+ typert-loader 新增的硬校验错误, 插件树加载阶段直接报错
          2) 兜底模式: node_modules/<包>/ 路径匹配
             - 适用于 module not found / SyntaxError 等老错误类型
             - 注意: 代码 import 语句里也会出现 node_modules/xxx 路径, 可能误伤
             - 只在精确模式没命中时才尝试

        返回包名或 None。"""
        if not log_text:
            return None
        if not any(keyword in log_text for keyword in UPGRADE_INCOMPATIBLE_LOG_KEYWORDS):
            return None
        manifest = self.read_profile_manifest(profile)
        if manifest is None:
            return None
        dependencies = set(manifest.get("dependencies") or {})
        bundles = set((manifest.get("dsh") or {}).get("profile", {}).get("bundles") or [])

        def _match_in(candidates):
            for pkg in candidates:
                if pkg in bundles and pkg in dependencies:
                    return pkg
            return None

        # 一级: 精确模式 (typert-loader 错误消息)
        exact_patterns = [
            r"\b([A-Za-z0-9_.-]+)\s+invocation\b",
            r"typert-loader:\s*([A-Za-z0-9_.-]+)\b",
        ]
        for pat in exact_patterns:
            candidates = re.findall(pat, log_text)
            hit = _match_in(candidates)
            if hit:
                return hit

        # 二级: 兜底模式 (node_modules 路径匹配, 避免了 import 误伤但需要 bundles+deps 双门禁)
        path_candidates = re.findall(
            r"node_modules[/\\](?:@deepseek-ai[/\\])?([A-Za-z0-9_.-]+)[/\\]", log_text)
        return _match_in(path_candidates)

    def _diagnose_framework_failure(self, log_text, profile=DEFAULT_PROFILE):
        """从启动失败日志里识别"框架级故障" (vs "单个插件不兼容")。

        框架级故障特征:
          - 日志含 "plugin tree failed to load" + "entries did not activate"
          - 多个 bundle 都在 "waiting for services: XXX" (相同的缺失服务名)
          - 缺失的服务 (如 webServer, workspaceRegistry) 应该由 runtime 里的
            profile 级 core bundle 提供 (不是用户插件能提供的)

        这种故障的修复方式不是"移除不兼容插件", 而是"确保 core bundles 存在"——
        也就是 DSH v0.1.2-alpha.3 自动注入机制失效后, profile 缺了 core 层。

        返回 (is_framework_failure: bool, missing_services: list[str], suggestion: str)。
        is_framework_failure=True 时调用方应先尝试 _ensure_core_bundles() 再重试。"""
        if not log_text:
            return False, [], ""

        # 检查核心特征
        has_plugin_tree_fail = "plugin tree failed to load" in log_text or \
                               "entries did not activate" in log_text
        has_waiting_services = "waiting for services" in log_text or \
                               "waiting for service" in log_text

        if not (has_plugin_tree_fail and has_waiting_services):
            return False, [], ""

        # 提取等待的服务名: 匹配 "waiting for services: a, b" 或 "waiting for service: x"
        # 注意日志里可能是单数 service 或复数 services, 后面跟一个或多个逗号分隔的服务名
        waiting_pattern = re.findall(
            r"waiting for services?:\s*([a-zA-Z0-9_, \t]+?)(?=\)|$)", log_text)
        if not waiting_pattern:
            return False, [], ""

        # 收集所有等待的服务 (去重 + 保持顺序)
        all_services = []
        seen = set()
        # 日志里 "waiting for services: webServer, workspaceRegistry" 可能被逗号分开
        for raw in waiting_pattern:
            for svc in raw.split(","):
                svc_clean = svc.strip()
                if svc_clean and svc_clean not in seen:
                    all_services.append(svc_clean)
                    seen.add(svc_clean)

        if not all_services:
            return False, [], ""

        # 判断: 这些服务里有没有"应该由 runtime core bundle 提供的服务"?
        # 常见 core 服务清单 (不是用户插件能提供的):
        CORE_SERVICE_NAMES = {
            "webServer", "webStartup", "workspaceRegistry",
            "session", "llm", "timer", "gateway",
            "deepseekLlmApiExtensions", "typert",
        }
        missing_core_services = [s for s in all_services if s in CORE_SERVICE_NAMES]

        if missing_core_services:
            suggestion = ("检测到框架级故障: 多个 bundle 等待核心服务 %s, "
                          "应尝试确保 core bundles 存在后重试"
                          % ", ".join(missing_core_services))
            return True, missing_core_services, suggestion

        # 如果全是非核心服务, 可能真的是用户插件问题 (但罕见)
        return True, all_services, ""

    def _remove_incompatible_bundles(self, profile=DEFAULT_PROFILE, extra_names=None):
        """升级 dsh 后自动移除与新版核心不兼容的 bundle 插件 (自愈第一步)。
        来源:
        1) 黑名单 UPGRADE_INCOMPATIBLE_BUNDLES (已知不兼容, 如 dshmarket);
        2) extra_names 参数 (冒烟验证从探针日志动态定位到的不兼容 bundle);
        3) 最近一次启动日志 (server.log 尾部) 里能定位到的不兼容 bundle (覆盖已发生过
           的失败)。
        移除方式: 从 dsh.profile.bundles 移除, 并从 dependencies 移除 (若仍在);
        若该包还出现在 disabled 列表则一并清掉, 避免残留。
        返回被移除的包名列表。"""
        manifest = self.read_profile_manifest(profile)
        if manifest is None:
            return []
        dependencies = manifest.get("dependencies") or {}
        profile_section = (manifest.get("dsh") or {}).get("profile") or {}
        bundles = profile_section.get("bundles") or []
        disabled = profile_section.get("disabled") or []
        removed = []
        # 来源 1: 黑名单
        incompatible_names = set(UPGRADE_INCOMPATIBLE_BUNDLES)
        # 来源 2: 显式传入 (冒烟验证定位到的不兼容 bundle)
        if extra_names:
            incompatible_names.update(extra_names)
        # 来源 3: 历史启动日志尾部 (只取最近一段, 避免旧错误干扰)
        try:
            if os.path.isfile(LOG_FILE):
                with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as file_handle:
                    log_tail = file_handle.readlines()[-300:]
                log_tail_text = "".join(log_tail)
                log_bundle = self._extract_bundle_from_log(log_tail_text, profile)
                if log_bundle:
                    incompatible_names.add(log_bundle)
        except Exception as error:
            self.log("[自愈] 读取启动日志失败, 仅按黑名单移除: %s" % error)
        for package_name in sorted(incompatible_names):
            if package_name in bundles:
                bundles.remove(package_name)
            if package_name in dependencies:
                del dependencies[package_name]
            if package_name in disabled:
                disabled.remove(package_name)
            if (package_name not in bundles and package_name not in dependencies):
                removed.append(package_name)
        if removed:
            profile_section["bundles"] = bundles
            manifest["dependencies"] = dependencies
            profile_section["disabled"] = disabled
            self.write_profile_manifest(profile, manifest)
            for package_name in removed:
                self.log("已移除不兼容 bundle 并清理依赖/停用残留: %s" % package_name)
        return removed

    def _rebuild_dependency_tree(self, profile=DEFAULT_PROFILE):
        """用便携 pnpm 在 profile 目录强制重建依赖树 (自愈第三步)。
        --force 重新拉取、--no-frozen-lockfile 允许锁文件随 package.json 更新,
        使前面的依赖修复真正落到 node_modules。失败抛异常 (调用方捕获提示)。"""
        node_exe = self.find_node_exe()
        if node_exe is None:
            raise RuntimeError("未找到便携 Node, 无法重建 profile 依赖 (请先安装环境)")
        if not self.pnpm_installed():
            self.install_pnpm()
        profile_dir = os.path.join(DSH_HOME_DIR, "profiles", profile)
        # ---- 前置清洗: 如果 package.json 已被污染, 先清掉 runtime 内部依赖 ----
        # 双保险: 即使不经过升级流程, 用户手动点"重建依赖树"也会触发清洗。
        # 清完再 strip BOM / allowBuilds / pnpm install, 避免污染被固化到 node_modules。
        self._clean_profile_manifest(profile)
        # 复用既有经验: 先清 BOM、补 pnpm 原生依赖 allowBuilds, 避免装到一半报错
        self.strip_bom_from_profile_packages(profile)
        self.ensure_pnpm_native_allowbuilds(profile)
        command = [self.find_pnpm_exe(), "install", "--force", "--no-frozen-lockfile"]
        mirror, is_auto = self.resolve_mirror()
        if not is_auto:
            command.append("--registry=%s" % NPM_REGISTRY[mirror])
        self.log("正在重建 profile 依赖树: %s (需联网下载, 请稍候) ..." % profile_dir)

        def run_once():
            """执行一次 pnpm install, 返回 (退出码, 输出文本)"""
            try:
                return self._stream_subprocess(
                    command, cwd=profile_dir, env=self.build_env(),
                    timeout=600, log_prefix="pnpm: ")
            except subprocess.TimeoutExpired:
                raise RuntimeError("重建 profile 依赖树超时 (超过 10 分钟), 请检查网络后重试")

        exit_code, output = run_once()
        if exit_code != 0:
            # 失败后清一遍本次新装包的 BOM、补两类放行 (git 源 prepare + 原生依赖 ignore),
            # 再重试一次 (幂等)。两类拦截分别用各自方法处理, 互不干扰。
            self.strip_bom_from_profile_packages(profile)
            self.auto_allow_git_build(profile, output)
            self.auto_approve_ignored_builds(profile, output)
            exit_code, output = run_once()
        # ---- 国内镜像滞后兜底 (2026-09-09, 与 install_dsh 同一策略) ----
        # pnpm 走的源也可能因镜像未同步到目标版本而报"版本不存在/域名解析失败"
        # (ETARGET/E404/ENOTFOUND/No matching version), 自动切官方源再试一次。
        primary_registry = NPM_REGISTRY[mirror]
        mirror_lag_markers = ("ETARGET", "E404", "ENOTFOUND", "No matching version")
        if (exit_code != 0
                and primary_registry != NPM_REGISTRY["official"]
                and any(marker in output for marker in mirror_lag_markers)):
            self.log("[提示] 来源 %s 未找到目标版本 (疑似镜像未同步, 改用官方源重试一次)" % primary_registry)
            command = [self.find_pnpm_exe(), "install", "--force", "--no-frozen-lockfile",
                       "--registry=%s" % NPM_REGISTRY["official"]]
            exit_code, output = run_once()
        if exit_code != 0:
            raise RuntimeError("重建 profile 依赖树失败, 请检查网络后重试 (详见上方 pnpm 输出)")
        # 与 run_plugin_command 一致: pnpm 非 0 退出时官方 reconcile 会跳过, 这里兜底对齐
        try:
            self.reconcile_bundles(profile)
        except Exception as error:
            self.log("[警告] 重建后同步编排层失败: %s" % error)
        self.log("profile 依赖树重建完成: %s" % profile)

    def _smoke_verify_core_upgrade(self, profile=DEFAULT_PROFILE, max_rounds=3):
        """升级后冒烟启动验证 (自愈第四步): 用独立子进程启动一次服务, 确认插件树能加载。
        启动成功判定: 在冒烟超时内服务端口被监听。
        若启动失败, 按优先级尝试自动修复:
          1) **框架级故障诊断**: 日志含 "all entries waiting for services: webServer"
             等特征时, 自动调 _ensure_core_bundles() 确保 core bundles 存在后重试;
             这是 DSH v0.1.2-alpha.3 自动注入机制失效后的主要故障模式。
          2) **不兼容插件诊断**: 原有逻辑, 从日志提取不兼容 bundle, 移除后重试。
        最多 max_rounds 轮 (框架修复算一轮, 插件移除算一轮)。
        返回 True 表示最终验证通过。"""
        if self.is_server_running():
            self.log("[自愈] 服务正在运行, 跳过冒烟验证 (请重启服务使新版核心生效)")
            return True
        port = int(self.config.get("dsh_port", 3080))
        command = self.build_server_command()
        probe_log = os.path.join(RUNTIME_DIR, "tmp", "boot_smoke.log")
        os.makedirs(os.path.dirname(probe_log), exist_ok=True)
        for round_index in range(1, max_rounds + 1):
            self.log("[自愈] 冒烟启动验证 (第 %d/%d 轮) ..." % (round_index, max_rounds))
            process = None
            try:
                with open(probe_log, "w", encoding="utf-8") as log_handle:
                    creation_flags = 0
                    if sys.platform == "win32":
                        creation_flags = subprocess.CREATE_NO_WINDOW
                    process = subprocess.Popen(
                        command, cwd=DSH_DIR, env=self.build_env(),
                        stdout=log_handle, stderr=subprocess.STDOUT,
                        creationflags=creation_flags,
                    )
                boot_deadline = time.time() + 30
                boot_success = False
                while time.time() < boot_deadline:
                    if self.port_open(port):
                        boot_success = True
                        break
                    if process.poll() is not None:
                        break   # 进程提前退出 = 插件树加载失败
                    time.sleep(1)
                if boot_success:
                    self.log("[自愈] 冒烟启动验证通过: 服务端口 %d 已就绪" % port)
                    return True
                # 启动失败: 读探针日志, 按优先级尝试两种诊断
                log_text = ""
                try:
                    with open(probe_log, "r", encoding="utf-8", errors="replace") as file_handle:
                        log_text = file_handle.read()
                except OSError:
                    pass

                # 诊断路径 1: 框架级故障 (优先 —— 这是 DSH 版本升级的高频故障模式)
                is_framework_failure, missing_services, suggestion = \
                    self._diagnose_framework_failure(log_text, profile)
                if is_framework_failure:
                    self.log("[自愈] %s" % suggestion)
                    # 框架级故障的修复: 确保 core bundles 存在 + reconcile
                    core_changed = False
                    try:
                        core_changed, _ = self._ensure_core_bundles(profile)
                    except Exception as error:
                        self.log("[自愈] _ensure_core_bundles 异常 (不阻断): %s" % error)
                    try:
                        bundle_changed = self.reconcile_bundles(profile)[0]
                        if bundle_changed and not core_changed:
                            core_changed = True
                    except Exception as error:
                        self.log("[自愈] reconcile_bundles 异常 (不阻断): %s" % error)
                    if core_changed:
                        self.log("[自愈] 已尝试修复 core bundles, 重试启动 (轮 %d/%d) ..."
                                 % (round_index, max_rounds))
                        self._rebuild_dependency_tree(profile)
                        continue   # 进入下一轮重试
                    else:
                        self.log("[自愈] core bundles 未修复任何东西, 框架级诊断无效, 放弃本轮")
                        # 框架诊断无效, 也不能再试插件移除了, 直接走失败
                        self.log("[自愈] 冒烟启动失败且无法自动修复, 日志: %s" % probe_log)
                        return False

                # 诊断路径 2: 不兼容插件 (原有逻辑)
                incompatible_bundle = self._extract_bundle_from_log(log_text, profile)
                if incompatible_bundle:
                    self.log("[自愈] 冒烟启动失败, 定位到不兼容 bundle: %s" % incompatible_bundle)
                    self._remove_incompatible_bundles(profile, extra_names=[incompatible_bundle])
                    self._rebuild_dependency_tree(profile)
                    continue  # 进入下一轮重试

                # 两种诊断都无效
                self.log("[自愈] 冒烟启动失败且无法自动定位原因, 日志: %s" % probe_log)
                return False
            except Exception as error:
                self.log("[自愈] 冒烟启动验证出错: %s" % error)
                return False
            finally:
                if process is not None and process.poll() is None:
                    try:
                        process.kill()
                        process.wait(timeout=5)
                    except Exception:
                        pass
        self.log("[自愈] 冒烟启动验证重试 %d 轮仍失败, 请查看 %s 日志" % (max_rounds, probe_log))
        return False

    def verify_environment_integrity(self, profile=DEFAULT_PROFILE):
        """安装环境时同步执行依赖完整性检查与自动修复 (幂等)。

        这是「安装环境」按钮点击时触发的通用检查流程, 与升级自愈流程不同:
        - 升级自愈 (_heal_after_core_upgrade) 只在 dsh 版本变更后跑一次, 且会强制重建 + 冒烟验证
        - 本函数每次安装环境都跑, 但只在发现问题时才执行修复, 已好的项直接跳过

        检查清单 (按优先级):
        1) package.json 污染检查: runtime 内部包被误写入 → 调用 _clean_profile_manifest()
        2) package.json 与 node_modules 一致性: 锁文件/元数据缺失或声明的依赖在
           node_modules 里找不到 → 需要 pnpm install 重建
        3) peer 依赖补齐: 宿主核心需要的 peer, profile 没声明 → 写入 package.json 后重建
        4) 核心版本同步: profile 声明的 @deepseek-ai/* 版本落后于宿主 → 同步版本

        所有 package.json 改动合并后一次性 pnpm install, 避免多次联网下载。
        返回三元组 (problems_found, problems_fixed, problems_unfixed), 供调用方记录日志。
        如果 profile 目录根本不存在, 返回 (0, 0, 0) —— 首次安装, 不算问题。"""
        profile_dir = os.path.join(DSH_HOME_DIR, "profiles", profile)
        manifest_path = os.path.join(profile_dir, "package.json")
        node_modules_dir = os.path.join(profile_dir, "node_modules")
        modules_yaml = os.path.join(node_modules_dir, ".modules.yaml")
        lockfile_path = os.path.join(profile_dir, "pnpm-lock.yaml")

        problems_found = 0
        problems_fixed = 0
        problems_unfixed = 0
        need_rebuild = False

        # profile 目录或 package.json 不存在 → 首次安装, 跳过检查
        if not os.path.isfile(manifest_path):
            self.log("[环境检查] profile %s 尚未初始化 (首次安装), 跳过完整性检查" % profile)
            return (0, 0, 0)

        self.log("--- 环境完整性检查开始 (profile: %s) ---" % profile)

        # ---- 检查 1: package.json 污染 ----
        manifest = self.read_profile_manifest(profile)
        version_map = self._host_core_versions()
        if manifest is not None:
            dependencies = manifest.get("dependencies") or {}
            # 简单估算: 如果依赖数 > 50, 大概率被污染 (正常应该 < 20)
            if len(dependencies) > 50:
                problems_found += 1
                self.log("[环境检查] package.json 依赖数异常 (%d 个), 疑似被污染"
                         % len(dependencies))
            # 真正跑一次清洗 (即使依赖数不多, 也可能有零星污染)
            cleaned = self._clean_profile_manifest(profile)
            if cleaned:
                problems_found += 1
                need_rebuild = True

            # ---- 检查 1.5: core bundles 存在性 ----
            # DSH v0.1.2-alpha.3 起框架不再自动注入 core bundles, profile 必须在
            # dsh.profile.bundles 里显式声明 @deepseek-ai/dsh-base / dsh-web-app 等,
            # 否则所有依赖它们提供的服务 (webServer, workspaceRegistry 等) 的本地
            # 插件都无法激活, 启动时会报 "plugin tree failed to load: 8 entries
            # did not activate, waiting for services: webServer".
            try:
                core_changed, _ = self._ensure_core_bundles(profile)
                if core_changed:
                    problems_found += 1
                    # core bundles 主要是改 package.json, 不一定需要重建
                    # (它们在 runtime 里, 不是 profile 的普通依赖)
                    # 但如果之前 dependencies 里没这些包, 版本写入后可能需要 install
            except Exception as error:
                self.log("[环境检查] 补 core bundles 失败: %s" % error)

        # ---- 检查 2: node_modules 元数据一致性 ----
        # pnpm 安装后 node_modules/.modules.yaml 一定会存在, 它是 pnpm 的内部状态文件
        # 如果这个文件缺失 → 说明上次 install 被中断 / node_modules 被手动删过
        has_node_modules = os.path.isdir(node_modules_dir)
        has_modules_yaml = os.path.isfile(modules_yaml)
        has_lockfile = os.path.isfile(lockfile_path)
        if has_lockfile and not has_node_modules:
            problems_found += 1
            self.log("[环境检查] pnpm-lock.yaml 存在但 node_modules 缺失 → 上次安装被中断")
            need_rebuild = True
        elif has_lockfile and has_node_modules and not has_modules_yaml:
            problems_found += 1
            self.log("[环境检查] node_modules 存在但 .modules.yaml 缺失 → 依赖树不完整")
            need_rebuild = True

        # ---- 检查 3: package.json 声明的依赖能否在 node_modules 中解析 ----
        # 只有 node_modules 基本存在时才查, 否则直接跳到重建
        if has_node_modules and has_modules_yaml:
            manifest = self.read_profile_manifest(profile)
            if manifest is not None:
                dependencies = manifest.get("dependencies") or {}
                missing_packages = []
                for package_name in dependencies:
                    if package_name.startswith("@"):
                        # 作用域包: node_modules/@scope/name
                        parts = package_name.split("/", 1)
                        pkg_dir = os.path.join(node_modules_dir, parts[0], parts[1])
                    else:
                        pkg_dir = os.path.join(node_modules_dir, package_name)
                    if not os.path.isdir(pkg_dir):
                        missing_packages.append(package_name)
                if missing_packages:
                    problems_found += 1
                    self.log("[环境检查] 声明的依赖在 node_modules 中找不到: %s"
                             % ", ".join(missing_packages[:8])
                             + (" ..." if len(missing_packages) > 8 else ""))
                    need_rebuild = True

        # ---- 检查 4: peer 依赖补齐 + 核心版本同步 ----
        # 复用 _heal_profile_dependencies 里的逻辑, 但只做 package.json 改动, 不重建
        if self.dsh_installed():
            manifest = self.read_profile_manifest(profile)
            if manifest is not None:
                changed = False
                dependencies = manifest.setdefault("dependencies", {})
                # 4a: peer 依赖补齐
                for peer_name in self._host_peer_dependencies():
                    if peer_name in dependencies:
                        continue
                    if peer_name not in version_map:
                        continue
                    dependencies[peer_name] = version_map[peer_name]
                    self.log("[环境检查] 补充缺失的 peer 依赖 %s: %s"
                             % (peer_name, version_map[peer_name]))
                    changed = True
                # 4b: 核心版本同步
                if self._sync_manifest_core_deps(manifest, version_map, "profile %s" % profile):
                    changed = True
                # 4c: file: 本地插件的核心版本同步
                for package_spec in list(dependencies.values()):
                    plugin_dir = self._resolve_file_dependency_dir(package_spec)
                    if plugin_dir is None:
                        continue
                    plugin_manifest_path = os.path.join(plugin_dir, "package.json")
                    if not os.path.isfile(plugin_manifest_path):
                        continue
                    try:
                        with open(plugin_manifest_path, "r", encoding="utf-8") as fh:
                            plugin_manifest = json.load(fh)
                    except Exception as error:
                        self.log("[环境检查] 读取插件配置失败, 跳过: %s (%s)"
                                 % (plugin_dir, error))
                        continue
                    plugin_name = plugin_manifest.get("name") or os.path.basename(plugin_dir)
                    if self._sync_manifest_core_deps(
                            plugin_manifest, version_map, "插件 %s" % plugin_name):
                        changed = True
                        try:
                            with open(plugin_manifest_path, "w", encoding="utf-8") as fh:
                                json.dump(plugin_manifest, fh, ensure_ascii=False, indent=2)
                                fh.write("\n")
                        except Exception as error:
                            self.log("[环境检查] 写回插件配置失败: %s (%s)"
                                     % (plugin_dir, error))
                if changed:
                    problems_found += 1
                    self.write_profile_manifest(profile, manifest)
                    need_rebuild = True

        # ---- 一次性重建依赖树 ----
        if need_rebuild:
            self.log("[环境检查] 发现 %d 个问题, 开始重建 profile 依赖树 ..." % problems_found)
            try:
                self._rebuild_dependency_tree(profile)
                problems_fixed += problems_found
                self.log("[环境检查] 依赖修复完成, 共修复 %d 个问题" % problems_found)
            except Exception as error:
                problems_unfixed += problems_found
                self.log("[环境检查] 依赖重建失败, 未修复 %d 个问题: %s"
                         % (problems_found, error))
        else:
            self.log("[环境检查] profile 依赖完整性良好, 无需修复 ✅")

        self.log("--- 环境完整性检查结束 (发现=%d 修复=%d 未修复=%d) ---"
                 % (problems_found, problems_fixed, problems_unfixed))
        return (problems_found, problems_fixed, problems_unfixed)

    def cleanup_update_files(self):
        """清空「清理更新缓存」按钮覆盖的全部本地缓存 (见 CLEANABLE_CACHE_DIRS):
        更新暂存 runtime/update、npm 下载缓存、pnpm 内容寻址存储 (含旧版
        runtime/pnpm-home/store 落点)、pip 下载缓存。
        这些都是可安全重建的下载缓存/升级暂存, 删除不影响已装版本、插件、会话与登录状态;
        需要时 npm/pnpm/pip 会自动重新下载。被占用的文件跳过 (不报错)。
        返回删除的文件/目录项数"""
        removed_count = 0
        for cache_dir, cache_label in CLEANABLE_CACHE_DIRS:
            if not os.path.isdir(cache_dir):
                self.log("%s 目录不存在, 无需清理: %s" % (cache_label, cache_dir))
                continue
            removed_in_dir = self._clear_directory_contents(cache_dir)
            removed_count += removed_in_dir
            self.log("已清理 %s: %s (删除 %d 项)"
                     % (cache_label, cache_dir, removed_in_dir))
        return removed_count

    def cleanup_backup_files(self):
        """清空统一备份目录 (runtime/backup) 与旧版散落在 runtime 根的 dsh-backup-* 目录
        (v1.0.x 时代的旧布局, 一并归入"备份"概念清理, 避免残留)。返回删除的文件/目录项数"""
        removed_count = 0
        if os.path.isdir(BACKUP_DIR):
            removed_count += self._clear_directory_contents(BACKUP_DIR)
        # 兼容旧布局: 清理 runtime 根下散落的 dsh-backup-* 目录 (新版本已统一进 BACKUP_DIR)
        if os.path.isdir(RUNTIME_DIR):
            for name in os.listdir(RUNTIME_DIR):
                if name.startswith("dsh-backup-"):
                    legacy_path = os.path.join(RUNTIME_DIR, name)
                    if os.path.isdir(legacy_path):
                        shutil.rmtree(legacy_path, ignore_errors=True)
                        removed_count += 1
        self.log("已清理版本备份目录: %s (删除 %d 项)" % (BACKUP_DIR, removed_count))
        return removed_count

    def _clear_directory_contents(self, target_dir):
        """清空目录内容 (保留目录本身), 返回删除的文件/目录项数。
        被占用的文件 (如更新程序运行中) 忽略不报错, 不阻断其余清理"""
        removed_count = 0
        for name in os.listdir(target_dir):
            entry_path = os.path.join(target_dir, name)
            try:
                if os.path.isdir(entry_path) and not os.path.islink(entry_path):
                    shutil.rmtree(entry_path, ignore_errors=True)
                else:
                    os.remove(entry_path)
                removed_count += 1
            except OSError:
                pass   # 文件被占用等, 跳过不阻断
        return removed_count

    def dsh_version(self):
        """读取已安装 dsh 的版本号"""
        try:
            package_path = os.path.join(DSH_DIR, "node_modules",
                                        "@deepseek-ai", "dsh", "package.json")
            with open(package_path, "r", encoding="utf-8") as file_handle:
                info = json.load(file_handle)
            return info.get("version", "未知")
        except Exception:
            return "未知"

    # ---------- 绿色版外围更新通道 (自更新, 与官方核心更新完全独立) ----------
    # 官方核心更新(update_dsh)动 runtime/dsh/ 目录; 本通道只更新项目根目录的外围文件
    # (launcher.py / DSH_Launcher.exe / 插件源码 / 文档等), 绝不触碰 runtime/(用户数据
    # 与已装环境) 与用户自定义的 config.json。两通道互不干扰、互不依赖。
    def _is_frozen(self):
        """判断当前是否以 exe 方式运行 (PyInstaller onefile)"""
        return getattr(sys, "frozen", False)

    # pre-release 标签优先级: alpha < beta < pre < rc < 无标记(正式版)
    # 值越大越新, 正式版统一用 3 (比所有 pre-release 都新)
    _VERSION_PRECEDENCE = {
        "alpha": 0, "a": 0,
        "beta": 1, "b": 1,
        "pre": 2, "preview": 2,
        "rc": 2, "c": 2,
    }

    def _green_version_tuple(self, version_text):
        """把 'v1.2.3-alpha.5' 之类的 semver 拆成可比较的元组.

        正确处理 pre-release 标签优先级: alpha < beta < rc < 无标记(正式版).
        返回格式: (major, minor, patch, pre_rank, pre_number)
        其中 pre_rank=3 表示正式版 (无 pre-release), 比所有 pre-release 都新.
        """
        text = (version_text or "").lstrip("v").strip()

        # 分离 main (major.minor.patch) 和 pre-release (-alpha.5 / -rc.1)
        if "-" in text:
            main_text, pre_text = text.split("-", 1)
        else:
            main_text, pre_text = text, None

        # main 部分: major.minor.patch, 补零到 3 段
        main_parts = [int(x) for x in main_text.split(".") if x.isdigit()]
        while len(main_parts) < 3:
            main_parts.append(0)
        major, minor, patch = main_parts[0], main_parts[1], main_parts[2]

        if pre_text:
            # pre-release 部分: alpha.5 / rc.1 / beta 等
            match = re.match(r"([a-zA-Z]+)\.?(\d*)", pre_text)
            if match:
                pre_type = match.group(1).lower()
                pre_num = int(match.group(2)) if match.group(2) else 0
                pre_rank = self._VERSION_PRECEDENCE.get(pre_type, 0)
            else:
                pre_rank = 0
                pre_num = 0
            return (major, minor, patch, pre_rank, pre_num)
        else:
            # 正式版: pre_rank=3 表示比所有 pre-release 都新
            return (major, minor, patch, 3, 0)

    def _green_version_greater(self, left, right):
        """判断 left 版本是否大于 right 版本 (正确处理 semver pre-release 优先级)"""
        return self._green_version_tuple(left) > self._green_version_tuple(right)

    def green_local_version(self):
        """当前绿色版本地版本号: 以 GREEN_VERSION 常量为准 (唯一来源)。

        仅当用户在 config.json 里显式写了 "green_version" 字段时才覆盖
        (直接读原始配置文件判断, 不读合并后的默认值, 避免默认值干扰版本比较)"""
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as file_handle:
                saved_config = json.load(file_handle)
            configured = saved_config.get("green_version") or ""
        except Exception:
            configured = ""
        if configured and str(configured).strip():
            return str(configured).strip()
        return GREEN_VERSION

    def green_latest_release(self):
        """查询本绿色版最新版本信息 (只读, 不改动本地)。

        通道优先级跟随下载源设置 (config.mirror) 分流 (用户需求 2026-08-20):
        - 官方源 (official)      : GitHub API -> 国内镜像 -> Gitee 兜底
        - 国内源 / 自动 (cn/auto) : Gitee 优先 (发布版 zip 直连) -> GitHub API ->
                                   国内镜像 兜底 (国内玩家默认走 Gitee 更快更稳)
        (Gitee 没有 Release 时从 master 分支 launcher.py 提取 GREEN_VERSION 当版本号,
        下载源是整仓 zip)。全部失败返回 None。
        返回 dict: tag_name / name / body / published_at / assets / source
        (source = "github" 或 "gitee"/"gitee_release", 供界面区分更新来源与手动提示地址)"""
        mirror, _is_auto = self.resolve_mirror()
        prefer_gitee = (mirror == "cn")   # auto 默认先试国内, 与 cn 同样优先 Gitee
        if prefer_gitee:
            # ---- 国内源/自动: 先试 Gitee (发布版 zip 直连, 国内快) ----
            gitee_info = self.green_gitee_latest()
            if gitee_info is not None:
                return gitee_info
            self.log("Gitee 优先通道不可用, 回退 GitHub 官方通道 ...")
        # ---- GitHub 官方通道 (含国内镜像) ----
        url_list = [GREEN_RELEASE_API, GREEN_RELEASE_MIRROR]
        ssl_context = ssl.create_default_context()
        for url in url_list:
            try:
                self.log("正在查询绿色版最新 Release: %s" % url)
                request = urllib.request.Request(
                    url, headers={"User-Agent": "DSH-Launcher/%s" % GREEN_VERSION})
                with urllib.request.urlopen(request, context=ssl_context, timeout=30) as response:
                    release_info = json.loads(response.read().decode("utf-8"))
                if release_info.get("tag_name"):
                    self.log("最新 Release: %s (发布时间: %s)" % (
                        release_info.get("tag_name"), release_info.get("published_at") or "未知"))
                    release_info["source"] = "github"
                    return release_info
                self.log("该地址返回的 Release 为空: %s" % url)
            except Exception as error:
                self.log("查询 Release 失败 [%s]: %s" % (url, error))
        if prefer_gitee:
            # 国内源/自动: Gitee 已先试过失败, 这里 GitHub 也失败 -> 整体不可达
            self.log("Gitee 与 GitHub Release 通道全部不可达, 无法获取最新版本")
            return None
        # 官方源: GitHub 与国内镜像都不可达 -> 自动切换 Gitee 整仓快照兜底
        self.log("GitHub Release 通道全部不可达, 自动切换 Gitee 镜像源 ...")
        return self.green_gitee_latest()

    def green_all_releases(self):
            """拉取本绿色版 **所有** GitHub Releases + Gitee Releases 列表
            (优先 GitHub, Gitee 作为兜底补充, 不重复收录)。
            返回 list[dict] (按版本从新到旧排序), 每项结构兼容 green_latest_release():
              {tag_name, name, body, published_at, assets, source, prerelease, version}
            整体失败 (GitHub + Gitee 都不可达) 返回 None。
            设计原则 (对齐官方 dsh ask_update):
              - 不过滤新旧, 用户可以降级;
              - installable (green_find_zip_asset 是否找到 zip) 在 UI 层判定,
                这里只负责把所有 tag 拉回来。"""
            ssl_context = ssl.create_default_context()
            mirror, _is_auto = self.resolve_mirror()
            prefer_gitee = (mirror == "cn")
            # ---- GitHub Releases 优先 ----
            github_list = []
            try:
                url = ("https://api.github.com/repos/%s/releases"
                       "?per_page=100" % GITHUB_REPO)
                self.log("正在查询绿色版全部 Release: %s" % url)
                request = urllib.request.Request(
                    url, headers={"User-Agent": "DSH-Launcher/%s" % GREEN_VERSION})
                with urllib.request.urlopen(request, context=ssl_context, timeout=30) as resp:
                    github_list = json.loads(resp.read().decode("utf-8"))
                self.log("GitHub Releases 拉到 %d 条" % len(github_list))
            except Exception as error:
                self.log("GitHub 全量 Release 查询失败: %s" % error)
            # ---- Gitee 兜底 (GitHub 部分拿到或全拿不到都补一下) ----
            gitee_list = []
            try:
                self.log("正在查询 Gitee 全部 Release: %s" % GITEE_RELEASES_API)
                request = urllib.request.Request(
                    GITEE_RELEASES_API + "?per_page=100",
                    headers={"User-Agent": "DSH-Launcher/%s" % GREEN_VERSION})
                with urllib.request.urlopen(request, context=ssl_context, timeout=30) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                if isinstance(raw, list):
                    gitee_list = raw
                    self.log("Gitee Releases 拉到 %d 条" % len(gitee_list))
            except Exception as error:
                self.log("Gitee 全量 Release 查询失败: %s" % error)
            if not github_list and not gitee_list:
                self.log("GitHub 与 Gitee Releases 全量查询均失败")
                return None

            def _github_to_item(rel):
                version = self.green_release_version(rel)
                if not version:
                    return None
                body = (rel.get("body") or "").strip()
                if len(body) > 4000:
                    body = body[:4000] + "\n...(发布说明过长已省略)"
                # GitHub release 自带 assets, 不用再补; published_at 已是 ISO
                return {
                    "tag_name": rel.get("tag_name") or ("v" + version),
                    "name": rel.get("name") or ("v" + version),
                    "body": body,
                    "published_at": (rel.get("published_at") or "").replace("T", " ")[:16],
                    "assets": rel.get("assets") or [],
                    "prerelease": bool(rel.get("prerelease")),
                    "source": "github",
                    "version": version,
                }

            def _gitee_to_item(rel):
                version = self.green_release_version(rel)
                if not version:
                    return None
                # 只认手动上传 zip (browser_download_url 含 /releases/download/),
                # 自动生成的 archive zip 走 JS 挑战页拿不到真实二进制 —— 与 _gitee_release_latest 对齐
                raw_assets = rel.get("assets") or rel.get("attachments") or []
                real_zip_assets = []
                for att in raw_assets:
                    a_name = att.get("name") or ""
                    dl_url = att.get("browser_download_url") or att.get("url") or ""
                    if (a_name.lower().endswith(".zip")
                            and dl_url and "/releases/download/" in dl_url):
                        real_zip_assets.append({
                            "name": a_name,
                            "browser_download_url": dl_url,
                            "size": att.get("size") or 0,
                        })
                if not real_zip_assets:
                    return None
                body = (rel.get("body") or "").strip()
                if len(body) > 4000:
                    body = body[:4000] + "\\n...(发布说明过长已省略)"
                return {
                    "tag_name": rel.get("tag_name") or ("v" + version),
                    "name": rel.get("name") or ("v" + version),
                    "body": body,
                    "published_at": (rel.get("created_at") or rel.get("published_at") or "").replace("T", " ")[:16],
                    "assets": real_zip_assets,
                    "prerelease": bool(rel.get("prerelease")),
                    "source": "gitee_release",
                    "version": version,
                }

            # ---- 合并: 按 version 分桶, 同版本多源合并 ----
            bucket = {}
            def _add(rel_list, to_item_fn):
                for rel in rel_list:
                    item = to_item_fn(rel)
                    if item is None:
                        continue
                    ver = item["version"]
                    src = item["source"]
                    if src in bucket.setdefault(ver, {}):
                        continue
                    bucket[ver][src] = item

            _add(github_list, _github_to_item)
            _add(gitee_list, _gitee_to_item)
            self.log("GitHub + Gitee Release 按版本分桶后 %d 个版本" % len(bucket))

            merged = []
            for ver, sources in bucket.items():
                primary = (sources.get("github")
                           or sources.get("gitee_release")
                           or sources.get("gitee"))
                if primary is None:
                    continue
                merged.append({
                    "version": ver,
                    "prerelease": primary.get("prerelease", False),
                    "published_at": primary.get("published_at") or "",
                    "sources": sources,
                    "tag_name": primary.get("tag_name"),
                    "name": primary.get("name"),
                    "body": primary.get("body"),
                    "assets": primary.get("assets"),
                    "source": primary.get("source"),
                })

            def _sort_key(item):
                t = self._green_version_tuple(item["version"])
                if t is None:
                    t = (0, 0, 0, 0)
                return (-t[0], -t[1], -t[2], 0 if t[3] is None else 1)
            merged.sort(key=_sort_key)
            self.log("绿色版全量 Release 合并后 %d 条, 最新: %s"
                     % (len(merged), merged[0]["version"] if merged else "无"))
            return merged
    def green_gitee_latest(self):
        """Gitee 兜底通道, 两级策略:
        1. Gitee Release 优先: GET GITEE_RELEASES_API (公开读无需令牌), 取最新带 .zip
           附件的发布版, 附件下载走 releases/download/<tag>/<file> 直连 (2026-08-18 已实测
           返回真实 zip, 不走 archive 挑战页)。返回 source="gitee_release"。
        2. 无 Release/无附件回退整仓快照: 读 master 分支 launcher.py 的 GREEN_VERSION
           当版本号, 下载源 = git 协议克隆整仓 (green_gitee_clone_tree)。
        返回与 green_latest_release 相同的 dict 结构; 全部失败返回 None"""
        # ---- 1. 优先查 Gitee Release (有 zip 附件则直接下载) ----
        release_info = self._gitee_release_latest()
        if release_info is not None:
            return release_info
        # ---- 2. 回退: 整仓快照 (git 协议克隆) ----
        try:
            self.log("Gitee 无可用 Release, 回退整仓快照: 读取 %s" % GITEE_RAW_LAUNCHER_URL)
            ssl_context = ssl.create_default_context()
            request = urllib.request.Request(
                GITEE_RAW_LAUNCHER_URL,
                headers={"User-Agent": "DSH-Launcher/%s" % GREEN_VERSION})
            with urllib.request.urlopen(request, context=ssl_context, timeout=30) as response:
                source_text = response.read().decode("utf-8", errors="replace")
            version_match = re.search(r'GREEN_VERSION\s*=\s*"([\d.]+)"', source_text)
            if not version_match:
                self.log("Gitee 源码里未找到 GREEN_VERSION, 无法判断版本")
                return None
            version = version_match.group(1)
            self.log("Gitee 镜像源最新版本: v%s (整仓快照)" % version)
            return {
                "tag_name": "v%s" % version,
                "name": "Gitee 整仓快照 v%s" % version,
                "body": "来自 Gitee 整仓快照 (GitHub 连不通且 Gitee 无 Release 时的兜底镜像源)。",
                "published_at": "",
                "assets": [{
                    "name": "DeepSeekHarnessGreen-%s.zip" % GITEE_BRANCH,
                    "browser_download_url": GITEE_ARCHIVE_URL,
                    "size": 0,   # 整仓 zip 无法预知大小, 传 0 跳过大小校验
                }],
                "source": "gitee",
            }
        except Exception as error:
            self.log("查询 Gitee 镜像源失败: %s" % error)
            return None

    def _gitee_release_latest(self):
        """查询 Gitee 发布版列表, 返回"最新且带 .zip 附件"的 release 信息。
        Gitee release 附件 (browser_download_url = releases/download/<tag>/<file>)
        已实测可直连下载 (不走 archive 挑战页), 上传需仓库主人在 Gitee 网页/API 操作。
        返回 dict (source="gitee_release", assets 含真实 zip 直连地址); 无可用返回 None"""
        try:
            self.log("正在查询 Gitee 发布版: %s" % GITEE_RELEASES_API)
            ssl_context = ssl.create_default_context()
            request = urllib.request.Request(
                # 带 per_page=100: Gitee /releases 默认每页 20 且按创建时间升序(旧->新),
                # 若发布数量超过默认页, 最新的会被截断, 必须拉全再自行降序。
                GITEE_RELEASES_API + "?per_page=100",
                headers={"User-Agent": "DSH-Launcher/%s" % GREEN_VERSION})
            with urllib.request.urlopen(request, context=ssl_context, timeout=30) as response:
                release_list = json.loads(response.read().decode("utf-8"))
            if not isinstance(release_list, list) or not release_list:
                self.log("Gitee 暂无发布版 (返回空列表)")
                return None
            # Gitee /releases 按创建时间升序(旧->新)返回, 直接顺序遍历会命中最早的
            # "带 zip 的发布"(如 v1.0.9), 导致明明有新版本却报"已是最新"。
            # 这里按 created_at 降序(新->旧)取第一个带可用 zip 的发布, 才符合"最新"语义。
            release_list = sorted(
                release_list,
                key=lambda rel: (rel.get("created_at") or ""),
                reverse=True)
            for item in release_list:
                tag_name = item.get("tag_name") or ""
                assets = item.get("assets") or []
                zip_asset = None
                for asset in assets:
                    asset_name = asset.get("name") or ""
                    download_url = asset.get("browser_download_url") or ""
                    # 只认"手动上传的附件" (releases/download/... 直连可下, 2026-08-18 实测);
                    # Gitee 自动生成的 tag 源码包 (archive/refs/tags/...zip) 会走挑战页,
                    # 拿不到真实 zip, 必须跳过
                    if (asset_name.lower().endswith(".zip")
                            and download_url
                            and "/releases/download/" in download_url):
                        zip_asset = asset
                        break
                if not zip_asset:
                    self.log("跳过 Gitee 发布版 %s (无手动上传的 zip 附件)" % (tag_name or "未知"))
                    continue
                self.log("Gitee 发布版最新版本: %s (附件 %s, 直连下载)"
                         % (tag_name, zip_asset.get("name")))
                return {
                    "tag_name": tag_name,
                    "name": item.get("name") or tag_name,
                    "body": item.get("body") or "来自 Gitee 发布版 (国内源优先时的首选镜像, 与 GitHub 发货内容一致)。",
                    "published_at": item.get("created_at") or "",
                    "assets": [{
                        "name": zip_asset.get("name"),
                        "browser_download_url": zip_asset.get("browser_download_url"),
                        "size": 0,   # Gitee 附件不返回大小, 传 0 跳过大小校验
                    }],
                    "source": "gitee_release",
                }
            self.log("Gitee 发布版列表无可用 zip 附件")
            return None
        except Exception as error:
            self.log("查询 Gitee 发布版失败: %s" % error)
            return None

    # ------------------------------------------------------------------
    # Gitee 整仓快照下载: git 智能 HTTP 协议克隆 (绕过 archive JS 挑战页)
    # ------------------------------------------------------------------
    def green_gitee_clone_tree(self, dest_dir):
        """通过 git 智能 HTTP 协议克隆 Gitee 仓库分支到 dest_dir。
        背景 (2026-08-18): Gitee 的 archive zip 地址 (repository/archive/master.zip)
        会返回带 JS 轮询的挑战页 (window._info / window._paths), 纯 urllib 拿不到
        真实 zip (checkURL 验证信息会过期)。改用 git 协议端点:
            1. GET  /<repo>.git/info/refs?service=git-upload-pack   取分支 head sha
            2. POST /<repo>.git/git-upload-pack                     取 pack 数据
            3. 解析 pack 对象 (含 REF_DELTA / OFS_DELTA 还原), 按 tree 落盘
        等价于下载整仓快照, 且只依赖标准库 (hashlib/struct/zlib/urllib)。
        返回落盘的文件数; 失败抛异常, 由调用方统一提示手动下载地址。
        本方法为只读远端操作, 不改动程序目录 (dest_dir 由调用方传入)"""
        # ---- 1. 取分支 head sha ----
        info_refs_url = ("https://gitee.com/%s.git/info/refs?service=git-upload-pack"
                         % GITEE_REPO)
        self.log("正在通过 git 协议获取 Gitee 仓库分支信息: %s" % info_refs_url)
        refs_data = self._gitee_http_get(info_refs_url)
        head_sha = self._gitee_refs_head_sha(refs_data, GITEE_BRANCH)
        if not head_sha:
            raise RuntimeError("Gitee 仓库未找到分支 %s" % GITEE_BRANCH)
        self.log("Gitee 分支 %s 最新提交: %s" % (GITEE_BRANCH, head_sha))
        # ---- 2. 拉取 pack ----
        upload_pack_url = "https://gitee.com/%s.git/git-upload-pack" % GITEE_REPO
        self.log("正在从 Gitee 拉取仓库数据 (pack) ...")
        pack_data = self._gitee_fetch_pack(upload_pack_url, head_sha)
        self.log("已获取 pack 数据 %.1f MB, 正在解析对象 ..." % (len(pack_data) / 1024.0 / 1024.0))
        # ---- 3. 解析对象 + checkout 落盘 ----
        file_count = self._gitee_checkout(head_sha, pack_data, dest_dir)
        self.log("Gitee 整仓克隆完成: 落盘 %d 个文件到 %s" % (file_count, dest_dir))
        return file_count

    def _gitee_http_get(self, url):
        """GET 请求 (git 协议端点), 返回响应字节; 失败抛异常"""
        ssl_context = ssl.create_default_context()
        request = urllib.request.Request(
            url, headers={"User-Agent": "DSH-Launcher/%s (git-upload-pack)"
                           % GREEN_VERSION})
        with urllib.request.urlopen(request, context=ssl_context, timeout=60) as response:
            return response.read()

    def _gitee_http_post_pack(self, url, payload):
        """POST git-upload-pack 请求, 返回响应字节; 失败抛异常"""
        ssl_context = ssl.create_default_context()
        request = urllib.request.Request(
            url, data=payload,
            headers={"User-Agent": "DSH-Launcher/%s (git-upload-pack)" % GREEN_VERSION,
                     "Content-Type": "application/x-git-upload-pack-request"})
        with urllib.request.urlopen(request, context=ssl_context, timeout=120) as response:
            return response.read()

    def _gitee_refs_head_sha(self, refs_data, branch_name):
        """解析 /info/refs 的 pkt-line 响应, 返回指定分支的 head sha (十六进制串);
        找不到返回空串"""
        lines, _ = self._gitee_pkt_lines(refs_data)
        for line in lines:
            text = line.decode("utf-8", "replace")
            if ("refs/heads/%s" % branch_name) in text:
                return text.split(" ", 1)[0].strip()
        return ""

    def _gitee_pkt_lines(self, data):
        """解析 pkt-line 流: 每行 = [4字节hex长度][内容(含结尾换行)]; 长度含 4 字节长度头。
        返回 (行内容列表, 解析结束位置)"""
        lines = []
        position = 0
        while position + 4 <= len(data):
            length = int(data[position:position + 4], 16)
            if length == 0:      # flush 空行
                position += 4
                continue
            position += 4
            lines.append(data[position:position + length - 4])
            position += length - 4
        return lines, position

    def _gitee_fetch_pack(self, upload_pack_url, head_sha):
        """构造 git upload-pack 请求体 (want + done), 拉取 pack 数据
        (响应里 NAK 之后的 PACK 段)"""
        want_line = ("want %s\n" % head_sha).encode("utf-8")
        # pkt-line: [4字节hex长度][内容]; 长度 = 4 + 内容字节数
        payload = b"%04x%s00000009done\n" % (len(want_line) + 4, want_line)
        response = self._gitee_http_post_pack(upload_pack_url, payload)
        pack_start = response.find(b"PACK")
        if pack_start < 0:
            raise RuntimeError("git 响应里没有 PACK 数据: %s" % response[:200])
        return response[pack_start:]

    def _gitee_parse_object_header(self, data, position):
        """读取 pack 对象头: 返回 (type, size, 内容起始位置)"""
        byte_value = data[position]
        position += 1
        object_type = (byte_value >> 4) & 7
        size = byte_value & 15
        shift = 4
        while byte_value & 0x80:
            byte_value = data[position]
            position += 1
            size |= (byte_value & 0x7F) << shift
            shift += 7
        return object_type, size, position

    def _gitee_read_varint_size(self, data, position):
        """git 对象头的大小字段 / delta 源目标大小: 小端 7bit 分组, 高位置续位。
        返回 (size, 读取后的新位置)"""
        shift = 0
        size = 0
        while True:
            byte_value = data[position]
            position += 1
            size |= (byte_value & 0x7F) << shift
            shift += 7
            if not byte_value & 0x80:
                break
        return size, position

    def _gitee_read_ofs_delta_offset(self, data, position):
        """ofs-delta 的负偏移编码: 大端 7bit 分组。返回 (offset, 读取后的新位置)"""
        offset = 0
        while True:
            byte_value = data[position]
            position += 1
            offset = (offset << 7) | (byte_value & 0x7F)
            if not byte_value & 0x80:
                break
        return offset, position

    def _gitee_object_hash(self, object_type_name, content):
        """计算 git 对象 sha1: sha1("<type> <size>\\0<content>")"""
        header = ("%s %d\0" % (object_type_name, len(content))).encode("ascii")
        return hashlib.sha1(header + content).digest()

    def _gitee_type_name(self, object_type):
        """pack 对象类型号 -> 类型名 (delta 还原后沿用基对象类型)"""
        return {1: "commit", 2: "tree", 3: "blob", 4: "tag"}.get(object_type, "blob")

    def _gitee_apply_delta(self, base_data, delta_data):
        """解 delta 指令流, 返回重建后的对象内容"""
        position = 0
        source_size, position = self._gitee_read_varint_size(delta_data, position)
        target_size, position = self._gitee_read_varint_size(delta_data, position)
        result = bytearray()
        while position < len(delta_data):
            opcode = delta_data[position]
            position += 1
            if opcode & 0x80:      # copy 指令: 从 base 复制
                copy_offset = 0
                copy_size = 0
                shift = 0
                for index in range(4):
                    if opcode & (1 << index):
                        copy_offset |= delta_data[position] << (index * 8)
                        position += 1
                for index in range(3):
                    if opcode & (0x10 << index):
                        copy_size |= delta_data[position] << (index * 8)
                        position += 1
                if copy_size == 0:
                    copy_size = 0x10000
                result.extend(base_data[copy_offset:copy_offset + copy_size])
            elif opcode:           # 插入指令: 字面量
                result.extend(delta_data[position:position + opcode])
                position += opcode
            else:
                raise RuntimeError("delta 指令流非法: opcode=0")
        return bytes(result)

    def _gitee_parse_pack(self, pack_data):
        """解析 pack 数据: 返回 raw_objects 列表, 每项 (type, payload, start_position)。
        payload 含义 (按类型区分):
            - 普通对象 (commit/tree/blob/tag): 解压后的完整内容
            - REF_DELTA (type 7): (base_sha20, delta解压数据)  前置 20 字节未压缩
            - OFS_DELTA (type 6): (offset, delta解压数据)      前置 varint 未压缩
        位置推进用 zlib 流实际消耗字节数 (zlib 流末尾后的剩余在 unused_data)"""
        if pack_data[:4] != b"PACK":
            raise RuntimeError("非法 pack 头")
        version, count = struct.unpack(">II", pack_data[4:12])
        if version not in (2, 3):
            raise RuntimeError("不支持的 pack 版本 %d" % version)
        position = 12
        raw_objects = []
        for index in range(count):
            start_position = position
            try:
                object_type, size, position = self._gitee_parse_object_header(
                    pack_data, position)
            except IndexError:
                raise RuntimeError("对象 %d 头部越界 (pos=%d total=%d)" % (
                    index, start_position, len(pack_data)))
            try:
                if object_type == 7:      # OBJ_REF_DELTA
                    base_sha = pack_data[position:position + 20]
                    if len(base_sha) < 20:
                        raise RuntimeError("对象 %d REF_DELTA 的 base sha 越界" % index)
                    position += 20
                    decompressor = zlib.decompressobj()
                    delta_data = decompressor.decompress(pack_data[position:])
                    consumed = len(pack_data) - position - len(decompressor.unused_data)
                    if consumed <= 0:
                        raise RuntimeError("对象 %d REF_DELTA 未消耗数据" % index)
                    position += consumed
                    payload = (base_sha, delta_data)
                elif object_type == 6:    # OBJ_OFS_DELTA
                    offset, position = self._gitee_read_ofs_delta_offset(
                        pack_data, position)
                    decompressor = zlib.decompressobj()
                    delta_data = decompressor.decompress(pack_data[position:])
                    consumed = len(pack_data) - position - len(decompressor.unused_data)
                    if consumed <= 0:
                        raise RuntimeError("对象 %d OFS_DELTA 未消耗数据" % index)
                    position += consumed
                    payload = (offset, delta_data)
                else:                     # 普通对象 (commit/tree/blob/tag)
                    decompressor = zlib.decompressobj()
                    content = decompressor.decompress(pack_data[position:])
                    consumed = len(pack_data) - position - len(decompressor.unused_data)
                    if consumed <= 0:
                        raise RuntimeError("对象 %d 未消耗数据" % index)
                    position += consumed
                    payload = content
            except zlib.error as error:
                raise RuntimeError("对象 %d 解压失败 (%s): pos=%d" % (
                    index, error, position))
            raw_objects.append((object_type, payload, start_position))
        return raw_objects

    def _gitee_checkout(self, head_sha, pack_data, dest_dir):
        """解析 pack 全部对象 (含 delta 还原), 按 head commit 的 tree 落盘到 dest_dir。
        返回落盘文件数"""
        raw_objects = self._gitee_parse_pack(pack_data)
        objects_by_sha = {}     # 20字节sha -> (type, content)
        objects_by_index = {}   # pack内序号 -> (type, content)
        pending_ref_delta = []  # [(index, base_sha, delta_data)]
        for index, (object_type, payload, start_position) in enumerate(raw_objects):
            if object_type == 7:      # REF_DELTA: 基对象可能后置, 进待解队列
                base_sha, delta_data = payload
                pending_ref_delta.append((index, base_sha, delta_data))
            elif object_type == 6:    # OFS_DELTA: 负偏移相对本对象起始位置
                offset, delta_data = payload
                base_offset = start_position - offset
                base_index = None
                for index2, (_, _, obj_position) in enumerate(raw_objects):
                    if obj_position == base_offset:
                        base_index = index2
                        break
                if base_index is None:
                    raise RuntimeError("ofs-delta 基线对象未定位 (offset=%d)" % offset)
                base_type, base_content = objects_by_index[base_index]
                resolved = self._gitee_apply_delta(base_content, delta_data)
                objects_by_index[index] = (base_type, resolved)
                objects_by_sha[self._gitee_object_hash(
                    self._gitee_type_name(base_type), resolved)] = (base_type, resolved)
            else:                     # 普通对象
                content = payload
                objects_by_index[index] = (object_type, content)
                objects_by_sha[self._gitee_object_hash(
                    self._gitee_type_name(object_type), content)] = (object_type, content)
        # 解析 ref-delta (基对象可能后置, 循环直到全部解析或无法推进)
        while pending_ref_delta:
            progress = False
            remaining = []
            for index, base_sha, delta_data in pending_ref_delta:
                if base_sha in objects_by_sha:
                    base_type, base_content = objects_by_sha[base_sha]
                    resolved = self._gitee_apply_delta(base_content, delta_data)
                    objects_by_index[index] = (base_type, resolved)
                    objects_by_sha[self._gitee_object_hash(
                        self._gitee_type_name(base_type), resolved)] = (base_type, resolved)
                    progress = True
                else:
                    remaining.append((index, base_sha, delta_data))
            if not progress and remaining:
                raise RuntimeError("ref-delta 基对象缺失, 无法还原 (%d 个)" % len(remaining))
            pending_ref_delta = remaining
        # 定位 head commit -> 根 tree -> 递归落盘
        head_digest = bytes.fromhex(head_sha)
        if head_digest not in objects_by_sha:
            raise RuntimeError("pack 里未找到 head 提交对象")
        commit_type, commit_content = objects_by_sha[head_digest]
        commit_text = commit_content.decode("utf-8", "replace")
        tree_line = [line for line in commit_text.split("\n") if line.startswith("tree ")]
        if not tree_line:
            raise RuntimeError("head 提交对象里没有 tree 字段")
        tree_sha = bytes.fromhex(tree_line[0].split(" ", 1)[1].strip())
        file_count = [0]
        self._gitee_write_tree(objects_by_sha, tree_sha, dest_dir, file_count)
        return file_count[0]

    def _gitee_write_tree(self, objects_by_sha, tree_sha, base_path, file_count):
        """递归把 tree 对象落盘为文件 (跳过 submodule)"""
        tree_type, tree_content = objects_by_sha[tree_sha]
        position = 0
        while position < len(tree_content):
            space_index = tree_content.index(b" ", position)
            mode = tree_content[position:space_index].decode("ascii")
            position = space_index + 1
            null_index = tree_content.index(b"\0", position)
            name = tree_content[position:null_index].decode("utf-8", "replace")
            position = null_index + 1
            child_sha = tree_content[position:position + 20]
            position += 20
            child_path = os.path.join(base_path, name)
            if mode == "40000":      # 子目录
                os.makedirs(child_path, exist_ok=True)
                self._gitee_write_tree(objects_by_sha, child_sha, child_path, file_count)
            elif mode == "160000":   # submodule, 跳过
                continue
            else:                    # blob (100644 / 100755 / 120000 symlink)
                blob_type, blob_content = objects_by_sha[child_sha]
                os.makedirs(os.path.dirname(child_path), exist_ok=True)
                with open(child_path, "wb") as file_handle:
                    file_handle.write(blob_content)
                if mode == "100755":
                    try:
                        os.chmod(child_path, 0o755)
                    except OSError:
                        pass
                file_count[0] += 1

    def green_release_version(self, release_info):
        """从 Release 信息取版本号 (去掉 tag 的 v 前缀, 如 v1.0.1 -> 1.0.1)"""
        tag = release_info.get("tag_name") or ""
        return tag[1:] if tag.startswith("v") else tag

    def green_find_zip_asset(self, release_info):
        """从版本信息里匹配绿色版分发 zip 资产。
        - GitHub 通道: 匹配 GREEN_ZIP_PREFIX + .zip 前缀的 Release 资产
        - Gitee 通道 : 整仓快照/发布版 asset 名不含该前缀, 直接取唯一 .zip 资产
        (source 为 "gitee" 或 "gitee_release" 都按 Gitee 规则匹配)
        返回元组 (资产名, 下载URL, 文件大小), 找不到返回 None"""
        assets = release_info.get("assets") or []
        is_gitee = release_info.get("source") in ("gitee", "gitee_release")
        for asset in assets:
            asset_name = asset.get("name") or ""
            if is_gitee:
                if asset_name.lower().endswith(".zip"):
                    return (asset_name, asset.get("browser_download_url") or "",
                            asset.get("size") or 0)
                continue
            if asset_name.startswith(GREEN_ZIP_PREFIX) and asset_name.lower().endswith(".zip"):
                return (asset_name, asset.get("browser_download_url") or "",
                        asset.get("size") or 0)
        return None

    def download_green_update(self, download_url, target_path, expected_size):
        """下载绿色版分发 zip 到 target_path (带进度日志), 下载后校验文件大小。
        大小不符则删除并抛异常; 成功返回 True"""
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        if os.path.exists(target_path):
            os.remove(target_path)      # 清除不完整/旧的下载文件
        self.log("开始下载: %s" % download_url)
        self.download_with_progress(download_url, target_path)
        actual_size = os.path.getsize(target_path)
        if expected_size and actual_size != expected_size:
            os.remove(target_path)
            raise RuntimeError("下载文件大小校验失败 (期望 %d 字节, 实际 %d 字节), 已删除请重试"
                               % (expected_size, actual_size))
        self.log("下载完成: %s (%.1f MB)" % (target_path, actual_size / 1024.0 / 1024.0))
        return True

    def _safe_extract_zip(self, zip_path, target_dir):
        """安全解压 zip 到目标目录 (逐成员写出, 防止 zip-slip 路径穿越)"""
        with zipfile.ZipFile(zip_path, "r") as zip_handle:
            for member in zip_handle.infolist():
                normalized_name = os.path.normpath(member.filename)
                if os.path.isabs(normalized_name) or normalized_name.startswith(".."):
                    self.log("跳过不安全路径(防路径穿越): %s" % member.filename)
                    continue
                target_path = os.path.join(target_dir, normalized_name)
                if member.is_dir():
                    os.makedirs(target_path, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(target_path), exist_ok=True)
                with zip_handle.open(member) as source_handle:
                    with open(target_path, "wb") as target_handle:
                        shutil.copyfileobj(source_handle, target_handle)

    def _detect_zip_content_root(self, extracted_dir):
        """判断解压后内容的根目录: 若解压后只有一个顶层目录且其内含绿色版标志文件
        (launcher.py / start.bat / DSH_Launcher.exe), 说明 zip 是"压缩整个文件夹"形态,
        返回该层目录; 否则返回解压目录本身"""
        entries = [name for name in os.listdir(extracted_dir)
                   if not name.startswith(".")]
        if len(entries) == 1:
            candidate = os.path.join(extracted_dir, entries[0])
            if os.path.isdir(candidate):
                if (os.path.isfile(os.path.join(candidate, "launcher.py")) or
                        os.path.isfile(os.path.join(candidate, "start.bat")) or
                        os.path.isfile(os.path.join(candidate, "DSH_Launcher.exe"))):
                    return candidate
        return extracted_dir

    def _normalize_update_structure(self, content_root):
        """修正旧版错误 zip 的目录结构 (2026-08-16, 需求 #21):
        旧打包命令 Compress-Archive 传 "plugins\\dsh-xxx" 子路径, PowerShell 会把该目录
        直接打在 zip 根、丢掉 plugins/ / skills/ 前缀, 导致更新覆盖时插件错位拷到程序根目录。
        这里把 content_root 下"本应位于 plugins/ / skills/ 的已知目录"归位到正确位置,
        使 robocopy 覆盖落点正确; 若正确位置已存在同名目录则跳过 (以 zip 内正确结构为准)"""
        plugin_names = ("dsh-archive-purge", "dsh-file-browser", "dsh-session-rewind")
        skill_names = ("dsh-deploy-maintain",)
        for plugin_name in plugin_names:
            misplaced_path = os.path.join(content_root, plugin_name)
            correct_path = os.path.join(content_root, "plugins", plugin_name)
            if os.path.isdir(misplaced_path) and not os.path.isdir(correct_path):
                plugins_dir = os.path.join(content_root, "plugins")
                os.makedirs(plugins_dir, exist_ok=True)
                shutil.move(misplaced_path, correct_path)
                self.log("归位错位插件目录: %s -> plugins\\%s" % (plugin_name, plugin_name))
        for skill_name in skill_names:
            misplaced_path = os.path.join(content_root, skill_name)
            correct_path = os.path.join(content_root, "skills", skill_name)
            if os.path.isdir(misplaced_path) and not os.path.isdir(correct_path):
                skills_dir = os.path.join(content_root, "skills")
                os.makedirs(skills_dir, exist_ok=True)
                shutil.move(misplaced_path, correct_path)
                self.log("归位错位 skill 目录: %s -> skills\\%s" % (skill_name, skill_name))

    def prepare_update_content_root(self, release_info, target_dir):
        """按更新来源准备"新版内容根目录", 返回该目录路径 (供 prepare_green_update 覆盖)。
        - github       : 下载分发 zip -> 解压 -> 检测内容根目录 (带/不带外层文件夹均兼容)
        - gitee_release: Gitee 发布版 zip 附件直连下载 (releases/download/... 不走挑战页,
                         2026-08-18 实测), 流程与 github 相同
        - gitee        : 整仓快照 -> git 智能 HTTP 协议克隆到 target_dir
                         (Gitee 无 Release 时的兜底; archive zip 会返回 JS 挑战页拿不到
                         真实 zip, 必须走 git 协议端点, 见 green_gitee_clone_tree)
        失败抛异常, 由调用方统一提示手动下载地址。
        注: 当 source 为 github 且实际下载 zip 失败时 (查询可达但 releases/download
        走不通), 会自动切换 Gitee 镜像源重试同版本 (见下方 download_green_update
        try/except 段, 用户需求 2026-08-19)。"""
        source = release_info.get("source") or "github"
        # 先清空目标目录, 避免上一次更新尝试残留旧文件被带进覆盖
        if os.path.exists(target_dir):
            shutil.rmtree(target_dir, ignore_errors=True)
        os.makedirs(target_dir, exist_ok=True)
        if source == "gitee":
            self.log("更新来源为 Gitee 整仓快照, 正在通过 git 协议克隆整仓 ...")
            # green_gitee_clone_tree 直接克隆到 target_dir (无外层嵌套), 返回落盘文件数;
            # 内容根目录即 target_dir 本身
            self.green_gitee_clone_tree(target_dir)
            self.log("更新内容根目录: %s" % target_dir)
            return target_dir
        # GitHub 发布版: 下载 zip -> 解压 -> 检测内容根目录
        # (下面的下载失败自动切换 Gitee 镜像, 见 prepare_update_content_root 开头注释)
        asset = self.green_find_zip_asset(release_info)
        if asset is None:
            raise RuntimeError("未找到匹配的绿色版分发 zip 资产")
        asset_name, download_url, asset_size = asset
        target_path = os.path.join(GREEN_UPDATE_DIR, asset_name)
        try:
            self.download_green_update(download_url, target_path, asset_size)
        except Exception as download_error:
            # 钩子: 若已是 Gitee 来源再失败则直接抛 (避免递归切换)
            is_gitee_now = source in ("gitee", "gitee_release")
            if is_gitee_now:
                raise
            # ===== 用户需求 (2026-08-19): GitHub 下载失败 -> 自动替换 Gitee 重试 =====
            # 场景: 查询阶段 api.github.com 可达能查到最新版本号, 但实际下载 zip 时
            # releases/download 走不通 (不同网络路径), 导致一直卡在 GitHub 反复失败。
            # 这里在首次下载异常后自动改用 Gitee 镜像源重新拉取同版本 zip。
            self.log("GitHub 下载失败: %s, 自动切换 Gitee 镜像源重试同版本 ..."
                     % download_error)
            gitee_info = self.green_gitee_latest()
            if gitee_info is None:
                self.log("Gitee 镜像源不可用, 放弃自动切换 (回到原始报错)")
                raise download_error
            # 防降级: 只接受版本号 >= 本次想下载的版本, 避免 Gitee 落后时装回旧版
            try:
                want_version = self.green_release_version(release_info)
                gitee_version = self.green_release_version(gitee_info)
                if (want_version and gitee_version
                        and self._green_version_greater(want_version, gitee_version)):
                    self.log("Gitee 镜像源版本 v%s 低于目标 v%s, 放弃自动切换"
                             % (gitee_version, want_version))
                    raise download_error
            except Exception:
                pass  # 版本比对失败不阻断, 直接用 Gitee 结果
            gitee_asset = self.green_find_zip_asset(gitee_info)
            if gitee_asset is None:
                self.log("Gitee 镜像源无可用 zip 资产, 放弃自动切换")
                raise download_error
            gitee_name, gitee_url, gitee_size = gitee_asset
            asset_name, download_url, asset_size = (gitee_name, gitee_url, gitee_size)
            target_path = os.path.join(GREEN_UPDATE_DIR, asset_name)
            self.log("已切换 Gitee 镜像源, 开始下载: %s" % gitee_url)
            self.download_green_update(gitee_url, target_path, gitee_size)
            # 成功后把来源记为 Gitee, 供后续失败提示与覆盖来源保持一致
            release_info["source"] = "gitee_release"
        self._safe_extract_zip(target_path, target_dir)
        content_root = self._detect_zip_content_root(target_dir)
        self.log("更新内容根目录: %s" % content_root)
        return content_root

    def prepare_green_update(self, content_root, new_version="", manual_zip_url="",
                             source="github"):
        """准备覆盖安装: 校验内容根目录, 修正旧版错位目录结构, 生成 update_job.json
        (由独立更新程序 DSH_Update.exe 在启动器退出后执行覆盖; 任务文件里带上手动下载
        地址供失败时提示)。
        content_root: 新版内容根目录 (由 prepare_update_content_root 按来源准备:
            GitHub=zip 解压, Gitee=git 协议克隆整仓, 见 green_gitee_clone_tree)。
        source: 更新来源 ("github" 或 "gitee"), 决定失败时给用户的"手动发布页"地址。
        返回元组 (内容根目录, job 文件路径); 失败抛异常"""
        update_dir = GREEN_UPDATE_DIR
        os.makedirs(update_dir, exist_ok=True)
        # 1. 校验内容根目录 (zip 解压或 git 克隆的产物)
        if not os.path.isdir(content_root):
            raise RuntimeError("更新内容根目录不存在: %s" % content_root)
        # 2. 修正旧版错误 zip 的插件/skill 错位目录 (需求 #21)
        self._normalize_update_structure(content_root)
        # 3. 生成更新任务文件 (JSON), 由 DSH_Update.exe 读取执行
        if source in ("gitee", "gitee_release"):
            manual_release_page = GITEE_REPO_PAGE_URL   # Gitee 提示去仓库页 (含发布版入口)
        else:
            manual_release_page = "https://github.com/%s/releases/latest" % GITHUB_REPO
        job_path = os.path.join(update_dir, "update_job.json")
        job_data = {
            "base_dir": BASE_DIR,                       # 程序根目录 (覆盖目标)
            "content_root": content_root,               # 新版内容根目录 (来源)
            "backup_dir": os.path.join(update_dir, "backup"),  # 旧文件备份目录
            "relaunch_mode": "bat" if not self._is_frozen() else "exe",  # 重启入口形态
            "new_version": new_version,                 # 新版本号 (状态窗口显示)
            # 失败时给用户手动下载覆盖源文件的地址 (用户需求 2026-08-18)
            "manual_release_url": manual_release_page,
            "manual_zip_url": manual_zip_url,
        }
        with open(job_path, "w", encoding="utf-8") as file_handle:
            json.dump(job_data, file_handle, ensure_ascii=False, indent=2)
        self.log("更新任务文件已生成: %s" % job_path)
        return content_root, job_path

    def launch_update_agent(self, job_path):
        """以分离进程方式启动独立更新程序 (DSH_Update.exe, 兜底用内置 python 跑
        update_agent.py), 使其脱离启动器进程树: 启动器随后退出, 由更新程序在独立
        进程里完成 等本体退出 -> 备份 -> 覆盖 -> 重启, 失败时弹窗给出手动下载地址。

        之所以用独立更新程序而不是 bat/自覆盖: 运行中的 DSH_Launcher.exe 被 Windows
        锁定, 无法原地替换; 更新程序启动后先把自己复制到 runtime/tmp 再从副本运行,
        连 DSH_Update.exe 自身也能被新版覆盖。"""
        update_exe = os.path.join(BASE_DIR, "DSH_Update.exe")
        if os.path.isfile(update_exe):
            # 首选独立更新程序 (绿色版自带, 不依赖系统 python / cmd)
            command_line = [update_exe, "--apply", job_path]
        else:
            # 兜底: 用内置便携 python 直接跑 update_agent.py
            python_exe = self.find_python_exe()
            if python_exe is None:
                raise RuntimeError(
                    "程序目录缺少 DSH_Update.exe 且找不到内置 Python, 无法自动更新。"
                    "请到 GitHub Release 手动下载新版覆盖。")
            script_path = os.path.join(BASE_DIR, "update_agent.py")
            if not os.path.isfile(script_path):
                raise RuntimeError("程序目录缺少 update_agent.py, 无法自动更新。")
            command_line = [python_exe, script_path, "--apply", job_path]
        if sys.platform == "win32":
            creation_flags = (subprocess.DETACHED_PROCESS |
                              subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            # 非 Windows: 普通后台启动 (绿色便携主要面向 Windows, 这里做兜底)
            creation_flags = 0
        self.log("正在启动独立更新程序 (启动器即将退出) ...")
        subprocess.Popen(command_line, creationflags=creation_flags,
                         cwd=BASE_DIR, close_fds=True,
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)

    def virtual_desktop_env(self):
        """构造 dsh-virtual-desktop 插件需要的环境变量 (仅 Windows)。

        返回字典 (可能为空):
          DSH_VD_HELPER_WRAPPER  虚拟桌面包装器 VdHelperWrapper.exe 绝对路径
          DSH_VD_REAL_HELPER     官方 dsh-cua-windows helper 绝对路径
          DSH_VD_DESKTOP_NAME    隐藏桌面名 (默认 DSH-VirtualDesktop)
        包装器或 helper 缺失时不设置这些变量并记录警告: 若 dsh-virtual-desktop 插件仍启用,
        其路径校验会显式报错 (不会静默退回主桌面 CUA); 停用该插件即可恢复官方行为。
        """
        env = {}
        if sys.platform != "win32":
            return env
        wrapper_candidates = [
            os.path.join(DSH_HOME_DIR, "profiles", DEFAULT_PROFILE, "node_modules",
                         "dsh-virtual-desktop", "bin", "VdHelperWrapper.exe"),
            os.path.join(BASE_DIR, "plugins", "dsh-virtual-desktop", "bin", "VdHelperWrapper.exe"),
        ]
        wrapper_path = None
        for candidate in wrapper_candidates:
            if os.path.isfile(candidate):
                wrapper_path = os.path.abspath(candidate)
                break
        real_helper_path = os.path.join(
            DSH_DIR, "node_modules", "@deepseek-ai", "dsh-cua-windows",
            "native", "bin", "win-x64", "dsh-cua-windows.exe")
        if wrapper_path is None:
            self.log("[警告] 未找到虚拟桌面包装器 VdHelperWrapper.exe (plugins/dsh-virtual-desktop/bin)，"
                     "dsh-virtual-desktop 插件若启用将显式报错；可在插件管理里停用该插件恢复主桌面 CUA")
            return env
        if not os.path.isfile(real_helper_path):
            self.log("[警告] 未找到官方 CUA helper (%s)，dsh-virtual-desktop 插件若启用将显式报错"
                     % real_helper_path)
            return env
        env["DSH_VD_HELPER_WRAPPER"] = wrapper_path
        env["DSH_VD_REAL_HELPER"] = os.path.abspath(real_helper_path)
        env["DSH_VD_DESKTOP_NAME"] = os.environ.get("DSH_VD_DESKTOP_NAME") or "DSH-VirtualDesktop"
        return env

    def build_env(self):
        """构造运行环境: 把便携 Node 的 bin 目录与 pnpm 全局目录加入 PATH,
        并把 npm/pnpm/临时目录全部重定向到本地 runtime, 实现绿色便携"""
        env = dict(os.environ)
        path_entries = []
        node_bin = self.node_bin_dir()
        if node_bin:
            path_entries.append(node_bin)
        # pnpm 全局目录加入 PATH: dsh plugin 命令会用 shell 转发 pnpm,
        # 必须能在 PATH 里找到便携 pnpm.cmd, 否则报 pnpm not found
        path_entries.append(PNPM_HOME_DIR)
        env["PATH"] = os.pathsep.join(path_entries) + os.pathsep + env.get("PATH", "")
        # 所有数据 (会话/配置/存储) 都放在程序目录内, 保证绿色便携
        env["DSH_HOME"] = DSH_HOME_DIR
        # npm: 缓存 / 用户配置 / 禁止全局安装 → 本地 (避免写用户主目录 ~/.npm 等)
        env["npm_config_cache"] = NPM_CACHE_DIR
        env["npm_config_userconfig"] = NPM_USER_CONFIG
        env["npm_config_global"] = "false"
        env["npm_config_update_notifier"] = "false"
        env["npm_config_fund"] = "false"
        # pnpm: 全局 home → 本地 (dsh 的插件管理基于 pnpm)。
        # 内容寻址存储不要另指位置: 只设 PNPM_HOME 时 pnpm 11 会自动落到
        # <PNPM_HOME>\store, 与已装 node_modules 记录的 store 天然一致。
        # 另设 storeDir 会触发 ERR_PNPM_UNEXPECTED_STORE (v1.0.51 踩坑, 见
        # remove_profile_store_dir_override)。
        env["PNPM_HOME"] = PNPM_HOME_DIR
        # 临时目录 → 本地 (绿色便携, 默认 runtime/tmp; config.json 的 tmp_dir 可覆盖)
        tmp_dir = self.config.get("tmp_dir") or TMP_DIR
        env["TEMP"] = tmp_dir
        env["TMP"] = tmp_dir
        # 虚拟桌面插件 (dsh-virtual-desktop) 的包装器与官方 CUA helper 路径
        env.update(self.virtual_desktop_env())
        return env

    def _apply_language_preference(self):
        """把启动器 config.json 的 language 写入 DSH profile 的 cordis.patch.yml。

        DSH v0.1.7+ (2026-09) 起, 插件配置持久化由 Cordis 框架直接写入
        profile 目录下的 cordis.patch.yml (每个插件一个 - id / name / config 条目),
        旧 settings.yaml 只在首次导入时读一次, 之后不再生效。
        本函数把 locale.preference 写成一个 id=locale 的 patch entry,
        DSH LocaleRuntime 启动时会从 Cordis 配置树自动读到。
        每次启动 DSH 前调用, 让 WebUI 以启动器语言为初始语言。
        """
        launcher_lang = self.config.get("language", "zh")
        if launcher_lang not in ("zh", "en"):
            launcher_lang = "zh"

        # cordis.patch.yml 路径: DSH_HOME_DIR/profiles/{DEFAULT_PROFILE}/cordis.patch.yml
        profile_dir_path = os.path.join(DSH_HOME_DIR, "profiles", DEFAULT_PROFILE)
        patch_yml_path = os.path.join(profile_dir_path, "cordis.patch.yml")
        os.makedirs(profile_dir_path, exist_ok=True)

        try:
            import yaml
        except ImportError:
            # PyInstaller 打包版可能没带 PyYAML; 内置 Python (start.bat) 已 pip install,
            # 但 EXE 模式下 PyInstaller 不会自动收集 yaml 子模块 (libyaml 等)。
            # 兜底: 记录日志后跳过, 不阻断启动流程。
            self.log("语言同步: PyYAML 未安装, 跳过 cordis.patch.yml 写入 (请在 PyInstaller 打包时 --collect-all yaml)")
            return

        # 读现有 patch 列表 + 保留文件前导注释 (PyYAML 会丢, 需要手动截取)
        leading_comments = ""   # 以 # 开头或空行的前导文本, 写回时拼在最前
        patch_entries = []
        if os.path.isfile(patch_yml_path):
            try:
                with open(patch_yml_path, "r", encoding="utf-8") as fh:
                    raw_text = fh.read()
                # 从第一个非注释/非空行开始切分 —— 切出来的就是 patch 列表正文
                first_data_index = 0
                for idx, line in enumerate(raw_text.splitlines(True)):
                    stripped = line.lstrip()
                    if stripped.startswith("#") or stripped == "":
                        first_data_index = idx + 1
                        continue
                    else:
                        break
                leading_comments = "".join(raw_text.splitlines(True)[:first_data_index])
                # 只有真的提取到了注释行, 才确保末尾有换行 (避免加出一个多余空行)
                if leading_comments and not leading_comments.endswith("\n"):
                    leading_comments += "\n"
                patch_entries = yaml.safe_load(raw_text) or []
                if not isinstance(patch_entries, list):
                    # 顶层不是 list, 放弃解析, 当作空列表重建
                    self.log("语言同步: cordis.patch.yml 顶层不是 list, 将重建 locale entry")
                    patch_entries = []
            except Exception as error:
                self.log("语言同步: 读 cordis.patch.yml 失败 (%s), 将重建 locale entry" % error)
                patch_entries = []

        # 找 id=locale 的 entry, 更新或追加
        found_entry = None
        for entry in patch_entries:
            if isinstance(entry, dict) and entry.get("id") == "locale":
                found_entry = entry
                break

        if found_entry is not None:
            found_entry.setdefault("config", {})["preference"] = launcher_lang
            action_label = "更新"
        else:
            patch_entries.append({
                "id": "locale",
                "config": {"preference": launcher_lang},
            })
            action_label = "新增"

        # 写回 YAML —— 先拼前导注释, 再 dump patch list (default_flow_style=False 块格式)
        try:
            dumped = yaml.dump(patch_entries, allow_unicode=True,
                               default_flow_style=False, sort_keys=False)
            # yaml.dump 末尾自带换行; leading_comments 也确保以 \n 结尾
            full_content = leading_comments + dumped
            with open(patch_yml_path, "w", encoding="utf-8") as fh:
                fh.write(full_content)
            self.log("语言同步: %s cordis.patch.yml locale.preference = %s" % (action_label, launcher_lang))
        except Exception as error:
            self.log("语言同步: 写 cordis.patch.yml 失败: %s" % error)

    def ensure_runtime_dirs(self):
        """确保 runtime 下的所有目录与本地配置文件存在"""
        tmp_dir = self.config.get("tmp_dir") or TMP_DIR
        workspace_path = self.resolve_default_workspace()
        for directory in (RUNTIME_DIR, NPM_CACHE_DIR, PNPM_HOME_DIR,
                          PNPM_STORE_DIR, tmp_dir, DSH_HOME_DIR, workspace_path):
            os.makedirs(directory, exist_ok=True)
        # 本地 npm 用户配置文件: 空文件即可, 用于阻断对用户主目录 ~/.npmrc 的读写
        if not os.path.exists(NPM_USER_CONFIG):
            with open(NPM_USER_CONFIG, "w", encoding="utf-8") as file_handle:
                file_handle.write("# local npm userconfig for DSH launcher\n")

    # ---------- 工作区自动解析 (解决 Windows ACL 临时目录冲突) ----------
    def _tmp_dir(self):
        """当前生效的临时根目录 (config.json 的 tmp_dir 优先, 否则默认 runtime/tmp)。"""
        return self.config.get("tmp_dir") or TMP_DIR

    def workspace_conflicts_with_tmp(self, workspace_path, tmp_dir=None):
        """判断某个工作区是否与临时根目录冲突。

        dsh 的 Windows ACL 沙箱要求临时根目录不能位于会话工作区内部, 否则
        该会话所有 shell 工具报: "Windows ACL temp root must be outside the workspace"。
        冲突判定: 临时目录是工作区的子路径(严格包含, 不含两者同路径)。
        路径无法归一化(如不同盘符)时按不冲突处理, 不阻断启动。
        """
        tmp_dir = tmp_dir or self._tmp_dir()
        workspace_abs = os.path.normcase(os.path.normpath(os.path.abspath(workspace_path)))
        tmp_abs = os.path.normcase(os.path.normpath(os.path.abspath(tmp_dir)))
        try:
            common = os.path.commonpath([workspace_abs, tmp_abs])
        except ValueError:
            return False   # 不同盘符等无法比较 → 视为不冲突
        return common == workspace_abs and tmp_abs != workspace_abs

    def resolve_default_workspace(self):
        """自动解析一个与临时目录不冲突的默认工作区路径 (不写死)。

        规则(按优先级):
          1) 用户 config.json 显式配置了 default_workspace → 直接使用;
             若它与临时目录冲突, 记警告并回退到自动解析结果。
          2) 程序根目录 BASE_DIR 本身与临时目录不冲突 → 直接用程序根目录。
          3) 冲突(即绿色便携默认形态: 程序根目录内含 runtime/tmp)
             → 取程序目录内不包含临时目录的子目录 BASE_DIR/workspace。
        返回: 解析出的工作区绝对路径。
        """
        configured = (self.config.get("default_workspace") or "").strip()
        if configured:
            if self.workspace_conflicts_with_tmp(configured):
                self.log("警告: 配置的默认工作区包含临时目录(%s), 已回退到自动解析"
                         % self._tmp_dir())
            else:
                return os.path.abspath(configured)
        if self.workspace_conflicts_with_tmp(BASE_DIR):
            return os.path.join(BASE_DIR, DEFAULT_WORKSPACE_SUBDIR)
        return BASE_DIR

    # ---------- 插件管理 (基于 dsh plugin 转发 pnpm) ----------
    def find_pnpm_exe(self):
        """返回便携 pnpm 的可执行文件路径 (Windows 为 pnpm.cmd, 其他平台为 pnpm)"""
        if sys.platform == "win32":
            return os.path.join(PNPM_HOME_DIR, "pnpm.cmd")
        return os.path.join(PNPM_HOME_DIR, "pnpm")

    def pnpm_installed(self):
        """判断便携 pnpm 是否已安装"""
        return os.path.isfile(self.find_pnpm_exe())

    def install_pnpm(self):
        """安装 pnpm 到便携 runtime (供 dsh plugin 命令转发使用)
        已安装则直接返回; 需要便携 Node 已就绪"""
        if self.pnpm_installed():
            self.log("pnpm 已就绪: %s" % self.find_pnpm_exe())
            return True
        npm_cli = self.find_npm_cli()
        node_exe = self.find_node_exe()
        if npm_cli is None or node_exe is None:
            raise RuntimeError("未找到便携 Node, 无法安装 pnpm (请先点击「安装环境」)")
        self.ensure_runtime_dirs()
        self.log("未检测到便携 pnpm, 开始自动安装 ...")
        # 用便携 npm 全局安装 pnpm, --prefix 使其落在本地 runtime/pnpm-home
        command = [node_exe, npm_cli, "install", "-g", "pnpm",
                   "--prefix", PNPM_HOME_DIR,
                   "--cache", NPM_CACHE_DIR,
                   "--userconfig", NPM_USER_CONFIG,
                   "--no-audit", "--no-fund"]
        mirror, is_auto = self.resolve_mirror()
        if not is_auto:
            command.append("--registry=%s" % NPM_REGISTRY[mirror])
            self.log("使用镜像源: %s" % NPM_REGISTRY[mirror])
        return_code, _output = self._stream_subprocess(
            command, cwd=DSH_DIR, env=self.build_env(),
            timeout=300, log_prefix="npm: ")
        if return_code != 0 or not self.pnpm_installed():
            raise RuntimeError("pnpm 安装失败, 请检查网络后重试 (详见上方 npm 输出)")
        self.log("pnpm 安装成功: %s" % self.find_pnpm_exe())
        return True

    def strip_bom_from_profile_packages(self, profile):
        """清除 profile 的 node_modules 下所有 package.json 开头的 UTF-8 BOM (U+FEFF).

        背景: 个别 npm 包(如 dsh-tool-vision)发布时 package.json 带了 UTF-8 BOM,
        dsh 内部用 JSON.parse 直接解析该文件时会报
        "SyntaxError: Unexpected token '\ufeff'" 而崩溃, 导致插件安装/移除失败。
        BOM 对 JSON 无任何语义, 剥掉后不影响任何 JSON 解析器。
        """
        profile_modules = os.path.join(DSH_HOME_DIR, "profiles", profile, "node_modules")
        if not os.path.isdir(profile_modules):
            return
        stripped_count = 0
        for root, _directories, files in os.walk(profile_modules):
            if "package.json" not in files:
                continue
            package_json_path = os.path.join(root, "package.json")
            try:
                with open(package_json_path, "rb") as file_handle:
                    head = file_handle.read(3)
                if head != b"\xef\xbb\xbf":
                    continue
                with open(package_json_path, "rb") as file_handle:
                    content = file_handle.read()
                with open(package_json_path, "wb") as file_handle:
                    file_handle.write(content[3:])
                stripped_count += 1
            except OSError:
                # 个别文件被占用或只读时忽略, 不阻断整个命令
                continue
        if stripped_count > 0:
            self.log("已清除 %d 个 package.json 的 UTF-8 BOM (修复 dsh JSON 解析崩溃)" % stripped_count)

    def run_plugin_command(self, profile, arguments):
        """执行 dsh plugin 命令 (转发给 profile 目录里的 pnpm), 返回 (退出码, 输出文本)
        会自动确保 pnpm 就绪; 找不到 node/dsh 时抛异常。
        特别处理: 个别 npm 包(package.json 带 UTF-8 BOM)会让 dsh 的 JSON.parse 崩溃,
        本方法在命令前先清一遍存量 BOM, 失败后清理本次新装的 BOM 并重试一次
        (见 strip_bom_from_profile_packages)。"""
        node_exe = self.find_node_exe()
        if node_exe is None:
            raise RuntimeError("未找到便携 Node, 请先安装环境")
        dsh_js = os.path.join(DSH_DIR, DSH_BIN_JS)
        if not os.path.isfile(dsh_js):
            raise RuntimeError("未找到 dsh 入口文件, 请先安装环境")
        if not self.pnpm_installed():
            self.install_pnpm()
        command = [node_exe, dsh_js, "plugin", "--profile", profile] + list(arguments)

        def execute_once():
            """实际执行一次 dsh 插件命令, 返回 (退出码, 输出文本)"""
            self.log("执行插件命令: dsh plugin --profile %s %s" % (profile, " ".join(arguments)))
            try:
                return self._stream_subprocess(
                    command, cwd=BASE_DIR, env=self.build_env(),
                    timeout=600, log_prefix="plugin: ")
            except subprocess.TimeoutExpired:
                raise RuntimeError("插件命令执行超时 (超过 10 分钟), 请检查网络后重试")

        # 先清一遍存量 package.json 的 BOM (历史遗留或重装时可能带 BOM)
        self.strip_bom_from_profile_packages(profile)
        # pnpm 11 strictDepBuilds (避坑 44): 提前补齐已预构建原生依赖的 false 声明,
        # 避免 ERR_PNPM_IGNORED_BUILDS 让安装以非 0 退出。绿色版分发不含 runtime/,
        # so 必须由启动器在本机自动化补丁, 新电脑无需手改 pnpm-workspace.yaml。
        self.ensure_pnpm_native_allowbuilds(profile)
        exit_code, output = execute_once()
        if exit_code != 0:
            # 本次 pnpm 刚下载的包可能带 BOM 导致 dsh JSON.parse 崩溃;
            # 清掉 BOM 后重试一次 (pnpm 幂等, 不重复下载, 很快完成)
            self.strip_bom_from_profile_packages(profile)
            # pnpm 11 两类构建拦截互补处理:
            #   - git 源插件 prepare 脚本 (ERR_PNPM_GIT_DEP_PREPARE_NOT_ALLOWED, 避坑 44)
            #     → 提取报错里的放行 key 写入 allowBuilds true (幂等);
            #   - 注册表原生依赖被忽略的构建脚本 (ERR_PNPM_IGNORED_BUILDS)
            #     → 把报错提示里的包名写入 allowBuilds false (幂等);
            # 无论是否发生写入都重试一次, 以保留原有 BOM 修复重试能力
            self.auto_allow_git_build(profile, output)
            self.auto_approve_ignored_builds(profile, output)
            exit_code, output = execute_once()
        # 无论 pnpm 退出码如何, 只要命令执行完就同步一次编排层:
        # 官方 reconcile 只在 pnpm exit 0 时运行, 且不识别 disabled 列表,
        # 这里兜底保证 bundles 始终与已安装依赖 + 停用状态一致。
        try:
            self.reconcile_bundles(profile)
        except Exception as error:
            self.log("同步编排层失败 (不影响插件命令结果): %s" % error)
        return exit_code, output

    # ---------- pnpm-workspace.yaml allowBuilds 自愈 (pnpm 11+) ----------
    # 背景: pnpm 11+ strictDepBuilds (见 DEV_NOTES 避坑 44) 默认拦 git 源插件
    # (如 dsh-market) 的 prepare 构建脚本 → ERR_PNPM_GIT_DEP_PREPARE_NOT_ALLOWED 中断;
    # 已预构建的原生依赖 (node-pty/ssh2 等) 则要显式声明 false 跳过重复构建, 否则报
    # ERR_PNPM_IGNORED_BUILDS 以非 0 退出。绿色版分发 zip 不含 runtime/, 因此必须由
    # 启动器在本机自动补齐, 新电脑无需手改 profile 的 pnpm-workspace.yaml。

    def _pnpm_workspace_yaml(self, profile):
        """返回 profile 的 pnpm-workspace.yaml 绝对路径"""
        return os.path.join(DSH_HOME_DIR, "profiles", profile, "pnpm-workspace.yaml")

    def _format_allow_build_key(self, each_key):
        """key 含冒号时自动加单引号包裹 (与现有 git 源 key 的写法一致),
        避免 YAML 把第一个冒号误判为 key 分隔。"""
        if ":" in each_key:
            return "'%s'" % each_key.replace("'", "''")
        return each_key

    def set_allow_builds(self, profile, entry_mapping):
        """把 {全key: bool} 合并写入 profile 的 pnpm-workspace.yaml 的 allowBuilds 节。
        幂等: 已存在的布尔声明 key 不动, 占位行/重复行/缺失项统一规范化; 返回是否发生了修改。
        key 含冒号 (如 git 源的 dshmarket@https://...) 时自动加单引号包裹,
        避免 YAML 把第一个冒号误判为 key 分隔。"""
        yaml_path = self._pnpm_workspace_yaml(profile)
        if not os.path.isfile(yaml_path):
            return False
        with open(yaml_path, "r", encoding="utf-8") as file_handle:
            text = file_handle.read()

        changed = False
        mapping = {}   # key -> {"line": str, "is_bool": bool}
        order = []     # [{"kind": "key", "key": str}, {"kind": "line", "line": str}, ...]

        allow_match = re.search(r"(?m)^allowBuilds:\s*\n((?:[ \t]+[^\n]*\n)*)", text)
        if allow_match:
            block = allow_match.group(1)
            for each_line in block.splitlines():
                if not each_line.strip():
                    order.append({"kind": "line", "line": each_line})
                    continue
                item_match = re.match(
                    r"[ \t]+(['\"]?)([^\n]*?)\1\s*:\s*(.+?)\s*$", each_line)
                if not item_match:
                    # 注释或其他非 key:value 行
                    order.append({"kind": "line", "line": each_line})
                    continue
                key = item_match.group(2)
                value = item_match.group(3).strip()
                is_bool = value in ("true", "false")

                if key in mapping:
                    # 重复 key → 去重
                    existing = mapping[key]
                    # 先从 order 里删掉旧的那条 key 条目
                    for idx, entry in enumerate(order):
                        if entry.get("kind") == "key" and entry.get("key") == key:
                            del order[idx]
                            break
                    if is_bool and not existing["is_bool"]:
                        # 新行是布尔 + 存量是占位 → 用新行替换
                        mapping[key] = {"line": each_line, "is_bool": True}
                        order.append({"kind": "key", "key": key})
                        changed = True
                    else:
                        # 新行是占位/非布尔 → 丢弃; 或两个都是布尔 → 保留先出现的那个
                        # 先出现的 mapping 还在, 需要重新加回 order
                        order.append({"kind": "key", "key": key})
                        changed = True
                else:
                    mapping[key] = {"line": each_line, "is_bool": is_bool}
                    order.append({"kind": "key", "key": key})

        # 合并 entry_mapping
        for each_key, each_value in entry_mapping.items():
            if each_key not in mapping:
                formatted_key = self._format_allow_build_key(each_key)
                target_line = "  %s: %s" % (formatted_key, "true" if each_value else "false")
                mapping[each_key] = {"line": target_line, "is_bool": True}
                order.append({"kind": "key", "key": each_key})
                changed = True
            elif not mapping[each_key]["is_bool"]:
                # 占位行 → 替换为目标布尔行
                formatted_key = self._format_allow_build_key(each_key)
                target_line = "  %s: %s" % (formatted_key, "true" if each_value else "false")
                mapping[each_key]["line"] = target_line
                mapping[each_key]["is_bool"] = True
                changed = True
            # 已是布尔 → 不动 (保留用户设置)

        # 写入阶段
        if allow_match is None and not mapping:
            # 没有 allowBuilds 节且无新条目可加
            return False
        if not changed:
            return False

        # 重建块
        new_block_lines = []
        for entry in order:
            if entry["kind"] == "key":
                new_block_lines.append(mapping[entry["key"]]["line"])
            else:
                new_block_lines.append(entry["line"])
        new_block = "\n".join(new_block_lines) + "\n"

        if allow_match:
            text = text[:allow_match.start(1)] + new_block + text[allow_match.end(1):]
        else:
            text = text.rstrip() + "\n\nallowBuilds:\n" + new_block

        with open(yaml_path, "w", encoding="utf-8") as file_handle:
            file_handle.write(text)
        return True

    def remove_profile_store_dir_override(self, profile):
        """移除 v1.0.51 写入 pnpm-workspace.yaml 的 storeDir 覆盖行, 返回是否修改。

        v1.0.51 把 storeDir 指到 runtime/pnpm-store, 但 profile 里既有 node_modules
        的 .modules.yaml 记录的是安装时的真实 store (runtime/pnpm-home/store/v11)。
        pnpm 11 发现当前 store 与记录不一致会报 ERR_PNPM_UNEXPECTED_STORE, 直接拒绝
        所有安装/卸载 (用户表现为插件装不上、卸不掉)。
        这里只删"等于旧版启动器写入值"的覆盖行, 用户自定义的其它 storeDir 保留;
        删掉后 pnpm 回到 PNPM_HOME 决定的默认 store, 与 node_modules 天然一致。"""
        yaml_path = self._pnpm_workspace_yaml(profile)
        if not os.path.isfile(yaml_path):
            return False
        with open(yaml_path, "r", encoding="utf-8") as file_handle:
            text = file_handle.read()
        override_value = PNPM_STORE_OVERRIDE_DIR.replace("\\", "/").lower()
        removed = False
        kept_lines = []
        for each_line in text.splitlines(True):
            line_match = re.match(r"^storeDir[ \t]*:[ \t]*(\S.*?)[ \t]*\r?\n?$", each_line)
            if line_match:
                current_value = line_match.group(1).strip().strip("'\"")
                if current_value.replace("\\", "/").rstrip("/").lower() == override_value.rstrip("/"):
                    removed = True
                    continue
            kept_lines.append(each_line)
        if not removed:
            return False
        with open(yaml_path, "w", encoding="utf-8") as file_handle:
            file_handle.write("".join(kept_lines))
        self.log("已移除 pnpm storeDir 覆盖, 恢复默认存储位置 (profile %s)" % profile)
        return True

    def remove_all_profiles_store_dir_override(self):
        """对所有已存在的 profile 移除旧版 storeDir 覆盖 (幂等, 服务启动前调用),
        修复 v1.0.51 升级用户"插件装不上/卸不掉"的问题。"""
        profiles_dir = os.path.join(DSH_HOME_DIR, "profiles")
        if not os.path.isdir(profiles_dir):
            return
        for profile in os.listdir(profiles_dir):
            if not os.path.isdir(os.path.join(profiles_dir, profile)):
                continue
            try:
                self.remove_profile_store_dir_override(profile)
            except Exception as error:
                self.log("[警告] 移除 profile %s 的 pnpm storeDir 覆盖失败: %s" % (profile, error))

    def ensure_pnpm_native_allowbuilds(self, profile):
        """首次装插件/装环境时幂等补齐已预构建原生依赖的 false 声明, 避免
        ERR_PNPM_IGNORED_BUILDS 让安装以非 0 退出 (避坑 44)。
        同一份 pnpm-workspace.yaml 里还负责移除旧版 storeDir 覆盖 (见
        remove_profile_store_dir_override), 避免 ERR_PNPM_UNEXPECTED_STORE。"""
        try:
            self.remove_profile_store_dir_override(profile)
        except Exception as error:
            self.log("[警告] 移除 pnpm storeDir 覆盖失败: %s" % error)
        entry_mapping = {}
        for package_name in ("cloudflared", "cpu-features", "koffi",
                             "node-pty", "protobufjs", "ssh2"):
            entry_mapping[package_name] = False
        try:
            if self.set_allow_builds(profile, entry_mapping):
                self.log("已为 profile %s 补充 pnpm allowBuilds 原生依赖跳过构建声明"
                         % profile)
        except Exception as error:
            self.log("[警告] 补充 pnpm allowBuilds 失败: %s" % error)

    def auto_approve_ignored_builds(self, profile, command_output):
        """检测 pnpm 的 ERR_PNPM_IGNORED_BUILDS, 把报错提示里"被忽略构建脚本"的
        注册表原生依赖 (如 koffi, 其发布包自带预编译产物) 按包名写入 allowBuilds
        false (幂等), 消除非 0 退出码, 返回是否发生写入。
        与 auto_allow_git_build 互补: 那个处理 git 源依赖的 prepare 构建拦截,
        本方法处理注册表里"有构建脚本但无需重复构建"的原生依赖。"""
        if "ERR_PNPM_IGNORED_BUILDS" not in command_output:
            return False
        match = re.search(r"Ignored build scripts:\s*([^\n]+)", command_output)
        if not match:
            return False
        package_names = set()
        for token in match.group(1).split(","):
            token = token.strip()
            if not token:
                continue
            # 去掉版本号后缀 (koffi@3.1.6 -> koffi), allowBuilds 用裸包名
            package_name = re.split(r"@", token, maxsplit=1)[0].strip()
            if package_name:
                package_names.add(package_name)
        if not package_names:
            return False
        self.log("检测到 pnpm 忽略构建脚本的原生依赖, 已按否写入 allowBuilds: %s"
                 % ", ".join(sorted(package_names)))
        return self.set_allow_builds(profile, {name: False for name in package_names})

    def auto_allow_git_build(self, profile, command_output):
        """检测安装失败输出里的 ERR_PNPM_GIT_DEP_PREPARE_NOT_ALLOWED, 提取 git 源插件的
        放行 key (形如 dshmarket@https://codeload.github.com/.../<commit>) 写入
        allowBuilds true (幂等), 返回是否发生了写入。key 含完整 commit hash,
        包名/版本/分支均不匹配 (见 DEV_NOTES 避坑 44)。"""
        if "ERR_PNPM_GIT_DEP_PREPARE_NOT_ALLOWED" not in command_output:
            return False
        key = None
        # 优先取 pnpm 报错里建议块给出的放行 key (name@commit-url: true)
        match = re.search(r"([A-Za-z0-9_.-]+@https?://\S+?):\s*true", command_output)
        if match:
            key = match.group(1)
        else:
            # 退一步: 用包名 + "fetched from \'<url>\'" 拼出 key
            url_match = re.search(r"fetched from\s+\"([^\"]+)\"", command_output)
            name_match = re.search(r"The git-hosted package\s+\"([^@\"]+)", command_output)
            if url_match and name_match:
                key = "%s@%s" % (name_match.group(1), url_match.group(1))
        if not key:
            return False
        changed = self.set_allow_builds(profile, {key: True})
        if changed:
            self.log("已放行 git 源插件构建脚本 (allowBuilds): %s" % key)
        return changed

    # ---------- profile 编排层 (dsh.profile.bundles) 同步 ----------
    # 背景: dsh plugin 命令内部会在 pnpm 成功 (退出码 0) 后自动把声明 dsh.bundle 的
    # 包写进 dsh.profile.bundles; 但 pnpm 遇到 ERR_PNPM_IGNORED_BUILDS (构建脚本被
    # 忽略的警告) 时以退出码 1 结束, 该 reconcile 会被跳过, 导致"包装上了但没生效"。
    # 这里由启动器兜底: 任何安装/移除/启停操作后都强制把 bundles 与已安装依赖对齐。
    def read_profile_manifest(self, profile=DEFAULT_PROFILE):
        """读取 profile 的 package.json, 不存在或解析失败返回 None"""
        package_json = os.path.join(DSH_HOME_DIR, "profiles", profile, "package.json")
        if not os.path.isfile(package_json):
            return None
        try:
            with open(package_json, "r", encoding="utf-8") as file_handle:
                return json.load(file_handle)
        except Exception as error:
            self.log("读取 profile 配置失败: %s" % error)
            return None

    def write_profile_manifest(self, profile, manifest):
        """写回 profile 的 package.json, 返回是否成功"""
        package_json = os.path.join(DSH_HOME_DIR, "profiles", profile, "package.json")
        try:
            with open(package_json, "w", encoding="utf-8") as file_handle:
                json.dump(manifest, file_handle, ensure_ascii=False, indent=2)
                file_handle.write("\n")
            return True
        except Exception as error:
            self.log("写回 profile 配置失败: %s" % error)
            return False

    def package_declares_bundle(self, package_name, profile=DEFAULT_PROFILE):
        """判断已安装的包是否声明了 dsh.bundle (即会成为 profile 编排层)。
        读取 node_modules 下该包的 package.json 的 dsh.bundle.patch 字段。"""
        module_dir = os.path.join(DSH_HOME_DIR, "profiles", profile,
                                  "node_modules", package_name)
        package_json = os.path.join(module_dir, "package.json")
        if not os.path.isfile(package_json):
            return False
        try:
            with open(package_json, "r", encoding="utf-8") as file_handle:
                manifest = json.load(file_handle)
            bundle = (manifest.get("dsh") or {}).get("bundle") or {}
            return bool(bundle.get("patch"))
        except Exception:
            return False

    def _detect_runtime_profile_core_bundles(self, profile=DEFAULT_PROFILE):
        """主动探测 runtime 里的 profile 级 core bundle, 并按 profile 名筛出需要的组合。

        这是对 REQUIRED_CORE_BUNDLES_BY_PROFILE 硬编码常量的自适应补充:
        - 先扫描 runtime/node_modules/@deepseek-ai/ 下所有有 cordis.patch.yml 的包;
        - 排除 client 侧包 (dsh-client-ui-xxx 等, 它们是 patch 不是 profile 层);
        - 从包的 description 推断它属于哪种 profile (web/headless/sdk/acp/base);
        - 按 profile 名匹配, 返回 [(profile 专用层), base 底座];

        返回 [core bundle 全名 (如 @deepseek-ai/dsh-base), ...], 空列表表示无法探测。
        """
        runtime_core_dir = os.path.join(DSH_DIR, "node_modules", "@deepseek-ai")
        if not os.path.isdir(runtime_core_dir):
            return []

        all_profile_bundles = []  # runtime 里所有 profile 级 core bundle
        for entry_name in os.listdir(runtime_core_dir):
            entry_path = os.path.join(runtime_core_dir, entry_name)
            patch_yml = os.path.join(entry_path, "cordis.patch.yml")
            pkg_json = os.path.join(entry_path, "package.json")
            if not os.path.isdir(entry_path) or not os.path.isfile(patch_yml):
                continue
            # 排除 client 侧包 (dsh-client-ui-xxx 等不是 profile 级)
            if entry_name.startswith("dsh-client-ui-"):
                continue
            # 有些 runtime 包也有 patch.yml 但不是 profile 级, 跳过明显非 profile 的
            # (host-*, gateway 等, 它们是 web-app 内部依赖, 不是独立 profile)
            if any(entry_name.startswith(prefix) for prefix in [
                "dsh-host-", "dsh-api-gateway", "dsh-sdk-minimal",
            ]):
                continue
            # 读 description 判断
            try:
                with open(pkg_json, "r", encoding="utf-8", errors="replace") as fh:
                    manifest = json.load(fh)
                description = (manifest.get("description") or "").lower()
            except Exception:
                description = ""

            # 识别各种 profile 类型
            is_base = "shared dsh core as a profile bundle" in description or "dsh-base" in entry_name
            is_web = "browser-surface" in description or ("web" in entry_name and "app" in entry_name)
            is_headless = "one-shot" in description or "headless" in entry_name
            is_sdk = ("sdk" in description and "minimal" not in description
                      and "sdk" in entry_name and "minimal" not in entry_name)
            is_acp = "acp" in description or "acp" in entry_name

            bundle_type = None
            if is_base:
                bundle_type = "base"
            elif is_web:
                bundle_type = "web"
            elif is_headless:
                bundle_type = "headless"
            elif is_sdk:
                bundle_type = "sdk"
            elif is_acp:
                bundle_type = "acp"
            else:
                continue   # 不认识的包跳过

            all_profile_bundles.append({
                "name": "@deepseek-ai/%s" % entry_name,
                "type": bundle_type,
            })

        if not all_profile_bundles:
            return []

        # 按 profile 名匹配: 所有 profile 都要 base + 对应的 profile 层
        type_to_bundle = {b["type"]: b["name"] for b in all_profile_bundles}
        required = []

        # 1) base 底座 (所有 profile 都要)
        if "base" in type_to_bundle:
            required.append(type_to_bundle["base"])

        # 2) profile 专用层
        profile_lower = profile.lower()
        # 尝试匹配 profile 名
        matched_profile_type = None
        for ptype in ["web", "headless", "sdk", "acp"]:
            if ptype in profile_lower and ptype in type_to_bundle:
                matched_profile_type = ptype
                break
        if matched_profile_type is None:
            # 兜底: 如果只有 base, 就只返回 base
            return required

        # 如果 profile 名匹配, 加专用层
        if matched_profile_type in type_to_bundle:
            required.append(type_to_bundle[matched_profile_type])

        return required

    def _ensure_core_bundles(self, profile=DEFAULT_PROFILE):
        """确保 profile 的 dsh.profile.bundles 包含必需的核心 bundle (幂等)。

        DSH v0.1.2-alpha.3 起框架不再自动注入 core bundles (如 @deepseek-ai/dsh-base,
        @deepseek-ai/dsh-web-app), 必须由 profile 的 bundles 列表显式声明。
        本函数负责:
        1) **先主动探测 runtime** 里的 profile 级 core bundle (自适应, 适合未来版本变化);
           探测失败/返回空 → 再用硬编码常量 REQUIRED_CORE_BUNDLES_BY_PROFILE 兜底。
        2) 检查 runtime 的 node_modules/@deepseek-ai/ 下确实存在这些包 (不存在则跳过,
           不强行写入 —— 避免 dsh-web-app 在 runtime 里缺失时导致 patch 加载失败);
        3) 把缺失的 core bundle 插入 bundles 列表最前端 (core 层是 patch 栈底层,
           必须在所有本地插件之前, 否则本地插件依赖的服务 (如 webServer) 不存在);

        注意: core bundles 只需要在 dsh.profile.bundles 数组里出现即可, 不需要写入
        dependencies —— 它们在 runtime 的 node_modules 里已经装好了 (框架自带),
        pnpm 不需要也不应该尝试安装它们。DSH 框架加载 bundle 时, 直接按名字在
        runtime/@deepseek-ai/ 下找对应的包, 不走 profile 的 node_modules。

        返回 (是否有变更, 完整 bundles 列表)。"""
        manifest = self.read_profile_manifest(profile)
        if manifest is None:
            return False, []

        # 1) 确定需要哪些 core bundles —— 优先主动探测, 失败再硬编码兜底
        required_cores = self._detect_runtime_profile_core_bundles(profile)
        if not required_cores:
            # 兜底: 用硬编码常量
            required_cores = list(REQUIRED_CORE_BUNDLES_BY_PROFILE.get(
                profile, _MINIMUM_CORE_BUNDLES))
            self.log("[core bundle] 主动探测无结果, 用硬编码常量: %s"
                     % ", ".join(required_cores))

        # 2) 检查 runtime 里实际存在哪些 —— 不存在的跳过 (core bundle 在 runtime 里不是普通
        #    依赖, 是框架自带的, 理论上应该全存在, 但万一 runtime 残缺就不要强行写进去)
        runtime_core_dir = os.path.join(DSH_DIR, "node_modules", "@deepseek-ai")
        available_cores = []
        missing_cores_in_runtime = []
        for core_name in required_cores:
            # core 包名格式: @deepseek-ai/dsh-base → 目录名就是 dsh-base
            pkg_dir_name = core_name.split("/", 1)[1] if "/" in core_name else core_name
            pkg_dir = os.path.join(runtime_core_dir, pkg_dir_name)
            if os.path.isdir(pkg_dir):
                available_cores.append(core_name)
            else:
                missing_cores_in_runtime.append(core_name)

        if missing_cores_in_runtime:
            self.log("[警告] core bundle 在 runtime 里找不到, 跳过: %s"
                     % ", ".join(missing_cores_in_runtime))

        if not available_cores:
            return False, []

        # 3) 检查 bundles 列表里缺失哪些 available_cores
        bundles = manifest.setdefault("dsh", {}).setdefault("profile", {}).setdefault("bundles", [])
        bundles_set = set(bundles)
        missing_cores_in_bundles = [c for c in available_cores if c not in bundles_set]

        if not missing_cores_in_bundles:
            return False, list(bundles)

        # 4) 把缺失的 core bundles 插到最前端 (保持 required_cores 里的顺序)
        #    先在 required_cores 里过滤出 bundles 里已有的和缺失的
        existing_core_in_bundles = [c for c in required_cores if c in bundles_set]
        # 找到 bundles 里第一个非 core 的位置 (在这之前插入)
        insert_at = 0
        for existing in existing_core_in_bundles:
            pos = bundles.index(existing)
            insert_at = max(insert_at, pos + 1)
        # 在 insert_at 处插入所有缺失的 cores, 保持它们在 required_cores 里的相对顺序
        # 但要确保 core 整体都在最底层 —— 如果已有 core 在 insert_at 前面, 我们不打乱它们
        for offset, new_core in enumerate(missing_cores_in_bundles):
            bundles.insert(insert_at + offset, new_core)

        self.log("已补 core bundles 到 dsh.profile.bundles: %s"
                 % ", ".join(missing_cores_in_bundles))

        # 注意: 不写 dependencies —— core bundles 在 runtime 里已装好,
        # profile 不需要 (也不应该) 自己 pnpm install 它们

        manifest["dsh"]["profile"]["bundles"] = bundles
        self.write_profile_manifest(profile, manifest)
        return True, list(bundles)

    def _prune_retired_bundles(self, profile=DEFAULT_PROFILE):
        """从 profile 的 dsh.profile.bundles 中移除官方已退役/合并的 bundle (幂等)。

        这些名字由旧版 dsh 写进 profile (例如 agent-team-web-profile 在 0.1.6 后合并进
        agent-team-profile), 新版安装里已不存在, 保留只会让每次启动打印
        "cannot resolve profile bundle ... skipping"。只改 bundles 列表, 不动 dependencies,
        不删除任何文件, 清理失败也不影响后续启动。返回是否发生变更。"""
        manifest = self.read_profile_manifest(profile)
        if manifest is None:
            return False
        bundles = manifest.get("dsh", {}).get("profile", {}).get("bundles")
        if not isinstance(bundles, list):
            return False
        removed_bundles = [name for name in bundles if name in RETIRED_OFFICIAL_BUNDLES]
        if not removed_bundles:
            return False
        manifest["dsh"]["profile"]["bundles"] = [
            name for name in bundles if name not in RETIRED_OFFICIAL_BUNDLES
        ]
        self.write_profile_manifest(profile, manifest)
        self.log("已清理官方已退役的 bundle: %s" % ", ".join(removed_bundles))
        return True

    def reconcile_bundles(self, profile=DEFAULT_PROFILE, removed=None):
        """把 dependencies 中声明 dsh.bundle 且未停用的包同步进 dsh.profile.bundles;
        停用的依赖包从 bundles 移除; removed 中列出的包 (本次移除操作的目标) 强制清除。

        DSH v0.1.2-alpha.3 起, 框架不再自动注入 core bundles (dsh-base / dsh-web-app 等),
        但本函数维护的"移除逻辑"只会移除 dependencies 里声明 bundle 的包 —— core bundle
        不在 dependencies 里, 所以 remove 分支不会碰它们 (符合注释里"永不触碰"的承诺)。
        但"补齐"逻辑只会从 dependencies 里扫描, core bundle 不在其中, 所以丢了也补不回来。
        解决: 开头先调 _ensure_core_bundles 把必需的 core bundle 注入 bundles 列表最前端,
        然后再做常规的本地插件 reconcile。

        返回 (是否有变更, 当前 bundles 列表)。"""
        # 前置: 确保 core bundles 存在 (v0.1.2-alpha.3+ 必需)
        core_changed = False
        try:
            core_changed, _ = self._ensure_core_bundles(profile)
        except Exception as error:
            self.log("[警告] 补 core bundles 失败 (不阻断): %s" % error)

        manifest = self.read_profile_manifest(profile)
        if manifest is None:
            return core_changed, []
        dependencies = manifest.get("dependencies") or {}
        profile_section = manifest.setdefault("dsh", {}).setdefault("profile", {})
        bundles = profile_section.get("bundles") or []
        disabled = set(profile_section.get("disabled") or [])
        removed = set(removed or [])
        changed = False
        # 新增/恢复: 声明 dsh.bundle 且未停用的依赖包
        for package_name in dependencies:
            if package_name in disabled:
                continue
            if package_name not in bundles and self.package_declares_bundle(package_name, profile):
                bundles.append(package_name)
                changed = True
        # 移除: 本次操作明确移除的包; 或仍在依赖中但已停用的包;
        # 或依赖中不再声明 bundle 的包 (更新后丢了声明)。内置 bundle 不在
        # dependencies 里, 不受影响。
        for package_name in list(bundles):
            in_dependencies = package_name in dependencies
            if package_name in removed:
                bundles.remove(package_name)
                changed = True
            elif in_dependencies and package_name in disabled:
                bundles.remove(package_name)
                changed = True
            elif in_dependencies and not self.package_declares_bundle(package_name, profile):
                bundles.remove(package_name)
                changed = True
        profile_section["bundles"] = bundles
        if changed or core_changed:
            self.write_profile_manifest(profile, manifest)
        return (changed or core_changed), list(bundles)

    def get_plugin_state(self, package_name, profile=DEFAULT_PROFILE):
        """返回插件当前状态: enabled / disabled / plain (非 bundle 依赖) / missing"""
        manifest = self.read_profile_manifest(profile)
        if manifest is None or package_name not in (manifest.get("dependencies") or {}):
            return "missing"
        if not self.package_declares_bundle(package_name, profile):
            return "plain"
        bundles = (manifest.get("dsh") or {}).get("profile", {}).get("bundles") or []
        disabled = (manifest.get("dsh") or {}).get("profile", {}).get("disabled") or []
        if package_name in bundles and package_name not in disabled:
            return "enabled"
        return "disabled"

    def get_installed_plugin_description(self, package_name, profile=DEFAULT_PROFILE):
        """读取已安装插件 package.json 的 description (插件管理列表的「功能描述」列)。
        纯本地读取, 无网络; 作用域包 @scope/name 走 node_modules/@scope/name;
        副本缺失或没有 description 时返回空串。"""
        manifest_dir = os.path.join(
            DSH_HOME_DIR, "profiles", profile, "node_modules", *(package_name.split("/")))
        manifest = self._load_plugin_manifest_file(manifest_dir)
        if not isinstance(manifest, dict):
            return ""
        return str(manifest.get("description") or "").strip()

    def set_plugin_enabled(self, package_name, profile=DEFAULT_PROFILE, enabled=True):
        """启用/停用一个已安装的 bundle 插件: 修改 dsh.profile.bundles 与停用列表。
        返回 True 表示成功; False 表示该包不是可启停的 bundle 插件。"""
        manifest = self.read_profile_manifest(profile)
        if manifest is None:
            return False
        if not self.package_declares_bundle(package_name, profile):
            return False
        profile_section = manifest.setdefault("dsh", {}).setdefault("profile", {})
        bundles = profile_section.get("bundles") or []
        disabled = profile_section.get("disabled") or []
        if enabled:
            if package_name in disabled:
                disabled.remove(package_name)
            if package_name not in bundles:
                bundles.append(package_name)
        else:
            if package_name in bundles:
                bundles.remove(package_name)
            if package_name not in disabled:
                disabled.append(package_name)
        profile_section["bundles"] = bundles
        profile_section["disabled"] = disabled
        return self.write_profile_manifest(profile, manifest)

    def install_plugin(self, package_spec, profile=DEFAULT_PROFILE):
        """安装插件到指定 profile (转发给 pnpm add), 失败抛异常。
        安装成功后自动把声明 dsh.bundle 的包同步进 dsh.profile.bundles,
        无需手动编辑 package.json。"""
        arguments = ["add", package_spec]
        mirror, is_auto = self.resolve_mirror()
        if not is_auto:
            arguments.append("--registry=%s" % NPM_REGISTRY[mirror])
        self.log("开始安装插件: %s (profile: %s) ..." % (package_spec, profile))
        before = self.list_installed_plugins(profile)
        exit_code, _output = self.run_plugin_command(profile, arguments)
        after = self.list_installed_plugins(profile)
        added = [name for name in after if name not in before]
        if exit_code != 0 and not added:
            # pnpm 非 0 且没有任何新依赖写入 -> 真失败
            raise RuntimeError("插件安装失败 (退出码 %s), 请查看上方日志" % exit_code)
        if exit_code != 0 and added:
            # pnpm 因 ERR_PNPM_IGNORED_BUILDS 等警告以非 0 退出, 但包实际已写入依赖
            self.log("pnpm 返回非 0 (可能是构建脚本忽略警告), 但已写入依赖: %s"
                     % ", ".join(added))
        changed, bundles = self.reconcile_bundles(profile)
        self.log("插件安装成功: %s" % package_spec)
        if changed:
            self.log("已自动同步编排层 (dsh.profile.bundles): %s" % ", ".join(bundles))
        return True

    def bundled_plugin_dirs(self):
        """返回程序目录 plugins/ 下所有内置插件目录 (含 package.json 的子目录)。
        内置插件 (dsh-archive-purge / dsh-session-rewind / dsh-file-browser /
        dsh-usage-stats / dsh-session-import) 以源码形式随绿色版一起发布, 需要时用 file: 本地安装。"""
        result = []
        plugins_root = os.path.join(BASE_DIR, "plugins")
        if not os.path.isdir(plugins_root):
            return result
        for entry_name in sorted(os.listdir(plugins_root)):
            entry_path = os.path.join(plugins_root, entry_name)
            if os.path.isfile(os.path.join(entry_path, "package.json")):
                result.append(entry_path)
        return result

    def _installed_plugin_ready(self, profile, package_name):
        """判断一个内置插件是否"真的已装好": node_modules 下存在真实的包目录。

        为什么不能只看 profile 的 dependencies (2026-10-27):
        `list_installed_plugins()` 只读 package.json 的 dependencies, 若用户手工删掉
        `node_modules/<包名>`, 或 pnpm 链接丢失, 旧逻辑会认为"已装 → 跳过安装",
        这台机器上的该插件就永远修不回来 (update_bundled_plugins 也只会记 not_installed)。
        这里额外确认副本存在 (含 package.json), 让 install_bundled_plugins 能自动补装。
        兼容 pnpm 布局: node_modules/<包名> 是符号链接, 先 realpath 再判断。"""
        module_dir = os.path.join(DSH_HOME_DIR, "profiles", profile,
                                  "node_modules", package_name)
        module_dir = os.path.realpath(module_dir)
        return os.path.isfile(os.path.join(module_dir, "package.json"))

    def install_bundled_plugins(self, profile=DEFAULT_PROFILE):
        """把程序目录 plugins/ 下所有内置插件批量装到指定 profile (已装的跳过)。
        返回 (本次新装列表, 已存在跳过列表, 失败列表); 单个失败不中断其余插件。
        安装环境后自动调用 (2026-08-17, 需求: 安装环境最后把所有计划内置插件都装上);
        插件管理窗口的「一键安装内置插件」按钮也复用本方法。

        跳过判定 = dependencies 里有 **且** node_modules 副本存在 (见
        `_installed_plugin_ready`): 清单里有但副本被删/装坏的插件会被自动补装,
        避免"这台机器的插件永远是坏的"。

        若插件 package.json 含 launcher.defaultDisabled=true, 安装成功后自动
        加入 dsh.profile.disabled 列表 (用户可在插件管理界面手动启用)。"""
        installed_now = []
        skipped = []
        failed = []
        already_installed = self.list_installed_plugins(profile)
        for folder in self.bundled_plugin_dirs():
            try:
                with open(os.path.join(folder, "package.json"), "r", encoding="utf-8") as file_handle:
                    manifest = json.load(file_handle)
            except Exception as error:
                failed.append(os.path.basename(folder))
                self.log("[警告] 读取内置插件 %s 的 package.json 失败: %s" % (folder, error))
                continue
            package_name = manifest.get("name") or ""
            if not package_name:
                failed.append(os.path.basename(folder))
                self.log("[警告] 内置插件 %s 缺少 name 字段, 已跳过" % folder)
                continue
            if package_name in already_installed and self._installed_plugin_ready(profile, package_name):
                skipped.append(package_name)
                continue
            if package_name in already_installed:
                # 清单里声明了但副本缺失 (用户手删 node_modules / 链接丢失): 重新装一次
                self.log("[插件] %s 在 package.json 里声明过但 node_modules 副本缺失, 自动补装"
                         % package_name)
            spec = "file:" + folder.replace("\\", "/")
            try:
                self.install_plugin(spec, profile)
                installed_now.append(package_name)
                # 检查插件是否声明了"默认停用"标记
                launcher_section = manifest.get("launcher") or {}
                if launcher_section.get("defaultDisabled"):
                    self.set_plugin_enabled(package_name, profile, enabled=False)
                    self.log("[插件] %s 已安装但按 launcher.defaultDisabled 标记默认停用"
                             % package_name)
            except Exception as error:
                failed.append(package_name)
                self.log("[警告] 内置插件 %s 安装失败: %s" % (package_name, error))
        return installed_now, skipped, failed

    def _plugin_tree_hashes(self, root):
        """收集目录内所有文件的相对路径 -> MD5, 返回 {相对路径: md5}。
        用于对比内置插件源码与 profile 内已安装副本是否一致。"""
        result = {}
        if not os.path.isdir(root):
            return result
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            for name in sorted(filenames):
                full_path = os.path.join(dirpath, name)
                relative = os.path.relpath(full_path, root)
                try:
                    with open(full_path, "rb") as file_handle:
                        result[relative] = hashlib.md5(file_handle.read()).hexdigest()
                except OSError:
                    result[relative] = "<unreadable>"
        return result

    def _load_plugin_manifest_file(self, plugin_dir):
        """读取某个插件目录下的 package.json, 失败返回 None (给清单比较用)"""
        manifest_path = os.path.join(plugin_dir, "package.json")
        try:
            with open(manifest_path, "r", encoding="utf-8") as file_handle:
                return json.load(file_handle)
        except (OSError, ValueError):
            return None

    def _plugin_manifests_match_after_core_sync(self, source_dir, installed_dir,
                                                host_version_map=None):
        """判断源码与已装副本的 package.json 是否"只在核心依赖版本上有差别"。

        背景 (2026-10-27 实测): 自愈流程 `_heal_profile_dependencies()` 会把本地插件
        package.json 里 `@deepseek-ai/*` 的核心依赖改写成宿主已装版本 (如 rc.3 → rc.4),
        而 `plugins/` 里随包分发的是发版时的旧版本号。若按原始哈希比对, 这两个文件会
        永远"不一致" → 每次同步都报"已更新", 还会把宿主版本改回旧版并反复重写文件。
        这里把两侧的核心依赖都归一化到宿主版本后再比较: 只有其它字段真的变了才算不同。
        host_version_map 可由调用方传入 (批量同步时只扫一次核心版本, 省重复扫盘)。
        返回 True 表示"除核心依赖版本外完全一致, 可视为同一份清单"。"""
        source_manifest = self._load_plugin_manifest_file(source_dir)
        installed_manifest = self._load_plugin_manifest_file(installed_dir)
        if source_manifest is None or installed_manifest is None:
            return False
        if host_version_map is None:
            host_version_map = self._host_core_versions()
        self._sync_manifest_core_deps(source_manifest, host_version_map, "", quiet=True)
        self._sync_manifest_core_deps(installed_manifest, host_version_map, "", quiet=True)
        # peerDependencies 已不再同步版本 (见 _sync_manifest_core_deps 的说明), 这里把
        # 两侧 peer 的版本写法统一成 "*" 再比较: 只关心"声明了哪些 peer", 不关心写的是
        # "*" 还是历史遗留的宿主精确版本, 避免每次同步都误判"有新版本"。
        for side_manifest in (source_manifest, installed_manifest):
            peer_dependencies = side_manifest.get("peerDependencies")
            if isinstance(peer_dependencies, dict):
                side_manifest["peerDependencies"] = {name: "*" for name in peer_dependencies}
        return source_manifest == installed_manifest

    def _normalize_installed_plugin_manifest(self, installed_dir, host_version_map=None):
        """把已装副本 package.json 的核心依赖重新对齐到宿主已装版本。

        镜像源码后必须调用: 随包源码里的核心依赖版本可能低于宿主 (发版时钉的旧版),
        直接留在已装副本里会让"自愈"成果被覆盖, 还会让下次比对永远不一致。
        返回是否发生了改动。"""
        manifest = self._load_plugin_manifest_file(installed_dir)
        if manifest is None:
            return False
        if host_version_map is None:
            host_version_map = self._host_core_versions()
        plugin_label = "已装插件 %s" % os.path.basename(os.path.normpath(installed_dir))
        if not self._sync_manifest_core_deps(manifest, host_version_map, plugin_label):
            return False
        manifest_path = os.path.join(installed_dir, "package.json")
        try:
            with open(manifest_path, "w", encoding="utf-8") as file_handle:
                json.dump(manifest, file_handle, ensure_ascii=False, indent=2)
                file_handle.write("\n")
        except OSError as error:
            self.log("[警告] 写回 %s 的 package.json 失败: %s" % (plugin_label, error))
            return False
        return True

    def update_bundled_plugins(self, profile=DEFAULT_PROFILE, package_names=None):
        """把已安装的内置插件一键更新为程序目录 plugins/ 的最新源码 (重装最新版)。

        背景: install_bundled_plugins() 对已安装的插件直接跳过, 而 profile 的
        node_modules 里是 file: 依赖的独立拷贝 (nodeLinker=hoisted, 并非指向
        plugins/ 源码的链接), 因此内置插件源码更新后, 已装副本不会自动同步 ——
        导致"别的电脑更新了插件, 这台机器还是旧版"(如用量统计的余额功能)。
        本方法逐文件对比源码与已装副本的哈希, 不一致时把源码镜像进已装副本
        (只写变化的文件, 避免重写被服务占用的未变化文件; 源码中已删除的陈旧
        文件一并清理), 实现一键同步最新版。

        package_names: 仅更新指定插件 (None = 更新全部已安装的内置插件)。

        返回 (updated, up_to_date, not_installed, failed):
          updated        已更新插件名列表
          up_to_date     已是最新、无需更新的插件名列表
          not_installed  未安装(或不在 node_modules)的内置插件名列表
          failed         [(插件名, 失败原因), ...]
        """
        updated, up_to_date, not_installed, failed = [], [], [], []
        installed = self.list_installed_plugins(profile)
        want = set(package_names or [])
        # 核心版本表整轮只扫一次 (每个插件比清单都要用, 重复扫盘没必要)
        host_version_map = self._host_core_versions()
        for folder in self.bundled_plugin_dirs():
            try:
                with open(os.path.join(folder, "package.json"), "r",
                          encoding="utf-8") as file_handle:
                    manifest = json.load(file_handle)
            except Exception as error:
                failed.append((os.path.basename(folder),
                               "读取 package.json 失败: %s" % error))
                continue
            package_name = manifest.get("name") or ""
            if not package_name:
                failed.append((os.path.basename(folder), "package.json 缺少 name 字段"))
                continue
            if want and package_name not in want:
                continue
            if package_name not in installed:
                not_installed.append(package_name)
                continue
            module_dir = os.path.join(DSH_HOME_DIR, "profiles", profile,
                                      "node_modules", package_name)
            module_dir = os.path.realpath(module_dir)  # 兼容符号链接布局, 写到真实目录
            if not os.path.isdir(module_dir):
                not_installed.append(package_name)
                continue
            try:
                installed_manifest_before = self._load_plugin_manifest_file(module_dir)
                source_default_disabled = bool((manifest.get("launcher") or {}).get("defaultDisabled"))
                installed_default_disabled_before = bool(
                    ((installed_manifest_before or {}).get("launcher") or {}).get("defaultDisabled"))
                newly_marked_default_disabled = source_default_disabled and not installed_default_disabled_before
                source_hashes = self._plugin_tree_hashes(folder)
                installed_hashes = self._plugin_tree_hashes(module_dir)
                # package.json 的 @deepseek-ai/* 核心依赖版本会被自愈流程改成宿主版本,
                # 与随包源码天然不同; 这种"只差核心依赖版本"的差异不算源码更新,
                # 否则每次同步都报"已更新"还会把宿主版本改回旧版 (2026-10-27 实测)。
                if self._plugin_manifests_match_after_core_sync(folder, module_dir,
                                                               host_version_map):
                    source_hashes.pop("package.json", None)
                    installed_hashes.pop("package.json", None)
                if source_hashes == installed_hashes:
                    up_to_date.append(package_name)
                    continue
                # 镜像源码 -> 已装副本: 只写内容变化的文件 + 删除源码中已不存在的陈旧文件
                source_files = set(source_hashes.keys())
                installed_files = set(installed_hashes.keys())
                errors = []
                copied_manifest = False
                for relative in sorted(source_files):
                    if installed_hashes.get(relative) == source_hashes[relative]:
                        continue  # 内容一致, 不重写 (避免触碰被服务占用的未变化文件)
                    src_path = os.path.join(folder, relative)
                    dst_path = os.path.join(module_dir, relative)
                    try:
                        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
                        shutil.copy2(src_path, dst_path)
                        if relative == "package.json":
                            copied_manifest = True
                    except OSError as error:
                        errors.append("%s: %s" % (relative, error))
                for relative in sorted(installed_files - source_files):
                    stale_path = os.path.join(module_dir, relative)
                    try:
                        if os.path.isfile(stale_path):
                            os.remove(stale_path)
                    except OSError as error:
                        errors.append("删除陈旧文件 %s: %s" % (relative, error))
                # 刚镜像过去的 package.json 里可能钉着发版时的旧核心版本, 立刻对齐回宿主版本
                if copied_manifest and self._normalize_installed_plugin_manifest(
                        module_dir, host_version_map):
                    self.log("已把内置插件 %s 的核心依赖重新对齐到宿主版本" % package_name)
                if errors:
                    failed.append((package_name, "; ".join(errors[:5])))
                    self.log("[警告] 内置插件 %s 更新不完整: %s"
                             % (package_name, "; ".join(errors)))
                else:
                    updated.append(package_name)
                    self.log("已把内置插件 %s 更新为 plugins/%s 最新源码"
                             % (package_name, package_name))
                if newly_marked_default_disabled:
                    # 插件从"默认启用"改为 launcher.defaultDisabled=true 时, 老用户 profile 里
                    # 已经把它写进启用列表; 这里一次性停用并移入 disabled。已装副本的 package.json
                    # 同步后也带有 defaultDisabled 标记, 之后用户手动启用不会被再次强制停用。
                    if self.set_plugin_enabled(package_name, profile, enabled=False):
                        self.log("[插件] %s 新标记为默认停用, 已从启用列表移到停用列表(可在插件管理手动启用)"
                                 % package_name)
            except Exception as error:
                failed.append((package_name, str(error)))
                self.log("[警告] 内置插件 %s 更新失败: %s" % (package_name, error))
        return updated, up_to_date, not_installed, failed

    def mark_bundled_plugin_sync_pending(self):
        """写入"绿色版更新后需同步一次内置插件"标记 (由 run_post_update_bundled_sync 消费)。

        绿色版更新流程: 启动器写标记 -> 退出 -> 独立更新程序覆盖 -> 重启。
        标记放在 runtime/ 下 (更新程序不替换 runtime/), 重启后新启动器检测到
        标记即自动同步一次内置插件 (先补装新增的, 再把已装副本更新为最新源码)。

        2026-10-27 起标记只是触发条件之一: 另有 runtime/last_run_version.txt 记录
        上次同步成功的本体版本号, 版本号变化同样会触发同步 (覆盖手动解压覆盖更新的
        情形, 那种更新没有标记)。两者都在同步成功后才清除/写入。"""
        try:
            with open(os.path.join(RUNTIME_DIR, "pending_bundled_plugin_check"),
                      "w", encoding="utf-8") as file_handle:
                file_handle.write("green-update")
        except OSError:
            pass

    def read_last_run_version(self):
        """读取上次启动时记录的绿色版本体版本号 (缺失/损坏/未写过一律返回空串)。

        用途: 检测"用户更新了绿色版本体"这一事件, 作为内置插件自动同步的触发条件
        (见 bundled_sync_pending)。空串表示"本机还没有成功同步过任何一次"。"""
        try:
            with open(LAST_RUN_VERSION_FILE, "r", encoding="utf-8") as file_handle:
                return (file_handle.read() or "").strip()
        except OSError:
            return ""

    def write_last_run_version(self):
        """记录本次启动的本体版本号 (只在同步成功后才写, 失败留待下次启动重试)"""
        try:
            os.makedirs(RUNTIME_DIR, exist_ok=True)
            with open(LAST_RUN_VERSION_FILE, "w", encoding="utf-8") as file_handle:
                file_handle.write(GREEN_VERSION)
        except OSError as error:
            self.log("[警告] 记录绿色版版本号失败: %s" % error)

    def plugins_source_fingerprint(self):
        """计算 plugins/ 下全部内置插件源码的指纹 (相对路径 + 文件内容 MD5)。

        用途: 本体版本号没变、但插件源码被改动时, 也能发现"已装副本落后于源码"。
        返回 32 位十六进制字符串; 一个内置插件都没有时返回空串 (调用方按"不比对"处理)。
        13 个插件合计约 1MB, 启动时读一遍耗时可忽略; 内容哈希不受复制/改时间戳影响,
        比单看文件大小或修改时间更确定。"""
        digest = hashlib.md5()
        has_file = False
        for folder in self.bundled_plugin_dirs():
            for dirpath, dirnames, filenames in os.walk(folder):
                dirnames.sort()   # 固定遍历顺序, 保证同一份源码每次算出同一个指纹
                for name in sorted(filenames):
                    full_path = os.path.join(dirpath, name)
                    relative = os.path.relpath(full_path, BASE_DIR)
                    try:
                        with open(full_path, "rb") as file_handle:
                            body = file_handle.read()
                    except OSError:
                        body = b"<unreadable>"
                    digest.update(relative.encode("utf-8"))
                    digest.update(hashlib.md5(body).hexdigest().encode("utf-8"))
                    has_file = True
        if not has_file:
            return ""
        return digest.hexdigest()

    def read_plugins_source_fingerprint(self):
        """读取上次成功同步时记录的插件源码指纹 (缺失/损坏返回空串)。"""
        try:
            with open(PLUGIN_SOURCE_FINGERPRINT_FILE, "r", encoding="utf-8") as file_handle:
                return (file_handle.read() or "").strip()
        except OSError:
            return ""

    def write_plugins_source_fingerprint(self):
        """记录本次同步时的插件源码指纹 (只在同步成功后写)。"""
        try:
            os.makedirs(RUNTIME_DIR, exist_ok=True)
            with open(PLUGIN_SOURCE_FINGERPRINT_FILE, "w", encoding="utf-8") as file_handle:
                file_handle.write(self.plugins_source_fingerprint())
        except OSError as error:
            self.log("[警告] 记录内置插件源码指纹失败: %s" % error)

    def clear_bundled_sync_marker(self):
        """删除"绿色版更新后需同步"标记 (同步成功后才删, 失败保留以便下次重试)"""
        marker = os.path.join(RUNTIME_DIR, "pending_bundled_plugin_check")
        try:
            if os.path.isfile(marker):
                os.remove(marker)
        except OSError:
            pass

    def bundled_sync_pending(self):
        """判断本次启动是否需要自动同步一次内置插件, 返回 (是否需要, 上次记录版本号)。

        两个触发条件, 任一成立即需要:
          1) runtime/pending_bundled_plugin_check 标记存在 —— 走启动器内更新流程
             (更新前 mark_bundled_plugin_sync_pending() 写入, 更新程序保留 runtime/)。
          2) 上次启动记录的版本号与当前 GREEN_VERSION 不同 (没记录过也算不同) ——
             用户用其它方式换了本体 (手动解压覆盖 zip / 直接替换程序文件), 这类更新
             没有标记, 只能靠版本号发现。
        条件 2 是 2026-10-27 补上的: 此前只有标记一条路, 手动覆盖更新的用户永远不会
        触发自动同步, 表现为"更新完内置插件还是旧版, 也没有任何提示"。没记录过版本号
        也按"需要同步"处理, 使刚升级到本版本的机器立刻补一次同步 (同步完才写版本号)。
        条件 3 是 2026-11-06 补上的: 本体版本号不变、只改了 plugins/ 里某个插件的源码时,
        前两条都不成立 -> 已装副本永远不更新, 桌面端一直跑旧插件 (本次"观星插件改动
        不生效"就是这一类)。改为比对 plugins/ 源码指纹, 有差异就同步一次。"""
        marker = os.path.join(RUNTIME_DIR, "pending_bundled_plugin_check")
        previous_version = self.read_last_run_version()
        version_changed = previous_version != GREEN_VERSION
        source_fingerprint = self.plugins_source_fingerprint()
        recorded_fingerprint = self.read_plugins_source_fingerprint()
        fingerprint_changed = bool(source_fingerprint) and (source_fingerprint != recorded_fingerprint)
        return (os.path.isfile(marker) or version_changed or fingerprint_changed), previous_version

    def run_post_update_bundled_sync(self):
        """启动时自动同步一次内置插件 (幂等: 无标记且版本未变直接返回 None)。

        执行顺序: 先装"新增的内置插件"(以前版本没有、老用户机器上不存在的)
        → 再更新"已装但源码变了的"(老插件新源码同步). 两个阶段都有独立日志。
        GUI 启动与 --start 无界面启动都会调用, 保证更新后首次启动即完成同步。
        仅在两阶段都无失败时记录版本号并清除标记; 失败则保留, 下次启动自动重试。

        返回摘要字典 {new, updated, up_to_date, failed, previous} 供 GUI 弹提示;
        本函数不弹窗 (GUI 线程安全由调用方负责)。"""
        pending, previous_version = self.bundled_sync_pending()
        if not pending:
            return None
        newly_installed, updated, up_to_date, failed = [], [], [], []
        try:
            # 阶段 1: 装新增的内置插件 (以前版本没有, 老用户机器上不存在的)。
            newly_installed, _skipped, install_failed = self.install_bundled_plugins()
            # 阶段 2: 更新已装但源码变了的。
            updated, up_to_date, _not_installed, update_failed = self.update_bundled_plugins()
            failed = list(install_failed) + [name for (name, _reason) in update_failed]
            summary = []
            if newly_installed:
                summary.append("新装 %d 个: %s" % (len(newly_installed), ", ".join(newly_installed)))
            if updated:
                summary.append("更新 %d 个: %s" % (len(updated), ", ".join(updated)))
            if up_to_date:
                summary.append("其余 %d 个已是最新" % len(up_to_date))
            if failed:
                summary.append("失败: %s" % "; ".join(failed))
            if previous_version and previous_version != GREEN_VERSION:
                self.log("检测到绿色版本体版本变化 (%s → %s), 自动同步内置插件 → %s"
                         % (previous_version, GREEN_VERSION,
                            "；".join(summary) if summary else "(无可同步)"))
            elif previous_version == "":
                # 本机第一次做这项同步 (还没有版本记录): 日志里区分开, 便于排查
                self.log("首次检查内置插件 → "
                         + ("；".join(summary) if summary else "(无可同步)"))
            else:
                self.log("绿色版更新完成, 自动同步内置插件 → "
                         + ("；".join(summary) if summary else "(无可同步)"))
            if failed:
                self.log("[警告] 内置插件同步未全部完成, 保留待同步标记, 下次启动自动重试; "
                         "也可以打开「插件管理」点「一键安装内置插件」手动重试")
            else:
                self.write_last_run_version()
                self.write_plugins_source_fingerprint()
                self.clear_bundled_sync_marker()
        except Exception as error:
            failed = ["%s" % error]
            self.log("[警告] 绿色版更新后的内置插件自动同步失败: %s" % error)
        return {
            "new": newly_installed,
            "updated": updated,
            "up_to_date": up_to_date,
            "failed": failed,
            "previous": previous_version,
        }

    def remove_plugin(self, package_name, profile=DEFAULT_PROFILE):
        """从指定 profile 移除插件 (转发给 pnpm remove), 失败抛异常。
        移除后同步编排层, 把已卸载的包从 dsh.profile.bundles 清掉。"""
        self.log("开始移除插件: %s (profile: %s) ..." % (package_name, profile))
        exit_code, _output = self.run_plugin_command(profile, ["remove", package_name])
        if exit_code != 0:
            raise RuntimeError("插件移除失败 (退出码 %s), 请查看上方日志" % exit_code)
        changed, bundles = self.reconcile_bundles(profile, removed=[package_name])
        self.log("插件移除成功: %s" % package_name)
        if changed:
            self.log("已同步编排层 (dsh.profile.bundles): %s" % ", ".join(bundles))
        return True

    def list_installed_plugins(self, profile=DEFAULT_PROFILE):
        """读取 profile 的 package.json, 返回已安装插件字典 {包名: 版本}
        注意: 这是 dsh plugin 命令实际维护的插件清单 (dependencies 字段)"""
        package_json = os.path.join(DSH_HOME_DIR, "profiles", profile, "package.json")
        dependencies = {}
        if os.path.isfile(package_json):
            try:
                with open(package_json, "r", encoding="utf-8") as file_handle:
                    manifest = json.load(file_handle)
                dependencies = manifest.get("dependencies") or {}
            except Exception as error:
                self.log("读取 profile 插件清单失败: %s" % error)
        return dependencies

    def _query_npm_package_latest(self, package_name):
        """查单个 npm 包的 latest 版本 + 发布时间 (一次 HTTP GET, 并发安全)。
        返回 dict: {latest: str|None, published_at: str|None, known: bool}
        known=False 表示该包不在 npm registry (404), 通常是内置插件 / git 源 / 私有源。"""
        mirror, _is_auto = self.resolve_mirror()
        registry_root = NPM_REGISTRY.get(mirror) or NPM_REGISTRY["official"]
        url = "%s/%s" % (registry_root, package_name)
        fallback_url = (NPM_REGISTRY["official"] + "/" + package_name) \
            if mirror != "official" else None
        last_error = None
        for try_url in (url, fallback_url):
            if not try_url:
                continue
            try:
                request = urllib.request.Request(
                    try_url,
                    headers={"User-Agent": "DSH-Launcher/%s" % GREEN_VERSION})
                with urllib.request.urlopen(request, timeout=15) as response:
                    data = json.loads(response.read().decode("utf-8"))
                latest = (data.get("dist-tags") or {}).get("latest")
                time_map = data.get("time") or {}
                published_iso = time_map.get(latest, "") if latest else ""
                published_at = published_iso.replace("T", " ")[:16] if published_iso else ""
                return {"latest": latest, "published_at": published_at, "known": True}
            except urllib.error.HTTPError as error:
                # 404 = 该包不在 npm (内置插件 / git 源), 明确 known=False, 不重试
                if error.code == 404:
                    return {"latest": None, "published_at": None, "known": False}
                last_error = error
            except Exception as error:
                last_error = error
        self.log("npm registry 查询 %s 失败: %s" % (package_name, last_error))
        return {"latest": None, "published_at": None, "known": False}

    def check_plugin_updates(self, profile=DEFAULT_PROFILE, package_names=None):
        """检查已安装插件的 npm registry 是否有更新版本 (自动过滤内置插件)。

        内置插件 (程序目录 plugins/<name> 下有源码) 随绿色版一起更新,
        不走 npm registry —— 本函数用 bundled_plugin_dirs() 自动排除它们,
        只查 profile 里用户自己装的第三方插件。

        返回 list[dict], 每项: {name, installed, latest, published_at, has_update, known}
        known=False 表示该包不在 npm registry (第三方但 git 源/私有), has_update 一律 False。
        package_names=None 时查所有已安装第三方插件; 否则只查指定子集 (自动过滤内置)。
        用 ThreadPool 并发查询, 10+ 个插件通常 2-3 秒完成。"""
        installed = self.list_installed_plugins(profile)
        if not installed:
            return []
        # 取内置插件包名集合, 自动排除 (内置随绿色版走, 不走 npm update)
        bundled_dirs = self.bundled_plugin_dirs()
        bundled_names = {os.path.basename(folder) for folder in bundled_dirs}
        if package_names:
            # 调用方指定了子集, 也过滤掉内置
            names = [n for n in package_names if n not in bundled_names and n in installed]
        else:
            names = sorted(n for n in installed.keys() if n not in bundled_names)
        if not names:
            self.log("插件更新检查跳过: 全部是内置插件")
            return []

        def _query_one(name):
            result = self._query_npm_package_latest(name)
            current = installed.get(name, "")
            has_update = False
            if result["known"] and result["latest"] and current \
                    and self._green_version_tuple(result["latest"]) \
                    > self._green_version_tuple(current):
                has_update = True
            return {
                "name": name,
                "installed": current,
                "latest": result["latest"],
                "published_at": result["published_at"],
                "has_update": has_update,
                "known": result["known"],
            }

        results = []
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for item in pool.map(_query_one, names):
                results.append(item)
        update_count = sum(1 for r in results if r["has_update"])
        self.log("插件更新检查完成: %d 个第三方包, %d 有更新" % (len(results), update_count))
        return results

    def update_plugins(self, package_names, profile=DEFAULT_PROFILE):
        """批量更新指定插件 (自动过滤内置)。逐包执行 dsh plugin add @<包>@latest,
        失败不阻断其他。返回 (成功列表, 失败列表)。"""
        bundled_dirs = self.bundled_plugin_dirs()
        bundled_names = {os.path.basename(folder) for folder in bundled_dirs}
        # 自动跳过内置 (内置靠 update_bundled_plugins 走)
        names = [n for n in package_names if n not in bundled_names]
        if not names:
            self.log("update_plugins: 全部是内置插件, 跳过")
            return [], []

        succeeded = []
        failed = []
        for package_name in package_names:
            self.log("更新插件: %s → latest ..." % package_name)
            try:
                exit_code, output = self.run_plugin_command(
                    profile, ["add", "%s@latest" % package_name])
                if exit_code != 0:
                    failed.append((package_name, "退出码 %d: %s" % (exit_code, output[-300:])))
                else:
                    succeeded.append(package_name)
                    self.log("插件更新成功: %s" % package_name)
            except Exception as error:
                failed.append((package_name, str(error)))
                self.log("插件更新异常 %s: %s" % (package_name, error))
        return succeeded, failed

    def classify_installed_plugin_compat(self, package_name, host_versions, profile=DEFAULT_PROFILE):
        """读取已安装插件在本地产物里的 package.json, best-effort 判定其与当前核心的兼容状态。
        纯本地读取、无网络; 返回 _classify_core_compat 的 result dict (status/detail)。
        作用域包 @deepseek-ai/... 的产物在 node_modules/@deepseek-ai/<子名>/package.json,
        其余在 node_modules/<包名>/package.json; 找不到产物或读取失败视为 unknown (2026-09-10)。"""
        # 作用域包 @scope/name 的目录形态是 node_modules/@scope/name
        manifest_path = os.path.join(
            DSH_HOME_DIR, "profiles", profile, "node_modules", *(package_name.split("/")))
        manifest_path = os.path.join(manifest_path, "package.json")
        manifest = None
        if os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as file_handle:
                    manifest = json.load(file_handle)
            except Exception as error:
                self.log("读取已安装插件产物 manifest 失败 (%s): %s" % (package_name, error))
        return _classify_core_compat(manifest, host_versions)

    @staticmethod
    def _is_dsh_plugin_package(package):
        """判断一个 npm 包是否像可安装的 dsh 插件 (过滤无关的普通 npm 包)
        判断依据: 包名 / 关键词 / 描述 任一命中 dsh 相关特征"""
        name = (package.get("name") or "").lower()
        keywords = " ".join(package.get("keywords") or []).lower()
        description = (package.get("description") or "").lower()
        if "dsh" in name:
            return True
        if "dsh" in keywords or "dsh-plugin" in keywords or "deepseek-harness" in keywords:
            return True
        if "dsh" in description or "deepseek harness" in description \
                or "deepseek-harness" in description:
            return True
        return False

    def search_npm_plugins(self, keyword, size=100):
        """通过 npm 注册表 (国内镜像优先) 搜索 dsh 插件, 返回列表
        结果只保留与 dsh 相关的包 (见 _is_dsh_plugin_package), 每项:
        {name, version, description, url, source='npm'}; 搜索失败抛异常"""
        mirror, is_auto = self.resolve_mirror()
        # auto 模式同样国内优先 (官方 registry 在国内访问很慢)
        registry = NPM_REGISTRY["cn"] if mirror == "cn" or is_auto else NPM_REGISTRY["official"]
        encoded_keyword = urllib.parse.quote(keyword)
        url = "%s/-/v1/search?text=%s&size=%d" % (registry, encoded_keyword, size)
        self.log("正在搜索插件: %s" % url)
        request = urllib.request.Request(url, headers={"User-Agent": "DSH-Launcher/1.0"})
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.load(response)
        plugins = []
        for item in payload.get("objects", []):
            package = item.get("package", {})
            if not self._is_dsh_plugin_package(package):
                continue
            # 排除 DeepSeek 官方自带/内置插件: 它们都是 @deepseek-ai/* 作用域,
            # 不该作为"可搜索的第三方插件"列出来 (2026-09-10)
            package_name = package.get("name", "")
            if package_name.startswith("@deepseek-ai/"):
                continue
            plugins.append({
                "name": package_name,
                "version": package.get("version", ""),
                "description": (package.get("description") or "").strip(),
                "url": package.get("links", {}).get("npm", ""),
                "source": "npm",
            })
        self.log("搜索到 %d 个相关结果" % len(plugins))
        return plugins

    def fetch_github_topic_plugins(self, topic="dsh-plugin"):
        """抓取 GitHub 官方话题页第一页热门仓库 (按星标排序, 约 20 个), 返回列表
        每项: {name(owner/repo), version='GitHub', description, url, source='github'}
        页面结构变化或网络失败时抛异常"""
        url = "https://github.com/topics/%s" % topic
        self.log("正在抓取 GitHub 官方话题页: %s" % url)
        ssl_context = ssl.create_default_context()
        request = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urllib.request.urlopen(request, context=ssl_context, timeout=30) as response:
            html = response.read().decode("utf-8", "ignore")
        # 仓库条目链接形如 href="/owner/repo" 且 class 含 "Link text-bold wb-break-word"
        pattern = re.compile(
            r'href="/([^"/]+/[^"/]+)"[^>]*class="Link text-bold wb-break-word">([^<]+)</a>')
        plugins = []
        seen = set()
        for owner_repo, repo_name in pattern.findall(html):
            if owner_repo in seen:
                continue
            seen.add(owner_repo)
            plugins.append({
                "name": owner_repo,                       # 形如 owner/repo
                "version": "GitHub",
                "description": repo_name,
                "url": "https://github.com/%s" % owner_repo,
                "source": "github",
            })
        self.log("GitHub 官方话题页抓到 %d 个热门仓库" % len(plugins))
        return plugins

    def fetch_plugin_manifest(self, package_name):
        """抓取 npm 插件 @latest 的 manifest (dependencies/peerDependencies/version)。
        走当前镜像源 (与安装一致); 失败返回 None。供 npm 搜索结果兼容判定用 (2026-09-10)。"""
        mirror, _is_auto = self.resolve_mirror()
        registry_root = NPM_REGISTRY[mirror]
        # 作用域包 @xxx/yyy 里的 @ 必须保留原样: quote 默认会把 @ 编成 %40,
        # npmmirror 等镜像对 /%40xxx/yyy/latest 返回 404, 导致 scoped 插件拉不到
        # manifest (2026-09-10 实测)。safe="@/" 让 @ 与 / 都不编码。
        url = "%s/%s/latest" % (registry_root, urllib.parse.quote(package_name, safe="@/"))
        try:
            ssl_context = ssl.create_default_context()
            request = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            with urllib.request.urlopen(request, context=ssl_context, timeout=8) as response:
                data = json.load(response)
            return data if isinstance(data, dict) else None
        except Exception as error:
            self.log("拉取插件 manifest 失败 (%s): %s" % (package_name, error))
            return None

    def enrich_npm_plugins(self, plugins, max_check=30):
        """为 **npm 源** 插件列表补齐"核心兼容状态" (2026-09-10, 用于搜索)。
        兼容判定需逐项额外抓 manifest (网络), 很难一次覆盖上百条, 故只实测前 max_check 个;
        其余(超量未测)与实测失败(拉取不到 manifest)统一标注"不明", 不再留空版本号。
        return 新的列表 (每项复制一份, 不改入参)。"""
        host_versions = self._host_core_versions()
        enriched = []
        checked = 0
        status_label = {
            "ok": i18n.t('plugin.compat_ok'),
            "warn": i18n.t('plugin.compat_warn'),
            "no_core_dep": i18n.t('plugin.compat_nocore'),
            "unknown": i18n.t('plugin.compat_unknown'),
        }
        for plugin in plugins:
            item = dict(plugin)
            if item.get("source") == "npm":
                status_key = "unknown"
                detail = ""
                if checked < max_check:
                    checked += 1
                    manifest = self.fetch_plugin_manifest(item["name"])
                    if manifest is not None:
                        result = _classify_core_compat(manifest, host_versions)
                        status_key = result["status"]
                        detail = result.get("detail", "")
                base_version = str(item.get("version") or "").lstrip("v")
                version_text = ("v%s" % base_version) if base_version else "latest"
                item["version"] = "%s [%s]" % (
                    version_text, status_label.get(status_key, status_label["unknown"]))
                if detail:
                    item["_compat_detail"] = detail
            enriched.append(item)
        return enriched

    def seed_default_workspace(self):
        """把自动解析出的安全默认工作区预置为 dsh 工作区 (绿色便携, 不写死)。

        背景: dsh 的 Windows ACL 沙箱要求临时根目录(runtime/tmp)不能位于
        会话工作区内部。若工作区是程序根目录, runtime/tmp 落在其内部, 所有
        shell 工具会报: "Windows ACL temp root must be outside the workspace"。
        解决: 不写死路径, 由 resolve_default_workspace() 自动判定——临时目录
        与程序根目录冲突时才预置程序目录内的 workspace 子目录, 不冲突时默认
        工作区直接用程序根目录本身。所有数据仍在程序目录内, 保持绿色便携。

        仅在服务未运行时调用(由 prepare_all 触发); 任何异常只记日志, 不阻断启动。
        """
        workspace_path = self.resolve_default_workspace()
        workspace_title = os.path.basename(workspace_path) or "workspace"
        storage_path = os.path.join(DSH_HOME_DIR, "storages", "workspace.json")
        try:
            if not os.path.isdir(workspace_path):
                return
            if not os.path.isfile(storage_path):
                return   # dsh 尚未初始化工作区注册表, 不做干预
            with open(storage_path, "r", encoding="utf-8") as file_handle:
                data = json.load(file_handle)
            tables = data.get("tables") if isinstance(data, dict) else None
            workspaces = tables.get("workspaces") if isinstance(tables, dict) else None
            if not isinstance(workspaces, dict):
                return   # 结构不符, 不干预
            target = os.path.normcase(os.path.normpath(workspace_path))
            for record in workspaces.values():
                if isinstance(record, dict) and \
                        os.path.normcase(os.path.normpath(record.get("path") or "")) == target:
                    return   # 已预置过
            import uuid
            new_id = str(uuid.uuid4())
            now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
            workspaces[new_id] = {
                "path": workspace_path,
                "title": workspace_title,
                "sessionIds": [],
                "createdAt": now,
                "updatedAt": now,
            }
            global_state = data.setdefault("global", {})
            if not isinstance(global_state, dict):
                return
            global_state.setdefault("workspaceIds", []).append(new_id)
            # 原子写回 (同目录临时文件 + 替换, 避免写坏)
            temp_path = storage_path + ".seed.tmp"
            with open(temp_path, "w", encoding="utf-8") as file_handle:
                json.dump(data, file_handle, ensure_ascii=False, indent=2)
            os.replace(temp_path, storage_path)
            self.log("已预置默认工作区: %s (在 dsh 界面左侧选择该工作区新建会话)" % workspace_path)
        except Exception as error:
            self.log("预置默认工作区失败(不影响启动): %s" % error)

    def prepare_all(self):
        """一键准备全部环境 (内置 Python + Node + dsh + 内置插件 + 桌面版依赖), 供启动前调用。
        返回内置 Python 是否就绪 (True/False)。Node/dsh 失败会抛异常; 仅 Python 属
        可降级项 —— dsh 服务由 Node 运行, 缺失内置 Python 不影响启动服务, 但 start.bat
        脚本版需要它, 故以布尔返回让调用方能看到"python 失败"而不是假装都装好了。"""
        self.ensure_runtime_dirs()
        self.seed_default_workspace()
        python_ok = self.prepare_python()
        self.prepare_node()
        self.prepare_dsh()
        # dsh 装好后, 同步检查 profile 依赖完整性: package.json 污染清理、node_modules
        # 元数据一致性、peer 依赖补齐、核心版本同步。幂等, 已好的项直接跳过; 发现问题
        # 时自动 pnpm install 修复, 让「安装环境」一次到位而不会留下隐藏的依赖隐患。
        if self.dsh_installed():
            # 先移除旧版 pnpm storeDir 覆盖: 否则与已装 node_modules 的 store 不一致,
            # 依赖修复/插件安装都会以 ERR_PNPM_UNEXPECTED_STORE 失败
            self.remove_all_profiles_store_dir_override()
            found, fixed, unfixed = self.verify_environment_integrity()
            if unfixed > 0:
                self.log("[警告] 发现 %d 个依赖问题未能自动修复, 服务可能无法正常加载 "
                         "插件 (详见上方日志)" % unfixed)
        # 安装环境最后自动把所有计划内置的插件都装上 (已装的跳过, 单个失败不中断)。
        # 注意: prepare_all 在每次启动服务前也会调用, 因"已装跳过"故幂等, 无重复安装开销。
        if self.dsh_installed():
            installed_now, skipped, failed = self.install_bundled_plugins()
            if installed_now:
                self.log("内置插件已自动安装: %s" % ", ".join(installed_now))
            if failed:
                self.log("[警告] 内置插件安装失败: %s (可在插件管理里重试)" % ", ".join(failed))
        if python_ok:
            self.log("环境准备完成, 可以启动服务")
        else:
            self.log("环境准备完成, 但内置便携 Python 下载失败 (不影响 dsh 服务; "
                     "可后续点「安装环境」重试, 或用 start.bat 走系统 Python 兜底)")
        # 桌面版依赖 (pywebview, WebView2 后端): 便携 python 就绪时一并装好,
        # 让【安装环境】一次到位; 之后点「桌面窗口」不再静默补装 (幂等, 已装跳过)。
        if python_ok:
            self.prepare_desktop_deps()
        return python_ok

    def _desktop_deps_ready(self, python_exe):
        """探测便携 python 是否已装好桌面版依赖 (pywebview 可 import)。

        桌面版 = desktop-shell.py 的内嵌 WebView2 独立窗口, 依赖 pywebview(pythonnet)。
        用"python -c import webview"以运行时为准探测, 避免只看目录是否存在。
        Args:
            python_exe (str): 便携 python 可执行文件绝对路径。
        Returns:
            bool: True 表示 pywebview 可用。
        """
        try:
            probe_result = subprocess.run(
                [python_exe, "-c", "import webview"],
                capture_output=True, timeout=30,
                creationflags=_SUBPROC_NO_WINDOW)
            return probe_result.returncode == 0
        except Exception:
            return False

    def prepare_desktop_deps(self):
        """确保桌面版依赖 (pywebview + pythonnet) 装进便携 python; 已装直接返回。

        由【安装环境】与【打开桌面窗口】前调用: 未装则自动 pip 安装
        (带实时进度日志, 非静默), 装不上返回 False (浏览器方式不受影响)。
        Returns:
            bool: True 表示桌面版依赖已就绪。
        """
        python_exe = self.find_python_exe()
        if python_exe is None:
            self.log("未找到便携 Python, 无法安装桌面版依赖 (桌面版需先点「安装环境」)")
            return False
        if self._desktop_deps_ready(python_exe):
            self.log("桌面版依赖已就绪 (pywebview)")
            return True
        self.log("未检测到桌面版依赖 pywebview, 开始自动安装 (首次约需几十秒, 仅桌面版需要) ...")
        pip_command = [
            python_exe, "-m", "pip", "install",
            "pywebview", "pythonnet",
            "--index-url", "https://mirrors.aliyun.com/pypi/simple/",
            "--cache-dir", PIP_CACHE_DIR,   # 下载缓存留在 runtime/, 不写 C 盘默认缓存
            "--no-warn-script-location",
        ]
        try:
            return_code, _output = self._stream_subprocess(
                pip_command, cwd=os.path.dirname(python_exe), env=dict(os.environ),
                timeout=300, log_prefix="pip: ", heartbeat_interval=60)
        except subprocess.TimeoutExpired:
            self.log("桌面版依赖安装超时, 可稍后点「桌面窗口」重试 (浏览器方式不受影响)")
            return False
        if return_code != 0 or not self._desktop_deps_ready(python_exe):
            self.log("桌面版依赖安装失败, 可稍后重试 (浏览器方式不受影响)")
            return False
        self.log("桌面版依赖安装成功, 可正常使用独立桌面窗口")
        return True

    # ---------- 服务启动 / 停止 ----------
    def build_server_command(self):
        """构造启动 dsh web 服务的命令列表"""
        node_exe = self.find_node_exe()
        if node_exe is None:
            raise RuntimeError("未找到便携版 Node, 请先准备环境")
        dsh_js = os.path.join(DSH_DIR, DSH_BIN_JS)
        if not os.path.isfile(dsh_js):
            raise RuntimeError("未找到 dsh 入口文件: %s" % dsh_js)
        port = int(self.config.get("dsh_port", 3080))
        command = [node_exe, dsh_js, "web", "--port", str(port)]
        # 官方 dsh 在服务就绪后默认会自动打开系统默认浏览器 (openBrowser 默认 true,
        # 仅加了 --no-open 才关闭)。界面打开方式由启动器 open_ui 统一接管
        # (桌面壳/网页窗口, 按 config.open_method), 故强制 --no-open,
        # 否则会"官方自动开一个浏览器 + 我们又开一个界面"双开。
        command.append("--no-open")
        # 绑定地址: 默认 127.0.0.1 (仅本机); 局域网模式为 0.0.0.0 (需 startup.js 补丁放开)
        dsh_host = str(self.config.get("dsh_host", "127.0.0.1")).strip()
        if dsh_host:
            command.extend(["--host", dsh_host])
        # 受信任主机: 逐条追加 --trusted-host。
        # 语义: 不填=绑定 0.0.0.0 时自动信任本机全部局域网 IPv4;
        # 填了任意一个=只信任显式填写的地址(host 或 host:port), 不再自动全局域网放行。
        # 2026-10-18: 新版 dsh 取消了「绑定 0.0.0.0 时自动把 lanAddresses 并入
        # trustedHosts」的官方逻辑 (web-app 只透传显式 --trusted-host), 因此这里由
        # 启动器补齐, 继续满足「留空=自动信任局域网」的既有交互; 不再依赖运行时代码注入。
        trusted_hosts = []
        for trusted_host in self.config.get("trusted_hosts", []) or []:
            trusted_host = str(trusted_host).strip()
            if trusted_host:
                trusted_hosts.append(trusted_host)
        if dsh_host == "0.0.0.0" and not trusted_hosts:
            trusted_hosts = self.lan_addresses()
            if trusted_hosts:
                self.log("局域网模式未填写信任主机, 自动信任本机局域网地址: %s"
                         % ", ".join(trusted_hosts))
        for trusted_host in trusted_hosts:
            command.extend(["--trusted-host", trusted_host])
        return command

    def patch_web_startup(self):
        """补丁 dsh web 启动器与 webserver: 放开 --host 0.0.0.0 (局域网远程访问用, 幂等可重复)。
        官方默认拒绝 wildcard 绑定 (会向局域网暴露远程工具执行能力), 有两道守卫:
          1. dsh-web-app/lib/startup.js 的 CLI 校验 (isWildcardHost → program.error);
          2. dsh-host-webserver/lib/index.js 的 Config schema 校验 (isWildcardAddress → throw)。
        2026-10-18: 新版 dsh 把原 `options.host === "0.0.0.0"` 改成了通用 wildcard 判定,
        旧锚点失效, 这里改为「只放行 0.0.0.0, 其它 wildcard (如 ::) 仍然拒绝」。
        两个包在 core / shared 两个副本位置都可能存在, 均需覆盖。
        本启动器仅在用户显式选择「局域网」绑定且了解风险后才会传 0.0.0.0。
        dsh 升级重装后由 _apply_all_patches 自动重新补丁。返回 True 表示就绪(或已是最新)。"""
        any_ok = False

        # ---------- 守卫 1: CLI 校验 (dsh-web-app/lib/startup.js) ----------
        startup_paths = [
            os.path.join(DSH_DIR, "node_modules", "@deepseek-ai",
                         "dsh-web-app", "lib", "startup.js"),
            os.path.join(DSH_HOME_DIR, "profiles", "node_modules",
                         "@deepseek-ai", "dsh-web-app", "lib", "startup.js"),
        ]
        startup_original = ("if (options.host !== void 0 && isWildcardHost(options.host)) "
                            "program.error(")
        startup_patched = ("if (options.host !== void 0 && isWildcardHost(options.host) "
                           '&& options.host !== "0.0.0.0") program.error(')
        for startup_path in startup_paths:
            if not os.path.isfile(startup_path):
                continue
            try:
                with open(startup_path, "r", encoding="utf-8") as file_handle:
                    text = file_handle.read()
            except OSError:
                continue
            if startup_patched in text:
                any_ok = True       # 已打, 幂等跳过
                continue
            if startup_original not in text:
                self.log("[警告] dsh web 启动器 wildcard 校验结构不匹配, "
                         "--host 0.0.0.0 可能被拒绝 @ %s" % startup_path)
                continue
            new_text = text.replace(startup_original, startup_patched, 1)
            try:
                with open(startup_path, "w", encoding="utf-8") as file_handle:
                    file_handle.write(new_text)
                any_ok = True
            except OSError:
                continue

        # ---------- 守卫 2: WebServer 配置校验 (dsh-host-webserver/lib/index.js) ----------
        webserver_paths = [
            os.path.join(DSH_DIR, "node_modules", "@deepseek-ai",
                         "dsh-host-webserver", "lib", "index.js"),
            os.path.join(DSH_HOME_DIR, "profiles", "node_modules",
                         "@deepseek-ai", "dsh-host-webserver", "lib", "index.js"),
        ]
        webserver_original = "if (isWildcardAddress(parsed)) throw new Error("
        webserver_patched = ('if (isWildcardAddress(parsed) && value !== "0.0.0.0") '
                             "throw new Error(")
        for webserver_path in webserver_paths:
            if not os.path.isfile(webserver_path):
                continue
            try:
                with open(webserver_path, "r", encoding="utf-8") as file_handle:
                    text = file_handle.read()
            except OSError:
                continue
            if webserver_patched in text:
                any_ok = True       # 已打, 幂等跳过
                continue
            if webserver_original not in text:
                self.log("[警告] dsh webserver wildcard 校验结构不匹配, "
                         "--host 0.0.0.0 可能被拒绝 @ %s" % webserver_path)
                continue
            new_text = text.replace(webserver_original, webserver_patched, 1)
            try:
                with open(webserver_path, "w", encoding="utf-8") as file_handle:
                    file_handle.write(new_text)
                any_ok = True
            except OSError:
                continue

        if any_ok:
            self.log("已补丁 dsh web 启动器: 放开 --host 0.0.0.0 (其它 wildcard 仍拒绝)")
        return any_ok

    def patch_lan_trust(self):
        """兼容旧版 dsh: 补丁 dsh web 的 resolveLanTrust「受信任主机」精确语义。
        旧版官方实现绑定 0.0.0.0 时无条件把全部局域网 IPv4 加入信任列表
        (trustedHosts = [...lanAddresses, ...extra]), 导致用户填写 trusted_hosts 后仍
        全局域网放行, "填了也白填"。本补丁改为: trusted_hosts 为空时保持默认(自动信任
        全部局域网); 非空时只信任显式填写的地址。
        2026-10-18: 新版 dsh 已移除 lanAddresses 自动信任, 只透传显式 --trusted-host,
        本补丁在新版上找不到锚点, 直接按「已就绪」返回; 「留空=自动信任局域网」的语义
        改由 build_server_command 自动追加 --trusted-host 实现。保留本函数是为了兼容
        仍停留在旧版 dsh 的环境。返回 True 表示就绪(或已是最新)。"""
        index_path = os.path.join(DSH_DIR, "node_modules", "@deepseek-ai",
                                  "dsh-web-app", "lib", "index.js")
        if not os.path.isfile(index_path):
            return False
        marker = 'trustedHosts: [...lanAddresses, ...extra]'
        try:
            with open(index_path, "r", encoding="utf-8") as file_handle:
                text = file_handle.read()
        except OSError:
            return False
        if marker not in text:
            return True
        replacement = ('trustedHosts: extra.length === 0 '
                       '? [...lanAddresses, ...extra] '
                       ': [...extra] /* dsh-launcher: 填了信任主机则只信任显式填写的 */')
        new_text = text.replace(marker, replacement)
        try:
            with open(index_path, "w", encoding="utf-8") as file_handle:
                file_handle.write(new_text)
        except OSError:
            return False
        self.log("已补丁 dsh web 信任围栏: 受信任主机非空时只信任显式填写的地址")
        return True

    def patch_commands_backoff(self):
        """补丁 dsh-client-ui-commands 的目录拉取失败退避 (双副本, 幂等可重复)。
        背景 (2026-08-31, 避坑 #102): 官方 ensureReady 原实现里目录拉取失败后直接 throw,
        上层 (输入触发 / 命令候选) 随后会立刻再次调用 ensureReady, 在服务不可用期间形成
        commands/list 高频热重拉风暴——刷爆浏览器连接池 (ERR_INSUFFICIENT_RESOURCES,
        侧栏与各插件界面一直"加载中"), 也加剧服务端 JS 堆压力。补丁在失败后加 1.5s
        退避再重试, 并保留 signal 中止语义。dsh 升级重装后由 install_dsh() 自动重新补丁。"""
        commands_paths = [
            os.path.join(DSH_DIR, "node_modules", "@deepseek-ai",
                         "dsh-client-ui-commands", "lib", "client.js"),
            os.path.join(DSH_HOME_DIR, "profiles", "node_modules",
                         "@deepseek-ai", "dsh-client-ui-commands", "lib", "client.js"),
        ]
        any_ok = False
        # 精确匹配原始代码块 (TAB 缩进 + LF 行尾, 与 dsh 官方打包保持一致)
        original_block = (
            '\t\t\tasync ensureReady(sessionId, signal) {\n'
            '\t\t\t\tconst entry = this.entry(sessionId);\n'
            '\t\t\t\twhile (true) {\n'
            '\t\t\t\t\tif (entry.state === "ready") return entry.commands;\n'
            '\t\t\t\t\tif (entry.state !== "pending") this.refresh(sessionId);\n'
            '\t\t\t\t\tawait settled(entry, signal);\n'
            '\t\t\t\t\tif (entry.state === "failed") throw new Error(`command directory warmup failed: '
            '${entry.lastError instanceof Error ? entry.lastError.message : String(entry.lastError)}`);\n'
            '\t\t\t\t}\n'
            '\t\t\t}'
        )
        patched_block = (
            '\t\t\tasync ensureReady(sessionId, signal) {\n'
            '\t\t\t\tconst entry = this.entry(sessionId);\n'
            '\t\t\t\twhile (true) {\n'
            '\t\t\t\t\tif (entry.state === "ready") return entry.commands;\n'
            '\t\t\t\t\tif (entry.state !== "pending") this.refresh(sessionId);\n'
            '\t\t\t\t\tawait settled(entry, signal);\n'
            '\t\t\t\t\tif (entry.state === "failed") {\n'
            '\t\t\t\t\t\t// dsh-launcher patch (2026-08-31): 目录拉取失败后加 1.5s 退避再重试,\n'
            '\t\t\t\t\t\t// 避免服务不可用期间 ensureReady 被高频重复调用, 造成 commands/list\n'
            '\t\t\t\t\t\t// 热重拉风暴 (刷爆浏览器连接池 + 加剧服务端内存压力)。\n'
            '\t\t\t\t\t\tawait new Promise((resolve) => setTimeout(resolve, 1500));\n'
            '\t\t\t\t\t\tif (signal.aborted) throw abortReason(signal);\n'
            '\t\t\t\t\t\tif (entry.state !== "ready") entry.state = "cold";\n'
            '\t\t\t\t\t\tcontinue;\n'
            '\t\t\t\t\t}\n'
            '\t\t\t\t}\n'
            '\t\t\t}'
        )
        # ---- 0.2.3+ 客户端产物压缩成单行 (2026-11-22) ----
        # 新版 dsh 的客户端 bundle 改成压缩产物, 没有换行与 tab 缩进, 上面的多行锚点
        # 永远匹配不到。这里改用一段不含模板占位符的短锚点, 只在 failed 分支的 throw
        # 前插入 1.5s 退避: 不改 throw 语义, 也不依赖压缩后被改名的 abortReason 等标识符。
        # ⚠ 绝不能把原 if 包成 { ...; throw ... } —— 压缩产物里 throw 后紧跟的两个 }
        # 分别关闭 while 和 ensureReady 方法, 多开一个 { 就会吃掉方法的右括号, 导致
        # "Unexpected token '{'"、client 模块加载后未注册 (2026-11-23 实测踩坑)。
        # 因此这里用两条并列的 if, 不新增任何花括号块。
        minified_anchor = ("if(entry.state===`failed`)throw new Error("
                           "`command directory warmup failed:")
        minified_replacement = ("if(entry.state===`failed`)await new Promise("
                                "function(resolveDelay){setTimeout(resolveDelay,1500)});"
                                "if(entry.state===`failed`)throw new Error("
                                "`command directory warmup failed:")
        # 早期错误版本 (多开 { 未补 }) 的原文, 用于把已写坏的旧安装自动改回正确形态。
        minified_broken_replacement = ("if(entry.state===`failed`){await new Promise("
                                       "function(resolveDelay){setTimeout(resolveDelay,1500)});"
                                       "throw new Error(`command directory warmup failed:")
        minified_marker = "setTimeout(resolveDelay,1500)"
        for commands_path in commands_paths:
            if not os.path.isfile(commands_path):
                continue
            try:
                with open(commands_path, "r", encoding="utf-8") as file_handle:
                    text = file_handle.read()
            except OSError:
                continue
            # 先修复早期错误补丁写坏的文件 (花括号不配对, 会让 client 模块整体加载失败)
            if minified_broken_replacement in text:
                repaired_text = text.replace(minified_broken_replacement,
                                             minified_replacement, 1)
                try:
                    with open(commands_path, "w", encoding="utf-8") as file_handle:
                        file_handle.write(repaired_text)
                    text = repaired_text
                    any_ok = True
                    self.log("已修复 ui-commands 压缩产物中多余的左花括号 @ %s"
                             % commands_path)
                except OSError as error:
                    self.log("[警告] 修复 ui-commands 压缩产物失败 @ %s: %s"
                             % (commands_path, error))
            # 幂等检查: 压缩版短标记或可读版退避, 只要存在其一即视为已打
            if minified_marker in text:
                any_ok = True
                continue
            if "await new Promise((resolve) => setTimeout(resolve, 1500))" in text:
                any_ok = True
                continue
            # 0.2.3+: 压缩单行产物 —— 短锚点必须唯一, 出现多次说明结构异常, 不强行替换
            if minified_anchor in text:
                if text.count(minified_anchor) != 1:
                    self.log("[警告] ui-commands 压缩产物中锚点出现多次, 目录退避补丁未应用 @ %s"
                             % commands_path)
                    continue
                new_text = text.replace(minified_anchor, minified_replacement, 1)
            elif original_block in text:
                new_text = text.replace(original_block, patched_block, 1)
            else:
                self.log("[警告] ui-commands 文件结构不匹配, 目录退避补丁未应用 @ %s "
                         "(dsh 版本可能已变化, 待人工确认)" % commands_path)
                continue
            try:
                with open(commands_path, "w", encoding="utf-8") as file_handle:
                    file_handle.write(new_text)
                any_ok = True
            except OSError:
                continue
        if any_ok:
            self.log("已补丁 ui-commands 目录拉取失败退避 (阻断 commands/list 热重拉风暴, 双副本覆盖)")
        return any_ok

    def patch_lan_api_trust(self):
        """补丁 dsh client-connection 的 /api 信任围栏 (幂等可重复, 双副本覆盖)。
        背景 (2026-08-17 实测): dsh 官方把 client-connection 的 /api 通道默认 pin 死在
        loopback——局域网模式 (0.0.0.0) 下用局域网 IP / 本机局域网 IP 访问 WebUI 时,
        所有 /api 请求都返回 HTTP 403, 报 "transport failure for /api/host.pickDirectory:
        HTTP 403"。
        dsh-client-connection 在两个位置都有副本:
          core   : DSH_DIR/node_modules/... —— 宿主核心自带的
          shared : DSH_HOME_DIR/profiles/node_modules/... —— profile 通过 pnpm 软链引用的共享副本
        dsh 运行时实际加载的是 shared 副本, 但两个副本可能独立存在, 两个都要 patch。

        补丁内容随官方结构演进分两代:
          v4 (2026-10-18, dsh 0.2.1-rc.2+): 官方重写为 isSameAuthorityOrigin(origin, host),
            仍用 originUrl.host(带端口) === hostUrl.host 比较。这里只把该比较放开为
            hostname(忽略端口), 修复 Chrome 150+ 无端口 Origin 导致的 /api 全 403。
            新版已不再有 apply() 作用域内的 trustedHosts 注入点, 局域网信任改由启动器
            在命令行显式追加 --trusted-host 实现 (见 build_server_command), 本函数不再注入。
          v1~v3 (旧版 dsh): 保留原有「Origin hostname 兼容 + 局域网 trustedHosts 注入」
            两段式逻辑, 兼容仍停留在旧版的环境。

        CSRF 防护 (sec-fetch-site / origin 同 hostname) 与 DNS-rebinding 防护均保留。
        dsh 升级重装后由 _apply_all_patches 自动重新补丁。
        返回 True 表示至少一个副本成功就绪 (或已是最新)。"""
        # dsh-client-connection 在两个位置都有副本:
        #   core   : DSH_DIR/node_modules/... —— 宿主核心自带的
        #   shared : DSH_HOME_DIR/profiles/node_modules/... —— profile 通过 pnpm 软链引用的共享副本
        # dsh 运行时实际加载的是 shared 副本, 但两个副本可能独立存在, 两个都要 patch。
        connection_paths = [
            os.path.join(DSH_DIR, "node_modules", "@deepseek-ai",
                         "dsh-client-connection", "lib", "index.js"),
            os.path.join(DSH_HOME_DIR, "profiles", "node_modules",
                         "@deepseek-ai", "dsh-client-connection",
                         "lib", "index.js"),
        ]
        any_ok = False

        for connection_path in connection_paths:
            if not os.path.isfile(connection_path):
                continue
            try:
                with open(connection_path, "r", encoding="utf-8") as file_handle:
                    text = file_handle.read()
            except OSError:
                continue

            # ---------- 新版 dsh (0.2.1-rc.2+): 只做 Origin hostname 兼容 ----------
            # 官方把同源比较重写进 isSameAuthorityOrigin(), 锚点从 try/catch 变成两行:
            #   const hostUrl = parseAuthority(host, scheme);
            #   return hostUrl !== void 0 && originUrl.host === hostUrl.host;
            # 新版没有 apply() 作用域内的 trustedHosts 注入点, 局域网信任改由启动器
            # 命令行 --trusted-host 传入, 故这里只补 Origin 比较。
            v4_original_origin = ("\tconst hostUrl = parseAuthority(host, scheme);\n"
                                  "\treturn hostUrl !== void 0 && originUrl.host === hostUrl.host;")
            v4_patched_origin = ("\tconst hostUrl = parseAuthority(host, scheme);\n"
                                 "\t// dsh-launcher patch v4 (2026-10-18): 只比较 hostname, 忽略端口。\n"
                                 "\t// Chrome 150+ 对 http://127.0.0.1:<port> 页面的同源请求会发送不带端口的\n"
                                 "\t// Origin (http://127.0.0.1), 官方用 host(带端口) 比较会判为不同源 → 全部\n"
                                 "\t// /api 403。端口不是 CSRF / DNS-rebinding 边界, 忽略它不影响安全语义。\n"
                                 "\treturn hostUrl !== void 0 && originUrl.hostname === hostUrl.hostname;")
            if "originUrl.hostname === hostUrl.hostname" in text:
                any_ok = True       # 已打 (或官方已自行放宽), 幂等跳过
                continue
            if v4_original_origin in text:
                new_text = text.replace(v4_original_origin, v4_patched_origin, 1)
                try:
                    with open(connection_path, "w", encoding="utf-8") as file_handle:
                        file_handle.write(new_text)
                except OSError:
                    continue
                any_ok = True
                self.log("已补丁 dsh client-connection (v4): Origin 同源比较忽略端口")
                continue

            # ---------- 旧版 dsh (v1~v3) 结构 ----------
            # 幂等检查 (v4, 2026-08-31): 只要具备 hostname 兼容比较(段1)即视为已打。
            # 段1 才是修复 Chrome150+ 无端口 Origin 导致 /api 全 403 的关键; log403 是
            # 旧版 dsh 结构的 段2 诊断日志, 新版结构未必存在, 不再作为幂等必要条件,
            # 避免每次启动都走"还原再重打"造成噪声与误伤风险。
            if "new URL(origin).hostname" in text:
                any_ok = True   # 已具备 hostname 兼容(段1), 幂等返回
                continue

            # ---------- 官方面貌 (用于还原与替换锚点) ----------
            original_trust = "const trustedHosts = config?.trustedHosts ?? [];"
            original_privileged = "!isTrustedApiRequest(request, [])) return new Response(\"forbidden\", { status: 403 });"
            original_route = ("if (!isTrustedApiRequest(req, trustedHosts)) {\n"
                              "\t\t\tres.writeHead(403);\n"
                              "\t\t\tres.end(\"forbidden\");\n"
                              "\t\t\treturn;\n"
                              "\t\t}")
            original_register = ("if (!isTrustedApiRequest(req, trustedHosts)) {\n"
                                 "\t\t\t\tres.writeHead(403);\n"
                                 "\t\t\t\tres.end(\"forbidden\");\n"
                                 "\t\t\t\treturn;\n"
                                 "\t\t\t}")
            original_ws = ("if (!isTrustedApiRequest(req, trustedHosts)) {\n"
                           "\t\t\t\t\trejectWebSocketUpgrade(socket);\n"
                           "\t\t\t\t\treturn;\n"
                           "\t\t\t\t}")
            original_interceptor = ('if (interceptor.options.authority === "loopback" && !isTrustedApiRequest(request, [])) '
                                    'return Promise.resolve(new Response("forbidden", { status: 403 }));')
            original_origin = ("try {\n"
                               "\t\treturn new URL(origin).host === hostUrl.host;\n"
                               "\t} catch {")

            # ---------- v1 / v2 已知补丁片段 (用于还原) ----------
            v1_trust = ("let trustedHosts = config?.trustedHosts ?? [];\n"
                        "\t// dsh-launcher LAN patch: 局域网模式(0.0.0.0)且未显式配置信任主机时, 自动把\n"
                        "\t// dsh-web-app 提供的本机局域网 IPv4 (webRuntime.lanAddresses) 并入信任列表;\n"
                        "\t// 否则 /api 通道与 pickDirectory 等特权 API 被 client-connection 默认 pin 死在\n"
                        "\t// loopback, 局域网 IP / 本机局域网 IP 访问会全部 HTTP 403 (仅 127.0.0.1 可用)。\n"
                        "\tconst webRuntime = ctx.get?.(\"webRuntime\");\n"
                        "\tif (trustedHosts.length === 0 && webRuntime?.lanAddresses?.length > 0) {\n"
                        "\t\ttrustedHosts = [...webRuntime.lanAddresses];\n"
                        "\t}")
            v1_privileged = "!isTrustedApiRequest(request, trustedHosts)) return new Response(\"forbidden\", { status: 403 });"
            v2_trust = (
                "let trustedHosts = config?.trustedHosts ?? [];\n"
                "\t// dsh-launcher LAN patch: 局域网模式(0.0.0.0)且未显式配置信任主机时, 自动把\n"
                "\t// dsh-web-app 提供的本机局域网 IPv4 (webRuntime.lanAddresses) 并入信任列表;\n"
                "\t// 否则 /api 通道与 pickDirectory 等特权 API 被 client-connection 默认 pin 死在\n"
                "\t// loopback, 局域网 IP / 本机局域网 IP 访问会全部 HTTP 403 (仅 127.0.0.1 可用)。\n"
                "\tconst webRuntime = ctx.get?.(\"webRuntime\");\n"
                "\tif (trustedHosts.length === 0 && webRuntime?.lanAddresses?.length > 0) {\n"
                "\t\ttrustedHosts = [...webRuntime.lanAddresses];\n"
                "\t}\n"
                "\t// dsh-launcher: 403 诊断日志 (v2) —— 记录被信任围栏拒绝的请求头, 排查\n"
                "\t// \"transport failure for /api/host.pickDirectory: HTTP 403\" 时看 server.log。\n"
                "\tconsole.error(\"[client-connection] LAN patch v2 active, trustedHosts=\" + JSON.stringify(trustedHosts)\n"
                "\t\t+ \" lanAddresses=\" + JSON.stringify(webRuntime?.lanAddresses));\n"
                "\tconst log403 = (where, request) => {\n"
                "\t\tconsole.error(\"[client-connection:403] \" + where\n"
                "\t\t\t+ \" url=\" + request.url\n"
                "\t\t\t+ \" method=\" + (request.method ?? \"\")\n"
                "\t\t\t+ \" ua=\" + header(request.headers, \"user-agent\")\n"
                "\t\t\t+ \" host=\" + header(request.headers, \"host\")\n"
                "\t\t\t+ \" origin=\" + header(request.headers, \"origin\")\n"
                "\t\t\t+ \" sec-fetch-site=\" + header(request.headers, \"sec-fetch-site\")\n"
                "\t\t\t+ \" referer=\" + header(request.headers, \"referer\")\n"
                "\t\t\t+ \" trustedHosts=\" + JSON.stringify(trustedHosts));\n"
                "\t};")
            v2_privileged = ("!isTrustedApiRequest(request, trustedHosts)) { log403(\"fetchHandler\", request); "
                             "return new Response(\"forbidden\", { status: 403 }); }")
            v2_route = ("if (!isTrustedApiRequest(req, trustedHosts)) {\n"
                        "\t\t\tlog403(\"route\", req);\n"
                        "\t\t\tres.writeHead(403);\n"
                        "\t\t\tres.end(\"forbidden\");\n"
                        "\t\t\treturn;\n"
                        "\t\t}")
            v2_register = ("if (!isTrustedApiRequest(req, trustedHosts)) {\n"
                           "\t\t\t\tconsole.error(\"[client-connection:403] register host=\" + header(req.headers, \"host\")\n"
                           "\t\t\t\t\t+ \" origin=\" + header(req.headers, \"origin\")\n"
                           "\t\t\t\t\t+ \" sec-fetch-site=\" + header(req.headers, \"sec-fetch-site\"));\n"
                           "\t\t\t\tres.writeHead(403);\n"
                           "\t\t\t\tres.end(\"forbidden\");\n"
                           "\t\t\t\treturn;\n"
                           "\t\t\t}")
            v2_register_flat = ("if (!isTrustedApiRequest(req, trustedHosts)) {\n"
                                "\t\t\t\tconsole.error(\"[client-connection:403] register host=\" + header(req.headers, \"host\")"
                                " + \" origin=\" + header(req.headers, \"origin\")"
                                " + \" sec-fetch-site=\" + header(req.headers, \"sec-fetch-site\"));\n"
                                "\t\t\t\tres.writeHead(403);\n"
                                "\t\t\t\tres.end(\"forbidden\");\n"
                                "\t\t\t\treturn;\n"
                                "\t\t\t}")
            v2_ws = ("if (!isTrustedApiRequest(req, trustedHosts)) {\n"
                     "\t\t\t\t\tlog403(\"websocket\", req);\n"
                     "\t\t\t\t\trejectWebSocketUpgrade(socket);\n"
                     "\t\t\t\t\treturn;\n"
                     "\t\t\t\t}")
            v2_interceptor = ('if (interceptor.options.authority === "loopback" && !isTrustedApiRequest(request, [])) { '
                              'console.error("[client-connection:403] interceptor host=" + header(request.headers, "host") '
                              '+ " origin=" + header(request.headers, "origin") '
                              '+ " sec-fetch-site=" + header(request.headers, "sec-fetch-site")); '
                              'return Promise.resolve(new Response("forbidden", { status: 403 })); }')
            v3_origin = ("try {\n"
                         "\t\t// dsh-launcher patch v3: 只比较 hostname, 忽略端口。\n"
                         "\t\t// Chrome 150+ 对 http://127.0.0.1:<port> 页面的同源请求会发送不带端口的\n"
                         "\t\t// Origin (http://127.0.0.1), 官方用 new URL(origin).host === hostUrl.host\n"
                         "\t\t// 比较会把 \"127.0.0.1\" 与 \"127.0.0.1:3080\" 判为不等 → 全部 /api 403。\n"
                         "\t\t// 端口不是 CSRF / DNS-rebinding 边界, 忽略它不影响安全语义。\n"
                         "\t\treturn new URL(origin).hostname === hostUrl.hostname;\n"
                         "\t} catch {")

            # ---------- 还原所有已知补丁片段为官方原样 ----------
            for old, new in ((v3_origin, original_origin),
                             (v2_trust, original_trust), (v1_trust, original_trust),
                             (v2_privileged, original_privileged), (v1_privileged, original_privileged),
                             (v2_route, original_route), (v2_register, original_register),
                             (v2_register_flat, original_register),
                             (v2_ws, original_ws), (v2_interceptor, original_interceptor)):
                text = text.replace(old, new, 1)

            # ---------- 打补丁: 段1 本机/共用 Chrome150 兼容 (仅 Origin 比较) ----------
            # 只改那一行判定: host(带端口) -> hostname(忽略端口)。
            origin_patched = False
            if "new URL(origin).hostname" in text:
                origin_patched = True                 # 官方已自行放宽/修复, 幂等跳过
            elif original_origin in text:
                text = text.replace(original_origin, v3_origin, 1)
                origin_patched = True
            else:
                self.log("跳过 client-connection 段1(Origin hostname 兼容) 补丁: 目标代码结构不匹配")

            # ---------- 打补丁: 段2 局域网 trustedHosts 注入 + 403 诊断日志 ----------
            # 官方把 trustedHosts 暴露为插件级 config schema; 这里仍以运行时代码注入兜底,
            # 端口/结构一旦不对只跳过本段, 不影响段1。
            lan_patched = False
            if "[client-connection:403]" in text and "LAN patch v2 active" in text:
                lan_patched = True                    # 已打
            elif original_trust not in text or original_privileged not in text:
                self.log("跳过 client-connection 段2(局域网 trustedHosts) 补丁: 目标代码结构不匹配 (dsh 版本可能已大改)")
            else:
                text = text.replace(original_trust, v2_trust, 1)
                text = text.replace(original_privileged, v2_privileged, 1)
                text = text.replace(original_route, v2_route, 1)
                text = text.replace(original_register, v2_register, 1)
                text = text.replace(original_ws, v2_ws, 1)
                text = text.replace(original_interceptor, v2_interceptor, 1)
                lan_patched = True

            if not (origin_patched or lan_patched):
                # 两段结构都不匹配 (dsh 版本大改时), 不强行写回, 避免破坏运行
                self.log("跳过 client-connection 补丁: 两段目标结构均不匹配 (dsh 版本可能已大改)")
                continue
            try:
                with open(connection_path, "w", encoding="utf-8") as file_handle:
                    file_handle.write(text)
            except OSError:
                continue
            any_ok = True

        if any_ok:
            self.log("已补丁 dsh client-connection 双副本: /api 不再 403")
        return any_ok

    # ---------- dsh web token 认证开关 (2026-08-31, 需求 #49) ----------
    # DSH 0.1.2-alpha.2+ 在 client-connection 里加了 BrowserAuth: 启动时生成一次性
    # ?token=<launchToken> URL, 首次访问换 30 天 Cookie, 之后裸地址返回 401。这套机制
    # 强制开启 (Config 里没有 enableAuth/disableAuth 开关), 用户要关掉只能 patch。
    # patch 只关 token 层 (BrowserAuth), Host/Origin 围栏 (isTrustedApiRequest) 保留。
    # 所以"关 token"≠ 回到旧版裸奔——旧版两层都没; 我们只关一层, 403 Host 防火墙还在。
    # 127.0.0.1 模式下 loopback 自动放行 403, 实际差异为零; 0.0.0.0 模式下关 token 等于
    # "局域网任何人靠 Host header 就能访问"——风险较高, GUI 会弹醒目警告。
    # 幂等: 搜 "dsh-launcher auth patch" 判断当前状态, 已打则跳过, 未打则补, 用户改回
    # require_auth=True 时自动还原原始代码。双副本覆盖 (core + shared), 与其它 patch 一致。

    # ---- 关闭 auth 时要 patch 的精确锚点 (新版 dsh 0.2.1-rc.2+, 官方打包纯 tab 缩进) ----
    # 新版把 BrowserAuth 校验收进 admit(): 先过 Host/Origin 围栏, 再校验 Cookie。
    # 关 auth 时直接在围栏之后返回共享 browserPeer, 与旧版 requestRejection 放行等价。
    _AUTH_PATCH_ORIGINAL_1 = ("\t\tif (this.browserAuth.isAuthenticated(request, secure)) "
                              "return { peer: this.browserPeer };")
    _AUTH_PATCH_NEW_1 = (
        "\t\t// dsh-launcher auth patch (2026-10-18): 跳过 BrowserAuth 校验, "
        "只保留 Host/Origin 围栏 (isTrustedApiRequest → 403). "
        "用户 config dsh_require_auth=False 主动要求关闭 token 认证.\n"
        "\t\treturn { peer: this.browserPeer };"
    )
    _AUTH_PATCH_ORIGINAL_2 = ("\tauthorizeIndex(request, response) {\n"
                              "\t\treturn this.browserAuth.authorizeIndex(request, response, "
                              'this.ctx.get("webServer")?.protocol === "https:");')
    _AUTH_PATCH_NEW_2 = (
        "\tauthorizeIndex(request, response) {\n"
        "\t\t// dsh-launcher auth patch (2026-10-18): 直接放行, 跳过 token/Cookie 校验. "
        "与 admit() 里的 browserAuth 跳过配套. 用户 config dsh_require_auth=False.\n"
        "\t\treturn true;\n"
        "\t\treturn this.browserAuth.authorizeIndex(request, response, "
        'this.ctx.get("webServer")?.protocol === "https:");'
    )
    # ---- 旧版 dsh 的锚点 (兼容停留旧版的环境; 新版找不到会自动跳过) ----
    _AUTH_PATCH_LEGACY_ORIGINAL_1 = "\t\treturn this.browserAuth.isAuthenticated(request) ? void 0 : 401;"
    _AUTH_PATCH_LEGACY_NEW_1 = (
        "\t\t// dsh-launcher auth patch (2026-08-31): 跳过 BrowserAuth 校验, "
        "只保留 Host/Origin 围栏 (isTrustedApiRequest → 403). "
        "用户 config dsh_require_auth=False 主动要求关闭 token 认证.\n"
        "\t\treturn void 0;"
    )
    _AUTH_PATCH_LEGACY_ORIGINAL_2 = ("\tauthorizeIndex(req, res) {\n"
                                     "\t\t/* v8 ignore next -- node:http always supplies url on server requests. */\n"
                                     '\t\tconst url = new URL(req.url ?? "/", "http://dsh.invalid");')
    _AUTH_PATCH_LEGACY_NEW_2 = (
        "\tauthorizeIndex(req, res) {\n"
        "\t\t// dsh-launcher auth patch (2026-08-31): 直接放行, 跳过 token/Cookie 校验. "
        "与 requestRejection 里的 browserAuth 跳过配套. 用户 config dsh_require_auth=False.\n"
        "\t\treturn true;\n"
        "\t\t/* v8 ignore next -- node:http always supplies url on server requests. */\n"
        '\t\tconst url = new URL(req.url ?? "/", "http://dsh.invalid");'
    )
    # ---- v3 (dsh 0.2.3+, ConnectionAuthentication 代) ----
    # 官方删除了 BrowserAuth 与 authorizeIndex(), 把凭据校验收进
    # ConnectionAuthentication(服务名 "connection.authentication"), 页面(/ 与 index.html)
    # 和 /api 都统一经 this.authentication.authenticate(...) 判定:
    #   - webserver/authorize 监听器里 "const admission = this.authentication.authenticate(facts);"
    #   - admit(request) 里 "return this.authentication.authenticate(request);"
    # 两处相互独立: 只把 authenticate 换成共享的 this.browserPeer, 保留前置的
    # isTrustedRequest(403) / disposed(401) 与 policy 分支, 语义与 v2「只关 token 层」一致。
    # browserPeer 在 0.2.3 仍由构造函数创建 (principal: { kind: "owner" })。
    # 注意: 这里不用 f-string, 锚点里的反引号/花括号均为普通字符。
    _AUTH_PATCH_V3_PAIRS = [
        (
            "\t\t\tconst admission = this.authentication.authenticate(facts);",
            "\t\t\t// dsh-launcher auth patch (2026-11-22): 跳过 ConnectionAuthentication 校验, "
            "只保留 Host/Origin 围栏与 403/401 判定. 用户 config dsh_require_auth=False.\n"
            "\t\t\tconst admission = { peer: this.browserPeer };",
        ),
        (
            "\t\treturn this.authentication.authenticate(request);",
            "\t\t// dsh-launcher auth patch (2026-11-22): admit() 直接返回浏览器 Peer, "
            "跳过凭据校验. 用户 config dsh_require_auth=False.\n"
            "\t\treturn { peer: this.browserPeer };",
        ),
    ]

    def patch_auth(self, require_auth=True):
        """补丁 dsh client-connection 的 token 认证层 (条件式, 幂等可重复, 双副本覆盖)。

        背景 (2026-08-31): DSH 0.1.2-alpha.2+ 在 dsh-client-connection 里内置 BrowserAuth——
        启动时生成一次性 ?token=<launchToken> URL, 首次访问换 30 天 Cookie, 之后裸地址返回 401。
        官方 Config 里没有 enableAuth 开关, 想要裸地址直开只能 patch。
        本补丁只关 token/Cookie 层 (BrowserAuth), 保留 Host/Origin 围栏 (isTrustedApiRequest → 403)。
        所以"关 token"≠ 回到旧版 0.1.1-rc.2 裸奔 (旧版两层都没), 仅 127.0.0.1 下 loopback 自动
        放行 403, 与旧版无异; 0.0.0.0 下等于"局域网任何人靠 Host header 就能直接访问"。

        patch 锚点按官方结构分三代, 匹配优先级 v3 → v2 → v1 (双版本兼容, 命中即停):
          v3 (0.2.3+): ConnectionAuthentication 代. 官方删除了 BrowserAuth/authorizeIndex,
             页面与 /api 统一走 this.authentication.authenticate(...)。两个独立锚点:
               1) webserver/authorize 监听器里的 "const admission = this.authentication.authenticate(facts);"
               2) admit(request) 里的 "return this.authentication.authenticate(request);"
             都替换为共享的 this.browserPeer, 保留前置 403/401 与 policy 分支。
          v2 (0.2.1-rc.2+ ~ 0.2.2): admit() 的 browserAuth.isAuthenticated 早退 +
             authorizeIndex(request, response) 开头 return true。
          v1 (更旧): requestRejection() 的 isAuthenticated ? void 0 : 401 +
             authorizeIndex(req, res) 开头 return true。

        双副本覆盖: core (DSH_DIR/node_modules) + shared (DSH_HOME_DIR/profiles/node_modules),
        与 patch_lan_api_trust / patch_commands_backoff 套路一致。

        Args:
            require_auth: True=确保 auth 开启 (若之前被关则还原原始代码);
                          False=关掉 auth (patch 两处)。默认 True (安全方向)。

        Returns:
            True 表示至少一个副本成功达到目标状态 (或已经是目标状态)。
        """
        connection_paths = [
            os.path.join(DSH_DIR, "node_modules", "@deepseek-ai",
                         "dsh-client-connection", "lib", "index.js"),
            os.path.join(DSH_HOME_DIR, "profiles", "node_modules",
                         "@deepseek-ai", "dsh-client-connection",
                         "lib", "index.js"),
        ]
        any_ok = False

        for connection_path in connection_paths:
            if not os.path.isfile(connection_path):
                continue
            try:
                with open(connection_path, "r", encoding="utf-8") as file_handle:
                    text = file_handle.read()
            except OSError:
                continue

            # ---------- 状态检测 + 幂等 ----------
            has_patch = "dsh-launcher auth patch" in text

            if require_auth:
                # 目标: auth 开启 (原始状态). 已 patch 过才需要还原, 没 patch 就跳过.
                if not has_patch:
                    any_ok = True   # 已是原始状态, 幂等跳过
                    continue
                # 还原 v3 (0.2.3+): ConnectionAuthentication 两处锚点, 各自独立还原
                for v3_original, v3_patched in self._AUTH_PATCH_V3_PAIRS:
                    if v3_patched in text:
                        text = text.replace(v3_patched, v3_original, 1)
                # 还原 patch 1: admit() (新版) / requestRejection (旧版)
                if self._AUTH_PATCH_NEW_1 in text:
                    text = text.replace(self._AUTH_PATCH_NEW_1, self._AUTH_PATCH_ORIGINAL_1, 1)
                elif self._AUTH_PATCH_LEGACY_NEW_1 in text:
                    text = text.replace(self._AUTH_PATCH_LEGACY_NEW_1,
                                        self._AUTH_PATCH_LEGACY_ORIGINAL_1, 1)
                # 还原 patch 2: authorizeIndex (新版 / 旧版)
                if self._AUTH_PATCH_NEW_2 in text:
                    text = text.replace(self._AUTH_PATCH_NEW_2, self._AUTH_PATCH_ORIGINAL_2, 1)
                elif self._AUTH_PATCH_LEGACY_NEW_2 in text:
                    text = text.replace(self._AUTH_PATCH_LEGACY_NEW_2,
                                        self._AUTH_PATCH_LEGACY_ORIGINAL_2, 1)
                # 残留检查: 如果还有其它 auth patch 标记, 可能是旧版 patch 格式, 一并清理
                if "dsh-launcher auth patch" in text:
                    self.log("[警告] auth patch 还原后仍存在 'dsh-launcher auth patch' 标记, "
                             "可能是旧版 patch 格式残留, 建议手动检查 %s" % connection_path)
            else:
                # 目标: auth 关闭 (patch 状态). 已 patch 就跳过, 未 patch 则补.
                if has_patch:
                    any_ok = True   # 已是 patch 状态, 幂等跳过
                    continue
                # v3 (0.2.3+): 两个锚点相互独立, 命中哪个换哪个; 命中其一即可写回,
                # 不再要求像 v2 那样两处必须成对出现。
                v3_matched = False
                for v3_original, v3_patched in self._AUTH_PATCH_V3_PAIRS:
                    if v3_original in text:
                        text = text.replace(v3_original, v3_patched, 1)
                        v3_matched = True
                if v3_matched:
                    # ConnectionAuthentication 代已覆盖 webserver/authorize (含 index.html)
                    # 与 admit() 两个通道, 无需再走 v2/v1 锚点。
                    pass
                elif self._AUTH_PATCH_ORIGINAL_1 in text:
                    # v2 (0.2.1-rc.2+): admit() 跳 browserAuth + authorizeIndex 放行,
                    # 保留 Host/Origin 围栏
                    text = text.replace(self._AUTH_PATCH_ORIGINAL_1, self._AUTH_PATCH_NEW_1, 1)
                    if self._AUTH_PATCH_ORIGINAL_2 in text:
                        text = text.replace(self._AUTH_PATCH_ORIGINAL_2, self._AUTH_PATCH_NEW_2, 1)
                    else:
                        self.log("[警告] auth patch: 未找到 authorizeIndex 原始锚点, "
                                 "结构不匹配跳过 @ %s" % connection_path)
                        continue
                elif self._AUTH_PATCH_LEGACY_ORIGINAL_1 in text:
                    # v1 (旧版): requestRejection + authorizeIndex(req, res)
                    text = text.replace(self._AUTH_PATCH_LEGACY_ORIGINAL_1,
                                        self._AUTH_PATCH_LEGACY_NEW_1, 1)
                    if self._AUTH_PATCH_LEGACY_ORIGINAL_2 in text:
                        text = text.replace(self._AUTH_PATCH_LEGACY_ORIGINAL_2,
                                            self._AUTH_PATCH_LEGACY_NEW_2, 1)
                    else:
                        self.log("[警告] auth patch: 未找到 authorizeIndex 原始锚点, "
                                 "结构不匹配跳过 @ %s" % connection_path)
                        continue
                else:
                    self.log("[警告] auth patch: 未找到 ConnectionAuthentication/admit/"
                             "requestRejection 原始锚点, 结构不匹配跳过 @ %s" % connection_path)
                    continue

            # 写回文件
            try:
                with open(connection_path, "w", encoding="utf-8") as file_handle:
                    file_handle.write(text)
                any_ok = True
            except OSError:
                self.log("[警告] auth patch 写回失败: %s" % connection_path)
                continue

        if require_auth:
            if any_ok:
                self.log("已还原 dsh client-connection: auth 开启 (默认安全状态)")
            elif any(p not in text for p in [self._AUTH_PATCH_NEW_1, self._AUTH_PATCH_NEW_2]):
                self.log("已还原 dsh client-connection: auth 恢复开启 (无残留)")
        else:
            if any_ok:
                bind_host = self.config.get("dsh_host", "127.0.0.1")
                if bind_host == "0.0.0.0":
                    self.log("[注意] 已关闭 web token 认证, 但当前绑定 0.0.0.0 局域网模式! "
                             "局域网内任何人可直接访问界面 (Host/Origin 围栏仍在). "
                             "如不需要局域网访问, 改回 127.0.0.1 可彻底消除外部暴露面.")
                else:
                    self.log("已关闭 dsh web token 认证 (本机模式 127.0.0.1, 外部无法访问, 风险极低)")
        return any_ok

    def _apply_all_patches(self):
        """统一应用 dsh 运行期全部补丁 (全部幂等, 可重复调用), 返回 lan_api_patched。

        调用场景 (两处, 原本各写一份相同的调用序列, 2026-09-23 合并到此):
            1. install_dsh(): 安装/升级成功后 —— dsh 重装会还原 node_modules 内文件, 补丁必须重打;
            2. start_server(): 启动服务前兜底 —— 防手工替换 node_modules 后补丁失效。

        顺序说明: 7 个补丁彼此无先后依赖, 此顺序仅沿用原顺序, 未做重排。
            - patch_frontend / patch_frontend_uuid 同写 index.html,
              但锚点分别是 </body> 与 </head>, 互不干扰;
            - patch_lan_api_trust / patch_auth 同写 client-connection/lib/index.js,
              但锚点互不相交。
            也没有任何补丁消费前一个补丁的返回值。

        返回: lan_api_patched (局域网 /api 补丁是否生效)。
              调用方据此决定是否告警 —— 两处告警文案不同 (安装场景 vs 启动场景),
              故告警留在各自调用点, 不在本方法内统一。
        """
        self.patch_frontend()
        self.patch_frontend_uuid()
        self.patch_web_startup()
        self.patch_lan_trust()
        self.patch_commands_backoff()
        lan_api_patched = self.patch_lan_api_trust()
        self.patch_auth(require_auth=bool(self.config.get("dsh_require_auth", True)))
        # 清理旧版 dsh 写进 profile 的已退役 bundle (幂等, 失败不阻断启动)
        try:
            self._prune_retired_bundles()
        except Exception as error:
            self.log("清理退役 bundle 失败 (不阻断): %s" % error)
        return lan_api_patched

    def lan_addresses(self):
        """枚举本机非内网 IPv4 地址列表 (绑定 0.0.0.0 时用于提示局域网访问地址)。
        仅作提示用途, 不保证覆盖所有网卡; 出错时静默返回空列表"""
        result = []
        try:
            for addresses in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip = addresses[4][0]
                if not ip.startswith("127.") and ip not in result:
                    result.append(ip)
        except OSError:
            pass
        return result

    def ensure_firewall_port(self, port):
        """为局域网访问放行指定 TCP 端口入站 (Windows 防火墙, 幂等可重复)。
        背景 (2026-08-18, 需求 #54): 局域网模式下服务由 node.exe 监听 3080, 但旧版
        防火墙规则按"程序 (dsh_launcher.exe)"放行, 只对该 exe 生效, node.exe 入站
        仍被拦, 导致手机连不上。绿色版要在任意电脑都能用, 必须改成按端口放行, 并在
        每次启动服务前自动确保规则存在, 而不是依赖用户手动设置。
        已存在同名规则 (同名多条 netsh 会累加, 会重复报已存在), 故先按名删除再新增,
        保证每次调用都能落到"端口级 TCP 放行"的最终状态; 删除失败(规则不存在)忽略。
        需管理员权限; 无权限/非 Windows/命令失败时仅记日志, 不阻断主流程。
        """
        if sys.platform != "win32":
            return False
        rule_name = "DSH Green 3080 %d" % port
        # 先清理同名旧规则 (无则忽略), 再新增端口级放行
        try:
            subprocess.call(
                ["netsh", "advfirewall", "firewall", "delete", "rule", "name=%s" % rule_name],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=_SUBPROC_NO_WINDOW)
        except OSError:
            pass
        try:
            command = ["netsh", "advfirewall", "firewall", "add", "rule",
                       "name=%s" % rule_name, "dir=in", "action=allow",
                       "protocol=TCP", "localport=%d" % port]
            result = subprocess.call(command, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL,
                                     creationflags=_SUBPROC_NO_WINDOW)
            if result != 0:
                self.log("[警告] 无法写入 Windows 防火墙放行规则 (需要管理员权限): "
                         "局域网访问端口 %d 可能不可达" % port)
                return False
            self.log("已放行 Windows 防火墙端口 %d (入站 TCP, 局域网可访问)" % port)
            return True
        except OSError as error:
            self.log("[警告] 写入 Windows 防火墙规则出错: %s" % error)
            return False

    # ---------- WebUI 单页面去重 (心跳检测) ----------
    def _ui_beacon_token(self):
        """读取(或生成并持久化)心跳令牌, 防止其它本地页面伪造"界面已打开"的上报"""
        try:
            if os.path.isfile(UI_BEACON_TOKEN_FILE):
                with open(UI_BEACON_TOKEN_FILE, "r", encoding="utf-8") as file_handle:
                    token = file_handle.read().strip()
                if token:
                    return token
            token = secrets.token_hex(8)
            with open(UI_BEACON_TOKEN_FILE, "w", encoding="utf-8") as file_handle:
                file_handle.write(token)
            return token
        except OSError:
            # 无法读写令牌文件时退化为固定令牌 (仅影响防伪造, 不影响去重功能)
            return "dsh-launcher-local"

    def _record_ui_ping(self, timestamp):
        """记录一次 WebUI 心跳 (由心跳服务回调)"""
        self._last_ui_ping = timestamp

    def _build_i18n_bridge_js(self):
        """读取 locales/zh.json + en.json + config.json, 生成完整的 i18n bridge JS.
        逻辑和 desktop-shell.py 的 _build_i18n_bridge_js 一致, 这里独立实现避免跨文件依赖.
        bridge 被两种场景消费:
          1) desktop-shell.py 的 pywebview evaluate_js 注入 WebView2 (桌面壳)
          2) 心跳 server 3081 端口的 /__dsh_i18n_bridge.js 路径 (浏览器直接访问)"""
        locales_dir = os.path.join(BASE_DIR, "locales")
        zh_path = os.path.join(locales_dir, "zh.json")
        en_path = os.path.join(locales_dir, "en.json")
        if not os.path.isfile(zh_path) or not os.path.isfile(en_path):
            return ""
        try:
            import json
            with open(zh_path, "r", encoding="utf-8") as fh:
                zh_raw = json.load(fh)
            with open(en_path, "r", encoding="utf-8") as fh:
                en_raw = json.load(fh)
            zh_flat = self._flatten_i18n_dict(zh_raw)
            en_flat = self._flatten_i18n_dict(en_raw)

            # config.json fallback
            config_fallback = "zh"
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                    cfg = json.load(fh)
                if cfg.get("language") in ("zh", "en"):
                    config_fallback = cfg["language"]
            except Exception:
                pass

            zh_json_str = json.dumps(zh_flat, ensure_ascii=False, separators=(",", ":"))
            en_json_str = json.dumps(en_flat, ensure_ascii=False, separators=(",", ":"))

            bridge = r"""
(function() {
    var BR = window.__DSH_I18N__ || (window.__DSH_I18N__ = {});
    BR.zh = """ + zh_json_str + r""";
    BR.en = """ + en_json_str + r""";
    BR._configFallback = """ + repr(config_fallback) + r""";
    BR._listeners = BR._listeners || [];

    if (BR._initialized) { return; }
    BR._initialized = true;

    function _parseHtmlLang() {
        try {
            var h = document.documentElement && document.documentElement.lang;
            if (h === 'zh-CN' || h === 'zh') return 'zh';
            if (h && h.indexOf('en') === 0) return 'en';
        } catch (_) {}
        return null;
    }

    function _resolveCurrent() {
        var fromHtml = _parseHtmlLang();
        if (fromHtml) return fromHtml;
        try {
            var ls = window.localStorage;
            if (ls) {
                var candidates = ['locale.preference', 'language', 'locale', 'dsh.locale'];
                for (var i = 0; i < candidates.length; i++) {
                    var v = ls.getItem(candidates[i]);
                    if (v) {
                        if (v === 'zh-CN' || v === 'zh') return 'zh';
                        if (v.indexOf('en') === 0) return 'en';
                    }
                }
            }
        } catch (_) {}
        return BR._configFallback || 'zh';
    }

    function _notifyChange(newLang) {
        try {
            document.dispatchEvent(new CustomEvent('dsh-i18n-change', { detail: { lang: newLang } }));
        } catch (_) {}
    }

    function _initAndWatch() {
        BR.current = _resolveCurrent();
        // 把全局 _dsht 也定义好 (方便插件调用, 即使插件没自己实现)
        window._dsht = function(key, fallback) {
            try {
                var br = window.__DSH_I18N__;
                if (br && br.current && br[br.current]) {
                    var val = br[br.current][key];
                    if (val !== undefined && val !== null && val !== '') return val;
                }
            } catch (_) {}
            return fallback || key;
        };
        // MutationObserver 监听 <html lang>
        if (window.MutationObserver) {
            var ob = new MutationObserver(function(muts) {
                for (var i = 0; i < muts.length; i++) {
                    var m = muts[i];
                    if (m.type === 'attributes' && m.attributeName === 'lang') {
                        var newLang = _resolveCurrent();
                        if (newLang !== BR.current) {
                            BR.current = newLang;
                            _notifyChange(newLang);
                        }
                    }
                }
            });
            ob.observe(document.documentElement, { attributes: true, attributeFilter: ['lang'] });
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', _initAndWatch);
    } else {
        _initAndWatch();
    }
})();
"""
            return bridge
        except Exception as exc:
            self.log(f"构建 i18n bridge 失败: {exc!r}")
            return ""

    def _flatten_i18n_dict(self, nested, parent=""):
        """把嵌套 dict 拍平成 {a.b.c: "value"} 形式, 和 desktop-shell.py 保持一致"""
        flat = {}
        for key, value in nested.items():
            full_key = f"{parent}.{key}" if parent else key
            if isinstance(value, dict):
                flat.update(self._flatten_i18n_dict(value, full_key))
            else:
                flat[full_key] = value
        return flat

    def _ensure_ui_beacon_server(self):
        """确保 WebUI 心跳接收服务已启动 (幂等, 失败不阻断主流程)。
        绑定地址随 dsh_host: 本机模式绑 127.0.0.1, 局域网模式绑 0.0.0.0 (远程浏览器也能上报)。
        端口被占用时仅记日志并禁用去重"""
        if self._beacon_server is not None:
            return True
        port = int(self.config.get("ui_beacon_port", UI_BEACON_PORT))
        bind_host = "0.0.0.0" if self.config.get("dsh_host", "127.0.0.1") == "0.0.0.0" else "127.0.0.1"
        try:
            handler_class = UiBeaconHandler
            handler_class.token = self._ui_beacon_token()
            handler_class.on_ping = self._record_ui_ping
            # 注入 i18n bridge + locales (浏览器直接访问也能加载翻译)
            bridge = self._build_i18n_bridge_js()
            handler_class.bridge_js = bridge
            try:
                import json
                locales_dir_path = os.path.join(BASE_DIR, "locales")
                with open(os.path.join(locales_dir_path, "zh.json"), "r", encoding="utf-8") as fh:
                    zh_raw = json.load(fh)
                    handler_class.zh_json = json.dumps(self._flatten_i18n_dict(zh_raw), ensure_ascii=False, separators=(",", ":"))
                with open(os.path.join(locales_dir_path, "en.json"), "r", encoding="utf-8") as fh:
                    en_raw = json.load(fh)
                    handler_class.en_json = json.dumps(self._flatten_i18n_dict(en_raw), ensure_ascii=False, separators=(",", ":"))
            except Exception as exc:
                self.log(f"i18n bridge locales 读取失败 (浏览器访问将退化为纯英文/中文 fallback): {exc!r}")
            server = http.server.ThreadingHTTPServer((bind_host, port), handler_class)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self._beacon_server = server
            self.log("WebUI 心跳+i18n bridge 服务已启动 (%s:%d)" % (bind_host, port))
            return True
        except OSError as error:
            self.log("WebUI 心跳服务启动失败 (端口 %d 可能被占用), 本次不启用去重: %s"
                     % (port, error))
            return False

    def ui_is_open(self):
        """判断 WebUI 是否已在浏览器中打开 (最近 UI_ALIVE_WINDOW 秒内收到过心跳)"""
        if self._last_ui_ping is None:
            return False
        return (time.time() - self._last_ui_ping) <= UI_ALIVE_WINDOW

    # ---------- WebUI 前端心跳脚本注入 (幂等) ----------
    def frontend_index_path(self):
        """返回 dsh Web 前端实际渲染的 index.html 路径 (服务从该文件读 HTML 再注入启动清单)"""
        return os.path.join(DSH_DIR, "node_modules", "@deepseek-ai",
                            "dsh-web-frontend", "dist", "index.html")

    def patch_frontend(self):
        """向 WebUI 前端 index.html 注入心跳脚本 (幂等, 可重复调用)。
        脚本在页面打开后运行, 每 UI_BEACON_PING_INTERVAL 秒向启动器心跳服务上报一次,
        供 ui_is_open() 判断"界面已打开"。dsh 安装/升级后由 install_dsh() 自动重新注入。
        返回 True 表示注入(或已是最新)成功, False 表示文件不可写/不存在"""
        index_path = self.frontend_index_path()
        if not os.path.isfile(index_path):
            return False
        port = int(self.config.get("ui_beacon_port", UI_BEACON_PORT))
        token = self._ui_beacon_token()
        beacon_block = (
            "%s\n"
            "<script>\n"
            "(function () {\n"
            "  try {\n"
            "    var endpoint = \"http://\" + location.hostname + \":%d%s?t=%s\";\n"
            "    function ping() { try { fetch(endpoint, { mode: \"no-cors\" }).catch(function () {}); } catch (e) {} }\n"
            "    ping(); setInterval(ping, %d);\n"
            "  } catch (e) {}\n"
            "})();\n"
            "</script>\n"
            "%s" % (UI_BEACON_MARKER_START, port, UI_BEACON_PATH, token,
                    UI_BEACON_PING_INTERVAL * 1000, UI_BEACON_MARKER_END))
        try:
            with open(index_path, "r", encoding="utf-8") as file_handle:
                html = file_handle.read()
        except OSError:
            return False
        # 已注入过: 令牌/端口变化时整体替换, 未变化则保持不变
        if UI_BEACON_MARKER_START in html:
            begin = html.index(UI_BEACON_MARKER_START)
            if UI_BEACON_MARKER_END in html[begin:]:
                end = html.index(UI_BEACON_MARKER_END, begin) + len(UI_BEACON_MARKER_END)
            else:
                end = len(html)
            if html[begin:end] == beacon_block:
                return True
            html = html[:begin] + beacon_block + html[end:]
        elif "</body>" in html:
            html = html.replace("</body>", beacon_block + "\n</body>", 1)
        else:
            html = html + "\n" + beacon_block
        try:
            with open(index_path, "w", encoding="utf-8") as file_handle:
                file_handle.write(html)
        except OSError:
            return False
        self.log("已向 WebUI 注入\"单页面去重\"心跳脚本 (端口 %d, 每 %d 秒上报)"
                 % (port, UI_BEACON_PING_INTERVAL))
        return True

    def patch_frontend_uuid(self):
        """向 WebUI 前端 index.html 注入 crypto.randomUUID polyfill (幂等, 可重复调用)。
        背景 (2026-08-18, 需求 #47): crypto.randomUUID() 是浏览器 Web API, 只在
        secure context (HTTPS 或 localhost/127.0.0.1 环回地址) 下存在。局域网模式下用
        内网 IP (如 http://192.168.x.x:3080) 普通 HTTP 访问时, 页面不被视为安全上下文,
        crypto.randomUUID 为 undefined, 官方客户端在 dsh-client-connection 的
        MessageId(crypto.randomUUID()) 与 mintRpcId()->RpcId(crypto.randomUUID()) 两处
        直接调用会抛 "crypto.randomUUID is not a function", 导致会话消息/RPC 全断,
        UA 现象就是"会话记录获取不到、添加工作区报错"; 而 127.0.0.1 属环回故正常。
        解决: 用 getRandomValues (官方 randomUuid 同思路, 非安全上下文也可用) 兜底实现
        RFC4122 v4, 仅在 crypto.randomUUID 缺失时注入, 已有则不重复。dsh 升级重装后
        由 install_dsh() 自动重新注入。返回 True 表示就绪, False 表示文件不可写/不存在。
        """
        index_path = self.frontend_index_path()
        if not os.path.isfile(index_path):
            return False
        helper = (
            "          var dshCryptoSrc = globalThis.crypto;\n"
            "          if (dshCryptoSrc && typeof dshCryptoSrc.getRandomValues === 'function'\n"
            "              && typeof dshCryptoSrc.randomUUID !== 'function') {\n"
            "            function dshRandomUUID() {\n"
            "              var bytes = dshCryptoSrc.getRandomValues(new Uint8Array(16));\n"
            "              bytes[6] = (bytes[6] & 0x0f) | 0x40;   // RFC4122 v4 版本字段\n"
            "              bytes[8] = (bytes[8] & 0x3f) | 0x80;   // variant 10xx\n"
            "              var hexList = [];\n"
            "              for (var i = 0; i < 16; i++) {\n"
            "                var part = bytes[i].toString(16);\n"
            "                if (part.length < 2) part = '0' + part;\n"
            "                hexList.push(part);\n"
            "              }\n"
            "              var hex = hexList.join('');\n"
            "              return hex.slice(0, 8) + '-' + hex.slice(8, 12) + '-'\n"
            "                + hex.slice(12, 16) + '-' + hex.slice(16, 20) + '-'\n"
            "                + hex.slice(20);\n"
            "            }\n"
            "            dshCryptoSrc.randomUUID = dshRandomUUID;\n"
            "          }\n"
        )
        uuid_block = (
            "%s\n"
            "<script>\n"
            "(function () {\n"
            "  try {\n"
            "%s"
            "  } catch (e) {}\n"
            "})();\n"
            "</script>\n"
            "%s" % (UI_UUID_MARKER_START, helper, UI_UUID_MARKER_END))
        try:
            with open(index_path, "r", encoding="utf-8") as file_handle:
                html = file_handle.read()
        except OSError:
            return False
        # 幂等: 已注入过直接返回, 避免重复
        if UI_UUID_MARKER_START in html:
            return True
        # 优先插到 </head> 前 (越靠前越早在官方 bundle 前执行), 否则兜底插到 </body> 前
        if "</head>" in html:
            html = html.replace("</head>", uuid_block + "\n</head>", 1)
        elif "</body>" in html:
            html = html.replace("</body>", uuid_block + "\n</body>", 1)
        else:
            html = html + "\n" + uuid_block
        try:
            with open(index_path, "w", encoding="utf-8") as file_handle:
                file_handle.write(html)
        except OSError:
            return False
        self.log("已向 WebUI 注入 crypto.randomUUID polyfill (局域网 http 访问不再缺失)")
        return True

    def start_server(self, open_browser=True):
        """启动 dsh web 服务, 可选自动打开浏览器"""
        if self.is_server_running():
            self.log("服务已在运行中, 无需重复启动")
            if open_browser:
                self.open_ui()
            return True

        # 启动前自动清理: 端口若被孤儿 dsh 进程占用则先清理, 避免新进程 EADDRINUSE
        # 启动失败 (2026-08-18, 需求 #46: 手动点「启动服务」时自动检查并清理)
        port = int(self.config.get("dsh_port", 3080))
        self._cleanup_orphan_dsh(port)

        self._ensure_ui_beacon_server()   # 先启动心跳服务, 使已打开页面的上报能尽早被记录
        self.log("正在准备环境 ...")
        self.prepare_all()
        # 统一重打全部官方文件补丁 (兜底: 防手工替换 node_modules 后补丁失效)。
        # 7 个补丁各自幂等, 调用序列与说明见 _apply_all_patches。
        lan_api_patched = self._apply_all_patches()
        # 确保带 Origin 的 /api 请求不会被误判 403 (Chrome 150+ 无端口 Origin);
        # 失败时给出醒目提示, 避免"静默 403" (2026-08-17, 避坑 #56)。
        if not lan_api_patched:
            self.log("[警告] client-connection Origin 兼容补丁未生效: 带 Origin 的 /api 请求"
                     "可能报 403 (可稍后重启服务重试)")

        # 局域网模式下为 Web 端口自动放行防火墙 (按端口放行, 任意电脑绿色版可用, 幂等)
        if self.config.get("dsh_host", "127.0.0.1") == "0.0.0.0":
            try:
                web_port = int(self.config.get("dsh_port", 3080))
            except (ValueError, TypeError):
                web_port = 3080
            self.ensure_firewall_port(web_port)

        # 把启动器语言同步到 DSH settings.yaml (LocaleRuntime 初始化时优先读这个)
        self._apply_language_preference()

        command = self.build_server_command()
        self.log("启动命令: %s" % " ".join(command))
        os.makedirs(RUNTIME_DIR, exist_ok=True)

        # Windows 下隐藏控制台窗口, 让服务在后台静默运行
        creation_flags = 0
        if sys.platform == "win32":
            creation_flags = subprocess.CREATE_NO_WINDOW

        log_handle = open(LOG_FILE, "a", encoding="utf-8")
        log_handle.write("\n===== DSH Server Start: %s =====\n"
                         % time.strftime("%Y-%m-%d %H:%M:%S"))
        log_handle.flush()

        self.server_process = subprocess.Popen(
            command,
            cwd=DSH_DIR,
            env=self.build_env(),
            stdin=subprocess.PIPE,       # 保持管道打开, 避免 dsh 读到 stdin EOF 后静默退出
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            creationflags=creation_flags,
        )
        # 保持 stdin 管道引用: 若被回收关闭, dsh 会因读到 EOF 而退出
        self.server_stdin = self.server_process.stdin
        self._stopping_server = False
        # 后台线程: 监听服务子进程, 意外退出时记录日志 (方便排查静默崩溃)
        threading.Thread(target=self.watch_server, daemon=True).start()

        # 记录进程号, 供 --stop 使用
        try:
            with open(PID_FILE, "w", encoding="utf-8") as file_handle:
                file_handle.write(str(self.server_process.pid))
        except Exception as error:
            self.log("写入进程号失败: %s" % error)

        self.log("服务进程已启动 (PID: %s), 正在等待就绪 ..." % self.server_process.pid)

        # 后台线程: 轮询端口直到就绪, 然后自动打开浏览器
        threading.Thread(target=self.wait_and_open, args=(open_browser,), daemon=True).start()
        return True

    def watch_server(self):
        """监听服务子进程: 主动停止时静默, 意外退出时记录日志帮助排查"""
        process = self.server_process
        if process is None:
            return
        process.wait()
        if not self._stopping_server:
            self.log("服务进程已退出 (退出码: %s); 若并非主动停止, 请查看日志 %s"
                     % (process.returncode, LOG_FILE))

    def wait_and_open(self, open_browser):
        """轮询检测服务端口是否就绪, 就绪后可选打开浏览器"""
        port = int(self.config.get("dsh_port", 3080))
        if self.wait_ready(port):
            # 服务就绪后再解析认证地址: dsh 先绑定端口、插件树加载完才打印 token,
            # 过早解析会拿到空 token 退回裸地址导致 401 (认证竞态, 2026-08-31)。
            url = self._web_auth_url("http://127.0.0.1:%d" % port)
            self.log("服务已就绪: %s" % url)
            # 局域网模式: 提示可被其他电脑远程访问的地址 (带认证 token, 需复制完整地址)
            if self.config.get("dsh_host", "127.0.0.1") == "0.0.0.0":
                for lan_ip in self.lan_addresses():
                    lan_url = self._web_auth_url("http://%s:%d" % (lan_ip, port))
                    self.log("局域网访问地址: %s (其他电脑浏览器打开, 请复制完整地址)" % lan_url)
            if open_browser:
                self.open_ui(force=False)   # 按默认打开方式(桌面窗口/网页窗口)自动打开; 已打开则内部跳过

    def wait_ready(self, port):
        """阻塞等待服务端口 + 前端都就绪, 成功返回 True, 超时返回 False.

        两阶段等待:
          1. port_open: DSH HTTP 端口开始监听 (快, 1-2s)
          2. HTTP GET / 能返回有效 HTML 或 401 (认证). 不能是:
               - ConnectionRefused (端口还没好)
               - 空响应 / 极短响应 (cordis bundle 还没构建完)
        为什么要等第二阶段? DSH 端口 open 后 cordis 还会异步构建 client bundle,
        如果此时打开浏览器, 插件 bundle 会 404 → 页面白屏, 用户手动刷新才好.
        """
        deadline = time.time() + SERVER_READY_TIMEOUT
        phase1_done = False
        while time.time() < deadline:
            if self.is_server_running() is False:
                self.log("服务进程已退出, 请查看日志 %s" % LOG_FILE)
                return False
            if not phase1_done:
                if self.port_open(port):
                    phase1_done = True
                    self.log("端口 %d 已监听, 等待前端构建完成 ..." % port)
                    continue
            else:
                # phase 2: 等 HTTP 响应有效
                if self._frontend_ready(port):
                    self.log("前端已就绪 (cordis bundle 构建完成)")
                    return True
            time.sleep(1)
        self.log("等待服务就绪超时, 请手动检查日志 %s" % LOG_FILE)
        return False

    def _frontend_ready(self, port):
        """判断前端是否真正可访问: HTTP GET / 能返回有效响应.

        - 200 + HTML → 肯定 ready
        - 401 (authentication required) → HTTP server OK, cordis bundle 也已输出
        - ConnectionRefused / 空响应 / 极短响应 → not ready
        """
        try:
            request = urllib.request.Request(
                "http://127.0.0.1:%d/" % port,
                headers={"User-Agent": "DSH-Launcher-HealthCheck"}
            )
            response = urllib.request.urlopen(request, timeout=3)
            body = response.read(2048)
            # 必须有实质 HTML 内容, 不是空壳
            if len(body) > 200:
                return True
        except urllib.error.HTTPError as error:
            # 401 也算 ready (认证页面是 server 主动返回的)
            if error.code == 401:
                try:
                    body = error.read(2048)
                    if len(body) > 50:
                        return True
                except Exception:
                    return True  # 401 本身就说明 server 活着
        except Exception:
            pass
        return False

    @staticmethod
    def port_open(port):
        """检测本地端口是否已被监听"""
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            return False

    # ---------- dsh web 认证地址 (2026-08-31, 需求 #48) ----------
    # 新版 dsh (0.1.2-alpha.2+) 的 client-connection 在首次访问前要求认证:
    # 启动时打印的 URL 带一次性 ?token=<launchToken>, 打开它才签发 30 天浏览器
    # Cookie (签名 secret 跨进程持久), 之后请求才被放行; 直接打开裸地址返回 401
    # "dsh web authentication required"。launchToken 每次进程启动都重新生成,
    # 故每次打开界面时都重新从 server.log 解析, 不能用缓存。
    def _read_launch_token(self):
        """从 server.log 最新一次启动块里解析 dsh 打印的 ?token= 值。
        旧版无认证 / 尚未打印时返回 None (调用方退回裸地址, 兼容旧版)。
        只取最后一个启动块, 避免旧进程的 token 干扰。"""
        try:
            if not os.path.isfile(LOG_FILE):
                return None
            with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as file_handle:
                lines = file_handle.readlines()
        except OSError:
            return None
        # 从后往前找最近一个启动标记, 取其后的文本 (含 dsh web: 打印行)
        start_marker = "===== DSH Server Start:"
        latest_index = None
        for index in range(len(lines) - 1, -1, -1):
            if lines[index].startswith(start_marker):
                latest_index = index
                break
        if latest_index is None:
            return None
        block_text = "".join(lines[latest_index:])
        # 注意 (2026-10-18): 局域网模式下新版 dsh 会先打印一行没有 token 的提示:
        #   dsh web: listening on 0.0.0.0 over plain HTTP; restrict this port ...
        # 之后才打印真正的认证地址:
        #   dsh web: http://0.0.0.0:3080/?token=xxx
        # 所以不能取第一个 "dsh web:" 匹配, 必须从后往前找带 token 的那条;
        # 否则会把 "listening" 当成 URL, 解析不到 token → 回退裸地址 → 局域网 401。
        url_matches = re.findall(r"dsh web:\s*(\S+)", block_text)
        for candidate in reversed(url_matches):
            token_match = re.search(r"[?&]token=([^&\s]+)", candidate)
            if token_match:
                return token_match.group(1)
        return None

    def _web_auth_url(self, base_url, wait_seconds=8.0):
        """把裸地址升级为带 ?token= 的认证地址 (若本次启动打印了 token)。
        无 token (旧版) 时原样返回, 保证兼容。
        统一补成 /?token=... 形式, 与 dsh 启动时打印的认证地址完全一致。
        注: 本启动器传入的 base_url 恒为干净的 http://host:port (无路径/查询参数)。

        竞态处理 (2026-08-31): dsh 先绑定端口、等插件树加载完成才打印带 token 的
        URL, 故"端口已就绪但 token 还没落盘"是常见窗口期。这里在端口已监听的前提
        下最多短等 wait_seconds 秒等 token 打印; 服务根本没启动时端口未开, 直接返回
        不白等, 兼容旧版无认证逻辑。

        auth 关闭短路 (2026-08-31, 需求 #49): 当用户 config dsh_require_auth=False 时
        直接返回裸地址, 不做 token 解析也不等 dsh 打印 token——反正 patch_auth 已关了
        BrowserAuth, 裸地址就能正常打开, 省掉启动时的 8s 竞态等待。"""
        # 用户显式关闭 web token 认证 → 裸地址直出, 跳过全部 token 逻辑
        if not bool(self.config.get("dsh_require_auth", True)):
            return base_url
        token = self._read_launch_token()
        if not token and wait_seconds > 0:
            try:
                parsed_port = urllib.parse.urlparse(base_url).port
            except (ValueError, TypeError):
                parsed_port = None
            if parsed_port is not None and self.port_open(parsed_port):
                deadline = time.time() + wait_seconds
                while time.time() < deadline:
                    token = self._read_launch_token()
                    if token:
                        break
                    time.sleep(0.5)
        if not token:
            return base_url
        base_url = base_url.rstrip("/")
        return "%s/?token=%s" % (base_url, token)

    @staticmethod
    def _find_port_owner(port):
        """查询监听指定端口的进程信息, 返回 [(pid, name, command_line), ...]。
        仅 Windows 支持 (借助 PowerShell Get-NetTCPConnection + CIM 查命令行);
        其它平台或查询失败返回空列表, 保证安全兜底。"""
        if sys.platform != "win32":
            return []
        script = (
            "$ErrorActionPreference='SilentlyContinue';"
            "Get-NetTCPConnection -LocalPort %d -State Listen | ForEach-Object {"
            "  $ownPid = $_.OwningProcess;"
            "  $p = Get-CimInstance Win32_Process -Filter \"ProcessId=$ownPid\";"
            "  if ($p) { Write-Output (\"$ownPid`t$($p.Name)`t$($p.CommandLine)\") }"
            "}"
        ) % int(port)
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, timeout=8, creationflags=_SUBPROC_NO_WINDOW)
        except Exception:
            return []
        owners = []
        for line in result.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and parts[0].strip().isdigit():
                owners.append((int(parts[0]),
                               parts[1].strip(),
                               parts[2] if len(parts) > 2 else ""))
        return owners

    @staticmethod
    def _wait_port_free(port, timeout=5):
        """等待端口释放 (taskkill /F 后端口一般立即释放, 此处做短暂兜底)"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not Launcher.port_open(port):
                return True
            time.sleep(0.3)
        return False

    def _cleanup_orphan_dsh(self, port):
        """启动前调用: 端口若被孤儿 dsh 进程占用 (非本启动器记录的进程), 确认后清理,
        避免新进程 EADDRINUSE 启动失败 (2026-08-18, 需求 #46)。
        只清理明确的 dsh 服务进程: node 进程 + bin.js + web 子命令 (有/无 --port 都识别),
        不误杀其它 node 程序。返回清理掉的进程数。"""
        if sys.platform != "win32":
            return 0
        if not self.port_open(port):
            return 0
        cleaned = 0
        for pid, name, command_line in self._find_port_owner(port):
            # 识别条件放宽: 只要是 node + bin.js + web 就是 dsh 服务,
            # --port 参数可选 (用默认端口启动时不带 --port 也能识别)
            is_dsh = ("node" in name.lower()
                      and "bin.js" in command_line
                      and re.search(r"\bweb\b", command_line))
            if not is_dsh:
                continue
            self.log("检测到残留 dsh 进程占用端口 %d (PID: %s), 正在清理 ..." % (port, pid))
            try:
                subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=8, creationflags=_SUBPROC_NO_WINDOW)
                self.log("已清理残留 dsh 进程 (PID: %s)" % pid)
                cleaned += 1
            except Exception as error:
                self.log("清理残留 dsh 进程失败 (PID: %s): %s" % (pid, error))
        if cleaned > 0:
            self._wait_port_free(port)
        return cleaned

    def is_server_running(self):
        """判断服务是否仍在运行 (依据进程对象或 PID 文件)"""
        if self.server_process is not None:
            if self.server_process.poll() is None:
                return True
        if os.path.exists(PID_FILE):
            try:
                with open(PID_FILE, "r", encoding="utf-8") as file_handle:
                    pid = int(file_handle.read().strip())
                if pid > 0:
                    # 进程存在则视为运行中
                    if sys.platform == "win32":
                        result = subprocess.run(
                            ["tasklist", "/FI", "PID eq %d" % pid],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, timeout=5,
                            creationflags=_SUBPROC_NO_WINDOW)   # 加超时, 避免刷新状态时界面卡住
                        return str(pid) in result.stdout
                    else:
                        if os.path.isdir("/proc/%d" % pid):
                            return True
            except Exception:
                pass
        return False

    def stop_server(self):
        """停止服务进程 (优先优雅退出, 再强制结束)"""
        stopped = False
        self._stopping_server = True    # 标记主动停止, 监听线程不再提示"意外退出"
        if self.server_process is not None and self.server_process.poll() is None:
            self.log("正在停止服务进程 (PID: %s) ..." % self.server_process.pid)
            self.server_process.terminate()
            try:
                self.server_process.wait(timeout=8)
                stopped = True
            except subprocess.TimeoutExpired:
                self.log("进程未响应, 强制结束 ...")
                self.server_process.kill()
                stopped = True
            self.server_process = None

        # 若本进程对象不存在, 则按 PID 文件处理
        if not stopped and os.path.exists(PID_FILE):
            try:
                with open(PID_FILE, "r", encoding="utf-8") as file_handle:
                    pid = int(file_handle.read().strip())
                if sys.platform == "win32":
                    subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=_SUBPROC_NO_WINDOW)
                else:
                    os.kill(pid, 15)
                stopped = True
            except Exception as error:
                self.log("按 PID 停止失败: %s" % error)

        if os.path.exists(PID_FILE):
            try:
                os.remove(PID_FILE)
            except OSError:
                pass

        if stopped:
            self.log("服务已停止")
        else:
            self.log("没有正在运行的服务")
        return stopped

    def _delete_session_log_dir(self, session_id):
        """删除一个会话的日志目录 (只在 sessions 根目录下按 id 查找, 防路径穿越)。
        找到并删除返回 True, 未找到返回 False。"""
        sessions_root = os.path.join(DSH_HOME_DIR, "sessions")
        if not os.path.isdir(sessions_root):
            return False
        for entry in os.listdir(sessions_root):
            workspace_dir = os.path.join(sessions_root, entry)
            if not os.path.isdir(workspace_dir):
                continue
            candidate = os.path.join(workspace_dir, session_id)
            if os.path.isdir(candidate):
                shutil.rmtree(candidate)
                return True
        return False

    def _atomic_write_json(self, path, data):
        """原子写回 JSON (同目录临时文件 + os.replace)。"""
        temp_path = path + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as file_handle:
            json.dump(data, file_handle, ensure_ascii=False, indent=2)
        os.replace(temp_path, path)

    def _remove_session_from_registries(self, session_id):
        """从 storages/workspace.json 与两种投影缓存中移除一个会话。
        返回 (workspace_changed, projcache_changed); 失败抛异常由调用方处理。

        2026-10-27 修复: DSH 0.1.2-rc.1 起投影缓存改成按会话分文件
        (storages/session_projcache/sessions/session-{id}.json), 而旧逻辑只清理
        旧版单文件 session_projcache.json。后果: 永久删除会话后, 新格式缓存文件
        残留, 会话管理列表仍从缓存里读出一行"无日志+无工作区"的幻影会话,
        而且勾选删除后依然是"删不掉"的样子 (列表每次都从残留缓存重建该行)。
        这里把新旧两种投影缓存一起清理, 彻底消除幻影会话。
        """
        workspace_storage = os.path.join(DSH_HOME_DIR, "storages", "workspace.json")
        workspace_changed = False
        if os.path.isfile(workspace_storage):
            with open(workspace_storage, "r", encoding="utf-8") as file_handle:
                data = json.load(file_handle)
            tables = data.get("tables") if isinstance(data, dict) else None
            workspaces = tables.get("workspaces") if isinstance(tables, dict) else None
            if isinstance(workspaces, dict):
                for record in workspaces.values():
                    if not isinstance(record, dict):
                        continue
                    session_ids = record.get("sessionIds")
                    if isinstance(session_ids, list) and session_id in session_ids:
                        record["sessionIds"] = [sid for sid in session_ids if sid != session_id]
                        workspace_changed = True
            global_state = data.get("global") if isinstance(data, dict) else None
            archived = global_state.get("archivedSessionIds") if isinstance(global_state, dict) else None
            if isinstance(archived, list) and session_id in archived:
                global_state["archivedSessionIds"] = [sid for sid in archived if sid != session_id]
                workspace_changed = True
            if workspace_changed:
                self._atomic_write_json(workspace_storage, data)

        # 旧格式投影缓存: storages/session_projcache.json (单文件, DSH 0.1.1 及以前)
        projcache_storage = os.path.join(DSH_HOME_DIR, "storages", "session_projcache.json")
        projcache_changed = False
        if os.path.isfile(projcache_storage):
            with open(projcache_storage, "r", encoding="utf-8") as file_handle:
                data = json.load(file_handle)
            tables = data.get("tables") if isinstance(data, dict) else None
            sessions = tables.get("sessions") if isinstance(tables, dict) else None
            if isinstance(sessions, dict) and session_id in sessions:
                del sessions[session_id]
                projcache_changed = True
            if projcache_changed:
                self._atomic_write_json(projcache_storage, data)

        # 新格式投影缓存: storages/session_projcache/sessions/session-{id}.json
        # (按会话分文件, DSH 0.1.2-rc.1 起)。写盘中断还会留下 .tmp, 一并清理。
        # 安全: 会话 id 只允许作为单个文件名使用, 带路径分隔符/上跳的 id 直接跳过,
        # 防止构造 id 造成越权删除。
        new_projcache_changed = False
        new_projcache_dir = os.path.join(DSH_HOME_DIR, "storages", "session_projcache", "sessions")
        session_id_safe = (isinstance(session_id, str) and session_id != ""
                           and "/" not in session_id and "\\" not in session_id
                           and session_id not in (".", ".."))
        if os.path.isdir(new_projcache_dir) and session_id_safe:
            for candidate_name in (session_id + ".json", session_id + ".json.tmp"):
                candidate_path = os.path.join(new_projcache_dir, candidate_name)
                if not os.path.isfile(candidate_path):
                    continue
                try:
                    os.remove(candidate_path)
                    new_projcache_changed = True
                except OSError as error:
                    self.log("清理新版投影缓存失败: %s: %s" % (candidate_path, error))
        return workspace_changed, (projcache_changed or new_projcache_changed)

    def purge_session(self, session_id):
        """永久删除一个会话 (需服务已停止)。

        dsh 本身没有内置的"永久删除会话"功能: 归档(archive)只是把会话隐藏,
        日志文件与注册表条目全部保留。本方法在服务停止后彻底删除:
          1) 删除 sessions/<工作区编码>/<session-id>/ 会话日志目录
          2) 从 storages/workspace.json 的 sessionIds / archivedSessionIds 中移除
          3) 从 storages/session_projcache.json 中移除该会话的缓存条目
        任何一步失败都会打印出来, 不静默吞掉。
        """
        # 1) 删除会话日志目录
        if self._delete_session_log_dir(session_id):
            self.log("已删除会话日志: %s" % session_id)
        else:
            self.log("未找到该会话的日志目录: %s" % session_id)

        # 2) + 3) 清理注册表与投影缓存
        try:
            self._remove_session_from_registries(session_id)
            self.log("已从注册表/缓存移除: %s" % session_id)
        except Exception as error:
            self.log("清理注册表/缓存失败: %s" % error)
            return False

        self.log("会话已永久删除: %s" % session_id)
        return True

    def purge_archived_sessions(self):
        """永久删除所有已归档(隐藏)的会话 (需服务已停止)。

        读取 storages/workspace.json 的 archivedSessionIds, 逐个删除日志目录,
        并统一从 workspace.json 的 sessionIds/archivedSessionIds 与
        session_projcache.json 中移除。返回 (删除数量, 跳过数量)。
        """
        workspace_storage = os.path.join(DSH_HOME_DIR, "storages", "workspace.json")
        if not os.path.isfile(workspace_storage):
            self.log("未找到工作区注册表, 没有可清理的归档会话")
            return 0, 0
        with open(workspace_storage, "r", encoding="utf-8") as file_handle:
            data = json.load(file_handle)
        global_state = data.get("global") if isinstance(data, dict) else None
        archived = []
        if isinstance(global_state, dict):
            archived = [sid for sid in (global_state.get("archivedSessionIds") or [])
                        if isinstance(sid, str) and sid]
        if not archived:
            self.log("没有已归档的会话")
            return 0, 0

        deleted = 0
        missing = 0
        for session_id in archived:
            if self._delete_session_log_dir(session_id):
                deleted += 1
                self.log("已删除会话日志: %s" % session_id)
            else:
                missing += 1
                self.log("未找到会话日志: %s" % session_id)

        # 统一清理注册表与投影缓存
        try:
            for session_id in archived:
                self._remove_session_from_registries(session_id)
            self.log("已从注册表/缓存移除 %d 个会话" % len(archived))
        except Exception as error:
            self.log("清理注册表/缓存失败: %s" % error)
            raise

        self.log("归档会话清理完成: 删除 %d 个, 未找到日志 %d 个" % (deleted, missing))
        return deleted, missing

    def restore_session(self, session_id):
        """复原(取消归档)一个会话 (需服务已停止)。

        归档(archive)只是把会话 id 放入 workspace.json 的
        global.archivedSessionIds, 会话日志、工作区归属与投影缓存全部保留。
        本方法反向操作: 把该 id 从 archivedSessionIds 中移除并原子写回,
        会话即重新出现在 WebUI 会话列表。若该会话并未归档, 返回 False。
        """
        workspace_storage = os.path.join(DSH_HOME_DIR, "storages", "workspace.json")
        if not os.path.isfile(workspace_storage):
            self.log("未找到工作区注册表, 无法复原会话: %s" % session_id)
            return False
        with open(workspace_storage, "r", encoding="utf-8") as file_handle:
            data = json.load(file_handle)
        global_state = data.get("global") if isinstance(data, dict) else None
        archived = global_state.get("archivedSessionIds") if isinstance(global_state, dict) else None
        if not isinstance(archived, list) or session_id not in archived:
            self.log("会话未在归档列表中, 无需复原: %s" % session_id)
            return False
        global_state["archivedSessionIds"] = [sid for sid in archived if sid != session_id]
        try:
            self._atomic_write_json(workspace_storage, data)
        except Exception as error:
            self.log("复原会话失败(写回注册表): %s: %s" % (session_id, error))
            return False
        self.log("会话已复原(取消归档): %s" % session_id)
        return True

    def list_sessions(self):
        """枚举本地会话列表 (供 GUI 可视化删除)。

        服务停止后读取 workspace.json / session_projcache.json / sessions 目录,
        合并出每条会话的 {id, title, workspace, archived, hasLog}。
        任何文件缺失/损坏都不影响其它来源。
        """
        sessions = {}

        def ensure(sid):
            rec = sessions.get(sid)
            if rec is None:
                rec = {"id": sid, "title": None, "workspace": None,
                       "archived": False, "hasLog": False, "orphan": False}
                sessions[sid] = rec
            return rec

        # 1) workspace.json → 工作区归属 + 归档标记
        workspace_storage = os.path.join(DSH_HOME_DIR, "storages", "workspace.json")
        if os.path.isfile(workspace_storage):
            try:
                with open(workspace_storage, "r", encoding="utf-8") as file_handle:
                    data = json.load(file_handle)
                tables = data.get("tables") if isinstance(data, dict) else None
                workspaces = tables.get("workspaces") if isinstance(tables, dict) else None
                global_state = data.get("global") if isinstance(data, dict) else None
                archived = global_state.get("archivedSessionIds") if isinstance(global_state, dict) else None
                if isinstance(workspaces, dict):
                    for record in workspaces.values():
                        if not isinstance(record, dict):
                            continue
                        wpath = record.get("path")
                        for sid in record.get("sessionIds") or []:
                            if isinstance(sid, str) and sid:
                                ensure(sid)["workspace"] = wpath
                for sid in archived or []:
                    if isinstance(sid, str) and sid:
                        ensure(sid)["archived"] = True
            except Exception:
                pass   # 读取失败不阻断

        # 2) session_projcache → 标题 (兼容新旧两种存储格式)
        # 旧格式: storages/session_projcache.json (单文件, 顶层 tables.sessions[sid].rows.title.val)
        # 新格式: storages/session_projcache/sessions/session-{sid}.json (每会话一文件, record.rows.title)
        proj_storage_file = os.path.join(DSH_HOME_DIR, "storages", "session_projcache.json")
        proj_storage_dir = os.path.join(DSH_HOME_DIR, "storages", "session_projcache", "sessions")

        # 2a) 旧格式: 单 json 文件
        if os.path.isfile(proj_storage_file):
            try:
                with open(proj_storage_file, "r", encoding="utf-8") as file_handle:
                    data = json.load(file_handle)
                tables = data.get("tables") if isinstance(data, dict) else None
                rows = tables.get("sessions") if isinstance(tables, dict) else None
                if isinstance(rows, dict):
                    for sid, row in rows.items():
                        if not isinstance(row, dict):
                            continue
                        title_row = (row.get("rows") or {}).get("title") or {}
                        title = title_row.get("val")
                        # 有标题就记录; 无标题也要 ensure 出记录, 否则无标题的缓存残留
                        # 不会出现在列表里, 用户就永远勾选不到、删不掉 (2026-10-27)。
                        if isinstance(title, str) and title:
                            ensure(sid)["title"] = title
                        else:
                            ensure(sid)
            except Exception:
                pass

        # 2b) 新格式: sessions/ 目录下每会话一个 json
        if os.path.isdir(proj_storage_dir):
            try:
                for proj_fn in os.listdir(proj_storage_dir):
                    if not proj_fn.endswith(".json"):
                        continue
                    # 文件名就是完整 session id 加 .json: session-{sid}.json
                    sid_match = re.match(r"^(.+)\.json$", proj_fn)
                    if not sid_match:
                        continue
                    sid = sid_match.group(1)  # 保留完整的 "session-xxx"
                    proj_fp = os.path.join(proj_storage_dir, proj_fn)
                    try:
                        with open(proj_fp, "r", encoding="utf-8") as file_handle:
                            proj_data = json.load(file_handle)
                        record = proj_data.get("record", {}) if isinstance(proj_data, dict) else {}
                        proj_rows = record.get("rows", {}) if isinstance(record, dict) else {}
                        title_obj = proj_rows.get("title")
                        # title 可能是字符串 (老版本) 或带 val 的对象 (新版本)
                        if isinstance(title_obj, str):
                            title = title_obj
                        elif isinstance(title_obj, dict):
                            title = title_obj.get("val")
                        else:
                            title = None
                        if isinstance(title, str) and title:
                            ensure(sid)["title"] = title
                        else:
                            # 无标题的缓存残留同样要出现在列表里, 否则无法勾选删除
                            # (2026-10-27: 幻影会话里的无标题残留此前被静默忽略)。
                            ensure(sid)
                    except Exception:
                        pass
            except Exception:
                pass

        # 3) sessions 目录 → 补齐孤儿会话 + 日志存在性
        sessions_root = os.path.join(DSH_HOME_DIR, "sessions")
        if os.path.isdir(sessions_root):
            try:
                for entry in os.listdir(sessions_root):
                    workspace_dir = os.path.join(sessions_root, entry)
                    if not os.path.isdir(workspace_dir):
                        continue
                    for sid in os.listdir(workspace_dir):
                        if os.path.isdir(os.path.join(workspace_dir, sid)):
                            ensure(sid)["hasLog"] = True
            except Exception:
                pass

        # 4) 标记幻影会话 (缓存残留): 无日志 + 无工作区 + 未归档。
        #    这类记录只剩投影缓存里的标题 (新版按会话分文件的缓存没被清理的历史
        #    残留), 不会出现在 WebUI 会话列表, 但会出现在本列表。标记后 GUI 状态列
        #    显示「缓存残留」, 用户勾选「删除选中」即可彻底清掉 (见
        #    _remove_session_from_registries 的新版缓存清理)。
        for rec in sessions.values():
            if not rec["hasLog"] and rec["workspace"] is None and not rec["archived"]:
                rec["orphan"] = True

        result = list(sessions.values())
        result.sort(key=lambda s: ((s["workspace"] or "").lower(),
                                   0 if s["archived"] else 1, s["id"]))
        return result

    def _read_desktop_shell_pid(self):
        """读取桌面壳记录的 PID (单实例身份); 无记录/非法返回 0。"""
        try:
            with open(DESKTOP_SHELL_PID_FILE, "r", encoding="utf-8") as file_handle:
                return int(file_handle.read().strip())
        except (OSError, ValueError):
            return 0

    def _write_desktop_shell_pid(self, pid):
        """把刚启动的桌面壳进程 PID 落盘 (供后续 _desktop_shell_alive 判重)。写失败仅失去快速判重, 不致命。"""
        try:
            os.makedirs(RUNTIME_DIR, exist_ok=True)
            with open(DESKTOP_SHELL_PID_FILE, "w", encoding="utf-8") as file_handle:
                file_handle.write(str(pid))
        except OSError:
            pass

    def _desktop_shell_alive(self):
        """桌面壳是否"单实例在线": 读 PID 文件 + 用 Win32 校验该进程是否存活。

        桌面版是固定一个程序, 用"进程身份"判比 WebUI 心跳更可靠 (心跳需要的
        前端 index.html 可能没注入 / 网页版才需要)。非 Windows 或不存活一律判假。
        """
        pid = self._read_desktop_shell_pid()
        if pid <= 0 or sys.platform != "win32":
            return False
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE,
                                                    ctypes.POINTER(ctypes.c_uint32)]
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            process_handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,
                                                  False, pid)
            if not process_handle:
                return False
            try:
                exit_code = ctypes.c_uint32(0)
                if not kernel32.GetExitCodeProcess(process_handle,
                                                   ctypes.byref(exit_code)):
                    return False
                return exit_code.value == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(process_handle)
        except Exception:
            return False

    def _find_window_handle_by_title(self, expected_title, wait_seconds=0.0):
        """按精确标题查找顶层窗口句柄; 可等待窗口出现。

        桌面壳进程刚拉起时窗口还没创建, 等待一小段时间能避免把"正在启动"
        误判成"窗口丢失"而重复拉起第二个桌面窗口。
        """
        deadline = time.time() + max(0.0, wait_seconds)
        while True:
            for window_handle, window_title, _process_id in _enumerate_top_level_windows():
                if window_title == expected_title:
                    return window_handle
            if time.time() >= deadline:
                return None
            time.sleep(0.15)

    def _find_browser_dsh_window_handle(self):
        """查找已经打开的 DSH 浏览器窗口句柄。

        官方前端会把 document.title 设为「DeepSeek Harness」或「会话标题 — DeepSeek Harness」,
        因此按标题包含产品名匹配; 排除启动器自身窗口(当前进程)与独立桌面窗口。
        """
        current_process_id = os.getpid()
        for window_handle, window_title, process_id in _enumerate_top_level_windows():
            if process_id == current_process_id:
                continue
            if window_title == DESKTOP_WINDOW_TITLE:
                continue
            if "deepseek harness" in window_title.lower():
                return window_handle
        return None

    def _focus_browser_dsh_window(self):
        """把已打开的 DSH 浏览器窗口置前; 找不到返回 False。"""
        window_handle = self._find_browser_dsh_window_handle()
        if not window_handle:
            return False
        return _activate_window_handle(window_handle)

    def _focus_desktop_window(self, wait_seconds=0.0):
        """尽力让已存在的桌面壳窗口回到前台 (找不到窗口则返回 False, 由调用方决定是否重建)。

        桌面版是固定单实例, 手动再点「桌面窗口」时在线则聚焦, 不重复新建。
        Args:
            wait_seconds: 等待窗口出现的最长秒数(用于覆盖桌面壳刚启动尚未建窗的竞态)。
        Returns:
            bool: True 表示找到并尝试激活了既有窗口。
        """
        if sys.platform != "win32":
            return False
        try:
            window_handle = self._find_window_handle_by_title(DESKTOP_WINDOW_TITLE,
                                                              wait_seconds=wait_seconds)
            if not window_handle:
                return False
            return _activate_window_handle(window_handle)
        except Exception:
            return False

    def _focus_existing_ui_window(self):
        """检测已经打开的 DSH 界面窗口并置前。

        返回 "desktop"(独立桌面窗口) / "browser"(浏览器 DSH 页面) / None(未找到)。
        托盘左键优先调用这里, 已打开界面时直接聚焦复用, 不再新建页签或重复拉起桌面壳。
        """
        if self._desktop_shell_alive():
            if self._focus_desktop_window(wait_seconds=4.0):
                return "desktop"
        # PID 文件丢失/过期时仍按窗口标题兜底查找桌面窗口
        desktop_handle = self._find_window_handle_by_title(DESKTOP_WINDOW_TITLE)
        if desktop_handle:
            _activate_window_handle(desktop_handle)
            return "desktop"
        if self._focus_browser_dsh_window():
            return "browser"
        return None

    def _find_pythonw(self):
        """定位便携版 pythonw.exe (GUI 子系统, 无控制台窗口); 找不到时回退系统 pythonw。

        绿色版优先取 runtime/python 下的 pythonw.exe, 保证桌面壳子进程不附属于任何
        cmd 控制台, 从根上避免启动时闪现一下黑色终端窗口。
        Returns:
            str: pythonw 可执行文件绝对路径; 找不到返回 None。
        """
        candidates = [
            os.path.join(BASE_DIR, "runtime", "python", "python", "pythonw.exe"),
            os.path.join(BASE_DIR, "runtime", "python", "pythonw.exe"),
        ]
        for candidate in candidates:
            if os.path.isfile(candidate):
                return candidate
        return sys.executable if sys.executable.lower().endswith("pythonw.exe") else None

    def launch_desktop_shell(self):
        """启动绿色版内嵌 WebView2 的独立桌面窗口 (完全脱离浏览器)。

        由绿色版根目录 desktop-shell.py 承担: 自检/自装 pywebview(WebView2 后端),
        再以 pythonw.exe(GUI 子系统)无控制台方式运行拎起独立桌面窗口。
        这里直接用 subprocess 直启 pythonw + desktop-shell.py, 不经过 .bat,
        从而不闪现任何 cmd 黑窗 (desktop-shell.bat 独立入口已于 2026-08-27 移除,
        桌面窗口统一从启动器 GUI「桌面窗口」按钮进入)。"""
        shell_script = os.path.join(BASE_DIR, "desktop-shell.py")
        pythonw_exe = self._find_pythonw()
        url = "http://127.0.0.1:%d" % int(self.config.get("dsh_port", 3080))
        # 新版 dsh 需带 ?token= 的认证地址打开一次换取 Cookie, 把认证地址传给桌面壳
        auth_url = self._web_auth_url(url)
        # 启动前先在 GUI 层确保桌面版依赖 (pywebview) 就绪: 缺失则带进度自动安装,
        # 不再静默由子进程后台补装; 装不上/无便携 python 时明确提示并回退浏览器。
        if not self.prepare_desktop_deps():
            self.log("桌面版依赖未就绪, 改用系统浏览器打开界面: %s" % auth_url)
            webbrowser.open(auth_url)
            return
        if pythonw_exe and os.path.isfile(shell_script):
            creation_flags = 0
            if sys.platform == "win32":
                creation_flags = subprocess.CREATE_NO_WINDOW
            try:
                shell_process = subprocess.Popen(
                    [pythonw_exe, shell_script, "--url", auth_url],
                    cwd=BASE_DIR,
                    creationflags=creation_flags,
                )
                # 立即把 PID 落盘: 桌面版是固定单实例, launcher 据此判重(而非心跳)。
                self._write_desktop_shell_pid(shell_process.pid)
                self.log("正在打开独立桌面窗口 (WebView2 桌面版, 无控制台) ...")
                return
            except Exception as error:
                self.log("启动桌面窗口失败: %s" % error)
        # 兜底: pythonw 或桌面壳脚本缺失/启动失败时直接用系统浏览器打开
        self.log("未找到 pythonw 或 desktop-shell.py, 改用系统浏览器打开: %s" % auth_url)
        webbrowser.open(auth_url)

    def _ui_open_state(self, write_method=None):
        """持久化"当前正在使用的界面方式", 返回最近记录的方式; 传 write_method 时先落盘。

        说明: 心跳检测(ui_is_open)只能判断"有一个界面在线", 区分不了那个界面是
        桌面窗口还是浏览器。于是把"上一次以哪种方式打开"写进 runtime 下的临时文件,
        配合心跳即可断定当前在线的是桌面窗还是网页窗——即使启动器重启过也能对上。
        Returns:
            "desktop" / "browser" / None(从未记录)。
        """
        state_file = os.path.join(RUNTIME_DIR, "ui_open_method.txt")
        if write_method is not None:
            try:
                os.makedirs(RUNTIME_DIR, exist_ok=True)
                with open(state_file, "w", encoding="utf-8") as file_handle:
                    file_handle.write(write_method)
            except OSError:
                pass
            return write_method
        try:
            with open(state_file, "r", encoding="utf-8") as file_handle:
                value = file_handle.read().strip()
            return value if value in ("desktop", "browser") else None
        except OSError:
            return None

    def open_ui(self, force=False, method=None):
        """打开 dsh 界面。

        - 打开方式 = method(手动指定) 或 config.open_method(默认)。
        - **手动打开(force=True)不排重**：桌面版在线则聚焦已有窗口、不在线则新建;
          网页版直接 webbrowser.open(同地址会自动复用/聚焦已有标签)。反复点按钮不会
          再被"已存在"挡住。
        - **自动打开(force=False)才排重**：桌面版用"进程 PID 身份"判(固定单实例,
          不用心跳)；网页版用心跳 + 记录的上次打开方式判，已打开则跳过不重复新建。
        - 只认一种打开方式，绝不顺带开另一种 —— 根治"选桌面却还弹浏览器 / 双开"。
        """
        self._ensure_ui_beacon_server()
        open_method = method or self.config.get("open_method", "desktop")
        # 新版 dsh 需要带 ?token= 的认证地址打开一次以换取浏览器 Cookie, 否则 401
        url = self._web_auth_url("http://127.0.0.1:%d"
                                 % int(self.config.get("dsh_port", 3080)))

        if open_method == "desktop":
            # 桌面版是固定单实例程序: 用进程PID身份判在线, 不用/不依赖 WebUI 心跳。
            if self._desktop_shell_alive():
                if force:
                    # 手动点「桌面窗口」: 已有则聚焦, 让用户"点了就看见", 不重复新建。
                    # 等待窗口出现, 覆盖桌面壳刚启动但 WebView2 窗口尚未创建的竞态。
                    if self._focus_desktop_window(wait_seconds=4.0):
                        self.log("独立桌面窗口已在运行, 已聚焦到该窗口")
                        return
                    # 找不到窗口(残留PID) → 按无窗口重建
                    self.log("桌面壳进程在但窗口丢失, 重新打开桌面窗口")
                else:
                    # 自动打开: 已在线则排重跳过, 不重复新建。
                    self.log("独立桌面窗口已在运行, 不再重复新建 (自动打开)")
                    return
            self._ui_open_state("desktop")
            self.launch_desktop_shell()
            return

        # ---- 网页版(浏览器): 优先聚焦已打开的 DSH 页面窗口, 找不到再 webbrowser.open ----
        self._ui_open_state("browser")
        if not force and self.ui_is_open() and self._ui_open_state() == "browser":
            if self._focus_browser_dsh_window():
                self.log("WebUI 网页窗口已在运行, 已聚焦到该窗口")
                return
            self.log("WebUI 网页窗口已在运行, 已切换到该页面: %s" % url)
            webbrowser.open(url)
            return
        self.log("正在打开界面(网页窗口): %s" % url)
        webbrowser.open(url)

    def on_exit(self):
        """程序退出时的清理工作 (停止服务)"""
        self.stop_server()


# ---------------------------------------------------------------------------
# Windows 系统托盘图标 (用 ctypes 调用 Win32 API, 零额外依赖)
# ---------------------------------------------------------------------------
class SysTrayIcon:
    """Windows 系统托盘图标: 启动即常驻, 不随最小化/恢复而消失 (2026-08-16)"""

    # Windows 常量
    NIM_ADD = 0x00000000
    NIM_DELETE = 0x00000002
    NIM_SETVERSION = 0x00000004
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004
    NIF_SHOWTIP = 0x40000000
    NOTIFYICON_VERSION_4 = 0x00000004
    WM_USER = 0x0400
    WM_TRAY_CALLBACK = 0x0400 + 100      # 自定义回调消息 ID
    WM_SYSCOMMAND = 0x0112
    SC_MINIMIZE = 0xF020
    SC_RESTORE = 0xF120
    ICON_BIG = 1
    GCL_HICON = -14
    IDI_APPLICATION = 32512

    # NOTIFYICONDATAW 结构 (Windows Vista+ 版本)
    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_byte * 16),
            ("hBalloonIcon", wintypes.HICON),
        ]

    def __init__(self, tk_root, on_click_restore=None, on_minimize=None, tooltip="DSH 启动器"):
        self.root = tk_root
        self.on_click_restore = on_click_restore
        self.on_minimize = on_minimize
        self.tooltip = tooltip
        self._icon_added = False
        self._old_wndproc = None
        self._wndproc_new = None
        self._nid = None
        # 标志位 (2026-08-16): WndProc 回调里只允许做纯 Python 赋值,
        # 绝不能直接调用 Tk 的 after/withdraw 等 — 那会让 Tcl 在消息派发中途
        # 被重入, 触发 "PyEval_RestoreThread: GIL is released" 崩溃。
        # 由 run_gui 里的 poll_tray() 定时轮询这些标志, 再在正常的
        # Tk 事件上下文里执行最小化/恢复。
        self._minimize_pending = False
        self._restore_pending = False
        # 右键菜单待办 (2026-09-10): WndProc 里只记录鼠标屏幕坐标 + 置标志,
        # 由 poll() 在正常的 Tk 事件上下文里弹出菜单。
        self._menu_pending = False
        self._menu_x = 0
        self._menu_y = 0
        # 右键菜单构建器 (延迟注入): run_gui 里 on_start/on_stop/on_plugin_manager/
        # on_close 都定义在托盘创建之后, 故不能构造时引用, 只能晚注入 builder。
        self._menu_builder = None
        # 原生右键菜单的菜单 ID → 动作回调 映射 (2026-09-15):
        # 每次右键重建, TrackPopupMenu 返回选中的菜单 ID, 据此查表执行对应动作。
        self._menu_actions = {}
        # 关键避坑 (2026-08-16): winfo_id() 返回的是 Tk 内部子窗口 HWND,
        # 不是真实顶层窗口。WM_SYSCOMMAND / 托盘回调消息都发到顶层窗口,
        # 若把钩子挂在子窗口上, 最小化消息永远收不到 (窗口会正常最小化到任务栏)。
        # 必须用 GetAncestor(GA_ROOT) 拿到真实顶层窗口 HWND。
        user32 = ctypes.windll.user32
        # GetAncestor 必须显式设置签名: 否则默认按 32 位 c_int 返回,
        # 64 位系统下句柄被截断, 拿到的仍是错误窗口。
        user32.GetAncestor.restype = ctypes.c_ssize_t
        user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_int]
        # 关键避坑 2 (2026-08-16): 构造时主窗口可能还没被真正映射 (realize),
        # 此时 Tk 只创建了内部子窗口 (TkChild), 真实顶层窗口 (TkTopLevel)
        # 尚未创建。若直接 GetAncestor, 拿到的仍是子窗口句柄, 钩子挂错窗口,
        # WM_SYSCOMMAND 收不到 → 最小化照样进任务栏。
        # 必须先 update_idletasks() 强制 Tk 完成窗口创建与布局。
        tk_root.update_idletasks()
        inner_hwnd = int(tk_root.winfo_id())
        top_hwnd = user32.GetAncestor(inner_hwnd, 2)   # GA_ROOT = 2
        if not top_hwnd:
            top_hwnd = inner_hwnd   # 极端情况下取不到父窗口, 退回子窗口
        self.hwnd = wintypes.HWND(top_hwnd)
        # 初始化时即挂钩窗口过程: 确保第一次点最小化就被拦截到托盘
        # (若等到 add() 才挂钩, 第一次最小化发生在托盘图标出现之前, 会漏拦截)
        self._hook_wndproc()

    def _get_icon(self):
        """获取窗口图标句柄, 失败则返回默认应用图标
        (2026-08-16): 优先从自定义 DSH_Launcher.ico 加载, 托盘/任务栏才能显示专属图标)"""
        user32 = ctypes.windll.user32
        # 设置函数签名, 避免 64 位系统下返回的句柄/指针被 ctypes 截断
        user32.SendMessageW.restype = ctypes.c_ssize_t
        user32.SendMessageW.argtypes = [
            wintypes.HWND, wintypes.UINT,
            wintypes.WPARAM, wintypes.LPARAM,
        ]
        user32.GetClassLongPtrW.restype = ctypes.c_ssize_t
        user32.GetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.LoadIconW.restype = wintypes.HICON
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_int]

        # 优先: 从自定义 .ico 文件加载 (LoadImageW + LR_LOADFROMFILE)
        icon_path = get_icon_path()
        if icon_path:
            try:
                user32.LoadImageW.restype = wintypes.HICON
                user32.LoadImageW.argtypes = [
                    wintypes.HINSTANCE, wintypes.LPCWSTR,
                    ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
                ]
                # LR_LOADFROMFILE=0x10, LR_DEFAULTSIZE=0x40 (按系统当前大小加载)
                hicon = user32.LoadImageW(
                    None, icon_path, 1, 0, 0, 0x10 | 0x40)
                if hicon:
                    return hicon
            except Exception:
                pass   # 自定义图标加载失败则走下面默认逻辑

        hicon = user32.SendMessageW(self.hwnd, 0x007F, self.ICON_BIG, 0)   # WM_GETICON
        if hicon:
            return hicon
        hicon = user32.GetClassLongPtrW(self.hwnd, self.GCL_HICON)
        if hicon:
            return hicon
        return user32.LoadIconW(None, self.IDI_APPLICATION)

    def add(self):
        """添加托盘图标 (窗口过程已在 __init__ 挂钩, 此处幂等补挂一次)"""
        if self._icon_added:
            return True
        shell32 = ctypes.windll.shell32
        # 设置函数签名, 避免 64 位下结构指针被截断; 返回 BOOL(整型)
        shell32.Shell_NotifyIconW.restype = ctypes.c_int
        shell32.Shell_NotifyIconW.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        hicon = self._get_icon()
        nid = self._NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(self._NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP
        nid.uCallbackMessage = self.WM_TRAY_CALLBACK
        nid.hIcon = hicon
        nid.szTip = self.tooltip[:127]
        self._hook_wndproc()
        result = shell32.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(nid))
        if not result:
            # 添加失败则还原窗口过程, 不让窗口停留在被挂钩状态
            self._unhook_wndproc()
            self._icon_added = False
            return False
        self._nid = nid
        self._icon_added = True
        return True

    def remove(self):
        """移除托盘图标 (保留窗口过程挂钩, 恢复窗口后再次最小化仍能进托盘)"""
        if not self._icon_added:
            return
        if self._nid is not None:
            shell32 = ctypes.windll.shell32
            shell32.Shell_NotifyIconW.restype = ctypes.c_int
            shell32.Shell_NotifyIconW.argtypes = [ctypes.c_uint, ctypes.c_void_p]
            shell32.Shell_NotifyIconW(self.NIM_DELETE, ctypes.byref(self._nid))
            self._nid = None
        self._icon_added = False

    def set_menu_builder(self, builder):
        """延迟注入右键菜单构建器 (2026-09-10):
        builder 是 () -> tk.Menu 或 None 的可调用对象, 由 run_gui 在 on_close 等
        闭包全部定义后注入, 因为托盘构造时这些闭包还不存在。"""
        self._menu_builder = builder

    def poll(self):
        """由 run_gui 的 poll_tray_loop() 定时轮询 (2026-08-16):
        处理 WndProc 里置位的待办标志, 在正常的 Tk 事件上下文里执行
        最小化/恢复 — 避免在 WndProc 回调里直接重入 Tcl 导致 GIL 崩溃。
        """
        if self._minimize_pending:
            self._minimize_pending = False
            try:
                if self.on_minimize:
                    self.on_minimize()
            except Exception:
                pass   # 回调异常不能中断 after 轮询链
        if self._restore_pending:
            self._restore_pending = False
            try:
                if self.on_click_restore:
                    self.on_click_restore()
            except Exception:
                pass   # 同上
        # 右键菜单待办 (2026-09-10): 在正常 Tk 上下文里弹出菜单。
        if self._menu_pending:
            self._menu_pending = False
            if self._menu_builder:
                try:
                    menu_items = self._menu_builder()   # [(label, action, state), ...]
                    if menu_items:
                        self._show_native_menu(menu_items, self._menu_x, self._menu_y)
                except Exception:
                    pass   # 同上

    def _show_native_menu(self, menu_items, screen_x, screen_y):
        """用 Win32 原生 TrackPopupMenu 弹出托盘右键菜单 (2026-09-15):

        不用 Tk 的 tk_popup (tk::Popup 依赖 Tk 窗口状态, root 被隐藏/最小化时
        菜单弹不出来或外部点击关闭失效)。TrackPopupMenu 是系统原生菜单,
        与 Tk 完全独立: 点桌面空白/其他窗口/ESC 都会自动关闭 (返回 0),
        选中某项则返回该菜单 ID, 据此执行对应动作 —— 这才是"托盘的方式"。

        Args:
            menu_items: [(label, action, state), ...]
                        label=="" 或 action=None 表示分隔线
                        state: "normal" / "disabled"
            screen_x, screen_y: 菜单在屏幕上的弹出坐标
        """
        user32 = ctypes.windll.user32
        # Win32 常量 (与 pywin32/win32con 同值)
        MF_STRING = 0x0000
        MF_SEPARATOR = 0x0800
        MF_DISABLED = 0x0002
        MF_GRAYED = 0x0001
        TPM_RIGHTBUTTON = 0x0002    # 允许右键选择菜单项
        TPM_RETURNCMD = 0x0100      # 返回所选菜单项 ID (不发送 WM_COMMAND)

        # 关键: 必须先设置 restype/argtypes 再调用, 否则 64 位下 HMENU 指针
        # 按默认 c_int(32位) 截断, CreatePopupMenu 返回无效句柄, 菜单静默失败。
        user32.CreatePopupMenu.restype = ctypes.c_void_p
        user32.AppendMenuW.restype = ctypes.c_int
        user32.AppendMenuW.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_wchar_p]
        user32.TrackPopupMenu.restype = ctypes.c_int
        user32.TrackPopupMenu.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
        user32.SetForegroundWindow.restype = ctypes.c_int
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.DestroyMenu.restype = ctypes.c_int
        user32.DestroyMenu.argtypes = [ctypes.c_void_p]

        hmenu = user32.CreatePopupMenu()
        if not hmenu:
            return   # 菜单句柄创建失败, 静默放弃本次弹出
        try:
            self._menu_actions = {}
            next_id = 1
            for label, action, state in menu_items:
                if not label or action is None:
                    # 分隔线
                    user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                    continue
                if state == "disabled":
                    # 灰色禁用: 不注册动作, 点了也没反应
                    user32.AppendMenuW(hmenu, MF_STRING | MF_DISABLED | MF_GRAYED,
                                       next_id, label)
                else:
                    user32.AppendMenuW(hmenu, MF_STRING, next_id, label)
                    self._menu_actions[next_id] = action
                next_id += 1

            # TrackPopupMenu 要求调用线程的进程有前台窗口, 否则菜单不显示。
            # 先 SetForegroundWindow 再弹 (pystray 在 Windows 上也是这么做的);
            # 失败不阻断, 只是降低弹出成功率。
            try:
                user32.SetForegroundWindow(self.hwnd)
            except Exception:
                pass

            # TrackPopupMenu 阻塞直到菜单关闭: 点外部/ESC 返回 0, 选菜单项返回其 ID
            selected_id = user32.TrackPopupMenu(
                hmenu, TPM_RIGHTBUTTON | TPM_RETURNCMD,
                screen_x, screen_y, 0, self.hwnd, None)
            if selected_id and selected_id in self._menu_actions:
                try:
                    self._menu_actions[selected_id]()
                except Exception:
                    pass
        except Exception:
            pass   # 弹菜单失败不影响托盘主流程
        finally:
            try:
                user32.DestroyMenu(hmenu)
            except Exception:
                pass
            self._menu_actions = {}

    def dispose(self):
        """退出前调用: 移除托盘图标 + 恢复原始窗口过程"""
        self.remove()
        self._unhook_wndproc()

    # -- 窗口过程子类化, 拦截托盘回调 + 最小化消息 --
    def _hook_wndproc(self):
        if self._old_wndproc is not None:
            return
        # WndProc 回调函数类型: LRESULT CALLBACK(HWND, UINT, WPARAM, LPARAM)
        WNDPROC = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t,             # LRESULT = LONG_PTR
            wintypes.HWND,                # hWnd
            wintypes.UINT,                # uMsg
            wintypes.WPARAM,              # wParam
            wintypes.LPARAM,              # lParam
        )
        def new_wndproc(hwnd, msg, wparam, lparam):
            # 整个回调用 try/except 包裹 (2026-08-16):
            # WndProc 回调里的 Python 异常会被 ctypes 吞掉并返回 0。
            # 若此时消息是 SC_MINIMIZE, 就会出现"最小化被吃掉但没触发最小化逻辑"
            # 的怪象 (窗口不隐藏、无托盘图标, 表现即"还在任务栏")。
            # 因此任何异常都必须放行给旧窗口过程, 保证窗口行为始终正常。
            try:
                if msg == self.WM_SYSCOMMAND and (wparam & 0xFFF0) == self.SC_MINIMIZE:
                    # 拦截最小化按钮 → 只置标志位, 不在此处调用任何 Tk 方法
                    # (WndProc 里重入 Tcl 会崩溃, 见 __init__ 里的注释)。
                    # poll_tray() 轮询到标志后, 再在正常事件上下文里执行隐藏。
                    self._minimize_pending = True
                    return 0
                # (2026-09-25) 拦截"从最小化恢复": 有模态对话框握着 grab 时,
                # Tk 会把 Windows 发来的 SC_RESTORE 丢掉 —— 实测主窗口永远停在
                # iconic, 点任务栏图标毫无反应, 用户以为程序卡死 (典型场景:
                # 版本选择/确认升级这类 grab 对话框开着时点了最小化)。
                # 这里自己接管: 只置标志, 由 poll() 调 on_click_restore, 用 Tk 侧
                # deiconify() 恢复 —— deiconify 不受 grab 影响, 而且会把被 Tk 自动
                # 置为 withdrawn 的 transient 子窗口一并带回 normal。
                # 无对话框时不拦截(条件里的 _ACTIVE_MODAL_DIALOGS), 保持 Tk 原生
                # 恢复行为完全不变。此处只判断模块级列表是否为空, 不碰任何 Tk
                # 对象, 符合 "WndProc 里严禁调用 Tk" 的硬约束。
                if (msg == self.WM_SYSCOMMAND
                        and (wparam & 0xFFF0) == self.SC_RESTORE
                        and _ACTIVE_MODAL_DIALOGS):
                    self._restore_pending = True
                    return 0
                # 拦截托盘图标回调消息
                if msg == self.WM_TRAY_CALLBACK:
                    if lparam == 0x0202:        # WM_LBUTTONUP → 左键单击: 恢复界面窗口
                        # (2026-09-10) 左键只置标志, 由 poll() 调用 on_click_restore,
                        # 而 restore_from_tray 已是"优先呼出运行中的桌面/网页窗口"。
                        self._restore_pending = True
                    elif lparam == 0x0205:      # WM_RBUTTONUP → 右键单击: 弹出上下文菜单
                        # 记录鼠标屏幕坐标, 由 poll() 在正常 Tk 上下文里弹出的菜单定位。
                        # GetCursorPos 是纯 ctypes Win32 调用, 不碰 Tk, 在 WndProc 里安全。
                        cursor_point = ctypes.wintypes.POINT()
                        ctypes.windll.user32.GetCursorPos(ctypes.byref(cursor_point))
                        self._menu_x = cursor_point.x
                        self._menu_y = cursor_point.y
                        self._menu_pending = True   # 不再置 _restore_pending
                    return 0
            except Exception:
                pass   # 回调异常一律放行给旧窗口过程, 不吞消息
            return ctypes.windll.user32.CallWindowProcW(
                self._old_wndproc, hwnd, msg, wparam, lparam)
        self._wndproc_new = WNDPROC(new_wndproc)
        # 设置签名, 避免 64 位下 SetWindowLongPtrW / CallWindowProcW 指针被截断
        user32 = ctypes.windll.user32
        user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        user32.CallWindowProcW.restype = ctypes.c_ssize_t
        user32.CallWindowProcW.argtypes = [
            ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
            wintypes.WPARAM, wintypes.LPARAM,
        ]
        # GWL_WNDPROC = -4, 替换为自定义窗口过程, 返回旧的窗口过程指针
        # 注意: SetWindowLongPtrW 需要整数指针, 不能直接传 WINFUNCTYPE 回调对象,
        # 需用 ctypes.cast 取其地址后再传。
        wndproc_address = ctypes.cast(self._wndproc_new, ctypes.c_void_p).value
        self._old_wndproc = user32.SetWindowLongPtrW(self.hwnd, -4, wndproc_address)

    def _unhook_wndproc(self):
        if self._old_wndproc is None:
            return
        user32 = ctypes.windll.user32
        user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        user32.SetWindowLongPtrW(self.hwnd, -4, self._old_wndproc)
        self._old_wndproc = None
        self._wndproc_new = None

    def __del__(self):
        try:
            self.dispose()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 多语言 i18n 全局引用列表 (run_gui 内所有需要动态翻译的控件注册到这里)
# ---------------------------------------------------------------------------
_i18n_widgets = []      # 每项: (widget, attr_name, i18n_key)  attr_name='text'|'labelframe_text'|'tooltip'
_i18n_stringvars = []   # 每项: (stringvar, i18n_key, None)  动态值的 StringVar 不注册


# ---------------------------------------------------------------------------
# 模态对话框「可见性保障」(2026-09-25)
# 背景 (用户实测): 主窗口最小化期间/之后, 对话框弹不回来 —— 点任务栏图标毫无
# 反应像卡死, 点托盘却正常。实测 (Tk 8.6 + Windows) 拆出三条独立机制:
#   ① Tk 在 master 被 iconify 时 **自动** 把 transient 子窗口置为 withdrawn,
#     而 master 恢复时 **不会** 自动还原 —— 对话框就永久停在 withdrawn;
#   ② 若对话框握着 grab (grab_set), Tk 会 **丢弃** Windows 发来的 SC_RESTORE,
#      主窗口永远停在 iconic → 点任务栏图标彻底没反应 (本 bug 的主因);
#   ③ 后台任务回调 (如「检查更新」查完弹版本选择框) 在窗口最小化时弹出对话框,
#      该对话框一出生就是隐藏态, 且已经把输入抓走 → 界面看起来完全卡死。
# 对策 (四层, 全部幂等, 失败静默):
#   ① 弹框前: 主窗口若最小化/隐藏, 先恢复它 (_restore_owner_window);
#   ② 弹框后: 用 after_idle 显式 deiconify + lift + focus_force
#      (_register_modal_dialog), 保证对话框真的在最前;
#   ③ 有 grab 对话框时接管 SC_RESTORE (见 SysTrayIcon 的窗口过程子类化), 改由
#      Tk 侧 deiconify() 恢复 —— deiconify 不受 grab 影响, 且会把被 ① 置成
#      withdrawn 的 transient 子窗口一并带回 normal;
#   ④ 主窗口重新显示后, 把登记表里所有非 normal 状态的对话框拉回 normal
#      (_reshow_active_modal_dialogs), 兜住 ① 留下的 withdrawn 状态。
# 另: 原生 messagebox 走 _RestoringMessagebox 包装 (见该类的说明)。
# ---------------------------------------------------------------------------
_ACTIVE_MODAL_DIALOGS = []   # 当前打开的对话框 (Toplevel), 后进先出 (末尾 = 最上层)


def _restore_owner_window(root_widget):
    """弹模态对话框前调用: 主窗口若处于最小化/隐藏状态, 先恢复并抬到最前。

    不恢复的话, 新建的 transient 子窗口会随隐藏的 owner 一起不可见, 而它的
    grab 又已经生效, 用户就会看到「点了图标没反应」的假死界面。
    """
    try:
        if root_widget.state() in ("iconic", "withdrawn"):
            root_widget.deiconify()
            root_widget.lift()
    except Exception:
        pass   # 窗口状态查询/恢复失败不应阻断弹框主流程


def _register_modal_dialog(root_widget, dialog):
    """登记对话框并保证它可见 (2026-09-25)。

    调用时机: 对话框已创建并设置了 transient 之后, 紧邻 grab_set() 前后均可。
    可见性动作放在 after_idle 里执行 —— 等当前构建函数完整返回、控件都 pack 完
    之后再显示, 避免出现「先显示空窗口再被控件撑大」的闪烁。

    模态与否不需要调用方声明: 重显示时用 dialog.grab_current() 判断它自己是否
    持有 grab, 因此模态对话框和非模态浮窗 (如会话列表窗口) 都能直接登记。
    """
    _restore_owner_window(root_widget)
    _ACTIVE_MODAL_DIALOGS.append(dialog)

    def _forget_dialog(event, target=dialog):
        """对话框销毁时从登记表移除 (只响应对话框自身, 忽略其子控件的 Destroy)。"""
        if event.widget is target:
            try:
                _ACTIVE_MODAL_DIALOGS.remove(target)
            except ValueError:
                pass

    dialog.bind("<Destroy>", _forget_dialog, add="+")

    def _ensure_visible():
        try:
            if not dialog.winfo_exists():
                return
            dialog.deiconify()
            dialog.lift()
            dialog.focus_force()
        except Exception:
            pass   # 可见性保障失败不能影响对话框本身的功能

    dialog.after_idle(_ensure_visible)


def _reshow_active_modal_dialogs():
    """主窗口重新显示时调用: 把仍打开的对话框重新抬回最前 (2026-09-25)。

    Windows 在 owner 最小化时会隐藏 transient 子窗口, 但 owner 恢复后不会自动
    把它们显示回来; 此时子窗口的 grab 仍在, 界面看起来就像卡死。
    这里用 withdraw + deiconify 强制重新映射 —— 单纯 deiconify 对 Tk 自认为
    「已是 normal 状态」的窗口是空操作, 必须先用 withdraw 把状态复位。

    末尾对持有 grab 的对话框再 grab_set 一次只是保险: 实测 (Tk 8.6 + Windows)
    withdraw/unmap 并不会释放本地 grab, 但个别环境组合下若不补这一手, 对话框
    能显示却失去模态, 代价仅一次幂等调用。
    """
    for dialog in list(_ACTIVE_MODAL_DIALOGS):
        try:
            if not dialog.winfo_exists():
                continue
            dialog.withdraw()
            dialog.deiconify()
            dialog.lift()
            if dialog.grab_current() == dialog:
                dialog.grab_set()   # 保险: 确保模态仍然生效
        except Exception:
            pass   # 单个对话框重显示失败不影响其余


class _RestoringMessagebox:
    """包装 tkinter.messagebox: 弹原生模态框前先确保主窗口可见 (2026-09-25)。

    与 _register_modal_dialog 处理的是同一类问题, 但原生模态框 (tk_messageBox)
    内部自己创建 Toplevel、弹完立即销毁, 没有可登记的窗口对象; 调用点又散落在
    十几处后台回调里 (安装/启动/停止/清理/更新完成的提示)。因此统一做一层薄
    包装: run_gui 里把 messagebox 这个名字换成本类实例, 所有
    showinfo / showerror / showwarning / askyesno 调用都会先走一次
    _restore_owner_window —— 不需要逐点修改, 也不会漏掉将来新增的调用。

    只转发实际用到的 4 个方法; 其他属性 (如 messagebox.YES 之类的常量) 由
    __getattr__ 透传到底层模块, 保证替换后行为完全一致。
    """

    def __init__(self, messagebox_module, root_widget):
        self._messagebox_module = messagebox_module
        self._root_widget = root_widget

    def _restore_then_call(self, method_name, *args, **kwargs):
        """先恢复主窗口, 再调用底层同名方法 (参数原样透传, 返回值原样返回)。"""
        _restore_owner_window(self._root_widget)
        method = getattr(self._messagebox_module, method_name)
        return method(*args, **kwargs)

    def showinfo(self, *args, **kwargs):
        return self._restore_then_call("showinfo", *args, **kwargs)

    def showerror(self, *args, **kwargs):
        return self._restore_then_call("showerror", *args, **kwargs)

    def showwarning(self, *args, **kwargs):
        return self._restore_then_call("showwarning", *args, **kwargs)

    def askyesno(self, *args, **kwargs):
        return self._restore_then_call("askyesno", *args, **kwargs)

    def __getattr__(self, name):
        """未显式转发的方法/常量直接从底层 tkinter.messagebox 模块取。"""
        return getattr(self._messagebox_module, name)


# ---------------------------------------------------------------------------
# tkinter 图形界面
# ---------------------------------------------------------------------------

def _show_about_dialog(root, tk, ttk):
    """弹出「关于」对话框: 作者 / 版本 / 本仓库 / 发布主页 / 官方 dsh 引用 (2026-08-16)。

    原为 run_gui 内的嵌套函数 (依赖闭包 root/tk/ttk), 2026-09-23 抽为模块级函数,
    依赖改为显式传参。控件 i18n 注册照旧写入模块级 _i18n_widgets, 不受搬迁影响。

    参数:
        root: 主窗口 (Toplevel 的 parent / transient 目标)
        tk:   tkinter 模块
        ttk:  tkinter.ttk 模块
    """
    about_window = tk.Toplevel(root)
    about_window.title(i18n.t('about.dialog_title'))
    about_window.resizable(False, False)
    about_window.geometry("500x525")
    about_window.transient(root)    # 依附主窗口
    _register_modal_dialog(root, about_window)   # 2026-09-25: 弹框前恢复主窗口 + 保证对话框可见
    about_window.grab_set()         # 模态, 关闭前不能操作主窗口

    # 主标题
    _iw_5835 = ttk.Label(about_window, text=i18n.t('about.main_title'),                   font=("Microsoft YaHei", 13, "bold"))
    _iw_5835.pack(pady=(18, 4))
    _i18n_widgets.append((_iw_5835, 'text', 'about.main_title'))
    _iw_5837 = ttk.Label(about_window, text=i18n.t('about.subtitle'),                   font=("Microsoft YaHei", 9), foreground="#666666")
    _iw_5837.pack(pady=(0, 12))
    _i18n_widgets.append((_iw_5837, 'text', 'about.subtitle'))

    # 信息表 (左标签 / 右取值)
    # 链接项: value 用 (url, 显示文本) 元组, 以可点击链接文字呈现, 鼠标手型 + 点击跳转
    info_items = [
        (i18n.t('about.author'), "刘俊亨"),
        (i18n.t('about.version'), "v" + GREEN_VERSION),
        (i18n.t('about.version_date'), GREEN_VERSION_DATE),
        (i18n.t('about.github_repo'), ("https://github.com/LiuJunheng/DeepSeekHarnessGreen",
                          "github.com/LiuJunheng/DeepSeekHarnessGreen")),
        (i18n.t('about.gitee_repo'), ("https://gitee.com/liujunheng/DeepSeekHarnessGreen",
                         "gitee.com/liujunheng/DeepSeekHarnessGreen")),
        (i18n.t('about.home_page'), (GREEN_HOME_PAGE_URL,
                       GREEN_HOME_PAGE_URL.replace("https://", ""))),
        (i18n.t('about.official_repo'), ("https://github.com/deepseek-ai/deepseek-harness",
                       "github.com/deepseek-ai/deepseek-harness")),
    ]
    info_frame = ttk.Frame(about_window)
    info_frame.pack(fill="x", padx=24, pady=4)
    for row_index, (label, value) in enumerate(info_items):
        ttk.Label(info_frame, text=label, font=("Microsoft YaHei", 9),
                  foreground="#666666").grid(row=row_index, column=0, sticky="w", pady=2, padx=(0, 14))
        if isinstance(value, tuple):
            # 链接项: 蓝色文字 + 手型光标 + 点击跳转
            url, link_text = value
            link_label = ttk.Label(info_frame, text=link_text, font=("Microsoft YaHei", 9),
                                   foreground="#0052d9", cursor="hand2")
            link_label.grid(row=row_index, column=1, sticky="w", pady=2)
            link_label.bind("<Button-1>", lambda _event, u=url: webbrowser.open(u))
        else:
            ttk.Label(info_frame, text=value, font=("Microsoft YaHei", 9)).grid(
                row=row_index, column=1, sticky="w", pady=2)

    # 绿色便携·本地化说明区块 (2026-08-16 补充: 强调所有文件与依赖全部本地化)
    local_frame = ttk.Frame(about_window)
    local_frame.pack(fill="x", padx=24, pady=(12, 0))
    _iw_5874 = ttk.Label(local_frame, text=i18n.t('about.local_title'), font=("Microsoft YaHei", 9, "bold"),                   foreground="#2f6f2f")
    _iw_5874.pack(anchor="w")
    _i18n_widgets.append((_iw_5874, 'text', 'about.local_title'))
    local_points = [
        i18n.t('about.local_point_1'),
        i18n.t('about.local_point_2'),
        i18n.t('about.local_point_3'),
        i18n.t('about.local_point_4'),
        i18n.t('about.local_point_5'),
        i18n.t('about.local_point_6'),
    ]
    for point in local_points:
        ttk.Label(local_frame, text=point, font=("Microsoft YaHei", 9),
                  foreground="#444444").pack(anchor="w", pady=1)

    # 按钮行 (仅关闭; 跳转统一用上方可点击链接文字)
    about_close_btn = ttk.Button(about_window, text=i18n.t('about.close'), command=about_window.destroy)
    about_close_btn.pack(pady=(18, 18))
    _i18n_widgets.append((about_close_btn, 'text', 'about.close'))


def _ask_close_choice_dialog(root, tk, ttk):
    """关闭时弹三选一对话框 (模态), 返回:
    "exit" 退出并停止服务; "tray" 最小化到托盘(服务继续); None 取消。
    这样"不关服务"时托盘/任务栏入口仍在, 可随时恢复, 与本项目期望一致。

    原为 run_gui 内的嵌套函数 (依赖闭包 root/tk/ttk), 2026-09-23 抽为模块级函数,
    依赖改为显式传参。

    参数:
        root: 主窗口 (Toplevel 的 parent / transient 目标, 也是居中计算的基准)
        tk:   tkinter 模块
        ttk:  tkinter.ttk 模块
    """
    choice = {"value": None}

    def choose(value):
        choice["value"] = value
        dialog.destroy()

    dialog = tk.Toplevel(root)
    dialog.title(i18n.t('close_dialog.title'))
    dialog.transient(root)
    _register_modal_dialog(root, dialog)   # 2026-09-25: 弹框前恢复主窗口 + 保证对话框可见
    dialog.grab_set()          # 模态: 关闭操作期间主窗口不响应
    dialog.resizable(False, False)

    label_frame = ttk.Frame(dialog, padding=14)
    label_frame.pack(fill="x")
    _iw_7672 = ttk.Label(label_frame, justify="left", text=i18n.t('close_dialog.label'))
    _iw_7672.pack(anchor="w")
    _i18n_widgets.append((_iw_7672, 'text', 'close_dialog.label'))

    button_row = ttk.Frame(dialog, padding=14)
    button_row.pack(fill="x")
    _iw_7676 = ttk.Button(button_row, text=i18n.t('close_dialog.cancel'),                    command=lambda: choose(None))
    _iw_7676.pack(side="right")
    _i18n_widgets.append((_iw_7676, 'text', 'close_dialog.cancel'))
    _iw_7678 = ttk.Button(button_row, text=i18n.t('close_dialog.minimize'),                    command=lambda: choose("tray"))
    _iw_7678.pack(side="right", padx=8)
    _i18n_widgets.append((_iw_7678, 'text', 'close_dialog.minimize'))
    _iw_7680 = ttk.Button(button_row, text=i18n.t('close_dialog.exit'),                    command=lambda: choose("exit"))
    _iw_7680.pack(side="right")
    _i18n_widgets.append((_iw_7680, 'text', 'close_dialog.exit'))

    # 居中于主窗口
    dialog.update_idletasks()
    pos_x = root.winfo_x() + (root.winfo_width() - dialog.winfo_reqwidth()) // 2
    pos_y = root.winfo_y() + (root.winfo_height() - dialog.winfo_reqheight()) // 2
    dialog.geometry("+%d+%d" % (pos_x, pos_y))

    root.wait_window(dialog)
    return choice["value"]


def _open_plugin_manager_dialog(app, root, tk, ttk, messagebox, filedialog):
    """插件管理窗口: 查看已安装 / 搜索 (npm + GitHub 官方话题页) / 安装 / 移除插件
    所有耗时操作都在后台线程执行, 通过 root.after 回主线程更新界面
    原为 run_gui 内的嵌套函数 (依赖闭包 app/root/tk/ttk/messagebox/filedialog),
    2026-09-23 抽为模块级函数, 依赖改为显式传参。
    """
    top = tk.Toplevel(root)
    top.title(i18n.t('plugin.title'))
    # 宽度与主启动器一致 (1160) 让右侧搜索结果列/版本列有足够空间 (2026-09-10)
    top.geometry("1160x680")
    top.minsize(1000, 580)

    profile = DEFAULT_PROFILE
    plugin_busy = [False]   # 本窗口忙碌标志, 防止重复操作
    plugin_checked = [False]  # 是否已跑过一次 npm 更新检查 (刷新后重置, 避免重复查)
    # 记录列表条目 -> 插件信息, 供右键菜单打开对应网页使用
    installed_item_urls = {}   # 左侧已安装: item_id -> 包名
    search_item_urls = {}      # 右侧搜索:  item_id -> {name, source, url}

    # ---------- 操作函数 (先全部定义, 再创建控件; 函数体内对控件的引用在调用时才解析) ----------
    def set_plugin_busy(busy):
        """设置本窗口忙碌状态, 统一禁用/恢复操作按钮"""
        plugin_busy[0] = busy
        button_state = "disabled" if busy else "normal"
        for button in (search_btn, load_github_btn, github_btn, load_rec_btn,
                       remove_btn, install_btn, manual_btn, local_install_btn,
                       enable_btn, disable_btn, refresh_btn, update_selected_btn):
            button.config(state=button_state)
        if not busy:
            plugin_status.set(i18n.t('plugin.status_ready'))

    def _apply_update_check_results(results):
        """把 npm 检查结果填回左侧 Treeview —— 有更新的第三方插件加 ★ + 标红。
        内置插件 (不在 results 里) 保持原样。"""
        result_by_name = {r["name"]: r for r in results}
        has_update_count = 0
        for item_id in installed_tree.get_children():
            pkg_name = installed_item_urls.get(item_id)
            if pkg_name is None:
                continue
            info = result_by_name.get(pkg_name)
            if info is None:
                continue  # 内置插件 / 非 npm 包 → 跳过
            if info["has_update"]:
                has_update_count += 1
                current_text = installed_tree.item(item_id, "text")
                if not current_text.startswith("★"):
                    installed_tree.item(item_id, text="★ " + current_text,
                                        tags=("has_update",))
        installed_tree.tag_configure("has_update", foreground="#dc2626")
        total = len(results)
        if has_update_count > 0:
            plugin_status.set(
                i18n.t('plugin.status_updates_found',
                       count=has_update_count, total=total))
        else:
            plugin_status.set(
                i18n.t('plugin.status_updates_all_up_to_date', total=total))
        plugin_checked[0] = True

    def refresh_installed():
        """本地刷新左侧已安装列表 (无网络) —— 恢复原版 3 列 (version/compat/state)。
        插件名的 ★ 标记会被清掉 (刷新 = 从头再来)。"""
        installed_tree.delete(*installed_tree.get_children())
        installed_item_urls.clear()
        plugin_checked[0] = False   # 刷新后重置检查状态
        dependencies = app.list_installed_plugins(profile)
        compat_label = {
            "ok": i18n.t('plugin.compat_ok'),
            "warn": i18n.t('plugin.compat_warn'),
            "no_core_dep": i18n.t('plugin.compat_nocore'),
            "unknown": i18n.t('plugin.compat_unknown'),
        }
        if not dependencies:
            installed_tree.insert("", "end", text=i18n.t('plugin.no_installed'),
                                  values=("", "", "", ""))
            return
        host_versions = app._host_core_versions()
        # 状态着色: 已启用绿色 / 已停用红色 (tag 作用于整行文字, 2026-12-25 用户要求更醒目)
        state_row_tags = {"enabled": "state_enabled", "disabled": "state_disabled"}
        for package_name, version in sorted(dependencies.items()):
            state = app.get_plugin_state(package_name, profile)
            state_label = {"enabled": i18n.t('plugin.status_enabled'),
                           "disabled": i18n.t('plugin.status_disabled'),
                           "plain": "—", "missing": "—"}.get(state, "—")
            result = app.classify_installed_plugin_compat(package_name, host_versions, profile)
            compat_text = compat_label.get(result["status"], compat_label["unknown"])
            description_text = app.get_installed_plugin_description(package_name, profile)
            row_tag = state_row_tags.get(state)
            item_id = installed_tree.insert("", "end", text=package_name,
                                            values=(version, compat_text, state_label,
                                                    description_text),
                                            tags=(row_tag,) if row_tag else ())
            installed_item_urls[item_id] = package_name

    def _run_async_update_check():
        """后台线程跑一次 npm 检查, 完成后把 ★ 标记填回 Treeview。
        刷新按钮和更新选中按钮都会调用 (更新选中会先等检查完成再继续)。"""
        plugin_status.set(i18n.t('plugin.status_checking_updates'))
        set_plugin_busy(True)
        def worker():
            try:
                results = app.check_plugin_updates(profile)
                root.after(0, lambda: _apply_update_check_results(results))
            except Exception as error:
                root.after(0, lambda: (
                    plugin_status.set(i18n.t('plugin.status_check_updates_fail')),
                    app.log("插件更新检查异常: %s" % error)))
            finally:
                root.after(0, lambda: set_plugin_busy(False))
        threading.Thread(target=worker, daemon=True).start()

    def on_refresh_installed():
        """刷新已安装列表 —— 本地读 + 自动后台查一次 npm 更新 (不阻塞)。"""
        refresh_installed()
        _run_async_update_check()

    def on_update_selected():
        """更新左侧树里选中的第三方插件 (逐个 dsh plugin add @latest)。
        若尚未跑过检查 (plugin_checked=False), 先自动跑一次 npm 检查再更新。"""
        selected = installed_tree.selection()
        if not selected:
            messagebox.showinfo(i18n.t('plugin.title'),
                                i18n.t('plugin.update_select_prompt'), parent=top)
            return

        def _do_update():
            """从已标记 ★ 的选中条目里挑出待更新包, 空则弹框 return (注意恢复 busy)。
            真正执行 pnpm 更新的 worker 自己管理 busy (set=True 后有 finally 保证恢复)。"""
            to_update = []
            for item_id in selected:
                pkg_name = installed_item_urls.get(item_id)
                if pkg_name is None:
                    continue
                tags = installed_tree.item(item_id, "tags") or ()
                if "has_update" in tags:
                    to_update.append(pkg_name)
            if not to_update:
                messagebox.showinfo(i18n.t('plugin.title'),
                                    i18n.t('plugin.update_none_pending'), parent=top)
                # 路径 A: pre_check 已经恢复了 busy (proceed 里先 restore 再 _do_update),
                # 这里不用再调; 路径 B: plugin_checked=True 直接调用 → 也没设过 busy
                return
            preview = "\n".join("  - %s" % n for n in to_update)
            if not messagebox.askyesno(
                    i18n.t('plugin.update_title'),
                    i18n.t('plugin.update_confirm', count=len(to_update), names=preview),
                    parent=top):
                return
            plugin_status.set(i18n.t('plugin.status_updating', count=len(to_update)))
            set_plugin_busy(True)
            def worker():
                try:
                    succeeded, failed = app.update_plugins(to_update, profile)
                    def report():
                        refresh_installed()
                        plugin_status.set(
                            i18n.t('plugin.status_update_done',
                                   ok=len(succeeded), fail=len(failed)))
                        if failed:
                            messagebox.showerror(
                                i18n.t('plugin.update_fail_title'),
                                i18n.t('plugin.update_fail_detail',
                                        ok=len(succeeded),
                                        fail=len(failed),
                                        details="\n".join(
                                            "%s: %s" % (n, m) for n, m in failed)),
                                parent=top)
                        else:
                            messagebox.showinfo(
                                i18n.t('plugin.update_done_title'),
                                i18n.t('plugin.update_done_detail',
                                       count=len(succeeded)),
                                parent=top)
                        # 更新完自动再查一次, 刷新 ★ 标记
                        _run_async_update_check()
                    root.after(0, report)
                except Exception as error:
                    root.after(0, lambda: (
                        messagebox.showerror(i18n.t('plugin.update_fail_title'),
                                              str(error), parent=top),
                        plugin_status.set(i18n.t('plugin.update_fail_title'))))
                finally:
                    root.after(0, lambda: set_plugin_busy(False))
            threading.Thread(target=worker, daemon=True).start()

        # 没检查过 → 自动触发一次 npm 检查, 检查完再更新
        if not plugin_checked[0]:
            plugin_status.set(i18n.t('plugin.status_checking_updates'))
            set_plugin_busy(True)
            def pre_check_worker():
                try:
                    results = app.check_plugin_updates(profile)
                    def proceed():
                        _apply_update_check_results(results)
                        # 检查阶段完成, 必须先恢复 busy 再进 _do_update
                        # (_do_update 里如果没包要更会弹框 return, 不会再碰 busy)
                        set_plugin_busy(False)
                        _do_update()
                    root.after(0, proceed)
                except Exception as error:
                    root.after(0, lambda: (
                        messagebox.showerror(i18n.t('plugin.status_check_updates_fail'),
                                              str(error), parent=top),
                        set_plugin_busy(False)))
            threading.Thread(target=pre_check_worker, daemon=True).start()
        else:
            _do_update()


    def show_search_results(plugins, default_source):
        """把搜索结果填入右侧列表; default_source 为 'npm' 或 'github'"""
        search_tree.delete(*search_tree.get_children())
        search_item_urls.clear()
        if not plugins:
            # 分类列已去掉, values 只剩 (source, version, description) 三列 (2026-09-10)
            search_tree.insert("", "end", text=i18n.t('plugin.search_no_result'), values=(default_source, "", ""))
            plugin_status.set(i18n.t('plugin.search_no_result'))
            return
        for plugin in plugins:
            item_source = plugin.get("source", default_source)
            item_id = search_tree.insert("", "end",
                                         text=plugin["name"],
                                         values=(item_source,
                                                 plugin.get("version", ""),
                                                 plugin.get("description", "")))
            # 记录每个条目对应的网址, 供右键菜单打开页面使用; spec 为显式安装标识 (推荐项才有)
            search_item_urls[item_id] = {
                "name": plugin["name"],
                "category": plugin.get("category", ""),
                "source": item_source,
                "url": plugin.get("url", ""),
                "spec": plugin.get("spec", ""),
            }
        plugin_status.set(i18n.t('plugin.status_results', count=len(plugins)))

    def do_search():
        """搜索插件 (npm 注册表, 国内镜像优先)"""
        if plugin_busy[0]:
            return
        keyword = keyword_var.get().strip() or "dsh-plugin"
        set_plugin_busy(True)
        plugin_status.set(i18n.t('plugin.status_searching', keyword=keyword))
        def worker():
            try:
                plugins = app.search_npm_plugins(keyword)
                # 纯 npm 结果: 后台再补前若干个的"核心兼容"标记 (其余保持版本号原样)
                enriched = app.enrich_npm_plugins(plugins)
                root.after(0, lambda: show_search_results(enriched, "npm"))
            except Exception as error:
                root.after(0, lambda: (messagebox.showerror(i18n.t('plugin.search_fail'), str(error), parent=top),
                                       plugin_status.set(i18n.t('plugin.status_search_fail'))))
            finally:
                root.after(0, lambda: set_plugin_busy(False))
        threading.Thread(target=worker, daemon=True).start()

    def do_load_github():
        """抓取 GitHub 官方话题页热门仓库并填入搜索结果"""
        if plugin_busy[0]:
            return
        set_plugin_busy(True)
        plugin_status.set(i18n.t('plugin.status_github_loading'))
        def worker():
            try:
                plugins = app.fetch_github_topic_plugins()
                root.after(0, lambda: show_search_results(plugins, "github"))
            except Exception as error:
                root.after(0, lambda: (messagebox.showerror(i18n.t('plugin.load_fail'), str(error), parent=top),
                                       plugin_status.set(i18n.t('plugin.status_load_fail'))))
            finally:
                root.after(0, lambda: set_plugin_busy(False))
        threading.Thread(target=worker, daemon=True).start()

    def do_load_recommended():
        """加载内置推荐插件列表。npm 源推荐项后台拉真实版本 + 兼容状态 (与搜索结果一致);
        github 源无法本地比对核心版本, 版本列显示"不明" (2026-09-10)"""
        if plugin_busy[0]:
            return
        items = [dict(item) for item in RECOMMENDED_PLUGINS]
        set_plugin_busy(True)
        plugin_status.set(i18n.t('plugin.status_rec_loading'))
        def worker():
            try:
                host_versions = app._host_core_versions()
                unknown_text = i18n.t('plugin.compat_unknown')
                status_label = {
                    "ok": i18n.t('plugin.compat_ok'),
                    "warn": i18n.t('plugin.compat_warn'),
                    "unknown": unknown_text,
                }
                for item in items:
                    if item.get("source") == "npm":
                        # npm 源: 用真实的 npm 包名拉版本 + 兼容 (spec 即包名, 可能与显示名不同, 如 dshmarket)
                        package_name = item.get("spec") or item.get("name")
                        manifest = app.fetch_plugin_manifest(package_name)
                        if manifest is not None:
                            result = _classify_core_compat(manifest, host_versions)
                            label = status_label.get(result["status"], unknown_text)
                            base_version = str(manifest.get("version") or "").lstrip("v")
                            version_text = ("v%s" % base_version) if base_version else "latest"
                            item["version"] = "%s [%s]" % (version_text, label)
                            if result.get("detail"):
                                item["_compat_detail"] = result["detail"]
                        else:
                            item["version"] = unknown_text
                    else:
                        # github 源: 无法本地比对核心版本, 显示"不明"
                        item["version"] = unknown_text
                root.after(0, lambda: (show_search_results(items, i18n.t('plugin.source_recommended')),
                                       plugin_status.set(i18n.t('plugin.status_rec_loaded', count=len(items)))))
            except Exception as error:
                root.after(0, lambda: (show_search_results(items, i18n.t('plugin.source_recommended')),
                                       plugin_status.set(i18n.t('plugin.status_rec_partial', count=len(items), error=error))))
            finally:
                root.after(0, lambda: set_plugin_busy(False))
        threading.Thread(target=worker, daemon=True).start()

    def do_open_github_topic():
        """在浏览器打开 GitHub 官方话题页 (完整入口, 可翻页浏览更多)"""
        webbrowser.open(GITHUB_TOPIC_URL)

    def build_open_urls(item_info):
        """根据条目信息构造可打开的网址列表
        返回 [(显示名, url), ...]; 推荐项 GitHub 标识用仓库地址, 其余用 npm 页面 + GitHub 搜索兜底"""
        name = item_info["name"]
        spec = item_info.get("spec", "")
        raw_url = item_info.get("url", "")
        url_list = []
        # 推荐项 GitHub 标识: 直接打开仓库地址; 仓库名不等于 npm 包名, 不给无效的 npm 页
        if spec.startswith("github:"):
            repo = spec[len("github:"):]
            url_list.append((i18n.t('plugin.menu_open_github_repo'),
                             raw_url or "https://github.com/%s" % repo))
            url_list.append((i18n.t('plugin.menu_open_github_search'),
                             "https://github.com/search?q=%s" % urllib.parse.quote(name)))
        else:
            # npm 包 / 搜索来源: 打开 npm 页面, 以及 GitHub 搜索
            url_list.append((i18n.t('plugin.menu_open_npm_page'),
                             "https://www.npmjs.com/package/%s" % urllib.parse.quote(name)))
            url_list.append((i18n.t('plugin.menu_open_github_search'),
                             "https://github.com/search?q=%s" % urllib.parse.quote(name)))
        return url_list

    def on_plugin_right_click(tree, item_urls, event):
        """Treeview 右键菜单: 打开对应网页 (npm / GitHub)
        tree 为被点击的 Treeview, item_urls 为条目映射表, event 为鼠标事件"""
        row_id = tree.identify_row(event.y)
        if not row_id:
            return
        tree.selection_set(row_id)
        info = item_urls.get(row_id)
        if info is None:
            return
        context_menu = tk.Menu(top, tearoff=0)
        for label, url in build_open_urls(info):
            context_menu.add_command(label=label, command=lambda u=url: webbrowser.open(u))
        context_menu.add_separator()
        context_menu.add_command(label=i18n.t('plugin.menu_copy_name'),
                                 command=lambda: root.clipboard_append(info["name"]))
        context_menu.tk_popup(event.x_root, event.y_root)

    def resolve_selected_spec():
        """取搜索结果选中项的安装规格与显示名
        返回 (安装规格, 显示名); 未选中或空条目返回 (None, None)"""
        selection = search_tree.selection()
        if not selection:
            return None, None
        package_name = search_tree.item(selection[0], "text")
        if package_name.startswith("("):
            return None, None
        # 推荐项: 优先用显式 spec (可能为 github:<repo> 或 npm 包名)
        item_spec = search_item_urls.get(selection[0], {}).get("spec", "")
        if item_spec:
            return item_spec, package_name
        # 搜索来源: 依来源列判断 (values 首项即 source; 分类列已去掉, 勿用 [1]) (2026-09-10)
        item_source = search_tree.item(selection[0], "values")[0]
        if item_source == "github":
            return "github:%s" % package_name, package_name
        return package_name, package_name

    def on_install_selected():
        """安装搜索结果中选中的插件"""
        if plugin_busy[0]:
            return
        spec, display_name = resolve_selected_spec()
        if spec is None:
            messagebox.showinfo(i18n.t('plugin.title'), i18n.t('plugin.install_select_prompt'), parent=top)
            return
        do_install(spec, display_name)

    def on_manual_install():
        """手动输入安装规格并安装"""
        if plugin_busy[0]:
            return
        spec = manual_var.get().strip()
        if not spec:
            messagebox.showinfo(i18n.t('plugin.title'),
                                i18n.t('plugin.manual_install_prompt'),
                                parent=top)
            return
        do_install(spec, spec)

    def on_install_local():
        """选择本地插件文件夹 (含 package.json) 并安装, 重启服务后生效"""
        if plugin_busy[0]:
            return
        default_plugins_dir = os.path.join(BASE_DIR, "plugins")
        if not os.path.isdir(default_plugins_dir):
            default_plugins_dir = BASE_DIR
        folder = filedialog.askdirectory(
            title=i18n.t('plugin.local_dir_title'),
            initialdir=default_plugins_dir,
            parent=top)
        if not folder:
            return
        if not messagebox.askyesno(
                i18n.t('plugin.local_install_title'),
                i18n.t('plugin.local_install_confirm', path=folder),
                parent=top):
            return
        spec = "file:" + os.path.abspath(folder).replace("\\", "/")
        do_install(spec, os.path.basename(folder))

    def on_install_bundled():
        """一键安装 + 同步程序目录 plugins/ 下所有内置插件:
        未安装的自动补装, 已安装的自动更新为最新源码 (附带检查更新操作)。
        复用 install_bundled_plugins() + update_bundled_plugins(), 与「安装环境」里
        的自动安装同一实现; 更新为增量: 逐文件哈希对比, 只写变化的文件"""
        if plugin_busy[0]:
            return
        if not app.bundled_plugin_dirs():
            messagebox.showinfo(i18n.t('plugin.title'), i18n.t('plugin.bundled_none'), parent=top)
            return
        if not messagebox.askyesno(
                i18n.t('plugin.bundled_install_title'),
                i18n.t('plugin.bundled_install_confirm', names="\n".join(
                    os.path.basename(folder) for folder in app.bundled_plugin_dirs())),
                parent=top):
            return
        set_plugin_busy(True)
        plugin_status.set(i18n.t('plugin.status_bundled_installing'))
        def worker():
            try:
                installed_now, _skipped, failed_install = \
                    app.install_bundled_plugins(profile)
                updated, up_to_date, _not_installed, failed_update = \
                    app.update_bundled_plugins(profile)
                summary = []
                if installed_now:
                    summary.append("%s: %s" % (i18n.t('plugin.bundled_new'), ", ".join(installed_now)))
                if updated:
                    summary.append("%s: %s" % (i18n.t('plugin.bundled_updated'), ", ".join(updated)))
                if up_to_date:
                    summary.append("%s: %s" % (i18n.t('plugin.bundled_latest'), ", ".join(up_to_date)))
                if failed_install:
                    summary.append("%s: %s" % (i18n.t('plugin.bundled_install_failed'), ", ".join(failed_install)))
                if failed_update:
                    summary.append("%s: %s" % (i18n.t('plugin.bundled_update_failed'), "; ".join(
                        "%s(%s)" % (name, reason) for name, reason in failed_update)))
                message = "\n".join(summary) if summary else i18n.t('plugin.bundled_nothing')
                root.after(0, lambda: (refresh_installed(),
                                       messagebox.showinfo(i18n.t('plugin.install_title'), message, parent=top),
                                       plugin_status.set(i18n.t('plugin.status_bundled_done'))))
            except Exception as error:
                root.after(0, lambda: (messagebox.showerror(i18n.t('plugin.status_install_fail'), str(error), parent=top),
                                       plugin_status.set(i18n.t('plugin.status_install_fail'))))
            finally:
                root.after(0, lambda: set_plugin_busy(False))
        threading.Thread(target=worker, daemon=True).start()

    def do_install(spec, display_name):
        """后台线程执行插件安装"""
        set_plugin_busy(True)
        plugin_status.set(i18n.t('plugin.status_installing', name=display_name))
        def worker():
            try:
                app.install_plugin(spec, profile)
                root.after(0, lambda: (refresh_installed(),
                                       plugin_status.set(i18n.t('plugin.status_installed', name=display_name))))
            except Exception as error:
                root.after(0, lambda: (messagebox.showerror(i18n.t('plugin.status_install_fail'), str(error), parent=top),
                                       plugin_status.set(i18n.t('plugin.status_install_fail'))))
            finally:
                root.after(0, lambda: set_plugin_busy(False))
        threading.Thread(target=worker, daemon=True).start()

    def auto_sync_bundled_on_open():
        """打开插件管理窗口即自动同步一次内置插件 (无需单独按钮):
        把已安装的内置插件更新为 plugins/ 最新源码, 结果写入状态栏。"""
        try:
            updated, up_to_date, _not_installed, failed = \
                app.update_bundled_plugins(profile)
            if updated:
                root.after(0, lambda: (refresh_installed(),
                                       plugin_status.set(i18n.t('plugin.status_auto_updated',
                                                                names=", ".join(updated)))))
            elif failed:
                root.after(0, lambda: plugin_status.set(
                    i18n.t('plugin.status_sync_failed', details="; ".join(
                        "%s(%s)" % (name, reason) for name, reason in failed))))
            else:
                root.after(0, lambda: plugin_status.set(
                    i18n.t('plugin.status_uptodate', count=len(up_to_date))))
        except Exception as error:
            root.after(0, lambda: plugin_status.set(i18n.t('plugin.status_sync_error', error=error)))

    def _collect_selected_package_names():
        """从已安装 Treeview 取所有选中条目的包名, 过滤掉 category 分组行 (以 "(" 开头的 text).
        返回合法包名列表; 无选中时返回空列表。"""
        selection = installed_tree.selection()
        package_names = []
        for row_id in selection:
            text = installed_tree.item(row_id, "text")
            if text and not text.startswith("("):
                package_names.append(text)
        return package_names

    def on_remove():
        """批量移除左侧选中的已安装插件 (支持多选, Ctrl/Shift 点击 Treeview 多行)"""
        if plugin_busy[0]:
            return
        package_names = _collect_selected_package_names()
        if not package_names:
            messagebox.showinfo(i18n.t('plugin.title'), i18n.t('plugin.remove_select_prompt'), parent=top)
            return
        if len(package_names) == 1:
            confirm_msg = i18n.t('plugin.remove_confirm_single', name=package_names[0])
        else:
            confirm_msg = "确定要移除以下 %d 个插件吗?\n\n%s" % (
                len(package_names), "\n".join("· " + name for name in package_names))
        if not messagebox.askyesno(i18n.t('plugin.remove_title'), confirm_msg, parent=top):
            return
        set_plugin_busy(True)
        plugin_status.set(i18n.t('plugin.status_removing', count=len(package_names)))
        def worker():
            removed_ok = []
            removed_fail = []
            for package_name in package_names:
                try:
                    app.remove_plugin(package_name, profile)
                    removed_ok.append(package_name)
                except Exception as error:
                    removed_fail.append((package_name, str(error)))
            summary_parts = []
            if removed_ok:
                summary_parts.append(i18n.t('plugin.removed_ok_fmt', count=len(removed_ok), names=", ".join(removed_ok)))
            if removed_fail:
                summary_parts.append(i18n.t('plugin.removed_fail_fmt', count=len(removed_fail), details="; ".join(
                    "%s(%s)" % (name, reason) for name, reason in removed_fail)))
            summary_text = "\n".join(summary_parts) if summary_parts else i18n.t('plugin.no_removed')
            root.after(0, lambda: (refresh_installed(),
                                   messagebox.showinfo(i18n.t('plugin.remove_title'), summary_text, parent=top),
                                   plugin_status.set(i18n.t('plugin.status_remove_done', summary=summary_text.split("\n")[0])),
                                   set_plugin_busy(False)))  # 复用开关: 结束后必须恢复正常按钮, 否则一直禁用
        threading.Thread(target=worker, daemon=True).start()

    def on_toggle(enable):
        """批量启用/停用左侧选中的插件 (支持多选, Ctrl/Shift 点击 Treeview 多行)"""
        if plugin_busy[0]:
            return
        package_names = _collect_selected_package_names()
        if not package_names:
            messagebox.showinfo(i18n.t('plugin.title'), i18n.t('plugin.toggle_select_prompt'), parent=top)
            return
        action = i18n.t('plugin.action_enable') if enable else i18n.t('plugin.action_disable')
        toggle_title = i18n.t('plugin.toggle_title', action=action)
        if len(package_names) == 1:
            confirm_msg = i18n.t('plugin.toggle_confirm_single', action=action, name=package_names[0])
        else:
            confirm_msg = i18n.t('plugin.toggle_confirm_multi', count=len(package_names),
                                 action=action, names="\n".join("· " + name for name in package_names))
        if not messagebox.askyesno(toggle_title, confirm_msg, parent=top):
            return
        bundle_ok = []      # 成功启停 (声明了 dsh.bundle)
        bundle_skip = []    # 跳过 (未声明 dsh.bundle, 非 bundle 插件)
        bundle_fail = []    # 异常
        for package_name in package_names:
            try:
                ok = app.set_plugin_enabled(package_name, profile, enabled=enable)
                if ok:
                    bundle_ok.append(package_name)
                else:
                    bundle_skip.append(package_name)
            except Exception as error:
                bundle_fail.append((package_name, str(error)))
        summary_parts = []
        if bundle_ok:
            summary_parts.append(i18n.t('plugin.toggle_summary_ok', action=action,
                                        count=len(bundle_ok), names=", ".join(bundle_ok)))
        if bundle_skip:
            summary_parts.append(i18n.t('plugin.toggle_summary_skip', count=len(bundle_skip),
                                        names=", ".join(bundle_skip)))
        if bundle_fail:
            summary_parts.append(i18n.t('plugin.toggle_summary_fail', count=len(bundle_fail), details="; ".join(
                "%s(%s)" % (name, reason) for name, reason in bundle_fail)))
        summary_text = "\n".join(summary_parts) if summary_parts else i18n.t('plugin.no_toggle')
        refresh_installed()
        messagebox.showinfo(toggle_title, summary_text, parent=top)
        plugin_status.set(i18n.t('plugin.status_toggle_done', action=action, summary=summary_text.split("\n")[0]))

    def on_update_from_context():
        """右键「更新插件」: 内置插件按 plugins/ 最新源码同步, 第三方插件复用「更新选中」走 npm 更新。
        混合选择时先同步内置插件, 弹框确认后再继续更新第三方插件。"""
        if plugin_busy[0]:
            return
        package_names = _collect_selected_package_names()
        if not package_names:
            return
        # 收集内置插件包名 (plugins/ 下各目录 package.json 的 name)
        bundled_names = set()
        for folder in app.bundled_plugin_dirs():
            manifest = app._load_plugin_manifest_file(folder)
            if manifest and manifest.get("name"):
                bundled_names.add(manifest["name"])
        bundled_selected = [name for name in package_names if name in bundled_names]
        third_party_selected_count = len(package_names) - len(bundled_selected)
        if not bundled_selected:
            # 全是第三方插件: 与底部「更新选中」完全一致 (未检查过会先自动跑 npm 更新检查)
            on_update_selected()
            return
        set_plugin_busy(True)
        plugin_status.set(i18n.t('plugin.status_updating', count=len(bundled_selected)))
        def worker():
            try:
                updated, up_to_date, _not_installed, failed = \
                    app.update_bundled_plugins(profile, package_names=bundled_selected)
                summary_parts = []
                if updated:
                    summary_parts.append("%s: %s" % (
                        i18n.t('plugin.bundled_updated'), ", ".join(updated)))
                if up_to_date:
                    summary_parts.append("%s: %s" % (
                        i18n.t('plugin.bundled_latest'), ", ".join(up_to_date)))
                if failed:
                    summary_parts.append("%s: %s" % (
                        i18n.t('plugin.bundled_update_failed'), "; ".join(
                            "%s(%s)" % (name, reason) for name, reason in failed)))
                summary_text = "\n".join(summary_parts) if summary_parts else i18n.t('plugin.bundled_nothing')
                def report():
                    refresh_installed()
                    messagebox.showinfo(i18n.t('plugin.update_title'), summary_text, parent=top)
                    set_plugin_busy(False)
                    if third_party_selected_count > 0:
                        # 混合选择: 内置插件处理完后再走第三方插件的 npm 更新流程
                        on_update_selected()
                root.after(0, report)
            except Exception as error:
                error_message = str(error)
                def report_error(message=error_message):
                    messagebox.showerror(i18n.t('plugin.update_fail_title'), message, parent=top)
                    plugin_status.set(i18n.t('plugin.update_fail_title'))
                    set_plugin_busy(False)
                root.after(0, report_error)
        threading.Thread(target=worker, daemon=True).start()

    # ---------- 顶部工具栏 ----------
    toolbar = ttk.Frame(top)
    toolbar.pack(fill="x", padx=10, pady=(10, 6))

    _iw_7245 = ttk.Label(toolbar, text=i18n.t('plugin.search_label'))
    _iw_7245.pack(side="left")
    _i18n_widgets.append((_iw_7245, 'text', 'plugin.search_label'))
    keyword_var = tk.StringVar(value="dsh-plugin")
    keyword_entry = ttk.Entry(toolbar, textvariable=keyword_var, width=28)
    keyword_entry.pack(side="left", padx=(6, 6))

    ttk.Label(toolbar, text="  ").pack(side="left")

    _iw_7252 = ttk.Label(toolbar, text=i18n.t('plugin.github_label'))
    _iw_7252.pack(side="left")
    _i18n_widgets.append((_iw_7252, 'text', 'plugin.github_label'))
    github_btn = ttk.Button(toolbar, text=i18n.t('plugin.github_btn'), command=do_open_github_topic)
    _i18n_widgets.append((github_btn, 'text', 'plugin.github_btn'))
    github_btn.pack(side="left", padx=(6, 0))

    bundled_btn = ttk.Button(toolbar, text=i18n.t('plugin.bundled_btn'),
                             command=on_install_bundled)
    _i18n_widgets.append((bundled_btn, 'text', 'plugin.bundled_btn'))
    bundled_btn.pack(side="left", padx=(12, 0))
    # 提示文案较长, wraplength 控制换行避免把工具栏撑出窗口
    _iw_7259 = ttk.Label(toolbar, text=i18n.t('plugin.bundled_hint'),
                         wraplength=400, justify="left")
    _iw_7259.pack(side="left", padx=(6, 0))
    _i18n_widgets.append((_iw_7259, 'text', 'plugin.bundled_hint'))

    # ---------- 中间: 左右两个面板 ----------
    middle = ttk.Panedwindow(top, orient="horizontal")
    middle.pack(fill="both", expand=True, padx=10, pady=6)

    # 左侧: 已安装插件
    installed_frame = ttk.LabelFrame(middle, text=i18n.t('plugin.installed_tab', profile=profile))
    _i18n_widgets.append((installed_frame, 'text', 'plugin.installed_tab'))
    # 左:右 = 1:1, 左侧新增「功能描述」列需要空间; 右侧版本/描述列宽相应略收窄保持不截断
    middle.add(installed_frame, weight=1)
    # 列表区: 左 Treeview + 右垂直滚动条 (方便上下滑动)
    installed_body = ttk.Frame(installed_frame)
    installed_body.pack(fill="both", expand=True, padx=6, pady=6)
    # selectmode="extended": 允许多选 (Ctrl+点击 逐个选, Shift+点击 连选)
    # description = 已安装插件 package.json 的 description (功能描述列)
    installed_tree = ttk.Treeview(installed_body,
                                  columns=("version", "compat", "state", "description"),
                                  show="tree headings", selectmode="extended")
    installed_tree.heading("#0", text=i18n.t('plugin.column_name'))
    installed_tree.heading("version", text=i18n.t('plugin.column_version'))
    installed_tree.heading("compat", text=i18n.t('plugin.column_compat'))
    installed_tree.heading("state", text=i18n.t('plugin.column_status'))
    installed_tree.heading("description", text=i18n.t('plugin.column_desc'))
    # 列宽: latest 不是独立列而是 ★ 标记; 功能描述列放最后并允许拉伸
    installed_tree.column("#0", width=130)
    installed_tree.column("version", width=60, anchor="center")
    installed_tree.column("compat", width=76, anchor="center")
    installed_tree.column("state", width=48, anchor="center")
    installed_tree.column("description", width=200, anchor="w")
    # 状态着色: 已启用绿色 / 已停用红色 (配合 refresh_installed 里的行 tag)
    installed_tree.tag_configure("state_enabled", foreground="#15803d")
    installed_tree.tag_configure("state_disabled", foreground="#dc2626")
    installed_scrollbar = ttk.Scrollbar(installed_body, orient="vertical",
                                        command=installed_tree.yview)
    installed_tree.configure(yscrollcommand=installed_scrollbar.set)
    installed_tree.pack(side="left", fill="both", expand=True)
    installed_scrollbar.pack(side="right", fill="y")

    installed_buttons = ttk.Frame(installed_frame)
    installed_buttons.pack(fill="x", padx=6, pady=(0, 6))
    remove_btn = ttk.Button(installed_buttons, text=i18n.t('plugin.batch_remove'), command=on_remove)
    _i18n_widgets.append((remove_btn, 'text', 'plugin.batch_remove'))
    remove_btn.pack(side="left")
    # 启用/停用按钮用 tk.Button 显式着色 (绿=启用, 红=停用; ttk 的 Windows 主题会忽略背景色)
    enable_btn = tk.Button(installed_buttons, text=i18n.t('plugin.batch_enable'),
                           command=lambda: on_toggle(True),
                           foreground="#ffffff", background="#16a34a",
                           activeforeground="#ffffff", activebackground="#15803d",
                           disabledforeground="#e5e7eb",
                           relief="solid", borderwidth=1, cursor="hand2", padx=8, pady=2)
    _i18n_widgets.append((enable_btn, 'text', 'plugin.batch_enable'))
    enable_btn.pack(side="left", padx=(6, 0))
    disable_btn = tk.Button(installed_buttons, text=i18n.t('plugin.batch_disable'),
                            command=lambda: on_toggle(False),
                            foreground="#ffffff", background="#dc2626",
                            activeforeground="#ffffff", activebackground="#b91c1c",
                            disabledforeground="#e5e7eb",
                            relief="solid", borderwidth=1, cursor="hand2", padx=8, pady=2)
    _i18n_widgets.append((disable_btn, 'text', 'plugin.batch_disable'))
    disable_btn.pack(side="left", padx=(6, 0))
    refresh_btn = ttk.Button(installed_buttons, text=i18n.t('plugin.refresh'), command=on_refresh_installed)
    refresh_btn.pack(side="left", padx=(6, 0))
    _i18n_widgets.append((refresh_btn, 'text', 'plugin.refresh'))
    update_selected_btn = ttk.Button(installed_buttons, text=i18n.t('plugin.update_selected'),
                                     command=on_update_selected)
    update_selected_btn.pack(side="left", padx=(10, 0))
    _i18n_widgets.append((update_selected_btn, 'text', 'plugin.update_selected'))
    _iw_7295 = ttk.Label(installed_buttons, text=i18n.t('plugin.multi_select_hint'), foreground="#666666")
    _iw_7295.pack(side="left", padx=(8, 0))
    _i18n_widgets.append((_iw_7295, 'text', 'plugin.multi_select_hint'))

    # 右侧: 搜索结果
    search_frame = ttk.LabelFrame(middle, text=i18n.t('plugin.search_tab'))
    _i18n_widgets.append((search_frame, 'text', 'plugin.search_tab'))
    middle.add(search_frame, weight=1)
    # 列表区: 左 Treeview + 右垂直滚动条 (方便上下滑动)
    search_body = ttk.Frame(search_frame)
    search_body.pack(fill="both", expand=True, padx=6, pady=6)
    search_tree = ttk.Treeview(search_body, columns=("source", "version", "description"), show="tree headings")
    search_tree.heading("#0", text=i18n.t('plugin.column_name'))
    search_tree.heading("source", text=i18n.t('plugin.column_source'))
    search_tree.heading("version", text=i18n.t('version_select.version_column'))
    search_tree.heading("description", text=i18n.t('plugin.column_desc'))
    # 列宽留足余量: 总和需明显小于面板宽度, 否则 pack 会把右侧滚动条压缩成 1x1.
    # 版本列会显示 "v0.48.0 [预估兼容]" 这类较长文本, 需要显著加宽 (2026-09-10 去掉分类列后调整).
    search_tree.column("#0", width=140)
    search_tree.column("source", width=48, anchor="center")
    search_tree.column("version", width=150, anchor="center")
    search_tree.column("description", width=180, stretch=True)
    search_scrollbar = ttk.Scrollbar(search_body, orient="vertical",
                                     command=search_tree.yview)
    search_tree.configure(yscrollcommand=search_scrollbar.set)
    search_tree.pack(side="left", fill="both", expand=True)
    search_scrollbar.pack(side="right", fill="y")

    search_buttons = ttk.Frame(search_frame)
    search_buttons.pack(fill="x", padx=6, pady=(0, 6))
    # 按钮顺序: 「加载推荐」在前,「搜索npm插件」在后 (2026-09-10 用户要求对调)
    load_rec_btn = ttk.Button(search_buttons, text=i18n.t('plugin.load_recommended'), command=do_load_recommended)
    _i18n_widgets.append((load_rec_btn, 'text', 'plugin.load_recommended'))
    load_rec_btn.pack(side="left")
    search_btn = ttk.Button(search_buttons, text=i18n.t('plugin.search_btn'), command=do_search)
    _i18n_widgets.append((search_btn, 'text', 'plugin.search_btn'))
    search_btn.pack(side="left", padx=(6, 0))
    load_github_btn = ttk.Button(search_buttons, text=i18n.t('plugin.load_github_hot'), command=do_load_github)
    _i18n_widgets.append((load_github_btn, 'text', 'plugin.load_github_hot'))
    load_github_btn.pack(side="left", padx=(6, 0))
    install_btn = ttk.Button(search_buttons, text=i18n.t('plugin.install_selected'), command=on_install_selected)
    _i18n_widgets.append((install_btn, 'text', 'plugin.install_selected'))
    install_btn.pack(side="left", padx=(6, 0))

    # ---------- 手动安装栏 ----------
    manual_frame = ttk.Frame(top)
    manual_frame.pack(fill="x", padx=10, pady=(0, 6))
    _iw_7336 = ttk.Label(manual_frame, text=i18n.t('plugin.manual_install_hint'))
    _iw_7336.pack(side="left")
    _i18n_widgets.append((_iw_7336, 'text', 'plugin.manual_install_hint'))
    manual_var = tk.StringVar()
    manual_entry = ttk.Entry(manual_frame, textvariable=manual_var, width=48)
    manual_entry.pack(side="left", padx=(6, 6))
    manual_btn = ttk.Button(manual_frame, text=i18n.t('plugin.install_btn'), command=on_manual_install)
    _i18n_widgets.append((manual_btn, 'text', 'plugin.install_btn'))
    manual_btn.pack(side="left")
    local_install_btn = ttk.Button(manual_frame, text=i18n.t('plugin.local_install'),
                                   command=on_install_local)
    _i18n_widgets.append((local_install_btn, 'text', 'plugin.local_install'))
    local_install_btn.pack(side="left", padx=(8, 0))
    _iw_7345 = ttk.Label(manual_frame, text=i18n.t('plugin.local_hint'),                   foreground="#666666")
    _iw_7345.pack(side="left", padx=(8, 0))
    _i18n_widgets.append((_iw_7345, 'text', 'plugin.local_hint'))

    # ---------- 底部状态栏 ----------
    plugin_status = tk.StringVar(value=i18n.t('plugin.status_ready'))
    ttk.Label(top, textvariable=plugin_status, font=("Microsoft YaHei", 9),
              foreground="#555555").pack(side="bottom", fill="x", padx=10, pady=(0, 8), anchor="w")

    # ---------- 悬停完整描述气泡 (左右两个列表通用) ----------
    def attach_description_tooltip(treeview):
        """鼠标悬停在 Treeview 某行约 450ms 后弹出小气泡显示该行 description 列完整文本。
        左右列表共用: 移出/点击/滚轮/切换行时隐藏; description 为空时不弹。"""
        tip_state = {
            "pending": None,      # 延迟显示用的 after id
            "row_id": None,       # 当前指针所在行
            "window": None,       # 气泡 Toplevel (懒创建, 复用)
            "label": None,
        }

        def hide_tooltip():
            if tip_state["pending"] is not None:
                try:
                    treeview.after_cancel(tip_state["pending"])
                except Exception:
                    pass
                tip_state["pending"] = None
            if tip_state["window"] is not None:
                tip_state["window"].withdraw()

        def show_tooltip(text, pointer_x, pointer_y):
            if tip_state["window"] is None:
                window = tk.Toplevel(top)
                window.withdraw()
                window.overrideredirect(True)
                window.attributes("-topmost", True)
                label = tk.Label(window, text="", background="#ffffe1", foreground="#222222",
                                 relief="solid", borderwidth=1, padx=6, pady=4,
                                 wraplength=420, justify="left", anchor="w",
                                 font=("Microsoft YaHei", 9))
                label.pack()
                tip_state["window"] = window
                tip_state["label"] = label
            tip_state["label"].config(text=text)
            window = tip_state["window"]
            window.deiconify()
            window.update_idletasks()
            tip_width = window.winfo_reqwidth()
            tip_height = window.winfo_reqheight()
            screen_width = window.winfo_screenwidth()
            screen_height = window.winfo_screenheight()
            tip_x = min(pointer_x + 14, max(0, screen_width - tip_width - 8))
            tip_y = min(pointer_y + 18, max(0, screen_height - tip_height - 8))
            window.geometry("+%d+%d" % (tip_x, tip_y))

        def on_motion(event):
            row_id = treeview.identify_row(event.y)
            if row_id == tip_state["row_id"]:
                return
            tip_state["row_id"] = row_id
            hide_tooltip()
            if not row_id:
                return
            try:
                description_text = treeview.set(row_id, "description")
            except Exception:
                return
            if not str(description_text or "").strip():
                return
            pointer_x = event.x_root
            pointer_y = event.y_root
            def show_if_still_hovered():
                tip_state["pending"] = None
                if tip_state["row_id"] == row_id:
                    show_tooltip(description_text, pointer_x, pointer_y)
            tip_state["pending"] = treeview.after(450, show_if_still_hovered)

        def on_leave(_event=None):
            tip_state["row_id"] = None
            hide_tooltip()

        treeview.bind("<Motion>", on_motion)
        treeview.bind("<Leave>", on_leave)
        treeview.bind("<Button-1>", on_leave, add="+")
        treeview.bind("<Button-3>", on_leave, add="+")
        treeview.bind("<MouseWheel>", on_leave, add="+")
        treeview.bind("<Button-4>", on_leave, add="+")
        treeview.bind("<Button-5>", on_leave, add="+")

    # 右键菜单: 已安装列表 -> 更新插件 / 启用·停用 / 卸载 / npm 页面 / 复制包名;
    # 搜索列表 -> 对应网页 (npm / GitHub) 或复制包名
    def on_installed_right_click(event):
        """已安装列表右键: 更新插件 / 启用·停用 / 卸载 / 打开 npm 页面 / 复制包名。

        支持多选: 右键点在已选中的行上时保留原多选 (操作作用于全部选中项),
        点在未选中的行上则只选该行。启用/停用项按选中项当前状态动态出现:
        选中的里有已启用 → 显示「停用」; 有已停用 → 显示「启用」。"""
        row_id = installed_tree.identify_row(event.y)
        if not row_id:
            return
        clicked_package_name = installed_item_urls.get(row_id)
        if not clicked_package_name:
            return
        if row_id not in installed_tree.selection():
            installed_tree.selection_set(row_id)
        selected_states = [app.get_plugin_state(package_name, profile)
                           for package_name in _collect_selected_package_names()]
        context_menu = tk.Menu(top, tearoff=0)
        context_menu.add_command(label=i18n.t('plugin.menu_update'),
                                 command=on_update_from_context)
        if "disabled" in selected_states:
            context_menu.add_command(label=i18n.t('plugin.menu_enable'),
                                     command=lambda: on_toggle(True))
        if "enabled" in selected_states:
            context_menu.add_command(label=i18n.t('plugin.menu_disable'),
                                     command=lambda: on_toggle(False))
        context_menu.add_command(label=i18n.t('plugin.menu_remove'),
                                 command=on_remove)
        context_menu.add_separator()
        context_menu.add_command(
            label=i18n.t('plugin.menu_open_npm_page'),
            command=lambda: webbrowser.open(
                "https://www.npmjs.com/package/%s" % urllib.parse.quote(clicked_package_name)))
        context_menu.add_command(label=i18n.t('plugin.menu_copy_name'),
                                 command=lambda: root.clipboard_append(clicked_package_name))
        context_menu.tk_popup(event.x_root, event.y_root)

    installed_tree.bind("<Button-3>", on_installed_right_click)
    search_tree.bind("<Button-3>",
                     lambda event: on_plugin_right_click(search_tree,
                                                         search_item_urls, event))
    # 悬停完整描述气泡: 左右两个列表都挂上 (描述列常被列宽截断, 悬停看全文)
    # 在右键绑定之后挂: helper 内部用 add="+" 追加 Button-3 收起气泡, 不覆盖右键菜单
    attach_description_tooltip(installed_tree)
    attach_description_tooltip(search_tree)

    # 初始刷新已安装列表; 回车触发搜索
    refresh_installed()
    keyword_entry.bind("<Return>", lambda event: do_search())

    # 打开窗口即自动同步一次内置插件 (2026-08-27): 源码随绿色版更新后,
    # 打开插件管理即可把已装副本更新到最新, 无需单独更新按钮
    threading.Thread(target=auto_sync_bundled_on_open, daemon=True).start()


def run_gui():
    """以 tkinter 图形界面方式运行"""
    global _i18n_widgets, _i18n_stringvars
    try:
        import tkinter as tk
        from tkinter import ttk, messagebox, filedialog
    except ImportError:
        print("未找到 tkinter 支持, 请使用官方 python.org 安装的 Python。")
        print("无界面模式下请运行: python launcher.py --start")
        sys.exit(1)

    app = Launcher()
    is_busy = [False]   # 用列表包装, 闭包内可赋值

    # ---------- 单实例检测 (2026-08-16): 已有一个启动器时, 激活旧窗口并退出本实例 ----------
    # 放在创建主窗口之前, 避免重复起服务/重复初始化占用资源
    mutex_handle, is_new_instance = _acquire_single_instance()
    if not is_new_instance:
        # 已有实例在运行: 把旧窗口调到前台 (托盘隐藏态也一并恢复显示)
        if _activate_existing_launcher():
            if mutex_handle:
                ctypes.windll.kernel32.CloseHandle(mutex_handle)
            return   # 激活成功, 本实例直接退出, 不再创建窗口
        # 旧实例可能还在初始化(窗口未创建), 短等待后重试几次
        for _ in range(10):
            time.sleep(0.3)
            if _activate_existing_launcher():
                if mutex_handle:
                    ctypes.windll.kernel32.CloseHandle(mutex_handle)
                return
        # 互斥量存在但找不到窗口: 提示用户后退出
        root_tmp = tk.Tk()
        root_tmp.withdraw()
        messagebox.showwarning(
            i18n.t('single_instance.dialog_title'),
            i18n.t('single_instance.already_running'),
            parent=root_tmp)
        root_tmp.destroy()
        return
    # 本实例是第一个: 模块级持有互斥量句柄, 防止 GC 提前释放导致单实例失效
    global _SINGLE_INSTANCE_MUTEX_HANDLE
    _SINGLE_INSTANCE_MUTEX_HANDLE = mutex_handle

    root = tk.Tk()
    root.title(i18n.t('window.title'))
    # 恢复上次保存的主窗口尺寸 (2026-11-01); 数值非法时回退默认值,
    # 再统一夹到最小尺寸以下 (防止旧配置/手改配置把窗口压得太小)
    try:
        saved_launcher_width = int(app.config.get(
            "launcher_window_width", LAUNCHER_WINDOW_DEFAULT_WIDTH))
        saved_launcher_height = int(app.config.get(
            "launcher_window_height", LAUNCHER_WINDOW_DEFAULT_HEIGHT))
    except (TypeError, ValueError):
        saved_launcher_width = LAUNCHER_WINDOW_DEFAULT_WIDTH
        saved_launcher_height = LAUNCHER_WINDOW_DEFAULT_HEIGHT
    launcher_width = max(LAUNCHER_WINDOW_MIN_WIDTH, saved_launcher_width)
    launcher_height = max(LAUNCHER_WINDOW_MIN_HEIGHT, saved_launcher_height)
    root.geometry("%dx%d" % (launcher_width, launcher_height))
    root.minsize(LAUNCHER_WINDOW_MIN_WIDTH, LAUNCHER_WINDOW_MIN_HEIGHT)

    # ---------- messagebox 统一包装 (2026-09-25) ----------
    # 本函数内后续所有 messagebox.xxx 调用改走包装对象: 弹原生模态框前先确保主窗口
    # 可见。原因见 _RestoringMessagebox / _register_modal_dialog 的说明 —— 主窗口
    # 最小化时弹出(或已存在)的模态框会被 Windows 随 owner 一起隐藏, 但输入已被
    # 抓走, 表现为「点任务栏图标看不到界面, 像卡死」。
    # 注意: 上面单实例检测分支里的那次 showwarning 用的是原生 messagebox, 那时
    # root 还没创建, 且它显式传了 parent=root_tmp, 不受此处替换影响。
    messagebox = _RestoringMessagebox(messagebox, root)

    # ---------- 窗口图标 (2026-08-16): 自定义 DSH 绿色小鲸鱼图标, 缺失时静默降级 ----------
    icon_path = get_icon_path()
    if icon_path:
        try:
            root.iconbitmap(icon_path)
        except Exception:
            pass   # 图标加载失败不影响主功能, 保持系统默认图标

    # ---------- 日志回调 ----------
    def append_log(line):
        """把日志追加到文本框 (跨线程安全)"""
        def do_append():
            log_text.configure(state="normal")
            log_text.insert("end", line + "\n")
            log_text.see("end")
            log_text.configure(state="disabled")
        root.after(0, do_append)
    app.on_log = append_log
    app._ensure_ui_beacon_server()   # 提前启动心跳服务, 使已打开页面的上报能持续被记录

    # ---------- 状态检查函数 ----------
    def check_environment_ready():
        """检查环境是否已就绪 (Node + dsh 已安装)"""
        return (app.find_node_exe() is not None) and app.dsh_installed()

    # ---------- 绿色版更新后的内置插件自动同步 (2026-08-27 引入, 2026-10-27 增强) ----------
    # 触发条件见 Launcher.bundled_sync_pending(): ①更新流程退出前写的标记
    # (mark_bundled_plugin_sync_pending) ②本体版本号变化 —— 手动解压覆盖更新的用户
    # 没有标记, 靠版本号发现。
    # 结果只写启动器日志, 不弹窗 (2026-10-27 用户要求: "放日志里写就好了"): 每个插件的
    # 处理明细与结尾汇总行都由 run_post_update_bundled_sync() 自己写进日志,
    # GUI 这层只负责同步期间置忙、结束后恢复按钮。
    def _safe_after(callback):
        """跨线程回主线程执行; 窗口已销毁时静默忽略 (关启动器时同步线程可能仍在跑)"""
        try:
            root.after(0, callback)
        except Exception:
            pass

    def sync_bundled_after_green_update():
        """后台线程: 启动时自动同步一次内置插件 (结果写日志, 不弹窗)。
        环境未就绪 (还没装 Node/dsh) 时不同步也不记录版本号, 留到下次启动自动重试。"""
        try:
            pending, _previous_version = app.bundled_sync_pending()
            if not pending:
                return
            if not check_environment_ready():
                app.log("[提示] 绿色版已更新, 但环境尚未就绪 (缺 Node/dsh), "
                        "内置插件同步将在下次启动时自动重试")
                return
            is_busy[0] = True
            _safe_after(refresh_status)
            app.run_post_update_bundled_sync()
        except Exception as error:
            app.log("[警告] 绿色版更新后的内置插件自动同步失败: %s" % error)
        finally:
            is_busy[0] = False
            _safe_after(refresh_status)

    def python_ok():
        """内置便携 Python 是否就绪 (供 start.bat 脚本版使用; 缺失不影响 dsh 服务)"""
        return app.find_python_exe() is not None

    def refresh_status():
        """刷新状态显示 + 按钮状态"""
        server_running = app.is_server_running()
        env_ready = check_environment_ready()

        # 更新状态指示灯 (绿/黄/红/灰)。2026-08-17 新增"内置 Python 缺失"红色态:
        # 此前 Node/dsh 就绪时 detail 里的 "Python: ✓" 是硬编码的, Python 实际没装
        # 也显示勾选, 且在"装环境"时 Python 失败还会被报成"安装完成", 误导用户。
        if server_running:
            status_indicator.itemconfig(dot, fill="#22c55e")   # 绿色
            status_text.set(i18n.t('status.server_running'))
            detail_text.set(i18n.t('status.port', port=app.config.get("dsh_port", 3080)))
        elif env_ready:
            if python_ok():
                status_indicator.itemconfig(dot, fill="#f59e0b")   # 黄色
                status_text.set(i18n.t('status.env_ready'))
                detail_text.set(i18n.t('status.node_dsh_python_ready'))
            else:
                status_indicator.itemconfig(dot, fill="#dc2626")   # 红色: 内置 Python 缺失
                status_text.set(i18n.t('status.env_ready_python_missing'))
                detail_text.set(i18n.t('status.python_missing_hint'))
        else:
            status_indicator.itemconfig(dot, fill="#999999")   # 灰色
            status_text.set(i18n.t('status.env_not_ready'))
            detail_text.set(i18n.t('status.install_hint'))

        # 更新按钮状态
        install_btn.config(state="normal" if not server_running and not is_busy[0] else "disabled")
        start_btn.config(state="normal" if env_ready and not server_running and not is_busy[0] else "disabled")
        stop_btn.config(state="normal" if server_running and not is_busy[0] else "disabled")
        update_btn.config(state="normal" if not server_running and not is_busy[0] else "disabled")
        green_update_btn.config(state="normal" if not server_running and not is_busy[0] else "disabled")
        purge_btn.config(state="normal" if not server_running and not is_busy[0] else "disabled")

    # ---------- 状态栏 (顶部) ----------
    status_frame = ttk.Frame(root)
    status_frame.pack(fill="x", padx=14, pady=(12, 0))

    # 状态指示灯 (Canvas 画圆)
    status_indicator = tk.Canvas(status_frame, width=18, height=18, highlightthickness=0)
    status_indicator.pack(side="left", padx=(0, 6))
    dot = status_indicator.create_oval(3, 3, 15, 15, fill="#999999", outline="")

    status_text = tk.StringVar(value=i18n.t('status.ready'))
    _i18n_stringvars.append((status_text, 'status.ready', None))
    ttk.Label(status_frame, textvariable=status_text,
              font=("Microsoft YaHei", 12, "bold")).pack(side="left")

    detail_text = tk.StringVar(value="")
    ttk.Label(status_frame, textvariable=detail_text,
              font=("Microsoft YaHei", 9), foreground="#666666").pack(side="left", padx=(12, 0))

    # ---------- 关于入口 (右上角) ----------
    # 弹窗实现已抽为模块级 _show_about_dialog (2026-09-23, 原为闭包嵌套函数)
    about_btn = ttk.Button(status_frame, text=i18n.t('buttons.about'),
                           command=lambda: _show_about_dialog(root, tk, ttk))
    _i18n_widgets.append((about_btn, 'text', 'buttons.about'))
    about_btn.pack(side="right", padx=(10, 0))

    # ---------- 语言切换按钮组 (右上角: 中文 / EN, 使用中亮起, 未使用暗色) ----------
    lang_btn_frame = ttk.Frame(status_frame)
    lang_btn_frame.pack(side="right", padx=(10, 0))

    # 激活态 (当前使用的语言): 深绿背景 + 白字
    LANG_ACTIVE_BG = "#2e7d32"
    LANG_ACTIVE_FG = "#ffffff"
    LANG_ACTIVE_BORDER = "#1b5e20"
    # 非激活态: 浅灰背景 + 深灰字
    LANG_INACTIVE_BG = "#f0f0f0"
    LANG_INACTIVE_FG = "#777777"
    LANG_INACTIVE_BORDER = "#cccccc"

    zh_lang_btn = tk.Button(
        lang_btn_frame, text="中文", width=4, bd=1,
        relief="solid", cursor="hand2",
        activebackground=LANG_ACTIVE_BG, activeforeground=LANG_ACTIVE_FG)
    en_lang_btn = tk.Button(
        lang_btn_frame, text="EN", width=3, bd=1,
        relief="solid", cursor="hand2",
        activebackground=LANG_ACTIVE_BG, activeforeground=LANG_ACTIVE_FG)

    def refresh_lang_buttons():
        """根据当前语言刷新两个按钮的样式 (激活态 vs 非激活态)"""
        current = i18n.translator.current_lang
        if current == 'zh':
            zh_lang_btn.config(bg=LANG_ACTIVE_BG, fg=LANG_ACTIVE_FG,
                               highlightbackground=LANG_ACTIVE_BORDER)
            en_lang_btn.config(bg=LANG_INACTIVE_BG, fg=LANG_INACTIVE_FG,
                               highlightbackground=LANG_INACTIVE_BORDER)
        else:
            zh_lang_btn.config(bg=LANG_INACTIVE_BG, fg=LANG_INACTIVE_FG,
                               highlightbackground=LANG_INACTIVE_BORDER)
            en_lang_btn.config(bg=LANG_ACTIVE_BG, fg=LANG_ACTIVE_FG,
                               highlightbackground=LANG_ACTIVE_BORDER)

    def set_lang_and_refresh(new_lang):
        """切换语言 + 保存 + 刷新按钮样式 + 刷新所有文本"""
        if i18n.translator.current_lang == new_lang:
            return  # 已经是这个语言, 不重复操作
        i18n.translator.switch(new_lang)
        app.config['language'] = new_lang
        app.save_config()
        refresh_lang_buttons()
        refresh_all_text()

    zh_lang_btn.config(command=lambda: set_lang_and_refresh('zh'))
    en_lang_btn.config(command=lambda: set_lang_and_refresh('en'))

    en_lang_btn.pack(side="left")
    zh_lang_btn.pack(side="left")
    refresh_lang_buttons()  # 初始态刷新

    def refresh_all_text():
        """语言切换时刷新所有界面控件文本 (主窗口, 已打开的子窗口不自动刷新, 需关闭重开)"""
        # 1. 刷新窗口标题
        root.title(i18n.t('window.title'))
        # 2. 刷新 StringVar
        for sv, key, _ in _i18n_stringvars:
            sv.set(i18n.t(key))
        # 3. 刷新静态控件 (Button/Label/LabelFrame 等)
        for widget, attr, key in _i18n_widgets:
            if attr == 'text' and key is not None:
                try:
                    widget.config(text=i18n.t(key))
                except Exception:
                    pass
            elif attr == 'labelframe_text' and key is not None:
                try:
                    widget.config(text=i18n.t(key))
                except Exception:
                    pass
        # 4. 刷新所有带 _i18n_internal 属性的 Combobox (更新 values 和显示值)
        for widget, attr, key in _i18n_widgets:
            if hasattr(widget, '_i18n_internal') and hasattr(widget, '_i18n_values_keys'):
                try:
                    widget['values'] = [i18n.t(k) for k in widget._i18n_values_keys]
                    internal = widget._i18n_internal
                    key_map = getattr(widget, '_i18n_key_map', {})
                    if internal in key_map:
                        widget.set(i18n.t(key_map[internal]))
                except Exception:
                    pass
        # 5. 刷新 auth_warning_label (动态计算, 直接调已有回调)
        try:
            _refresh_auth_warning()
        except Exception:
            pass

    i18n.translator.on_change(refresh_all_text)

    # ---------- 最小化: 任务栏 + 托盘图标都保持常驻 (2026-08-16) ----------
    # 设计说明: 旧逻辑是"最小化 → 隐藏窗口进托盘; 恢复 → 移除托盘图标",
    # 导致最小化后任务栏消失、展开后托盘消失, 用户容易误以为程序退出了。
    # 现在改为: 最小化只把窗口缩到任务栏 (任务栏图标保留), 托盘图标从启动
    # 就常驻不消失; 点任务栏或托盘图标都能恢复窗口, 双入口始终可见。
    def minimize_to_tray():
        """点击最小化按钮时: 根据 config.show_taskbar_on_minimize 决定行为。

        - True (默认): iconify → 保留任务栏图标, 托盘图标也保留 (双入口)
        - False:       withdraw → 完全隐藏窗口, 任务栏图标消失, 仅托盘图标可见
        服务进程始终运行, 不受此开关影响。桌面窗口图标独立存在, 也不受此开关影响。
        """
        tray_icon.add()   # 幂等: 已常驻则直接返回 True
        show_taskbar = bool(app.config.get("show_taskbar_on_minimize", True))
        if show_taskbar:
            root.iconify()    # 最小化到任务栏, 保留任务栏图标
        else:
            root.withdraw()   # 完全隐藏, 任务栏图标消失; 托盘图标仍保留作为唯一入口

    def show_launcher_window():
        """把启动器主窗口显示并推到最上层可见。

        托盘菜单「显示启动器」和托盘左键在服务未运行时的默认行为都走这里。
        先恢复/显示窗口并 lift/focus，再用短暂 topmost + Win32 置前兜底，
        避免窗口被其他程序遮挡或停在任务栏后面。
        """
        root.deiconify()
        root.lift()
        root.focus_force()
        try:
            root.attributes("-topmost", True)
            root.update_idletasks()
            root.after(200, lambda: root.attributes("-topmost", False))
        except Exception:
            pass
        try:
            _activate_existing_launcher(root.title())
        except Exception:
            pass
        if _ACTIVE_MODAL_DIALOGS:
            _reshow_active_modal_dialogs()

    def restore_from_tray():
        """托盘左键(2026-09-10, 2026-12-31 优化):
        先判断 dsh 服务是否在运行:
          - 服务运行中: 先检测是否已经打开着桌面窗口或浏览器 DSH 页面, 找到就直接
            置前复用, 不再必定新建页签/重复拉起桌面壳;
          - 服务未运行: 不再打开不可用的网页，直接显示启动器主窗口并推到最上层可见。
        有模态对话框等待操作时优先恢复启动器与对话框。
        """
        # (2026-09-25) 有模态对话框正等用户操作时, 必须先把它抬回最前再返回:
        # 此时去开桌面/网页窗口会跟对话框的 grab 抢焦点, 用户会以为界面卡死;
        # 而且最小化期间对话框已被 Windows 隐藏, 需要一并显式恢复。
        if _ACTIVE_MODAL_DIALOGS:
            show_launcher_window()
            return
        if app.is_server_running():
            try:
                focused_kind = app._focus_existing_ui_window()
                if focused_kind is not None:
                    return   # 已聚焦桌面窗口或已打开的浏览器 DSH 页面
                if app._desktop_shell_alive():
                    # 桌面壳进程在但等待后仍找不到窗口: 不重复拉起第二个桌面壳,
                    # 回到启动器让用户查看状态。
                    show_launcher_window()
                    return
                if app.ui_is_open():
                    url = app._web_auth_url("http://127.0.0.1:%d"
                                            % int(app.config.get("dsh_port", 3080)))
                    webbrowser.open(url)   # 兜底: 心跳在线但未识别到窗口时按原方式打开
                    return
            except Exception:
                pass
        # 服务未运行，或运行中但没有可呼出的界面窗口 → 恢复启动器主窗口并置顶
        show_launcher_window()

    class _NoTray:
        """系统托盘初始化失败时的安全替身: 所有操作均为空操作, 不干扰窗口行为"""

        def add(self):
            return False

        def remove(self):
            return None

        def poll(self):
            return None

        def set_menu_builder(self, builder):
            return None

        def dispose(self):
            return None

    try:
        tray_icon = SysTrayIcon(
            tk_root=root,
            on_click_restore=restore_from_tray,
            on_minimize=minimize_to_tray,
            tooltip=i18n.t('tray.tooltip'),
        )
        # 启动即添加托盘图标并常驻 (2026-08-16): 无论是否最小化, 托盘图标都显示,
        # 避免"展开后托盘消失"让用户误以为程序退出了。add() 幂等且失败不抛异常,
        # 若启动时添加失败, 最小化时会再次尝试。
        if tray_icon.add():
            append_log(i18n.t('tray.log_initialized'))
    except Exception as error:
        # 托盘初始化失败 (如窗口环境异常) 时降级: 退回普通最小化, 不拖垮整个 GUI
        tray_icon = _NoTray()
        append_log(i18n.t('tray.log_init_failed', error=error))

    # ---------- 按钮区 ----------
    button_frame = ttk.Frame(root)
    button_frame.pack(fill="x", padx=14, pady=10)

    def set_busy(busy):
        """设置忙碌状态, 禁用/启用按钮"""
        is_busy[0] = busy
        # 忙碌时所有操作按钮都禁用, 仅刷新状态可用
        for btn in (install_btn, start_btn, stop_btn, update_btn,
                    green_update_btn, purge_btn):
            btn.config(state="disabled" if busy else "normal")
        if not busy:
            refresh_status()   # 恢复后重新刷新按钮状态

    def on_install():
        """安装环境 (Node + dsh, 含内置 Python)"""
        if is_busy[0]:
            return
        sync_gui(silent=True)   # 安装/下载前也按界面当前填入值落盘 (含镜像源), 所见即所得
        set_busy(True)
        status_text.set(i18n.t('status.installing'))
        status_indicator.itemconfig(dot, fill="#f59e0b")   # 黄色闪烁
        append_log("--- 开始安装环境 ---")
        def worker():
            try:
                python_ok = app.prepare_all()
                def finish(python_ok_value):
                    if python_ok_value:
                        append_log("--- 环境安装完成 ---")
                    else:
                        # 明确提示 Python 失败, 不再假装"全部装好" (2026-08-17)
                        append_log("--- 环境安装完成, 但内置 Python 下载失败 ---")
                        messagebox.showwarning(
                            i18n.t('install.python_fail_title'),
                            i18n.t('install.python_fail_detail'))
                root.after(0, lambda: finish(python_ok))
            except Exception as error:
                root.after(0, lambda: messagebox.showerror(i18n.t('install.fail_title'), str(error)))
            finally:
                root.after(0, lambda: set_busy(False))
        threading.Thread(target=worker, daemon=True).start()

    def on_start():
        """启动服务

        「所见即所得」: 用户可能改了网络/常规设置却没点「保存设置」就直接启动,
        这里启动前把界面当前填入的全部设置同步进 config 并落盘 (静默, 不弹框),
        保证界面上显示的值就是实际绑定的值 (端口/绑定/受信任主机/镜像/打开方式等)。
        """
        if is_busy[0]:
            return
        sync_gui(silent=True)   # 端口非法仅警告不阻断, 沿用旧端口
        set_busy(True)
        status_text.set(i18n.t('status.starting'))
        status_indicator.itemconfig(dot, fill="#f59e0b")
        def worker():
            try:
                ok = app.start_server(open_browser=bool(app.config.get("auto_open_browser", True)))
                if not ok:
                    root.after(0, lambda: append_log("启动失败, 请查看日志"))
            except Exception as error:
                root.after(0, lambda: messagebox.showerror(i18n.t('start.fail_title'), str(error)))
            finally:
                root.after(0, lambda: set_busy(False))
        threading.Thread(target=worker, daemon=True).start()

    def on_stop():
        """停止服务"""
        if is_busy[0]:
            return
        set_busy(True)
        status_text.set(i18n.t('status.stopping'))
        status_indicator.itemconfig(dot, fill="#f59e0b")
        def worker():
            try:
                app.stop_server()
            except Exception as error:
                root.after(0, lambda: messagebox.showerror(i18n.t('stop.fail_title'), str(error)))
            finally:
                root.after(0, lambda: set_busy(False))
        threading.Thread(target=worker, daemon=True).start()

    def on_purge():
        """会话管理: 弹出可视化列表, 支持勾选(全选/单选)后选择「恢复(取消归档)」或「永久删除」"""
        if is_busy[0]:
            return
        if app.is_server_running():
            messagebox.showwarning(i18n.t('purge.title_short'), i18n.t('purge.hint_server_running'))
            return
        open_purge_dialog()

    def open_purge_dialog():
        """可视化会话列表窗口: 显示标题/工作区/状态, 支持勾选(全选/单选)后
        选择「恢复(取消归档)」或「永久删除」。"""
        top = tk.Toplevel(root)
        top.title(i18n.t('purge.title'))
        top.geometry("920x540")
        top.minsize(720, 380)
        top.transient(root)
        _register_modal_dialog(root, top)   # 2026-09-25: 弹框前恢复主窗口 + 保证对话框可见

        # 数据: 所有会话列表, 勾选字典 {id: True}
        all_items = []          # list of dict
        checked = {}            # {id: True}

        # 容器框架
        main_frame = ttk.Frame(top)
        main_frame.pack(fill="both", expand=True, padx=8, pady=(8, 4))

        # 带滚动条的 Treeview
        tree_frame = ttk.Frame(main_frame)
        tree_frame.pack(fill="both", expand=True)
        tree_scrollbar = ttk.Scrollbar(tree_frame, orient="vertical")
        tree_scrollbar.pack(side="right", fill="y")

        tree = ttk.Treeview(tree_frame,
                            columns=("check", "title", "workspace", "status", "log"),
                            show="headings", selectmode="none",
                            yscrollcommand=tree_scrollbar.set)
        tree_scrollbar.config(command=tree.yview)
        tree.heading("check", text=i18n.t('purge.check_col'))
        tree.column("check", width=40, anchor="center")
        tree.heading("title", text=i18n.t('purge.title_col'))
        tree.column("title", width=260)
        tree.heading("workspace", text=i18n.t('purge.workspace_col'))
        tree.column("workspace", width=280)
        tree.heading("status", text=i18n.t('purge.status_col'))
        tree.column("status", width=70, anchor="center")
        tree.heading("log", text=i18n.t('purge.log_col'))
        tree.column("log", width=50, anchor="center")
        tree.pack(fill="both", expand=True)

        # 点击行切换勾选
        def on_row_click(event):
            item_id = tree.identify_row(event.y)
            if not item_id:
                return
            if item_id == "__all__":
                toggle_all()
                return
            if item_id == "__none__":
                return
            # 切换勾选
            checked[item_id] = not checked.get(item_id)
            update_check_display()

        tree.bind("<ButtonRelease-1>", on_row_click)

        # 更新勾选显示
        def update_check_display():
            for child in tree.get_children():
                if child == "__all__":
                    all_checked = all(checked.get(s["id"], False) for s in all_items) if all_items else False
                    tree.set(child, "check", "☑" if all_checked else "☐")
                else:
                    tree.set(child, "check", "☑" if checked.get(child) else "☐")
            # 更新选中计数
            selected_count = sum(1 for v in checked.values() if v)
            if selected_count > 0:
                delete_btn.config(text=i18n.t('purge.delete_selected_count', count=selected_count))
            else:
                delete_btn.config(text=i18n.t('purge.delete_selected'))
            # 更新已归档选中计数 (供恢复按钮显示, 只有已归档的才可恢复)
            archived_selected = sum(1 for sid, value in checked.items()
                                    if value and any(rec["id"] == sid and rec["archived"]
                                                     for rec in all_items))
            if archived_selected > 0:
                restore_btn.config(text=i18n.t('purge.restore_selected_count', count=archived_selected))
            else:
                restore_btn.config(text=i18n.t('purge.restore_selected'))
            # 更新全选/全不选按钮文字
            all_checked = all(checked.get(s["id"], False) for s in all_items) if all_items else False
            if all_items:
                toggle_all_btn.config(text=i18n.t('purge.select_none') if all_checked else i18n.t('purge.select_all'))

        def toggle_all():
            if not all_items:
                return
            all_checked = all(checked.get(s["id"], False) for s in all_items)
            for s in all_items:
                checked[s["id"]] = not all_checked
            update_check_display()

        # 加载数据
        def refresh():
            nonlocal all_items, checked
            tree.delete(*tree.get_children())
            checked = {}
            try:
                all_items = app.list_sessions()
            except Exception as error:
                messagebox.showerror(i18n.t('purge.read_error_title'), str(error), parent=top)
                count_label.config(text=i18n.t('purge.read_failed'))
                all_items = []
                return
            if not all_items:
                tree.insert("", "end", iid="__none__",
                            values=("", i18n.t('purge.no_sessions'), "", "", ""))
            else:
                # 全选/全不选行
                tree.insert("", "end", iid="__all__",
                            values=(i18n.t('purge.check_col'), i18n.t('purge.select_all_label'), i18n.t('purge.total_count', count=len(all_items)), "", ""),
                            tags=("all_row",))
                # 会话行
                for rec in all_items:
                    if rec["archived"]:
                        status_text = i18n.t('purge.status_archived')
                    elif rec.get("orphan"):
                        status_text = i18n.t('purge.status_orphan')
                    else:
                        status_text = i18n.t('purge.status_normal')
                    tree.insert("", "end", iid=rec["id"], values=(
                        "☐",
                        rec["title"] or i18n.t('purge.untitled'),
                        rec["workspace"] or i18n.t('purge.no_workspace'),
                        status_text,
                        i18n.t('purge.has_log_yes') if rec["hasLog"] else i18n.t('purge.has_log_no'),
                    ))
            # 幻影(缓存残留)会话: 单独计数提示, 让用户知道这些是历史残留、可勾选删除
            orphan_count = sum(1 for rec in all_items if rec.get("orphan"))
            if orphan_count > 0:
                count_label.config(text=i18n.t('purge.total_count_orphan', count=len(all_items), orphan=orphan_count))
            else:
                count_label.config(text=i18n.t('purge.total_count', count=len(all_items)))
            update_check_display()

        # 删除选中
        def on_delete():
            selected_ids = [sid for sid, v in checked.items() if v]
            if not selected_ids:
                messagebox.showinfo(i18n.t('purge.delete_title'), i18n.t('purge.delete_select_first'), parent=top)
                return
            preview = "\n".join(selected_ids[:8]) + ("\n…" if len(selected_ids) > 8 else "")
            if not messagebox.askyesno(
                    i18n.t('purge.delete_title'),
                    i18n.t('purge.delete_confirm', count=len(selected_ids), preview=preview),
                    parent=top):
                return
            delete_btn.config(state="disabled")
            restore_btn.config(state="disabled")
            toggle_all_btn.config(state="disabled")
            refresh_btn.config(state="disabled")
            failed = []
            try:
                for sid in selected_ids:
                    try:
                        ok = app.purge_session(sid)
                        if not ok:
                            failed.append(sid)
                    except Exception as error:
                        failed.append(sid)
                        append_log("删除会话 %s 失败: %s" % (sid, error))
                refresh()
                if failed:
                    messagebox.showwarning(i18n.t('purge.delete_done_title'), i18n.t('purge.delete_partial_done', success=len(selected_ids) - len(failed), fail=len(failed)), parent=top)
                else:
                    messagebox.showinfo(i18n.t('purge.delete_done_title'), i18n.t('purge.delete_all_done', count=len(selected_ids)), parent=top)
            except Exception as error:
                messagebox.showerror(i18n.t('purge.delete_fail'), str(error), parent=top)
            finally:
                delete_btn.config(state="normal")
                restore_btn.config(state="normal")
                toggle_all_btn.config(state="normal")
                refresh_btn.config(state="normal")

        # 恢复选中 (取消归档): 只处理勾选且已归档的会话
        def on_restore():
            archived_by_id = {rec["id"] for rec in all_items if rec["archived"]}
            selected_ids = [sid for sid, value in checked.items()
                            if value and sid in archived_by_id]
            if not selected_ids:
                messagebox.showinfo(i18n.t('purge.restore_title'), i18n.t('purge.restore_select_first'), parent=top)
                return
            preview = "\n".join(selected_ids[:8]) + ("\n…" if len(selected_ids) > 8 else "")
            if not messagebox.askyesno(
                    i18n.t('purge.restore_title'),
                    i18n.t('purge.restore_confirm', count=len(selected_ids), preview=preview),
                    parent=top):
                return
            delete_btn.config(state="disabled")
            restore_btn.config(state="disabled")
            toggle_all_btn.config(state="disabled")
            refresh_btn.config(state="disabled")
            failed = []
            try:
                for sid in selected_ids:
                    try:
                        ok = app.restore_session(sid)
                        if not ok:
                            failed.append(sid)
                    except Exception as error:
                        failed.append(sid)
                        append_log("恢复会话 %s 失败: %s" % (sid, error))
                refresh()
                if failed:
                    messagebox.showwarning(i18n.t('purge.restore_done_title'), i18n.t('purge.restore_partial_done', success=len(selected_ids) - len(failed), fail=len(failed)), parent=top)
                else:
                    messagebox.showinfo(i18n.t('purge.restore_done_title'), i18n.t('purge.restore_all_done', count=len(selected_ids)), parent=top)
            except Exception as error:
                messagebox.showerror(i18n.t('purge.restore_fail'), str(error), parent=top)
            finally:
                delete_btn.config(state="normal")
                restore_btn.config(state="normal")
                toggle_all_btn.config(state="normal")
                refresh_btn.config(state="normal")

        # 底部按钮栏
        bottom = ttk.Frame(top)
        bottom.pack(fill="x", padx=8, pady=(0, 8))
        count_label = ttk.Label(bottom, text="")
        count_label.pack(side="left")
        _iw_6335 = ttk.Label(bottom, text=i18n.t('purge.need_stop_hint'),                   foreground="#a04040")
        _iw_6335.pack(side="left", padx=(10, 0))
        _i18n_widgets.append((_iw_6335, 'text', 'purge.need_stop_hint'))
        toggle_all_btn = ttk.Button(bottom, text=i18n.t('purge.select_all'), command=toggle_all)
        _i18n_widgets.append((toggle_all_btn, 'text', 'purge.select_all'))
        toggle_all_btn.pack(side="right", padx=(6, 0))
        close_btn = ttk.Button(bottom, text=i18n.t('purge.close'), command=top.destroy)
        _i18n_widgets.append((close_btn, 'text', 'purge.close'))
        close_btn.pack(side="right", padx=(6, 0))
        refresh_btn = ttk.Button(bottom, text=i18n.t('purge.refresh'), command=refresh)
        _i18n_widgets.append((refresh_btn, 'text', 'purge.refresh'))
        refresh_btn.pack(side="right", padx=(6, 0))
        delete_btn = ttk.Button(bottom, text=i18n.t('purge.delete_selected'), command=on_delete)
        _i18n_widgets.append((delete_btn, 'text', 'purge.delete_selected'))
        delete_btn.pack(side="right", padx=(6, 0))
        restore_btn = ttk.Button(bottom, text=i18n.t('purge.restore_selected'), command=on_restore)
        _i18n_widgets.append((restore_btn, 'text', 'purge.restore_selected'))
        restore_btn.pack(side="right", padx=(6, 0))

        # 初始加载
        refresh()

    def on_open(method):
        """手动按指定方式打开 dsh 界面 (必定打开, 不受单页面去重拦截)。
        method: "desktop"=独立桌面窗口(WebView2壳) / "browser"=系统浏览器。"""
        app.open_ui(force=True, method=method)

    def on_check_update():
        """检查 dsh 是否有新版本, 有则弹窗让用户选择 更新 / 不更新"""
        if is_busy[0]:
            return
        # 环境未就绪时先提示 (查询需要便携 Node + 已安装 dsh)
        if not app.dsh_installed():
            messagebox.showinfo(i18n.t('check_update.title'), i18n.t('check_update.no_dsh'))
            return
        set_busy(True)
        status_text.set(i18n.t('status.checking_update'))
        status_indicator.itemconfig(dot, fill="#f59e0b")
        append_log("--- 开始检查 dsh 更新 ---")
        def worker():
            try:
                current_version = app.dsh_version()
                # 动态检测所有标签 (不再写死 latest/next 两个):
                # ① npm dist-tags (稳定版/预发布)  ② GitHub Releases 全部 tag
                tags = app.dsh_dist_tags()
                npm_versions = app.dsh_npm_versions()
                github_releases = app.dsh_github_releases()
                if tags is None and github_releases is None:
                    root.after(0, lambda: messagebox.showerror(
                        i18n.t('check_update.fetch_fail_title'),
                        i18n.t('check_update.fetch_fail_detail')))
                    return
                # 设计原则: 不按"新旧"过滤候选, 让用户自己选
                # - 用户可能想降级 / 切换通道 / 锁定某个已知稳定版本
                # - npm dist-tag 的 latest / next 是两条独立通道, 不该混在一起比
                candidates = []
                seen = set()
                def add_candidate(version, channel, tag_label, installable,
                                  published_at="", body="", tag_name=""):
                    if not version or version in seen:
                        return
                    seen.add(version)
                    is_current = (version == current_version)
                    candidates.append({
                        "version": version,
                        "channel": channel,          # stable / prerelease / history
                        "tag_label": tag_label,
                        "installable": installable,
                        "published_at": published_at,
                        "tag_name": tag_name,
                        "body": body,
                        "is_current": is_current,
                    })
                # 1) npm dist-tags: 官方定义的两条独立通道 (带发布时间)
                #    latest = 稳定正式版通道    next = 预发布/rc/alpha 通道
                if tags:
                    latest_info = tags.get("latest") or {}
                    next_info = tags.get("next") or {}
                    add_candidate(latest_info.get("version"), "stable",
                                  i18n.t('check_update.npm_latest'), True,
                                  latest_info.get("published_at", ""))
                    add_candidate(next_info.get("version"), "prerelease",
                                  i18n.t('check_update.npm_next'), True,
                                  next_info.get("published_at", ""))
                # 2) GitHub Releases 全部 tag: 历史版本, 是否可安装看 npm 有没有发
                #    发布时间优先用 npm 的 (更准, 是实际 publish 时间), 没发过才用 GitHub tag 时间
                if github_releases:
                    for item in github_releases:
                        version = item["version"]
                        installable = (npm_versions is not None
                                       and version in npm_versions)
                        channel = "prerelease" if item["prerelease"] else "history"
                        source_label = (i18n.t('check_update.github_prerelease')
                                        if item["prerelease"]
                                        else i18n.t('check_update.github_release'))
                        # 发布时间: npm 可安装版本 → npm time (更准); 否则 → GitHub tag 时间
                        npm_publish_at = (npm_versions.get(version, "")
                                          if npm_versions is not None else "")
                        published = npm_publish_at or item["published_at"]
                        add_candidate(version, channel, source_label,
                                      installable, published,
                                      item["body"], item["tag_name"])
                # 3) npm 全量版本兜底 (2026-12-09): 镜像源的 dist-tags 经常滞后
                #    (实测 npmmirror 的 next 仍指向旧的 0.2.2-rc.5, 而 npm 上已发布
                #    0.2.3-alpha.4), GitHub Releases 又可能整体拉取失败 (IncompleteRead)。
                #    两条通道都覆盖不到时, 用户看到的只有当前稳定版, 误以为"没有新版本"。
                #    这里用 npm 已发布版本列表补齐: 只补比现有候选都新的版本,
                #    不会把几十个历史版本全塞进列表; 通道按版本号是否带预发布后缀判断。
                if npm_versions and candidates:
                    known_max_tuple = None
                    for candidate in candidates:
                        candidate_tuple = app._green_version_tuple(candidate["version"])
                        if known_max_tuple is None or candidate_tuple > known_max_tuple:
                            known_max_tuple = candidate_tuple
                    newer_versions = []
                    for version_key in npm_versions.keys():
                        version_tuple = app._green_version_tuple(version_key)
                        if known_max_tuple is not None and version_tuple <= known_max_tuple:
                            continue
                        newer_versions.append((version_tuple, version_key))
                    # 版本从新到旧补入 (排序在下面统一再做一次, 这里保证稳定顺序)
                    newer_versions.sort(reverse=True)
                    for _version_tuple, version_key in newer_versions:
                        channel = ("prerelease" if "-" in version_key else "stable")
                        seen_count_before = len(seen)
                        add_candidate(version_key, channel,
                                      i18n.t('check_update.npm_published'), True,
                                      npm_versions.get(version_key, ""))
                        if len(seen) > seen_count_before:
                            app.log("npm 版本列表补充候选: %s (dist-tag 滞后)" % version_key)

                # 排序: 先按通道 (stable → prerelease → history), 通道内按版本从新到旧
                channel_order = {"stable": 0, "prerelease": 1, "history": 2}
                candidates.sort(key=lambda c: (
                    channel_order.get(c["channel"], 99),
                    tuple(-num for num in app._green_version_tuple(c["version"]))))

                if not candidates:
                    root.after(0, lambda: messagebox.showinfo(
                        i18n.t('check_update.fetch_fail_title'),
                        i18n.t('check_update.no_candidate')))
                else:
                    root.after(0, lambda: ask_update(current_version, candidates))
            finally:
                root.after(0, lambda: set_busy(False))
        threading.Thread(target=worker, daemon=True).start()

    def on_cleanup_update():
        """清空「清理更新缓存」按钮覆盖的本地缓存: 更新暂存 + npm/pnpm/pip 下载缓存
        注: 文件删除可能涉及大目录递归, 用后台线程异步执行避免 UI 冻结"""
        if is_busy[0]:
            return
        choose = messagebox.askyesno(
            i18n.t('cleanup.update_confirm_title'),
            i18n.t('cleanup.update_confirm_detail'),
            icon="warning")
        if not choose:
            append_log(i18n.t('cleanup.cancelled_update'))
            return
        set_busy(True)
        def worker():
            try:
                removed_count = app.cleanup_update_files()
                root.after(0, lambda: messagebox.showinfo(
                    i18n.t('cleanup.update_done_title'),
                    i18n.t('cleanup.update_done_detail', count=removed_count)))
                root.after(0, lambda: append_log(
                    "已清理本地缓存 (更新暂存/npm/pnpm/pip), 删除 %d 项" % removed_count))
            except Exception as error:
                root.after(0, lambda: messagebox.showerror(
                    i18n.t('cleanup.update_done_title'),
                    "清理更新缓存目录失败: %s" % error))
            finally:
                root.after(0, lambda: set_busy(False))
        threading.Thread(target=worker, daemon=True).start()

    def on_cleanup_backup():
        """清空统一备份目录 (runtime/backup) 与旧版散落的 dsh-backup-* 目录
        注: 备份目录可能很大 (旧版 dsh 完整拷贝), 用后台线程异步执行避免 UI 冻结"""
        if is_busy[0]:
            return
        choose = messagebox.askyesno(
            i18n.t('cleanup.backup_confirm_title'),
            i18n.t('cleanup.backup_confirm_detail'),
            icon="warning")
        if not choose:
            append_log(i18n.t('cleanup.cancelled_backup'))
            return
        set_busy(True)
        def worker():
            try:
                removed_count = app.cleanup_backup_files()
                root.after(0, lambda: messagebox.showinfo(
                    i18n.t('cleanup.backup_done_title'),
                    i18n.t('cleanup.backup_done_detail', count=removed_count)))
                root.after(0, lambda: append_log(
                    "已清理版本备份目录, 删除 %d 项" % removed_count))
            except Exception as error:
                root.after(0, lambda: messagebox.showerror(
                    i18n.t('cleanup.backup_done_title'),
                    "清理版本备份目录失败: %s" % error))
            finally:
                root.after(0, lambda: set_busy(False))
        threading.Thread(target=worker, daemon=True).start()

    def start_update_to(target_version):
        """按用户选择的目标版本, 后台执行 备份 + 重装"""
        set_busy(True)
        status_text.set(i18n.t('status.updating_dsh'))
        status_indicator.itemconfig(dot, fill="#f59e0b")
        append_log("--- 开始更新 dsh (目标: %s) ---" % target_version)
        def update_worker():
            try:
                new_version = app.update_dsh(target_version=target_version)
                # 未开启自动备份时, 完成提示不能声称"旧版本已备份"
                done_message_key = ('update.done_msg'
                                    if app.config.get("auto_backup_on_dsh_upgrade", True)
                                    else 'update.done_msg_no_backup')
                root.after(0, lambda: messagebox.showinfo(
                    i18n.t('update.done_title'),
                    i18n.t(done_message_key, version=new_version)))
            except Exception as error:
                root.after(0, lambda: messagebox.showerror(i18n.t('update.failed_title'), str(error)))
            finally:
                root.after(0, lambda: set_busy(False))
        threading.Thread(target=update_worker, daemon=True).start()

    def confirm_upgrade(current_version, version, tag_name, preloaded_notes=None):
        """点击某个目标版本后弹出「确认升级」: 先展示该版本的更新描述,
        用户点「确认升级」才真正执行; 点「取消」则回到版本选择/关闭 (需求 #57)。
        preloaded_notes: 动态检测时已拉到的发布说明 (GitHub body), 有则直接用,
        避免重复网络查询; 无则在后台线程拉取 (需求: 动态 tag 列表复用)"""
        detail_dialog = tk.Toplevel(root)
        detail_dialog.title(i18n.t('upgrade_confirm.title'))
        detail_dialog.transient(root)
        _register_modal_dialog(root, detail_dialog)   # 2026-09-25: 弹框前恢复主窗口 + 保证对话框可见
        detail_dialog.grab_set()   # 模态

        header_frame = ttk.Frame(detail_dialog, padding=12)
        header_frame.pack(fill="x")
        _iw_confirm_header = ttk.Label(
            header_frame, justify="left",
            text=i18n.t('upgrade_confirm.current_version',
                        current=current_version, target=version, tag=tag_name))
        _iw_confirm_header.pack(anchor="w")
        _i18n_widgets.append((_iw_confirm_header, 'text', 'upgrade_confirm.current_version'))

        # 更新描述文本区 (初始加载中, 后台线程查询后填充)
        notes_text = tk.Text(detail_dialog, height=12, width=72, wrap="word",
                             state="disabled")
        notes_text.pack(fill="both", expand=True, padx=12)
        scrollbar = ttk.Scrollbar(detail_dialog,
                                  command=notes_text.yview)
        scrollbar.pack(side="right", fill="y")
        notes_text.configure(yscrollcommand=scrollbar.set)

        def load_notes():
            notes = (preloaded_notes if preloaded_notes
                     else app.dsh_version_notes(version))
            root.after(0, lambda: fill_notes(notes))

        def fill_notes(notes):
            notes_text.configure(state="normal")
            notes_text.delete("1.0", "end")
            placeholder = (
                i18n.t('upgrade_confirm.notes_unavailable', version=version)
                if not notes else notes)
            notes_text.insert("1.0", placeholder)
            notes_text.configure(state="disabled")

        threading.Thread(target=load_notes, daemon=True).start()

        footer_frame = ttk.Frame(detail_dialog, padding=12)
        footer_frame.pack(fill="x")
        # 底部说明随「升级前自动备份」开关变化, 避免关闭备份后仍宣称会自动备份
        footer_message_key = ('upgrade_confirm.footer'
                              if app.config.get("auto_backup_on_dsh_upgrade", True)
                              else 'upgrade_confirm.footer_no_backup')
        _iw_6632 = ttk.Label(footer_frame, justify="left", foreground="#888888",
                  text=i18n.t(footer_message_key))
        _iw_6632.pack(anchor="w")
        _i18n_widgets.append((_iw_6632, 'text', footer_message_key))
        button_row = ttk.Frame(footer_frame)
        button_row.pack(side="right")
        _iw_6528 = ttk.Button(button_row, text=i18n.t('close_dialog.cancel'), command=detail_dialog.destroy)
        _iw_6528.pack(side="right")
        _i18n_widgets.append((_iw_6528, 'text', 'close_dialog.cancel'))
        _iw_6529 = ttk.Button(button_row, text=i18n.t('upgrade_confirm.confirm'), command=lambda: (             detail_dialog.destroy(), start_update_to(version)))
        _iw_6529.pack(side="right", padx=6)
        _i18n_widgets.append((_iw_6529, 'text', 'upgrade_confirm.confirm'))

        # 居中于主窗口
        detail_dialog.update_idletasks()
        pos_x = root.winfo_x() + (root.winfo_width() - detail_dialog.winfo_reqwidth()) // 2
        pos_y = root.winfo_y() + (root.winfo_height() - detail_dialog.winfo_reqheight()) // 2
        detail_dialog.geometry("+%d+%d" % (pos_x, pos_y))

    def ask_update(current_version, candidates):
        """发现新版本时弹出对话框: 按 npm 通道分组展示所有可安装版本.

        设计原则 (L6285):
        - 不过滤新旧, 用户可能想降级 / 切换通道 / 锁定已知稳定版本
        - npm dist-tag 的 latest / next 是两条独立通道, 分组展示
        - 标记当前已安装版本, 让用户清楚自己在哪

        candidates: [{"version","channel","tag_label","installable",
                      "published_at","tag_name","body","is_current"}, ...],
        已按 通道(stable→prerelease→history) + 通道内版本新到旧 排序."""
        # 按通道分组, 收集通道内版本
        channel_info = {
            "stable": (i18n.t('version_select.channel_stable_title'),
                       i18n.t('version_select.channel_stable_desc')),
            "prerelease": (i18n.t('version_select.channel_prerelease_title'),
                           i18n.t('version_select.channel_prerelease_desc')),
            "history": (i18n.t('version_select.channel_history_title'),
                       i18n.t('version_select.channel_history_desc')),
        }
        groups = {}
        for c in candidates:
            groups.setdefault(c["channel"], []).append(c)

        dialog = tk.Toplevel(root)
        dialog.title(i18n.t('version_select.title'))
        dialog.transient(root)
        _register_modal_dialog(root, dialog)   # 2026-09-25: 弹框前恢复主窗口 + 保证对话框可见
        dialog.grab_set()   # 模态: 关闭前主窗口不可操作
        dialog.geometry("720x520")

        # Header: 当前版本 + 检测概况
        header = ttk.Frame(dialog, padding=12)
        header.pack(fill="x")
        channel_count = len(groups)
        version_count = len(candidates)
        _iw_ask_header = ttk.Label(
            header, justify="left",
            text=i18n.t('version_select.header_summary',
                        current=current_version,
                        version_count=version_count,
                        channel_count=channel_count))
        _iw_ask_header.pack(anchor="w")
        _i18n_widgets.append((_iw_ask_header, 'text', 'version_select.header_summary'))

        # Treeview: 按通道分组的层级展示
        body = ttk.Frame(dialog)
        body.pack(fill="both", expand=True, padx=12, pady=(0, 6))
        tree = ttk.Treeview(body, columns=("source", "time", "installable"),
                            show="tree headings", height=12)
        tree.heading("#0", text=i18n.t('version_select.version_column'))
        tree.heading("source", text=i18n.t('version_select.channel_column'))
        tree.heading("time", text=i18n.t('version_select.published_column'))
        tree.heading("installable", text=i18n.t('version_select.status_column'))
        tree.column("#0", width=180, anchor="w")
        tree.column("source", width=220, anchor="w")
        tree.column("time", width=140, anchor="center")
        tree.column("installable", width=120, anchor="center")

        # tag 样式: 当前版本 + 不可安装
        tree.tag_configure("current", foreground="#16a34a")   # 绿色 = 当前
        tree.tag_configure("disabled", foreground="#999999")  # 灰色 = 不可安装

        tree_scrollbar = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=tree_scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        tree_scrollbar.pack(side="right", fill="y")

        selected_items = {}   # iid -> candidate dict
        iid_counter = [0]

        def add_item(parent_iid, item, row_tags):
            iid = str(iid_counter[0])
            iid_counter[0] += 1
            version_text = item["version"]
            if item["is_current"]:
                version_text += "  (%s)" % i18n.t('version_select.current_mark')
            installable_text = (
                i18n.t('version_select.status_installable')
                if item["installable"]
                else i18n.t('version_select.status_not_installable'))
            tree.insert(parent_iid, "end", iid=iid, text=version_text,
                        values=(item["tag_label"], item["published_at"],
                                installable_text),
                        tags=row_tags)
            selected_items[iid] = item
            return iid

        # 按通道顺序插入分组 + 子项
        for channel_key in ("stable", "prerelease", "history"):
            if channel_key not in groups:
                continue
            title, desc = channel_info[channel_key]
            # 通道父节点 (不可选中)
            parent_iid = str(iid_counter[0])
            iid_counter[0] += 1
            tree.insert("", "end", iid=parent_iid, text=title,
                        values=(desc, "", ""), open=True)
            # 每个版本子节点
            for item in groups[channel_key]:
                row_tags = []
                if item["is_current"]:
                    row_tags.append("current")
                if not item["installable"]:
                    row_tags.append("disabled")
                add_item(parent_iid, item, tuple(row_tags))

        def get_selected():
            selection = tree.selection()
            if not selection:
                messagebox.showwarning(i18n.t('version_select.title'),
                                       i18n.t('version_select.select_first'), parent=dialog)
                return None
            iid = selection[0]
            # 如果选的是通道父节点, 提示选子项
            if iid not in selected_items:
                messagebox.showwarning(i18n.t('version_select.title'),
                                       i18n.t('version_select.pick_channel_not_version'),
                                       parent=dialog)
                return None
            return selected_items[iid]

        def on_confirm():
            item = get_selected()
            if item is None:
                return
            if item["is_current"]:
                messagebox.showinfo(i18n.t('version_select.title'),
                                    i18n.t('version_select.already_current',
                                           version=item["version"]),
                                    parent=dialog)
                return
            if not item["installable"]:
                messagebox.showwarning(
                    i18n.t('version_select.not_installable_title'),
                    i18n.t('version_select.not_installable_detail',
                           version=item["version"]),
                    parent=dialog)
                return
            dialog.destroy()
            confirm_upgrade(current_version, item["version"],
                            item["tag_label"], item.get("body"))

        def on_open_github():
            item = get_selected()
            if item is None:
                return
            tag_name = item.get("tag_name") or item["version"]
            url = ("https://github.com/deepseek-ai/deepseek-harness/"
                   "releases/tag/%s" % urllib.parse.quote(tag_name))
            try:
                webbrowser.open(url)
                append_log("已打开 GitHub 发布页: %s" % url)
            except Exception as error:
                messagebox.showerror(i18n.t('open_fail.title'), i18n.t('open_fail.detail', error=error),
                                     parent=dialog)

        footer = ttk.Frame(dialog, padding=12)
        footer.pack(fill="x")
        _iw_footer_hint = ttk.Label(
            footer, justify="left", foreground="#888888",
            text=i18n.t('version_select.footer_hint'))
        _iw_footer_hint.pack(anchor="w")
        _i18n_widgets.append((_iw_footer_hint, 'text', 'version_select.footer_hint'))
        button_row = ttk.Frame(footer)
        button_row.pack(side="right")
        _iw_6695 = ttk.Button(button_row, text=i18n.t('version_select.close'), command=lambda: (             dialog.destroy(), append_log("用户关闭版本选择")))
        _iw_6695.pack(side="right")
        _i18n_widgets.append((_iw_6695, 'text', 'version_select.close'))
        _iw_6697 = ttk.Button(button_row, text=i18n.t('version_select.open_github_page'),                    command=on_open_github)
        _iw_6697.pack(side="right", padx=6)
        _i18n_widgets.append((_iw_6697, 'text', 'version_select.open_github_page'))
        _iw_6699 = ttk.Button(button_row, text=i18n.t('version_select.install_selected'),                    command=on_confirm)
        _iw_6699.pack(side="right", padx=(6, 0))
        _i18n_widgets.append((_iw_6699, 'text', 'version_select.install_selected'))

        # 居中于主窗口
        dialog.update_idletasks()
        pos_x = root.winfo_x() + (root.winfo_width() - dialog.winfo_reqwidth()) // 2
        pos_y = root.winfo_y() + (root.winfo_height() - dialog.winfo_reqheight()) // 2
        dialog.geometry("+%d+%d" % (pos_x, pos_y))

    # -------------------------------------------------------------------------
    # 绿色版外围更新 (自更新通道, 与上面的官方核心更新完全独立):
    # 查询 GitHub Release -> 对比版本 -> 下载 zip 到 runtime/update 暂存 ->
    # 解压并生成 update_job.json -> 启动独立更新程序 DSH_Update.exe -> 启动器退出 ->
    # 由更新程序完成覆盖安装 (等本体退出/备份/覆盖/重启), 失败时弹窗给出手动下载地址。
    # 绝不触碰 runtime/ 与用户自定义的 config.json, 保证与官方核心更新互不干扰。
    # -------------------------------------------------------------------------
    def on_check_green_update():
        # 检查绿色版是否有新版本 (全量 Release + 同版本多源合并)
        if is_busy[0]:
            return
        if app.is_server_running():
            messagebox.showinfo(i18n.t('green_update.title'), i18n.t('green_update.need_stop'))
            return
        set_busy(True)
        status_text.set(i18n.t('green_update.checking'))
        status_indicator.itemconfig(dot, fill="#f59e0b")
        append_log("--- 开始检查绿色版更新 ---")
        def worker():
            try:
                all_releases = app.green_all_releases()
                if all_releases is None:
                    root.after(0, lambda: messagebox.showerror(
                        i18n.t('green_update.title'),
                        i18n.t('green_version_select.network_fail')))
                    return
                local_version = app.green_local_version()
                candidates = []
                for grouped in all_releases:
                    version = grouped.get("version")
                    if not version:
                        continue
                    is_current = (version == local_version)
                    channel = "prerelease" if grouped.get("prerelease") else "stable"
                    sources_dict = grouped.get("sources") or {}
                    any_zip = False
                    for src, info in sources_dict.items():
                        tmp = {"source": src, "assets": info.get("assets") or []}
                        if app.green_find_zip_asset(tmp) is not None:
                            any_zip = True
                            break
                    candidates.append({
                        "version": version,
                        "channel": channel,
                        "is_current": is_current,
                        "installable": any_zip,
                        "sources": sources_dict,
                        "release_info": grouped,
                    })
                channel_order = {"stable": 0, "prerelease": 1}
                candidates.sort(key=lambda c: (
                    channel_order.get(c["channel"], 99),
                    tuple(-num for num in app._green_version_tuple(c["version"]) or (0, 0, 0, 0))
                ))
                if not candidates:
                    root.after(0, lambda: messagebox.showinfo(
                        i18n.t('green_update.title'),
                        i18n.t('green_version_select.no_candidate')))
                    return
                latest_stable = None
                for c in candidates:
                    if c["channel"] == "stable":
                        latest_stable = c["version"]
                        break
                root.after(0, lambda: ask_green_update(
                    local_version, candidates, latest_stable))
            except Exception as error:
                import traceback
                traceback.print_exc()
                append_log("检查绿色版更新异常: %s" % error)
                root.after(0, lambda: messagebox.showerror(
                    i18n.t('green_update.title'),
                    "检查更新时发生异常:\n%s" % error))
            finally:
                root.after(0, lambda: set_busy(False))
        threading.Thread(target=worker, daemon=True).start()
    def ask_green_update(current_version, candidates, latest_stable=None):
        # 每行一个版本; "来源"列显示 GitHub / Gitee / 两者都有
        channel_title = {
            "stable": (i18n.t('green_version_select.channel_stable_title'),
                       i18n.t('green_version_select.channel_stable_desc')),
            "prerelease": (i18n.t('green_version_select.channel_prerelease_title'),
                           i18n.t('green_version_select.channel_prerelease_desc')),
        }
        groups = {}
        for c in candidates:
            groups.setdefault(c["channel"], []).append(c)

        dialog = tk.Toplevel(root)
        dialog.title(i18n.t('green_version_select.title'))
        dialog.transient(root)
        _register_modal_dialog(root, dialog)   # 2026-09-25: 弹框前恢复主窗口 + 保证对话框可见
        dialog.grab_set()
        dialog.geometry("780x540")

        header = ttk.Frame(dialog, padding=12)
        header.pack(fill="x")
        channel_count = len(groups)
        version_count = len(candidates)
        _iw_green_header = ttk.Label(
            header, justify="left",
            text=i18n.t('green_version_select.header_summary',
                        current=current_version, latest=latest_stable or "?",
                        version_count=version_count, channel_count=channel_count))
        _iw_green_header.pack(anchor="w")
        _i18n_widgets.append((_iw_green_header, 'text', 'green_version_select.header_summary'))

        body = ttk.Frame(dialog)
        body.pack(fill="both", expand=True, padx=12, pady=(0, 6))
        tree = ttk.Treeview(body, columns=("source", "time", "status"),
                            show="tree headings", height=12)
        tree.heading("#0", text=i18n.t('green_version_select.version_column'))
        tree.heading("source", text=i18n.t('green_version_select.channel_column'))
        tree.heading("time", text=i18n.t('green_version_select.published_column'))
        tree.heading("status", text=i18n.t('green_version_select.status_column'))
        tree.column("#0", width=200, anchor="w")
        tree.column("source", width=180, anchor="center")
        tree.column("time", width=140, anchor="center")
        tree.column("status", width=130, anchor="center")
        tree.tag_configure("current", foreground="#16a34a")
        tree.tag_configure("latest", foreground="#2563eb", font=("", 9, "bold"))
        tree.tag_configure("disabled", foreground="#999999")
        tree.tag_configure("current_latest", foreground="#008080", font=("", 9, "bold"))

        tree_scrollbar = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=tree_scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        tree_scrollbar.pack(side="right", fill="y")

        selected_items = {}
        iid_counter = [0]

        def _source_tag(sources_dict):
            has_gh = "github" in sources_dict
            has_gi = any(k.startswith("gitee") for k in sources_dict.keys())
            if has_gh and has_gi:
                return i18n.t('green_version_select.source_both')
            if has_gh:
                return i18n.t('green_version_select.source_github_only')
            if has_gi:
                return i18n.t('green_version_select.source_gitee_only')
            return i18n.t('green_version_select.source_none')

        def _has_zip(sources_dict):
            for src, info in sources_dict.items():
                tmp = {"source": src, "assets": info.get("assets") or []}
                if app.green_find_zip_asset(tmp) is not None:
                    return True
            return False

        def _pick_default_source(sources_dict):
            if "github" in sources_dict:
                info = sources_dict["github"]
                if app.green_find_zip_asset({"source": "github",
                                             "assets": info.get("assets") or []}) is not None:
                    return "github"
            for k in sources_dict.keys():
                if k.startswith("gitee"):
                    info = sources_dict[k]
                    if app.green_find_zip_asset({"source": k,
                                                 "assets": info.get("assets") or []}) is not None:
                        return k
            return None

        def add_item(parent_iid, item, row_tags):
            iid = str(iid_counter[0])
            iid_counter[0] += 1
            version_text = item["version"]
            if item["is_current"]:
                version_text += "  (%s)" % i18n.t('green_version_select.current_mark')
            if latest_stable and item["channel"] == "stable" and item["version"] == latest_stable:
                version_text += "  (%s)" % i18n.t('green_version_select.latest_mark')
            sources_dict = item.get("sources") or {}
            source_label = _source_tag(sources_dict)
            installable = _has_zip(sources_dict)
            installable_text = (
                i18n.t('green_version_select.status_installable')
                if installable
                else i18n.t('green_version_select.status_not_installable'))
            primary = sources_dict.get("github")
            if primary is None:
                for k in sources_dict.keys():
                    if k.startswith("gitee"):
                        primary = sources_dict[k]
                        break
            tree.insert(parent_iid, "end", iid=iid, text=version_text,
                        values=(source_label,
                                primary.get("published_at") if primary else "",
                                installable_text),
                        tags=row_tags)
            selected_items[iid] = item
            return iid

        for channel_key in ("stable", "prerelease"):
            if channel_key not in groups:
                continue
            title, desc = channel_title[channel_key]
            parent_iid = str(iid_counter[0])
            iid_counter[0] += 1
            tree.insert("", "end", iid=parent_iid, text=title,
                        values=(desc, "", ""), open=True)
            for item in groups[channel_key]:
                row_tags = []
                if item["is_current"] and latest_stable and item["version"] == latest_stable:
                    row_tags.append("current_latest")
                elif item["is_current"]:
                    row_tags.append("current")
                elif latest_stable and item["channel"] == "stable" and item["version"] == latest_stable:
                    row_tags.append("latest")
                if not _has_zip(item.get("sources") or {}):
                    row_tags.append("disabled")
                add_item(parent_iid, item, tuple(row_tags))

        def get_selected():
            selection = tree.selection()
            if not selection:
                messagebox.showwarning(i18n.t('green_version_select.title'),
                                       i18n.t('green_version_select.select_first'),
                                       parent=dialog)
                return None
            iid = selection[0]
            if iid not in selected_items:
                messagebox.showwarning(i18n.t('green_version_select.title'),
                                       i18n.t('green_version_select.pick_channel_not_version'),
                                       parent=dialog)
                return None
            return selected_items[iid]

        def on_confirm():
            item = get_selected()
            if item is None:
                return
            if item["is_current"]:
                messagebox.showinfo(i18n.t('green_version_select.title'),
                                    i18n.t('green_version_select.already_current',
                                           version=item["version"]),
                                    parent=dialog)
                return
            sources_dict = item.get("sources") or {}
            if not _has_zip(sources_dict):
                messagebox.showwarning(
                    i18n.t('green_version_select.title'),
                    i18n.t('green_version_select.not_installable_detail',
                           version=item["version"]),
                    parent=dialog)
                return
            preferred = _pick_default_source(sources_dict)
            dialog.destroy()
            confirm_green_upgrade(item, preferred)

        default_iid = None
        for iid, item in selected_items.items():
            if (latest_stable and item["channel"] == "stable"
                    and item["version"] == latest_stable
                    and _pick_default_source(item.get("sources") or {})):
                default_iid = iid
                break
        if default_iid is not None:
            tree.selection_set(default_iid)
            tree.see(default_iid)

        footer = ttk.Frame(dialog, padding=12)
        footer.pack(fill="x")
        _iw_green_footer = ttk.Label(footer, justify="left", foreground="#888888",
                                       text=i18n.t('green_version_select.footer_hint'))
        _iw_green_footer.pack(anchor="w")
        _i18n_widgets.append((_iw_green_footer, 'text', 'green_version_select.footer_hint'))
        button_row = ttk.Frame(footer)
        button_row.pack(side="right")
        _iw_close_btn = ttk.Button(button_row, text=i18n.t('green_version_select.close'),
                                    command=dialog.destroy)
        _iw_close_btn.pack(side="right")
        _i18n_widgets.append((_iw_close_btn, 'text', 'green_version_select.close'))
        _iw_install_btn = ttk.Button(button_row, text=i18n.t('green_version_select.install_selected'),
                                      command=on_confirm)
        _iw_install_btn.pack(side="right", padx=6)
        _i18n_widgets.append((_iw_install_btn, 'text', 'green_version_select.install_selected'))

        dialog.update_idletasks()
        pos_x = root.winfo_x() + (root.winfo_width() - dialog.winfo_reqwidth()) // 2
        pos_y = root.winfo_y() + (root.winfo_height() - dialog.winfo_reqheight()) // 2
        dialog.geometry("+%d+%d" % (pos_x, pos_y))
    def confirm_green_upgrade(candidate, preferred_source=None):
        sources_dict = candidate.get("sources") or {}
        local_version = app.green_local_version()
        target_version = candidate["version"]
        if preferred_source is None or preferred_source not in sources_dict:
            preferred_source = "github" if "github" in sources_dict else next(iter(sources_dict))
        release_info = sources_dict[preferred_source]

        detail_dialog = tk.Toplevel(root)
        detail_dialog.title(i18n.t('green_update.title'))
        detail_dialog.transient(root)
        _register_modal_dialog(root, detail_dialog)   # 2026-09-25: 弹框前恢复主窗口 + 保证对话框可见
        detail_dialog.grab_set()

        header_frame = ttk.Frame(detail_dialog, padding=12)
        header_frame.pack(fill="x")
        _iw_confirm_header = ttk.Label(
            header_frame, justify="left",
            text=i18n.t('green_version_select.confirm_header',
                        current=local_version, target=target_version))
        _iw_confirm_header.pack(anchor="w")
        _i18n_widgets.append((_iw_confirm_header, 'text', 'green_version_select.confirm_header'))

        def _has_zip_for(src_key):
            info = sources_dict.get(src_key)
            if not info:
                return False
            return app.green_find_zip_asset({"source": src_key,
                                              "assets": info.get("assets") or []}) is not None
        def _src_label(src_key):
            return (i18n.t('green_version_select.source_github')
                    if src_key == "github"
                    else i18n.t('green_version_select.source_gitee'))
        def _all_installable():
            res = []
            if "github" in sources_dict and _has_zip_for("github"):
                res.append("github")
            for k in sources_dict.keys():
                if k.startswith("gitee") and _has_zip_for(k):
                    res.append(k)
            return res
        def _source_line(cur_key):
            cur_label = _src_label(cur_key)
            avail = _all_installable()
            if len(avail) >= 2:
                return i18n.t('green_version_select.source_row_choose',
                              source=cur_label,
                              available=" / ".join(_src_label(k) for k in avail))
            return i18n.t('green_version_select.source_row_only', source=cur_label)

        _iw_source_line = ttk.Label(
            header_frame, justify="left", foreground="#2563eb",
            text=_source_line(preferred_source))
        _iw_source_line.pack(anchor="w", pady=(4, 0))

        notes_text = tk.Text(detail_dialog, height=14, width=72, wrap="word", state="disabled")
        notes_text.pack(fill="both", expand=True, padx=12)
        scrollbar = ttk.Scrollbar(detail_dialog, command=notes_text.yview)
        scrollbar.pack(side="right", fill="y")
        notes_text.configure(yscrollcommand=scrollbar.set)

        notes = (release_info.get("body") or "").strip()
        if not notes:
            notes = i18n.t('green_version_select.notes_unavailable', version=target_version)
        notes_text.configure(state="normal")
        notes_text.insert("1.0", notes)
        notes_text.configure(state="disabled")

        footer_frame = ttk.Frame(detail_dialog, padding=12)
        footer_frame.pack(fill="x")
        _iw_confirm_footer = ttk.Label(footer_frame, justify="left", foreground="#888888",
                                        text=i18n.t('green_version_select.confirm_footer'))
        _iw_confirm_footer.pack(anchor="w")
        _i18n_widgets.append((_iw_confirm_footer, 'text', 'green_version_select.confirm_footer'))

        button_row = ttk.Frame(footer_frame)
        button_row.pack(side="right")

        gh_key = "github"
        has_gh = _has_zip_for(gh_key)
        def _install_github():
            detail_dialog.destroy()
            _do_start_green_download(sources_dict[gh_key], target_version, gh_key)
        _iw_gh_btn = ttk.Button(button_row, text=i18n.t('green_version_select.install_github'),
                                  command=_install_github,
                                  state=("normal" if has_gh else "disabled"))
        _iw_gh_btn.pack(side="right", padx=4)
        _i18n_widgets.append((_iw_gh_btn, 'text', 'green_version_select.install_github'))

        gi_key = None
        for k in sources_dict.keys():
            if k.startswith("gitee"):
                gi_key = k
                break
        has_gi = _has_zip_for(gi_key) if gi_key else False
        def _install_gitee():
            detail_dialog.destroy()
            _do_start_green_download(sources_dict[gi_key], target_version, gi_key)
        _iw_gi_btn = ttk.Button(button_row, text=i18n.t('green_version_select.install_gitee'),
                                  command=_install_gitee,
                                  state=("normal" if has_gi else "disabled"))
        _iw_gi_btn.pack(side="right", padx=4)
        _i18n_widgets.append((_iw_gi_btn, 'text', 'green_version_select.install_gitee'))

        _iw_cancel_btn = ttk.Button(button_row, text=i18n.t('green_version_select.cancel'),
                                    command=detail_dialog.destroy)
        _iw_cancel_btn.pack(side="right")
        _i18n_widgets.append((_iw_cancel_btn, 'text', 'green_version_select.cancel'))

        detail_dialog.update_idletasks()
        pos_x = root.winfo_x() + (root.winfo_width() - detail_dialog.winfo_reqwidth()) // 2
        pos_y = root.winfo_y() + (root.winfo_height() - detail_dialog.winfo_reqheight()) // 2
        detail_dialog.geometry("+%d+%d" % (pos_x, pos_y))
    def _do_start_green_download(release_info, target_version, preferred_source=None):
        """confirm_green_upgrade 用户点确认后: 后台下载 + 准备 + 进入 ask_apply_green_update。
        原 confirm_green_update.download_worker 升级到此, 额外加了 source_hint 展示。"""
        asset = app.green_find_zip_asset(release_info)
        if asset is None:
            messagebox.showwarning(
                i18n.t('green_update.title'),
                i18n.t('green_version_select.not_installable_detail',
                       version=target_version))
            return
        asset_name, download_url, asset_size = asset
        is_gitee_source = (release_info.get("source") or "") in ("gitee", "gitee_release")
        prefer_gitee = (app.resolve_mirror()[0] == "cn")
        source_hint = ""
        if is_gitee_source:
            source_hint = (i18n.t('source_hint.gitee_preferred')
                           if prefer_gitee
                           else i18n.t('source_hint.gitee_fallback'))
            if source_hint:
                append_log(source_hint)
        set_busy(True)
        status_text.set(i18n.t('green_update.downloading'))
        append_log("--- 开始下载绿色版更新: %s ---" % asset_name)
        def download_worker():
            try:
                extracted_dir = os.path.join(GREEN_UPDATE_DIR, "extracted")
                content_root = app.prepare_update_content_root(
                    release_info, extracted_dir)
                source = release_info.get("source") or "github"
                content_root, job_path = app.prepare_green_update(
                    content_root, target_version, download_url, source)
                root.after(0, lambda: ask_apply_green_update(
                    content_root, job_path))
            except Exception as error:
                root.after(0, lambda: messagebox.showerror(
                    i18n.t('green_update.download_fail'), str(error)))
                root.after(0, lambda: set_busy(False))
        threading.Thread(target=download_worker, daemon=True).start()


    def ask_apply_green_update(content_root, job_path):
        """下载与准备完成: 提示用户将退出启动器并覆盖安装, 确认后启动独立更新程序并退出"""
        choose = messagebox.askyesno(
            "准备完成",
            "新版已下载并准备就绪。\n\n"
            "接下来将退出启动器, 由独立更新程序自动完成覆盖安装, 然后重新启动。\n"
            "旧文件会自动备份到 runtime/update/backup/ (可手动回退)。\n\n是否继续?",
            icon="question")
        if not choose:
            append_log("用户取消应用绿色版更新")
            set_busy(False)
            return
        try:
            # 更新完成重启后, 新启动器会自动同步一次内置插件 (见 run_post_update_bundled_sync)
            app.mark_bundled_plugin_sync_pending()
            app.launch_update_agent(job_path)
            # 脚本已分离启动, 启动器随即退出; 不重置 busy(窗口即将销毁)
            append_log("绿色版更新脚本已启动, 启动器即将退出 ...")
            on_close(confirm=False)
        except Exception as error:
            messagebox.showerror(i18n.t('green_update.start_script_fail'), str(error))
            set_busy(False)

    def on_plugin_manager():
        """打开插件管理新窗口 (需环境就绪)"""
        if is_busy[0]:
            return
        if not check_environment_ready():
            messagebox.showinfo(i18n.t('plugin.title'), "请先点击「安装环境」准备环境 (需要 Node + dsh)。")
            return
        # 窗口实现已抽为模块级 _open_plugin_manager_dialog (2026-09-23, 原为闭包嵌套函数)
        _open_plugin_manager_dialog(app, root, tk, ttk, messagebox, filedialog)

    # 八个按钮: 安装环境 / 启动服务 / 停止服务 / 打开界面 / 检查更新 / 检查绿色版更新 / 插件管理 / 刷新状态
    install_btn = ttk.Button(button_frame, text=i18n.t('buttons.install'), command=on_install)
    _i18n_widgets.append((install_btn, 'text', 'buttons.install'))
    install_btn.pack(side="left", padx=(0, 8))

    start_btn = ttk.Button(button_frame, text=i18n.t('buttons.start'), command=on_start)
    _i18n_widgets.append((start_btn, 'text', 'buttons.start'))
    start_btn.pack(side="left", padx=8)

    stop_btn = ttk.Button(button_frame, text=i18n.t('buttons.stop'), command=on_stop)
    _i18n_widgets.append((stop_btn, 'text', 'buttons.stop'))
    stop_btn.pack(side="left", padx=8)

    # 分隔: 打开界面 → 桌面窗口 / 网页窗口 两项 (可分别手动打开)
    _iw_7401 = ttk.Button(button_frame, text=i18n.t('buttons.desktop'),                command=lambda: on_open("desktop"))
    _iw_7401.pack(side="left", padx=(0, 8))
    _i18n_widgets.append((_iw_7401, 'text', 'buttons.desktop'))
    browser_btn = ttk.Button(button_frame, text=i18n.t('buttons.browser'),
               command=lambda: on_open("browser"))
    browser_btn.pack(side="left", padx=8)
    _i18n_widgets.append((browser_btn, 'text', 'buttons.browser'))

    update_btn = ttk.Button(button_frame, text=i18n.t('buttons.check_update'), command=on_check_update)
    _i18n_widgets.append((update_btn, 'text', 'buttons.check_update'))
    update_btn.pack(side="left", padx=8)

    green_update_btn = ttk.Button(button_frame, text=i18n.t('buttons.check_green_update'), command=on_check_green_update)
    _i18n_widgets.append((green_update_btn, 'text', 'buttons.check_green_update'))
    green_update_btn.pack(side="left", padx=8)

    plugin_btn = ttk.Button(button_frame, text=i18n.t('buttons.plugin_manager'), command=on_plugin_manager)
    _i18n_widgets.append((plugin_btn, 'text', 'buttons.plugin_manager'))
    plugin_btn.pack(side="left", padx=8)

    _iw_7418 = ttk.Button(button_frame, text=i18n.t('buttons.refresh'), command=refresh_status)
    _iw_7418.pack(side="left", padx=8)
    _i18n_widgets.append((_iw_7418, 'text', 'buttons.refresh'))

    # ---------- 数据维护区 (需先停止服务) ----------
    maintenance_frame = ttk.LabelFrame(root, text=i18n.t('maintenance.labelframe'))
    _i18n_widgets.append((maintenance_frame, 'labelframe_text', 'maintenance.labelframe'))
    maintenance_frame.pack(fill="x", padx=14, pady=(0, 8))
    purge_btn = ttk.Button(maintenance_frame, text=i18n.t('maintenance.session_manage'), command=on_purge)
    _i18n_widgets.append((purge_btn, 'text', 'maintenance.session_manage'))
    purge_btn.pack(side="left", padx=8, pady=6)
    maintenance_session_hint = ttk.Label(maintenance_frame,
               text=i18n.t('maintenance.session_hint'),
               foreground="#a04040")
    maintenance_session_hint.pack(side="left", padx=(12, 8))
    _i18n_widgets.append((maintenance_session_hint, 'text', 'maintenance.session_hint'))
    # 清理维护: 清空更新暂存目录 / 统一备份目录 (独立文件夹集中管理)
    cleanup_row = ttk.Frame(maintenance_frame)
    cleanup_row.pack(fill="x", padx=8, pady=(0, 6))
    cleanup_update_btn = ttk.Button(cleanup_row, text=i18n.t('maintenance.cleanup_update'),
                                    command=on_cleanup_update)
    _i18n_widgets.append((cleanup_update_btn, 'text', 'maintenance.cleanup_update'))
    cleanup_update_btn.pack(side="left", padx=(0, 8))
    cleanup_backup_btn = ttk.Button(cleanup_row, text=i18n.t('maintenance.cleanup_backup'),
                                    command=on_cleanup_backup)
    _i18n_widgets.append((cleanup_backup_btn, 'text', 'maintenance.cleanup_backup'))
    cleanup_backup_btn.pack(side="left", padx=(0, 8))
    cleanup_hint_label = ttk.Label(cleanup_row,
              text=i18n.t('maintenance.cleanup_hint'),
              foreground="#606060")
    cleanup_hint_label.pack(side="left", padx=(4, 8))
    _i18n_widgets.append((cleanup_hint_label, 'text', 'maintenance.cleanup_hint'))

    # 初始刷新状态
    refresh_status()

    # ---------- 配置区: 「网络设置」左、「常规设置」右 (左右分栏, 总宽控制在窗口默认宽 ~1280 内) ----------
    config_area = ttk.Frame(root)
    config_area.pack(fill="x", padx=14, pady=(0, 8))
    config_area.columnconfigure(0, weight=1)   # 左列: 网络设置
    config_area.columnconfigure(1, weight=1)   # 右列: 常规设置

    # ===== 左: 网络设置 (局域网远程访问) =====
    network_frame = ttk.LabelFrame(config_area, text=i18n.t('network.labelframe'))
    _i18n_widgets.append((network_frame, 'labelframe_text', 'network.labelframe'))
    network_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

    _iw_7457 = ttk.Label(network_frame, text=i18n.t('network.bind_label'))
    _iw_7457.grid(row=0, column=0, padx=8, pady=6, sticky="w")
    _i18n_widgets.append((_iw_7457, 'text', 'network.bind_label'))
    _bind_internal = "lan" if app.config.get("dsh_host", "127.0.0.1") == "0.0.0.0" else "local"
    _bind_display = i18n.t('network.bind_lan') if _bind_internal == "lan" else i18n.t('network.bind_local')
    bind_var = tk.StringVar(value=_bind_display)
    bind_choices = [i18n.t('network.bind_local'), i18n.t('network.bind_lan')]
    bind_combo = ttk.Combobox(network_frame, textvariable=bind_var,
                              values=bind_choices, state="readonly", width=30)
    bind_combo.grid(row=0, column=1, padx=8, pady=6, sticky="w")
    bind_combo._i18n_internal = _bind_internal
    bind_combo._i18n_key_map = {"local": "network.bind_local", "lan": "network.bind_lan"}
    bind_combo._i18n_values_keys = ["network.bind_local", "network.bind_lan"]
    _i18n_widgets.append((bind_combo, 'combobox', None))
    def _on_bind_change(event):
        for _int_val, _key in bind_combo._i18n_key_map.items():
            if i18n.t(_key) == bind_combo.get():
                bind_combo._i18n_internal = _int_val
                break
    bind_combo.bind('<<ComboboxSelected>>', _on_bind_change)

    _iw_7475 = ttk.Label(network_frame, text=i18n.t('network.trusted_hosts_label'))
    _iw_7475.grid(row=1, column=0, padx=8, pady=6, sticky="w")
    _i18n_widgets.append((_iw_7475, 'text', 'network.trusted_hosts_label'))
    trusted_var = tk.StringVar(
        value=", ".join(str(host) for host in app.config.get("trusted_hosts", [])))
    trusted_entry = ttk.Entry(network_frame, textvariable=trusted_var, width=30)
    trusted_entry.grid(row=1, column=1, padx=8, pady=6, sticky="w")

    trusted_hosts_hint = ttk.Label(network_frame,
              text=i18n.t('network.trusted_hosts_hint'),
              foreground="#606060", justify="left", wraplength=430)
    trusted_hosts_hint.grid(
                   row=2, column=0, columnspan=2, padx=8, pady=(0, 6), sticky="w")
    _i18n_widgets.append((trusted_hosts_hint, 'text', 'network.trusted_hosts_hint'))

    # web token 认证开关 (2026-08-31, 需求 #49):
    # DSH 0.1.2-alpha.2+ 强制 BrowserAuth, 关掉 token 层后裸地址直开 (Host/Origin 围栏仍在).
    # 默认 True (安全方向), 允许用户显式关掉. 127.0.0.1 下关了几乎无风险 (外部打不到),
    # 0.0.0.0 下关了 = 局域网任何人可直接访问, 需醒目警告.
    auth_var = tk.BooleanVar(value=bool(app.config.get("dsh_require_auth", True)))
    auth_checkbox = ttk.Checkbutton(network_frame,
                                    text=i18n.t('network.auth_label'),
                                    variable=auth_var)
    auth_checkbox.grid(row=3, column=0, columnspan=2, padx=8, pady=4, sticky="w")
    _i18n_widgets.append((auth_checkbox, 'text', 'network.auth_label'))

    # 动态安全警告: 仅当 "关 auth + 绑定 0.0.0.0" 时才显示 (红色醒目)
    auth_warning_label = ttk.Label(network_frame, text="",
                                   foreground="#c03030", justify="left",
                                   wraplength=430)
    auth_warning_label.grid(row=4, column=0, columnspan=2, padx=8, pady=(0, 6), sticky="w")

    def _refresh_auth_warning(*_args):
        """auth_var / bind_var 任一变化时刷新安全警告标签的内容与可见性。"""
        require_auth = bool(auth_var.get())
        is_lan = bind_combo._i18n_internal == "lan"
        if not require_auth and is_lan:
            auth_warning_label.config(
                text=i18n.t('network.auth_warning_lan_off'),
                foreground="#c03030")
        elif not require_auth and not is_lan:
            auth_warning_label.config(
                text=i18n.t('network.auth_warning_local_off'),
                foreground="#b07030")
        else:
            auth_warning_label.config(text="")   # auth 开启时清空警告

    # 监测两个变量的变化, 实时刷新警告 (用户在 GUI 上改绑定地址或 auth 开关时立即反馈)
    auth_var.trace_add("write", _refresh_auth_warning)
    bind_var.trace_add("write", _refresh_auth_warning)
    _refresh_auth_warning()   # 初始渲染

    # ===== 右: 常规设置 =====
    settings_frame = ttk.LabelFrame(config_area, text=i18n.t('settings.labelframe'))
    _i18n_widgets.append((settings_frame, 'labelframe_text', 'settings.labelframe'))
    settings_frame.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

    _mirror_internal = app.config.get("mirror", "auto")
    if _mirror_internal not in ("auto", "cn", "official"):
        _mirror_internal = "auto"
    _mirror_key_map = {"auto": "settings.mirror_auto", "cn": "settings.mirror_cn", "official": "settings.mirror_official"}
    _mirror_display = i18n.t(_mirror_key_map.get(_mirror_internal, "settings.mirror_auto"))
    mirror_var = tk.StringVar(value=_mirror_display)
    mirror_choices = [i18n.t('settings.mirror_auto'), i18n.t('settings.mirror_cn'), i18n.t('settings.mirror_official')]
    mirror_combo = ttk.Combobox(settings_frame, textvariable=mirror_var,
                                values=mirror_choices, state="readonly", width=30)
    _iw_7536 = ttk.Label(settings_frame, text=i18n.t('settings.mirror_label'))
    _iw_7536.grid(row=0, column=0, padx=8, pady=6, sticky="w")
    _i18n_widgets.append((_iw_7536, 'text', 'settings.mirror_label'))
    # 常规设置里让「镜像源」与「端口」同一行并列, 善用横向宽度, 压缩纵向高度
    mirror_combo.grid(row=0, column=1, padx=8, pady=6, sticky="w")
    mirror_combo._i18n_internal = _mirror_internal
    mirror_combo._i18n_key_map = _mirror_key_map
    mirror_combo._i18n_values_keys = ["settings.mirror_auto", "settings.mirror_cn", "settings.mirror_official"]
    _i18n_widgets.append((mirror_combo, 'combobox', None))
    def _on_mirror_change(event):
        for _int_val, _key in mirror_combo._i18n_key_map.items():
            if i18n.t(_key) == mirror_combo.get():
                mirror_combo._i18n_internal = _int_val
                break
    mirror_combo.bind('<<ComboboxSelected>>', _on_mirror_change)

    _iw_7549 = ttk.Label(settings_frame, text=i18n.t('settings.port_label'))
    _iw_7549.grid(row=0, column=2, padx=(16, 0), pady=6, sticky="w")
    _i18n_widgets.append((_iw_7549, 'text', 'settings.port_label'))
    port_var = tk.StringVar(value=str(app.config["dsh_port"]))
    port_entry = ttk.Entry(settings_frame, textvariable=port_var, width=10)
    port_entry.grid(row=0, column=3, padx=8, pady=6, sticky="w")

    # 默认打开方式: 影响「启动服务后自动打开」与单击按钮时的默认方式 (也可在按钮区单独指定)。
    # 注意: 下拉选项是中文, 初始值必须也用中文标签, 否则选项框显示出英文 desktop/browser 对不上。
    _open_method_internal = app.config.get("open_method", "desktop")
    if _open_method_internal not in ("desktop", "browser"):
        _open_method_internal = "desktop"
    _open_display = i18n.t('settings.open_desktop') if _open_method_internal == "desktop" else i18n.t('settings.open_browser')
    open_method_var = tk.StringVar(value=_open_display)
    _iw_7561 = ttk.Label(settings_frame, text=i18n.t('settings.open_method_label'))
    _iw_7561.grid(row=1, column=0, padx=8, pady=6, sticky="w")
    _i18n_widgets.append((_iw_7561, 'text', 'settings.open_method_label'))
    open_method_choices = [i18n.t('settings.open_desktop'), i18n.t('settings.open_browser')]
    open_method_combo = ttk.Combobox(settings_frame, textvariable=open_method_var,
                                     values=open_method_choices, state="readonly", width=30)
    open_method_combo.grid(row=1, column=1, padx=8, pady=6, sticky="w")
    open_method_combo._i18n_internal = _open_method_internal
    open_method_combo._i18n_key_map = {"desktop": "settings.open_desktop", "browser": "settings.open_browser"}
    open_method_combo._i18n_values_keys = ["settings.open_desktop", "settings.open_browser"]
    _i18n_widgets.append((open_method_combo, 'combobox', None))
    def _on_open_method_change(event):
        for _int_val, _key in open_method_combo._i18n_key_map.items():
            if i18n.t(_key) == open_method_combo.get():
                open_method_combo._i18n_internal = _int_val
                break
    open_method_combo.bind('<<ComboboxSelected>>', _on_open_method_change)

    auto_open_var = tk.BooleanVar(value=bool(app.config.get("auto_open_browser", True)))
    auto_open_checkbox = ttk.Checkbutton(settings_frame,
                     text=i18n.t('settings.auto_open_label'),
                     variable=auto_open_var)
    auto_open_checkbox.grid(row=2, column=0, columnspan=4,
                                              padx=8, pady=4, sticky="w")
    _i18n_widgets.append((auto_open_checkbox, 'text', 'settings.auto_open_label'))

    # 最小化到任务栏时是否保留任务栏图标 (2026-09-15, 托盘始终常驻, 桌面窗口图标独立)
    taskbar_var = tk.BooleanVar(value=bool(app.config.get("show_taskbar_on_minimize", True)))
    taskbar_checkbox = ttk.Checkbutton(settings_frame,
                     text=i18n.t('settings.taskbar_on_minimize_label'),
                     variable=taskbar_var)
    taskbar_checkbox.grid(row=3, column=0, columnspan=4,
                                              padx=8, pady=4, sticky="w")
    _i18n_widgets.append((taskbar_checkbox, 'text', 'settings.taskbar_on_minimize_label'))

    # 升级 dsh 核心前是否自动备份当前版本 (2026-10-09, 需求):
    # 默认开启, 保留回退能力; 关闭后升级更快且不占额外磁盘, 但无法回退旧版。
    upgrade_backup_var = tk.BooleanVar(
        value=bool(app.config.get("auto_backup_on_dsh_upgrade", True)))
    upgrade_backup_checkbox = ttk.Checkbutton(settings_frame,
                     text=i18n.t('settings.upgrade_backup_label'),
                     variable=upgrade_backup_var)
    upgrade_backup_checkbox.grid(row=4, column=0, columnspan=4,
                                              padx=8, pady=4, sticky="w")
    _i18n_widgets.append((upgrade_backup_checkbox, 'text', 'settings.upgrade_backup_label'))

    def sync_gui(silent=False):
        """把界面当前填入的值("所见")同步进 config 并落盘("所得")。

        统一了「保存设置 / 启动服务前 / 安装下载前」三处的同步逻辑, 保证
        "界面上看到的值就是实际在用的值"——用户改了没点保存, 启动或安装时
        也会按最新输入自动落盘后再操作。

        silent=True (启动/安装前的自动同步): 端口非法时只记警告不阻断(沿用旧端口),
        不弹对话框; 否则(手动保存)端口非法弹错误框并返回 False 中止。
        """
        try:
            raw_port = port_var.get().strip()
            new_port = int(raw_port) if raw_port else None
            if new_port is not None and not (1 <= new_port <= 65535):
                raise ValueError(i18n.t('settings.port_invalid'))
            if new_port is not None:
                app.config["dsh_port"] = new_port
        except ValueError as error:
            if not silent:
                messagebox.showerror(i18n.t('settings.settings_error'), i18n.t('settings.port_invalid_detail', error=error))
                return False
            append_log("[警告] 端口无效, 本次未改动端口: %s" % error)
        # 网络设置: 服务绑定 (仅允许 127.0.0.1 / 0.0.0.0) + 受信任主机 (逗号/空白分隔, 去空)
        app.config["dsh_host"] = "0.0.0.0" if bind_combo._i18n_internal == "lan" else "127.0.0.1"
        trusted_list = []
        for item in trusted_var.get().replace("，", ",").split(","):
            item = item.strip()
            if item:
                trusted_list.append(item)
        app.config["trusted_hosts"] = trusted_list
        # web token 认证开关 (2026-08-31, 需求 #49):
        # 关掉 auth 后启动服务前 patch_auth 会跳过 BrowserAuth, 裸地址直开.
        app.config["dsh_require_auth"] = bool(auth_var.get())
        # 常规设置: 镜像源 / 默认打开方式 / 自动打开 / 背景视频目录
        app.config["mirror"] = mirror_combo._i18n_internal
        app.config["open_method"] = open_method_combo._i18n_internal
        app.config["auto_open_browser"] = bool(auto_open_var.get())
        app.config["show_taskbar_on_minimize"] = bool(taskbar_var.get())
        app.config["auto_backup_on_dsh_upgrade"] = bool(upgrade_backup_var.get())
        # 记住主窗口当前尺寸 (2026-11-01): 下限=最小尺寸, 不限制最大值。
        # 窗口最小化/未映射时 winfo_width 可能异常, 低于下限就跳过, 保留上次值。
        try:
            current_width = root.winfo_width()
            current_height = root.winfo_height()
            if current_width >= LAUNCHER_WINDOW_MIN_WIDTH \
                    and current_height >= LAUNCHER_WINDOW_MIN_HEIGHT:
                app.config["launcher_window_width"] = current_width
                app.config["launcher_window_height"] = current_height
        except Exception:
            pass  # 读取尺寸失败不影响设置保存
        # 桌面窗口的尺寸/最大化由 desktop-shell 进程在关闭时写盘; 这里先从
        # config.json 读回最新值, 避免用启动时的旧值覆盖桌面窗口刚记录的结果。
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as file_handle:
                latest_config = json.load(file_handle)
            for desktop_key in ("desktop_window_width", "desktop_window_height",
                                "desktop_window_maximized"):
                if desktop_key in latest_config:
                    app.config[desktop_key] = latest_config[desktop_key]
        except Exception:
            pass  # 读取失败沿用内存值, 不阻断保存
        app.save_config()
        return True

    def on_save():
        """手动「保存设置」: 同步两块并将结果落盘"""
        if sync_gui(silent=False):
            messagebox.showinfo(i18n.t('settings.settings_saved'), i18n.t('settings.settings_saved_detail'))

    # ===== 保存设置 (「网络设置」与「常规设置」共同, 放在两块下方统一提交) =====
    settings_action = ttk.Frame(root)
    settings_action.pack(fill="x", padx=14, pady=(0, 8))
    _iw_7630 = ttk.Label(settings_action, text=i18n.t('settings.save_hint'),               foreground="#606060")
    _iw_7630.pack(side="left", padx=8)
    _i18n_widgets.append((_iw_7630, 'text', 'settings.save_hint'))
    _iw_7632 = ttk.Button(settings_action, text=i18n.t('settings.save_button'), command=on_save)
    _iw_7632.pack(side="right", padx=8)
    _i18n_widgets.append((_iw_7632, 'text', 'settings.save_button'))

    # ---------- 日志文本框 ----------
    log_frame = ttk.LabelFrame(root, text=i18n.t('log.labelframe'))
    _i18n_widgets.append((log_frame, 'labelframe_text', 'log.labelframe'))
    log_frame.pack(fill="both", expand=True, padx=14, pady=(0, 12))

    # 内容多的运行日志需要用滚动条上下翻看 (消息多了自动换行成很长的滚动区,
    # 不加速滚动的话只能靠鼠标滚轮, 回看早期输出很费劲)。
    log_inner = ttk.Frame(log_frame)
    log_inner.pack(fill="both", expand=True, padx=6, pady=6)
    # Text 与滚动条互相引用, 需先建控件、再双向绑定命令 (见下方 config)
    log_scrollbar = ttk.Scrollbar(log_inner, orient="vertical")
    log_text = tk.Text(log_inner, height=14, state="disabled",
                       font=("Consolas", 9), wrap="word",
                       yscrollcommand=log_scrollbar.set)
    log_scrollbar.config(command=log_text.yview)   # 拖滚动条 → 文本上下滚动
    log_scrollbar.pack(side="right", fill="y")
    log_text.pack(side="left", fill="both", expand=True)

    # ---------- 关闭窗口时选择: 退出 / 最小化到托盘 / 取消 ----------
    # 弹窗实现已抽为模块级 _ask_close_choice_dialog (2026-09-23, 原为闭包嵌套函数)

    def on_close(confirm=True):
        """按 X 关闭窗口: 先弹三选一, 避免误关
        - 退出并停止服务: 移除托盘 + 停止服务 + 退出;
        - 最小化到托盘: dsh 服务继续运行, 保留任务栏/托盘入口可恢复;
        - 取消: 保持现状。
        :param confirm: True 为普通手动关闭 (按 X); False 用于绿色版自更新流程
                        (此前已确认过, 不再重复询问, 直接退出)。
        """
        if confirm:
            close_choice = _ask_close_choice_dialog(root, tk, ttk)
            if close_choice == "tray":
                minimize_to_tray()   # 服务继续运行, 任务栏/托盘入口保留
                return
            if close_choice is None:   # 取消
                return
            # close_choice == "exit" → 继续往下执行退出
        status_text.set(i18n.t('status.exiting'))
        tray_icon.dispose()   # 先移除托盘图标并还原窗口过程, 避免残留
        app.on_exit()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)

    # ---------- 托盘右键菜单 (2026-09-10) ----------
    # 懒构建: 每次右键时重建, 以便反映最新的服务/界面状态 (如"启动/停止服务"
    # 的可用性)。因 on_start/on_stop/on_plugin_manager/on_close 均已定义,
    # 在此注入给托盘; 同时闭包在正常 Tk 上下文通过 poll() 触发, 无 GIL 问题。
    def build_tray_menu():
        """托盘右键菜单构建器 (2026-09-15):
        返回 [(label, action, state), ...] 列表, 由 SysTrayIcon 用 Win32 原生
        TrackPopupMenu 渲染 (系统原生菜单, 点外部自动关闭, 不依赖 Tk 窗口状态)。
        label=="" 或 action=None 表示分隔线。
        """
        items = []
        server_running = app.is_server_running()
        items.append((i18n.t('tray.menu.start_service'), on_start,
                      "disabled" if server_running else "normal"))
        items.append((i18n.t('tray.menu.stop_service'), on_stop,
                      "normal" if server_running else "disabled"))
        items.append(("", None, None))  # 分隔线
        items.append((i18n.t('tray.menu.open_desktop'),
                      lambda: app.open_ui(force=True, method="desktop"), "normal"))
        items.append((i18n.t('tray.menu.open_web'),
                      lambda: app.open_ui(force=True, method="browser"), "normal"))
        items.append(("", None, None))  # 分隔线
        items.append((i18n.t('tray.menu.plugin_manager'), on_plugin_manager, "normal"))
        items.append((i18n.t('tray.menu.restore_launcher'), show_launcher_window, "normal"))
        items.append((i18n.t('tray.menu.exit'),
                      lambda: on_close(confirm=False), "normal"))
        return items

    # 关键 (2026-09-14 修复): 必须把菜单构建器注入托盘, 否则 poll() 里
    # builder=False, 右键弹不出任何菜单。此前只定义了 build_tray_menu 却
    # 忘了调用 set_menu_builder, 导致右键菜单完全失效。
    tray_icon.set_menu_builder(build_tray_menu)

    def poll_tray_loop():
        """定时轮询托盘待办标志 (2026-08-16):
        WndProc 回调里只置位 _minimize_pending/_restore_pending, 不直接碰 Tk;
        这里在正常的 Tk 事件上下文里执行最小化/恢复, 彻底避开 WndProc 重入 Tcl。

        2026-09-15 关键修复: poll() 内部任一步抛异常都不能中断 after 轮询链,
        否则托盘右键/最小化/恢复一次性全部失效 (曾因 builder 异常杀死整条链,
        表现为"右键弹不出菜单")。
        """
        try:
            tray_icon.poll()
        except Exception:
            pass   # poll 内部异常不能中断 after 轮询链
        root.after(80, poll_tray_loop)
    root.after(80, poll_tray_loop)

    def on_main_window_reshown(event=None):
        """主窗口重新显示时, 把仍打开的模态对话框一并抬回最前 (2026-09-25)。

        覆盖「点任务栏图标恢复」这条路径 (点托盘走 restore_from_tray, 已单独处理):
        Windows 在 owner 最小化时会把 transient 子窗口一起隐藏, 但 owner 恢复后
        不会自动把它们显示回来; 此时子窗口的 grab 仍在, 界面看起来就像卡死。

        <Map> 只绑定在主窗口自身的显示事件上, 子控件/对话框的 Map 事件不会触发
        本回调 (event.widget 判断是二次保险); 启动时注册表为空, 无副作用。
        """
        if event is not None and event.widget is not root:
            return
        _reshow_active_modal_dialogs()

    root.bind("<Map>", on_main_window_reshown, add="+")

    # 启动时: 检测到绿色版本体更新 (更新标记 或 版本号变化) 即后台同步一次内置插件。
    # 放在这里 (所有按钮/控件已创建) 才安全: 同步期间会置 busy 态禁用「启动服务」,
    # 避免插件文件正被镜像到 node_modules 时服务就启动, 出现"插件加载失败"。
    try:
        _bundled_sync_pending, _ = app.bundled_sync_pending()
    except Exception:
        _bundled_sync_pending = False
    if _bundled_sync_pending:
        threading.Thread(target=sync_bundled_after_green_update, daemon=True).start()

    append_log(i18n.t('log.launch_hint'))
    root.mainloop()


# ---------------------------------------------------------------------------
# 命令行模式入口
# ---------------------------------------------------------------------------
def main():
    args = sys.argv[1:]
    # 隐藏 flag: 发布脚本 release_upload.py 用它读取 launcher.py 当前的 GREEN_VERSION,
    # 并与打包 exe 内的版本做一致性校验. 这里直接 import GREEN_VERSION 常量即可,
    # 不走 Launcher() 初始化 (省启动开销).
    if "--print-green-version" in args:
        print(GREEN_VERSION)
        return 0
    if "--stop" in args:
        app = Launcher()
        app.on_log = lambda message: print(message)   # 命令行模式把日志打印到终端
        app.stop_server()
        return 0
    if "--start" in args:
        app = Launcher()
        app.on_log = lambda message: print(message)   # 命令行模式把日志打印到终端
        try:
            # 绿色版更新后 (更新标记 或 版本号变化) 自动同步一次内置插件, 结果打到控制台
            _sync_result = app.run_post_update_bundled_sync()
            if _sync_result:
                print("内置插件同步: 新装 %d 个, 更新 %d 个, 失败 %d 个"
                      % (len(_sync_result["new"]), len(_sync_result["updated"]),
                         len(_sync_result["failed"])))
            started = app.start_server(open_browser=False)   # 启动(或复用已运行)服务
            app._ensure_ui_beacon_server()
            port = int(app.config.get("dsh_port", 3080))
            if app.wait_ready(port):
                # 就绪提示用带 ?token= 的认证地址, 用户复制打印的地址可直接进界面 (新版 dsh 认证)
                print("服务已就绪: %s" % app._web_auth_url("http://127.0.0.1:%d" % port))
                if app.config.get("dsh_host", "127.0.0.1") == "0.0.0.0":
                    for lan_ip in app.lan_addresses():
                        print("局域网访问地址: %s (其他电脑浏览器打开, 请复制完整地址)"
                              % app._web_auth_url("http://%s:%d" % (lan_ip, port)))
                if app.config.get("auto_open_browser", True):
                    app.open_ui(force=False)   # 按默认打开方式(桌面窗口/网页窗口)打开
            # 守护模式: 保持本进程存活以维持服务子进程的 stdin 管道打开,
            # 否则 dsh 会因读到 stdin EOF 而退出。服务退出后本进程随之返回。
            if started and app.server_process is not None:
                print("服务运行中。停止服务: python launcher.py --stop 或关闭本窗口")
                while app.server_process.poll() is None:
                    time.sleep(1)
                print("服务进程已退出 (退出码: %s)。" % app.server_process.returncode)
            return 0
        except Exception as error:
            print("启动失败: %s" % error)
            return 1
    if "--purge-session" in args:
        app = Launcher()
        app.on_log = lambda message: print(message)   # 命令行模式把日志打印到终端
        try:
            index = args.index("--purge-session")
            session_id = args[index + 1] if index + 1 < len(args) else ""
            session_id = (session_id or "").strip()
            if not session_id:
                print("用法: python launcher.py --purge-session <会话ID>")
                return 2
            if app.is_server_running():
                print("服务正在运行, 请先停止服务: python launcher.py --stop")
                return 1
            return 0 if app.purge_session(session_id) else 1
        except Exception as error:
            print("永久删除失败: %s" % error)
            return 1
    if "--purge-archived" in args:
        app = Launcher()
        app.on_log = lambda message: print(message)   # 命令行模式把日志打印到终端
        try:
            if app.is_server_running():
                print("服务正在运行, 请先停止服务: python launcher.py --stop")
                return 1
            deleted, missing = app.purge_archived_sessions()
            print("归档会话清理完成: 删除 %d 个, 未找到日志 %d 个" % (deleted, missing))
            return 0
        except Exception as error:
            print("清理归档失败: %s" % error)
            return 1
    if "--restore-session" in args:
        app = Launcher()
        app.on_log = lambda message: print(message)   # 命令行模式把日志打印到终端
        try:
            index = args.index("--restore-session")
            session_id = args[index + 1] if index + 1 < len(args) else ""
            session_id = (session_id or "").strip()
            if not session_id:
                print("用法: python launcher.py --restore-session <会话ID>")
                return 2
            if app.is_server_running():
                print("服务正在运行, 请先停止服务: python launcher.py --stop")
                return 1
            return 0 if app.restore_session(session_id) else 1
        except Exception as error:
            print("复原会话失败: %s" % error)
            return 1
    if "--install-plugin" in args or "--remove-plugin" in args:
        app = Launcher()
        app.on_log = lambda message: print(message)   # 命令行模式把日志打印到终端
        try:
            if "--install-plugin" in args:
                index = args.index("--install-plugin")
                spec = args[index + 1] if index + 1 < len(args) else ""
                spec = (spec or "").strip()
                if not spec:
                    print("用法: python launcher.py --install-plugin <本地插件目录或npm包名>")
                    return 2
                if app.is_server_running():
                    print("提示: 服务正在运行, 插件将在重启服务后生效。")
                # 本地目录: 归一化为 file: 形式的绝对路径 (pnpm 可识别), 不改动目录本身
                if os.path.isdir(spec):
                    spec = "file:" + os.path.abspath(spec).replace("\\", "/")
                app.install_plugin(spec)
                print("插件已安装: %s (重启服务后生效)" % spec)
                return 0
            else:
                index = args.index("--remove-plugin")
                package_name = args[index + 1] if index + 1 < len(args) else ""
                package_name = (package_name or "").strip()
                if not package_name:
                    print("用法: python launcher.py --remove-plugin <包名>")
                    return 2
                if app.is_server_running():
                    print("提示: 服务正在运行, 插件移除将在重启服务后生效。")
                app.remove_plugin(package_name)
                print("插件已移除: %s" % package_name)
                return 0
        except Exception as error:
            print("插件操作失败: %s" % error)
            return 1
    # 默认: 图形界面
    run_gui()
    return 0


if __name__ == "__main__":
    sys.exit(main())
