// dsh-virtual-desktop 辅助包装器 ( .NET Framework 4.8, C# 5 语法 )
// 作用:
//   1. serve 模式(默认): 由官方 @deepseek-ai/dsh-cua-windows 提供方通过 helperPath 启动,
//      创建/打开独立隐藏桌面, 把官方 dsh-cua-windows.exe 原始参数原样转发,
//      但以 STARTUPINFO.lpDesktop 把真实 helper 启动到该隐藏桌面内;
//      同时把真实 helper 绑定到命名 Job 对象, 保证包装器/服务退出时回收。
//   2. --launch 模式: 把指定可执行文件启动到同一隐藏桌面, 并挂到同一个命名 Job,
//      随虚拟桌面服务一起回收; stdout 输出一行 JSON 结果。
//   3. --pick-exe 模式: 在主桌面弹出系统文件选择框, 供预览小窗手动选择要启动的可执行文件;
//      stdout 输出一行 JSON 结果(选中路径或取消标记), 不改变隐藏桌面状态。
// 约束:
//   - 绝不调用 SwitchDesktop / SetForegroundWindow / SetCursorPos / SendInput,
//     不触碰主桌面的前台窗口和物理键鼠。
//   - 不创建任何窗口; 只做进程与桌面句柄管理。
// 环境变量:
//   DSH_VD_DESKTOP_NAME  隐藏桌面名, 默认 DSH-VirtualDesktop
//   DSH_VD_REAL_HELPER   官方 dsh-cua-windows.exe 绝对路径(serve 模式必需, 也可按 DSH_HOME 兜底查找)

using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

public static class VdHelperWrapper
{
    private const string WindowStationName = "WinSta0";
    private const uint DesktopAllAccess = 0x000F01FFu;
    private const int ErrorAlreadyExists = 183;
    private const int ErrorNotEnoughQuota = 1816;
    private const int StartfUseStdHandles = 0x00000100;
    private const int JobObjectExtendedLimitInformation = 9;
    private const uint JobObjectLimitKillOnJobClose = 0x00002000u;
    private const uint JobObjectLimitBreakawayOk = 0x00000800u;
    private const uint CreateSuspended = 0x00000004u;
    private const uint Infinite = 0xFFFFFFFFu;
    private const int StdInputHandle = -10;
    private const int StdOutputHandle = -11;
    private const int StdErrorHandle = -12;
    private const string JobNamePrefix = "Local\\DSH-VirtualDesktop-";

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct STARTUPINFO
    {
        public int cb;
        public string lpReserved;
        public string lpDesktop;
        public string lpTitle;
        public int dwX;
        public int dwY;
        public int dwXSize;
        public int dwYSize;
        public int dwXCountChars;
        public int dwYCountChars;
        public int dwFillAttribute;
        public int dwFlags;
        public short wShowWindow;
        public short cbReserved2;
        public IntPtr lpReserved2;
        public IntPtr hStdInput;
        public IntPtr hStdOutput;
        public IntPtr hStdError;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct PROCESS_INFORMATION
    {
        public IntPtr hProcess;
        public IntPtr hThread;
        public int dwProcessId;
        public int dwThreadId;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT
    {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct POINT
    {
        public int X;
        public int Y;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct GUITHREADINFO
    {
        public int cbSize;
        public int flags;
        public IntPtr hwndActive;
        public IntPtr hwndFocus;
        public IntPtr hwndCapture;
        public IntPtr hwndMenuOwner;
        public IntPtr hwndMoveSize;
        public IntPtr hwndCaret;
        public RECT rcCaret;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct IO_COUNTERS
    {
        public ulong ReadOperationCount;
        public ulong WriteOperationCount;
        public ulong OtherOperationCount;
        public ulong ReadTransferCount;
        public ulong WriteTransferCount;
        public ulong OtherTransferCount;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct MONITORINFOEXW
    {
        public int cbSize;
        public RECT rcMonitor;
        public RECT rcWork;
        public uint dwFlags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
        public string szDevice;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct DISPLAY_DEVICEW
    {
        public int cb;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
        public string DeviceName;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)]
        public string DeviceString;
        public uint StateFlags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)]
        public string DeviceID;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)]
        public string DeviceKey;
    }

    private delegate bool MonitorEnumProc(IntPtr hMonitor, IntPtr hdcMonitor, ref RECT lprcMonitor, IntPtr dwData);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateDesktopW(string lpszDesktop, IntPtr lpszDevice, IntPtr pDevmode, uint dwFlags, uint dwDesiredAccess, IntPtr lpsa);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr OpenDesktopW(string lpszDesktop, uint dwFlags, bool fInherit, uint dwDesiredAccess);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool CloseDesktop(IntPtr hDesktop);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool CreateProcessW(string lpApplicationName, StringBuilder lpCommandLine, IntPtr lpProcessAttributes, IntPtr lpThreadAttributes, bool bInheritHandles, uint dwCreationFlags, IntPtr lpEnvironment, string lpCurrentDirectory, ref STARTUPINFO lpStartupInfo, out PROCESS_INFORMATION lpProcessInformation);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr GetStdHandle(int nStdHandle);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint ResumeThread(IntPtr hThread);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint WaitForSingleObject(IntPtr hHandle, uint dwMilliseconds);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetExitCodeProcess(IntPtr hProcess, out uint lpExitCode);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr hObject);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateJobObjectW(IntPtr lpJobAttributes, string lpName);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr OpenJobObjectW(uint dwDesiredAccess, bool bInheritHandle, string lpName);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(IntPtr hJob, int infoClass, IntPtr lpJobObjectInfo, uint cbJobObjectInfoLength);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool SetProcessDPIAware();

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool SetProcessDpiAwarenessContext(IntPtr value);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool IsWindow(IntPtr hWnd);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool GetClientRect(IntPtr hWnd, out RECT lpRect);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool ClientToScreen(IntPtr hWnd, ref POINT lpPoint);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr lprcClip, MonitorEnumProc lpfnEnum, IntPtr dwData);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool GetMonitorInfoW(IntPtr hMonitor, ref MONITORINFOEXW lpmi);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool EnumDisplayDevicesW(string lpDevice, uint iDevNum, ref DISPLAY_DEVICEW lpDisplayDevice, uint dwFlags);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool ProcessIdToSessionId(uint dwProcessId, out uint pSessionId);

    [DllImport("kernel32.dll")]
    private static extern uint GetCurrentProcessId();

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool PrintWindow(IntPtr hwnd, IntPtr hdcBlt, uint nFlags);

    private delegate bool EnumWindowsProc(IntPtr windowHandle, IntPtr lParam);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool EnumWindows(EnumWindowsProc enumProc, IntPtr lParam);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool IsWindowVisible(IntPtr hWnd);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool IsIconic(IntPtr hWnd);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern int GetWindowTextW(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern int GetClassNameW(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);

    [DllImport("user32.dll")]
    private static extern int GetSystemMetrics(int nIndex);

    [DllImport("user32.dll")]
    private static extern IntPtr WindowFromPoint(POINT point);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool ScreenToClient(IntPtr hWnd, ref POINT lpPoint);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr GetAncestor(IntPtr hWnd, uint gaFlags);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool PostMessageW(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr SendMessageTimeoutW(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam, uint flags, uint timeout, out IntPtr result);

    [DllImport("user32.dll")]
    private static extern bool IsZoomed(IntPtr hWnd);

    [DllImport("user32.dll")]
    private static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    private static extern IntPtr SetFocus(IntPtr hWnd);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);

    [DllImport("kernel32.dll")]
    private static extern uint GetCurrentThreadId();

    [DllImport("user32.dll", SetLastError = true)]
    private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool GetGUIThreadInfo(uint idThread, ref GUITHREADINFO lpgui);

    [DllImport("user32.dll")]
    private static extern uint MapVirtualKeyW(uint uCode, uint uMapType);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr GetMenu(IntPtr hWnd);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern int GetMenuItemCount(IntPtr hMenu);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr GetSubMenu(IntPtr hMenu, int nPos);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool GetMenuItemRect(IntPtr hWnd, IntPtr hMenu, uint uItem, out RECT lprcItem);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern int GetMenuStringW(IntPtr hMenu, uint uIDItem, StringBuilder lpString, int cchMax, uint uFlag);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern uint GetMenuState(IntPtr hMenu, uint uId, uint uFlags);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr GetWindow(IntPtr hWnd, uint uCmd);

    private const uint GaRoot = 2;
    private const uint GwOwner = 4;
    private const uint WmKeyDown = 0x0100;
    private const uint WmKeyUp = 0x0101;
    private const uint WmChar = 0x0102;
    private const uint WmMouseMove = 0x0200;
    private const uint WmLButtonDown = 0x0201;
    private const uint WmLButtonUp = 0x0202;
    private const uint WmLButtonDblClk = 0x0203;
    private const uint WmRButtonDown = 0x0204;
    private const uint WmRButtonUp = 0x0205;
    private const uint WmMButtonDown = 0x0207;
    private const uint WmMButtonUp = 0x0208;
    private const uint WmMouseWheel = 0x020A;
    private const uint WmNcHitTest = 0x0084;
    private const uint WmSysCommand = 0x0112;
    private const int ScClose = 0xF060;
    private const int ScMinimize = 0xF020;
    private const int ScMaximize = 0xF030;
    private const int ScRestore = 0xF120;
    private const int ScContextHelp = 0xF180;
    private const int ScKeyMenu = 0xF100;
    private const uint SmtoAbortIfHung = 0x0002;
    private const int HitTestClient = 1;
    private const int HitTestCaption = 2;
    private const int HitTestMenu = 5;
    private const int HitTestMinButton = 8;
    private const int HitTestMaxButton = 9;
    private const int HitTestClose = 20;
    private const int HitTestHelp = 21;
    // 原生菜单相关常量: 菜单栏命中码为 HTMENU, 弹出菜单窗口类名为 #32768,
    // 向其发送 MN_GETHMENU 可取出当前弹出菜单的 HMENU。
    private const uint MnGetHMenu = 0x01E1;
    private const uint WmCancelMode = 0x001F;
    private const uint MfByPosition = 0x00000400;
    private const uint MfSeparator = 0x00000800;
    private const uint MfGrayed = 0x00000001;
    private const uint MfDisabled = 0x00000002;
    private const uint MfsHilite = 0x00000080;
    private const int VkReturn = 0x0D;
    private const int VkRight = 0x27;
    private const int VkDown = 0x28;

    // 输入注入状态: 记录最近一次点击命中的目标窗口, 供后续文本/按键命令发送。
    private static IntPtr inputTargetHandle = IntPtr.Zero;
    private static IntPtr inputRootHandle = IntPtr.Zero;
    private static POINT inputLastScreenPoint = new POINT();
    private static bool inputHasTarget = false;

    private const uint JobObjectAllAccess = 0x001F001Fu;

    // 虚拟屏幕区域(多显示器时包含全部显示器坐标), 用于合成虚拟桌面预览画面。
    private const int SmXVirtualScreen = 76;
    private const int SmYVirtualScreen = 77;
    private const int SmCxVirtualScreen = 78;
    private const int SmCyVirtualScreen = 79;

    // 虚拟桌面预览抓图的默认最大宽度(像素); 面板本身很小, 1280 足够清晰又能降低传输与编码耗时。
    private const int DefaultSnapshotMaxWidth = 1280;

    // 不参与虚拟桌面预览合成的系统/外壳窗口类名(隐藏桌面通常没有外壳, 这里做防御性过滤)。
    private static readonly string[] ExcludedSnapshotWindowClasses = new string[]
    {
        "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "SysShadow",
        "ForegroundStaging", "TaskListThumbnailWnd", "IME", "MSCTFIME UI",
        "UAC_InputIndicatorOverlayWnd", "UAC Input Indicator",
    };

    /// <summary>参与虚拟桌面预览合成的顶层窗口信息。</summary>
    private sealed class SnapshotWindowInfo
    {
        public IntPtr Handle;
        public RECT Rectangle;
        public string Title;
        public string ClassName;
    }

    /// <summary>当前会话的显示器拓扑信息(诊断与未来独立虚拟屏后端对照用)。</summary>
    private sealed class SnapshotMonitorInfo
    {
        public string DeviceName;
        public string DeviceString;
        public string DeviceId;
        public int Left;
        public int Top;
        public int Width;
        public int Height;
        public bool Primary;
        public bool VirtualLikely;
    }

    private const uint MonitorInfoPrimaryFlag = 0x00000001u;

    // 虚拟显示器关键词启发式(仅诊断, 不参与任何行为分支): 覆盖常见 IddCx / 远程 / 虚拟机显示设备命名。
    private static readonly string[] VirtualDisplayKeywords = new string[]
    {
        "virtual", "parsec", "idd", "indirect", "mirror", "rdp", "remote",
        "vmware", "virtualbox", "hyper-v", "vbox", "spacedesk", "usbmmidd", "citrix", "vdd",
    };

    /// <summary>让包装器按物理像素读取窗口尺寸与截图, 与官方 helper 的坐标空间一致。</summary>
    private static void EnableDpiAwareness()
    {
        try
        {
            // DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
            if (SetProcessDpiAwarenessContext(new IntPtr(-4)))
            {
                return;
            }
        }
        catch (EntryPointNotFoundException)
        {
            // 旧版 Windows 走下面兜底
        }
        catch (DllNotFoundException)
        {
            // 旧版 Windows 走下面兜底
        }
        try
        {
            SetProcessDPIAware();
        }
        catch (EntryPointNotFoundException)
        {
            // 忽略; 无法设置时按系统默认
        }
    }

    /// <summary>把字符串参数安全地包装成 Windows 命令行片段。</summary>
    private static string QuoteArgument(string value)
    {
        if (value == null || value.Length == 0)
        {
            return "\"\"";
        }
        bool needQuote = false;
        for (int index = 0; index < value.Length; index++)
        {
            char character = value[index];
            if (character == ' ' || character == '\t' || character == '"')
            {
                needQuote = true;
                break;
            }
        }
        if (!needQuote)
        {
            return value;
        }
        StringBuilder builder = new StringBuilder();
        builder.Append('"');
        int backslashCount = 0;
        for (int index = 0; index < value.Length; index++)
        {
            char character = value[index];
            if (character == '\\')
            {
                backslashCount++;
                continue;
            }
            if (character == '"')
            {
                builder.Append('\\', backslashCount * 2 + 1);
                builder.Append('"');
                backslashCount = 0;
                continue;
            }
            if (backslashCount > 0)
            {
                builder.Append('\\', backslashCount);
                backslashCount = 0;
            }
            builder.Append(character);
        }
        if (backslashCount > 0)
        {
            builder.Append('\\', backslashCount * 2);
        }
        builder.Append('"');
        return builder.ToString();
    }

    /// <summary>把两个短整型(坐标/按键参数)打包为窗口消息 lParam。</summary>
    private static IntPtr MakeLParam(int low, int high)
    {
        return new IntPtr((high << 16) | (low & 0xFFFF));
    }

    private static string ResolveDesktopName()
    {
        string configured = Environment.GetEnvironmentVariable("DSH_VD_DESKTOP_NAME");
        if (!String.IsNullOrEmpty(configured))
        {
            return configured.Trim();
        }
        return "DSH-VirtualDesktop";
    }

    private static string ResolveRealHelperPath()
    {
        string configured = Environment.GetEnvironmentVariable("DSH_VD_REAL_HELPER");
        if (!String.IsNullOrEmpty(configured) && File.Exists(configured))
        {
            return configured;
        }
        string dshHome = Environment.GetEnvironmentVariable("DSH_HOME");
        if (!String.IsNullOrEmpty(dshHome))
        {
            string candidate = Path.GetFullPath(Path.Combine(dshHome, "..", "dsh", "node_modules", "@deepseek-ai", "dsh-cua-windows", "native", "bin", "win-x64", "dsh-cua-windows.exe"));
            if (File.Exists(candidate))
            {
                return candidate;
            }
        }
        return null;
    }

    /// <summary>创建或打开隐藏桌面; 失败返回 IntPtr.Zero 并输出错误。</summary>
    private static IntPtr EnsureDesktop(string desktopName)
    {
        IntPtr desktopHandle = CreateDesktopW(desktopName, IntPtr.Zero, IntPtr.Zero, 0, DesktopAllAccess, IntPtr.Zero);
        if (desktopHandle != IntPtr.Zero)
        {
            return desktopHandle;
        }
        int createError = Marshal.GetLastWin32Error();
        if (createError == ErrorAlreadyExists)
        {
            IntPtr opened = OpenDesktopW(desktopName, 0, false, DesktopAllAccess);
            if (opened != IntPtr.Zero)
            {
                return opened;
            }
            Console.Error.WriteLine("VdHelperWrapper: OpenDesktopW 失败: " + Marshal.GetLastWin32Error());
            return IntPtr.Zero;
        }
        Console.Error.WriteLine("VdHelperWrapper: CreateDesktopW 失败: " + createError);
        return IntPtr.Zero;
    }

    private static string GetJobName(string desktopName)
    {
        StringBuilder safeName = new StringBuilder();
        for (int index = 0; index < desktopName.Length; index++)
        {
            char character = desktopName[index];
            bool allowed = (character >= 'a' && character <= 'z') || (character >= 'A' && character <= 'Z') ||
                           (character >= '0' && character <= '9') || character == '-' || character == '_';
            safeName.Append(allowed ? character : '_');
        }
        return JobNamePrefix + safeName.ToString();
    }

    /// <summary>创建命名 Job 并设置 kill-on-close + 允许子进程显式 breakaway(官方 connector 需要)。</summary>
    private static IntPtr CreateNamedJob(string jobName)
    {
        IntPtr jobHandle = CreateJobObjectW(IntPtr.Zero, jobName);
        if (jobHandle == IntPtr.Zero)
        {
            Console.Error.WriteLine("VdHelperWrapper: CreateJobObjectW 失败: " + Marshal.GetLastWin32Error());
            return IntPtr.Zero;
        }
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
        info.BasicLimitInformation.LimitFlags = JobObjectLimitKillOnJobClose | JobObjectLimitBreakawayOk;
        int infoSize = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
        IntPtr infoPointer = Marshal.AllocHGlobal(infoSize);
        try
        {
            Marshal.StructureToPtr(info, infoPointer, false);
            if (!SetInformationJobObject(jobHandle, JobObjectExtendedLimitInformation, infoPointer, (uint)infoSize))
            {
                Console.Error.WriteLine("VdHelperWrapper: SetInformationJobObject 失败: " + Marshal.GetLastWin32Error());
            }
        }
        finally
        {
            Marshal.FreeHGlobal(infoPointer);
        }
        return jobHandle;
    }

    /// <summary>serve 模式: 把官方 helper 启动在隐藏桌面并转发其 stdio 与退出码。</summary>
    private static int RunServeMode(string desktopName, string[] rawArguments, int startIndex)
    {
        string realHelperPath = ResolveRealHelperPath();
        if (realHelperPath == null)
        {
            Console.Error.WriteLine("VdHelperWrapper: 找不到官方 CUA helper, 请检查环境变量 DSH_VD_REAL_HELPER 或 DSH_HOME");
            return 2;
        }

        IntPtr desktopHandle = EnsureDesktop(desktopName);
        if (desktopHandle == IntPtr.Zero)
        {
            return 2;
        }
        string jobName = GetJobName(desktopName);
        IntPtr jobHandle = CreateNamedJob(jobName);

        StringBuilder commandLine = new StringBuilder();
        commandLine.Append(QuoteArgument(realHelperPath));
        for (int index = startIndex; index < rawArguments.Length; index++)
        {
            commandLine.Append(' ').Append(QuoteArgument(rawArguments[index]));
        }

        STARTUPINFO startupInfo = new STARTUPINFO();
        startupInfo.cb = Marshal.SizeOf(typeof(STARTUPINFO));
        startupInfo.lpDesktop = WindowStationName + "\\" + desktopName;
        startupInfo.dwFlags = StartfUseStdHandles;
        startupInfo.hStdInput = GetStdHandle(StdInputHandle);
        startupInfo.hStdOutput = GetStdHandle(StdOutputHandle);
        startupInfo.hStdError = GetStdHandle(StdErrorHandle);

        PROCESS_INFORMATION processInformation;
        bool created = CreateProcessW(realHelperPath, commandLine, IntPtr.Zero, IntPtr.Zero, true, 0,
            IntPtr.Zero, Environment.CurrentDirectory, ref startupInfo, out processInformation);
        if (!created)
        {
            Console.Error.WriteLine("VdHelperWrapper: 启动官方 CUA helper 失败: " + Marshal.GetLastWin32Error());
            if (jobHandle != IntPtr.Zero) CloseHandle(jobHandle);
            CloseDesktop(desktopHandle);
            return 2;
        }
        if (jobHandle != IntPtr.Zero)
        {
            if (!AssignProcessToJobObject(jobHandle, processInformation.hProcess))
            {
                // 不阻断启动; 官方 helper 自身还有基于 host-pid 的 Job 生命周期兜底
                Console.Error.WriteLine("VdHelperWrapper: AssignProcessToJobObject(serve) 失败: " + Marshal.GetLastWin32Error());
            }
        }
        WaitForSingleObject(processInformation.hProcess, Infinite);
        uint exitCode = 0;
        GetExitCodeProcess(processInformation.hProcess, out exitCode);
        CloseHandle(processInformation.hThread);
        CloseHandle(processInformation.hProcess);
        if (jobHandle != IntPtr.Zero) CloseHandle(jobHandle);
        CloseDesktop(desktopHandle);
        return unchecked((int)exitCode);
    }

    /// <summary>--launch 模式: 把目标应用启动到隐藏桌面, 输出 JSON 结果。</summary>
    private static int RunLaunchMode(string desktopName, string[] rawArguments, int startIndex)
    {
        if (startIndex >= rawArguments.Length)
        {
            Console.Error.WriteLine("VdHelperWrapper: --launch 需要目标可执行文件路径");
            return 2;
        }
        string targetPath = rawArguments[startIndex];
        if (!File.Exists(targetPath))
        {
            WriteLaunchResult(false, 0, desktopName, "目标可执行文件不存在: " + targetPath);
            return 3;
        }

        IntPtr desktopHandle = EnsureDesktop(desktopName);
        if (desktopHandle == IntPtr.Zero)
        {
            WriteLaunchResult(false, 0, desktopName, "无法创建或打开隐藏桌面");
            return 3;
        }

        // 只打开已存在的命名 Job(由 serve 模式包装器持有); 不存在则不挂 Job,
        // 避免本进程退出时 kill-on-close 把刚启动的应用一起杀掉。
        string jobName = GetJobName(desktopName);
        IntPtr jobHandle = OpenJobObjectW(JobObjectAllAccess, false, jobName);

        StringBuilder commandLine = new StringBuilder();
        commandLine.Append(QuoteArgument(targetPath));
        for (int index = startIndex + 1; index < rawArguments.Length; index++)
        {
            commandLine.Append(' ').Append(QuoteArgument(rawArguments[index]));
        }

        STARTUPINFO startupInfo = new STARTUPINFO();
        startupInfo.cb = Marshal.SizeOf(typeof(STARTUPINFO));
        startupInfo.lpDesktop = WindowStationName + "\\" + desktopName;

        PROCESS_INFORMATION processInformation;
        bool created = CreateProcessW(targetPath, commandLine, IntPtr.Zero, IntPtr.Zero, false, CreateSuspended,
            IntPtr.Zero, null, ref startupInfo, out processInformation);
        if (!created)
        {
            int createError = Marshal.GetLastWin32Error();
            if (jobHandle != IntPtr.Zero) CloseHandle(jobHandle);
            CloseDesktop(desktopHandle);
            WriteLaunchResult(false, 0, desktopName, "CreateProcessW 失败: " + createError);
            return 3;
        }
        if (jobHandle != IntPtr.Zero)
        {
            if (!AssignProcessToJobObject(jobHandle, processInformation.hProcess))
            {
                Console.Error.WriteLine("VdHelperWrapper: AssignProcessToJobObject(launch) 失败: " + Marshal.GetLastWin32Error());
            }
            CloseHandle(jobHandle);
        }
        ResumeThread(processInformation.hThread);
        int processId = processInformation.dwProcessId;
        CloseHandle(processInformation.hThread);
        CloseHandle(processInformation.hProcess);
        CloseDesktop(desktopHandle);
        WriteLaunchResult(true, processId, desktopName, null);
        return 0;
    }

    /// <summary>--pick-exe 模式: 在独立 STA 线程弹出系统文件选择框, 返回选中的可执行文件绝对路径。</summary>
    private static int RunPickExecutableMode()
    {
        string selectedPath = null;
        string errorMessage = null;
        bool cancelled = false;
        Thread dialogThread = new Thread(delegate()
        {
            try
            {
                // 用一个透明的置顶所有者窗体挂住对话框: 服务进程不在前台,
                // 直接 ShowDialog 可能被浏览器挡住, 置顶所有者可保证对话框显示在最前面。
                using (Form ownerForm = new Form())
                using (OpenFileDialog dialog = new OpenFileDialog())
                {
                    ownerForm.TopMost = true;
                    ownerForm.ShowInTaskbar = false;
                    ownerForm.FormBorderStyle = FormBorderStyle.None;
                    ownerForm.StartPosition = FormStartPosition.Manual;
                    ownerForm.Size = new Size(1, 1);
                    ownerForm.Opacity = 0;
                    // 优先把对话框放到鼠标所在显示器(存在虚拟显示器或副屏时避免落到虚拟屏/错误屏幕)。
                    Rectangle workingArea = Screen.PrimaryScreen.WorkingArea;
                    try
                    {
                        workingArea = Screen.FromPoint(Cursor.Position).WorkingArea;
                    }
                    catch (Exception)
                    {
                        // 取鼠标所在屏幕失败时保留主屏兜底
                    }
                    ownerForm.Location = new Point(workingArea.Left + workingArea.Width / 2, workingArea.Top + workingArea.Height / 2);
                    ownerForm.Show();
                    ownerForm.Activate();
                    dialog.Title = "选择要在虚拟桌面启动的应用";
                    dialog.Filter = "可执行文件 (*.exe)|*.exe|所有文件 (*.*)|*.*";
                    dialog.CheckFileExists = true;
                    dialog.Multiselect = false;
                    dialog.RestoreDirectory = true;
                    if (dialog.ShowDialog(ownerForm) == DialogResult.OK)
                    {
                        selectedPath = dialog.FileName;
                    }
                    else
                    {
                        cancelled = true;
                    }
                    ownerForm.Close();
                }
            }
            catch (Exception error)
            {
                errorMessage = error.Message;
            }
        });
        dialogThread.IsBackground = true;
        dialogThread.SetApartmentState(ApartmentState.STA);
        dialogThread.Start();
        dialogThread.Join();

        StringBuilder builder = new StringBuilder();
        if (selectedPath != null)
        {
            builder.Append("{\"ok\":true,\"path\":\"").Append(EscapeJson(selectedPath)).Append("\"}");
        }
        else if (cancelled)
        {
            builder.Append("{\"ok\":false,\"cancelled\":true}");
        }
        else
        {
            builder.Append("{\"ok\":false,\"cancelled\":false,\"error\":\"").Append(EscapeJson(errorMessage ?? "未知错误")).Append("\"}");
        }
        Console.WriteLine(builder.ToString());
        return 0;
    }

    private static void WriteScreenshotError(string code, string message)
    {
        StringBuilder builder = new StringBuilder();
        builder.Append("{\"ok\":false,\"code\":\"").Append(EscapeJson(code)).Append("\",\"message\":\"").Append(EscapeJson(message)).Append("\"}");
        Console.WriteLine(builder.ToString());
    }

    private static string EscapeJson(string value)
    {
        if (value == null)
        {
            return "";
        }
        return value.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "\\r").Replace("\n", "\\n");
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern uint GetModuleFileNameW(IntPtr hModule, StringBuilder lpFilename, uint nSize);

    private const uint CreateNoWindow = 0x08000000u;

    /// <summary>读取自身可执行文件路径, 供 --screenshot 模式在隐藏桌面内再启动自己抓图。</summary>
    private static string GetSelfExecutablePath()
    {
        StringBuilder builder = new StringBuilder(1024);
        uint length = GetModuleFileNameW(IntPtr.Zero, builder, (uint)builder.Capacity);
        if (length == 0)
        {
            return null;
        }
        return builder.ToString();
    }

    /// <summary>
    /// --screenshot 模式: 官方 helper 的截图在隐藏桌面因拿不到可用捕获尺寸而失败。
    /// HWND 在其它桌面的窗口无法从主桌面直接访问(GetWindowRect 会报 1400),
    /// 所以这里以 lpDesktop 隐藏桌面重新启动自身执行 --screenshot-here, 在目标桌面内用 PrintWindow 抓图。
    /// </summary>
    private static int RunScreenshotMode(string desktopName, string[] rawArguments, int startIndex)
    {
        if (startIndex >= rawArguments.Length)
        {
            WriteScreenshotError("INVALID_ARGUMENT", "--screenshot 需要窗口 ID");
            return 2;
        }
        string windowIdText = rawArguments[startIndex];
        string selfPath = GetSelfExecutablePath();
        if (selfPath == null)
        {
            WriteScreenshotError("CAPTURE_FAILED", "无法确定包装器自身路径");
            return 3;
        }
        string outputPath = Path.Combine(Path.GetTempPath(), "dsh-vd-screenshot-" + Guid.NewGuid().ToString("N") + ".json");
        StringBuilder commandLine = new StringBuilder();
        commandLine.Append(QuoteArgument(selfPath));
        commandLine.Append(" --screenshot-here ").Append(QuoteArgument(windowIdText)).Append(' ').Append(QuoteArgument(outputPath));

        STARTUPINFO startupInfo = new STARTUPINFO();
        startupInfo.cb = Marshal.SizeOf(typeof(STARTUPINFO));
        startupInfo.lpDesktop = WindowStationName + "\\" + desktopName;
        PROCESS_INFORMATION processInformation;
        bool created = CreateProcessW(selfPath, commandLine, IntPtr.Zero, IntPtr.Zero, false, CreateNoWindow,
            IntPtr.Zero, null, ref startupInfo, out processInformation);
        if (!created)
        {
            WriteScreenshotError("WINDOW_CHANGED", "无法在隐藏桌面内启动截图进程: " + Marshal.GetLastWin32Error());
            return 3;
        }
        WaitForSingleObject(processInformation.hProcess, 30000);
        uint exitCode = 0;
        GetExitCodeProcess(processInformation.hProcess, out exitCode);
        CloseHandle(processInformation.hThread);
        CloseHandle(processInformation.hProcess);

        string outputText = null;
        try
        {
            if (File.Exists(outputPath))
            {
                outputText = File.ReadAllText(outputPath, new UTF8Encoding(false));
            }
        }
        catch (Exception readError)
        {
            WriteScreenshotError("CAPTURE_FAILED", "读取截图结果失败: " + readError.Message);
            return 3;
        }
        finally
        {
            try
            {
                if (File.Exists(outputPath))
                {
                    File.Delete(outputPath);
                }
            }
            catch (Exception)
            {
                // 临时文件清理失败不影响结果
            }
        }
        if (String.IsNullOrEmpty(outputText))
        {
            WriteScreenshotError("CAPTURE_FAILED", "隐藏桌面截图进程没有输出结果, exitCode=" + exitCode);
            return 3;
        }
        Console.WriteLine(outputText);
        return unchecked((int)exitCode);
    }

    /// <summary>在隐藏桌面上下文内执行 PrintWindow 截图, 结果写入 outputPath。</summary>
    private static int RunScreenshotHereMode(string[] rawArguments, int startIndex)
    {
        if (startIndex + 1 >= rawArguments.Length)
        {
            return 2;
        }
        string windowIdText = rawArguments[startIndex];
        string outputPath = rawArguments[startIndex + 1];
        string jsonText;
        int exitCode = 0;

        long windowHandleValue;
        if (!long.TryParse(windowIdText, out windowHandleValue))
        {
            jsonText = BuildScreenshotErrorJson("WINDOW_CHANGED", "窗口 ID 不是有效的 HWND 数值");
            exitCode = 3;
        }
        else
        {
            IntPtr windowHandle = new IntPtr(windowHandleValue);
            RECT rectangle;
            if (!GetWindowRect(windowHandle, out rectangle))
            {
                jsonText = BuildScreenshotErrorJson("WINDOW_CHANGED", "无法读取窗口尺寸: " + Marshal.GetLastWin32Error());
                exitCode = 3;
            }
            else
            {
                int width = rectangle.Right - rectangle.Left;
                int height = rectangle.Bottom - rectangle.Top;
                if (width <= 0 || height <= 0 || width > 16384 || height > 16384)
                {
                    jsonText = BuildScreenshotErrorJson("WINDOW_CHANGED", "The window has no usable capture size");
                    exitCode = 3;
                }
                else
                {
                    bool captured = false;
                    byte[] pngBytes = null;
                    using (Bitmap bitmap = new Bitmap(width, height, PixelFormat.Format32bppArgb))
                    {
                        using (Graphics graphics = Graphics.FromImage(bitmap))
                        {
                            IntPtr deviceContext = graphics.GetHdc();
                            try
                            {
                                captured = PrintWindow(windowHandle, deviceContext, 2u);
                                if (!captured)
                                {
                                    captured = PrintWindow(windowHandle, deviceContext, 0u);
                                }
                            }
                            finally
                            {
                                graphics.ReleaseHdc(deviceContext);
                            }
                        }
                        if (captured)
                        {
                            using (MemoryStream memoryStream = new MemoryStream())
                            {
                                bitmap.Save(memoryStream, ImageFormat.Png);
                                pngBytes = memoryStream.ToArray();
                            }
                        }
                    }
                    if (!captured || pngBytes == null)
                    {
                        jsonText = BuildScreenshotErrorJson("CAPTURE_FAILED", "PrintWindow 截图失败");
                        exitCode = 3;
                    }
                    else
                    {
                        string base64Data = Convert.ToBase64String(pngBytes);
                        StringBuilder builder = new StringBuilder(base64Data.Length + 256);
                        builder.Append("{\"ok\":true");
                        builder.Append(",\"windowId\":\"").Append(EscapeJson(windowIdText)).Append("\"");
                        builder.Append(",\"bounds\":{\"x\":").Append(rectangle.Left).Append(",\"y\":").Append(rectangle.Top)
                               .Append(",\"width\":").Append(width).Append(",\"height\":").Append(height).Append("}");
                        builder.Append(",\"pixelWidth\":").Append(width);
                        builder.Append(",\"pixelHeight\":").Append(height);
                        builder.Append(",\"mimeType\":\"image/png\"");
                        builder.Append(",\"coordinateSpace\":\"window-pixels\"");
                        builder.Append(",\"data\":\"").Append(base64Data).Append("\"}");
                        jsonText = builder.ToString();
                    }
                }
            }
        }
        try
        {
            File.WriteAllText(outputPath, jsonText, new UTF8Encoding(false));
        }
        catch (Exception writeError)
        {
            Console.Error.WriteLine("VdHelperWrapper: 写入截图结果失败: " + writeError.Message);
            return 4;
        }
        return exitCode;
    }

    private static string BuildScreenshotErrorJson(string code, string message)
    {
        StringBuilder builder = new StringBuilder();
        builder.Append("{\"ok\":false,\"code\":\"").Append(EscapeJson(code)).Append("\",\"message\":\"").Append(EscapeJson(message)).Append("\"}");
        return builder.ToString();
    }

    /// <summary>
    /// --desktop-snapshot 模式: 抓取整个虚拟桌面的合成画面(供 WebUI 浮动预览小窗显示)。
    /// 与 --screenshot 同理, 跨桌面无法直接枚举/读取窗口, 所以以隐藏桌面为 lpDesktop
    /// 重启自身执行 --desktop-snapshot-here, 在隐藏桌面上下文内完成窗口枚举与合成。
    /// </summary>
    private static int RunDesktopSnapshotMode(string desktopName, string[] rawArguments, int startIndex)
    {
        string maxWidthText = startIndex < rawArguments.Length ? rawArguments[startIndex] : DefaultSnapshotMaxWidth.ToString();
        string selfPath = GetSelfExecutablePath();
        if (selfPath == null)
        {
            WriteScreenshotError("CAPTURE_FAILED", "无法确定包装器自身路径");
            return 3;
        }
        IntPtr desktopHandle = EnsureDesktop(desktopName);
        if (desktopHandle == IntPtr.Zero)
        {
            WriteScreenshotError("DESKTOP_UNAVAILABLE", "无法创建或打开隐藏桌面");
            return 3;
        }
        string outputPath = Path.Combine(Path.GetTempPath(), "dsh-vd-snapshot-" + Guid.NewGuid().ToString("N") + ".json");
        StringBuilder commandLine = new StringBuilder();
        commandLine.Append(QuoteArgument(selfPath));
        commandLine.Append(" --desktop-snapshot-here ").Append(QuoteArgument(maxWidthText)).Append(' ').Append(QuoteArgument(outputPath));

        STARTUPINFO startupInfo = new STARTUPINFO();
        startupInfo.cb = Marshal.SizeOf(typeof(STARTUPINFO));
        startupInfo.lpDesktop = WindowStationName + "\\" + desktopName;
        PROCESS_INFORMATION processInformation;
        bool created = CreateProcessW(selfPath, commandLine, IntPtr.Zero, IntPtr.Zero, false, CreateNoWindow,
            IntPtr.Zero, null, ref startupInfo, out processInformation);
        if (!created)
        {
            int createError = Marshal.GetLastWin32Error();
            CloseDesktop(desktopHandle);
            WriteScreenshotError("CAPTURE_FAILED", "无法在隐藏桌面内启动预览抓图进程: " + createError);
            return 3;
        }
        WaitForSingleObject(processInformation.hProcess, 30000);
        uint exitCode = 0;
        GetExitCodeProcess(processInformation.hProcess, out exitCode);
        CloseHandle(processInformation.hThread);
        CloseHandle(processInformation.hProcess);
        CloseDesktop(desktopHandle);

        string outputText = null;
        try
        {
            if (File.Exists(outputPath))
            {
                outputText = File.ReadAllText(outputPath, new UTF8Encoding(false));
            }
        }
        catch (Exception readError)
        {
            WriteScreenshotError("CAPTURE_FAILED", "读取虚拟桌面预览结果失败: " + readError.Message);
            return 3;
        }
        finally
        {
            try
            {
                if (File.Exists(outputPath))
                {
                    File.Delete(outputPath);
                }
            }
            catch (Exception)
            {
                // 临时文件清理失败不影响结果
            }
        }
        if (String.IsNullOrEmpty(outputText))
        {
            WriteScreenshotError("CAPTURE_FAILED", "隐藏桌面预览进程没有输出结果, exitCode=" + exitCode);
            return 3;
        }
        Console.WriteLine(outputText);
        return 0;
    }

    /// <summary>在隐藏桌面上下文内枚举可见窗口并合成为一张 PNG, 结果写入 outputPath。</summary>
    private static int RunDesktopSnapshotHereMode(string[] rawArguments, int startIndex)
    {
        if (startIndex + 1 >= rawArguments.Length)
        {
            return 2;
        }
        string maxWidthText = rawArguments[startIndex];
        string outputPath = rawArguments[startIndex + 1];
        int maxWidth = DefaultSnapshotMaxWidth;
        int parsedWidth;
        if (Int32.TryParse(maxWidthText, out parsedWidth))
        {
            if (parsedWidth < 320)
            {
                parsedWidth = 320;
            }
            if (parsedWidth > 4096)
            {
                parsedWidth = 4096;
            }
            maxWidth = parsedWidth;
        }
        string jsonText = BuildDesktopSnapshotJson(maxWidth);
        try
        {
            File.WriteAllText(outputPath, jsonText, new UTF8Encoding(false));
        }
        catch (Exception writeError)
        {
            Console.Error.WriteLine("VdHelperWrapper: 写入虚拟桌面预览结果失败: " + writeError.Message);
            return 4;
        }
        return 0;
    }

    /// <summary>
    /// 判断抓取到的窗口位图中客户区是否全黑。
    /// 隐藏桌面不是活动桌面, DWM 不会合成 OpenGL / Direct3D9 等绕过重定向表面的 GPU 画面,
    /// PrintWindow 只能抓到标题栏与边框, 客户区全黑; 这里用于给预览小窗提示用户切换应用渲染后端
    /// (例如 PPSSPP 改为 Direct3D 11 后 PrintWindow 即可抓到完整画面)。
    /// 注意: 只用纯黑(阈值 4)判断, 避免把深色主题但有内容的窗口误报。
    /// </summary>
    private static bool HasUniformlyBlankClientArea(IntPtr windowHandle, Bitmap windowBitmap, RECT windowRectangle)
    {
        RECT clientRectangle;
        if (!GetClientRect(windowHandle, out clientRectangle))
        {
            return false;
        }
        int clientWidth = clientRectangle.Right - clientRectangle.Left;
        int clientHeight = clientRectangle.Bottom - clientRectangle.Top;
        if (clientWidth < 64 || clientHeight < 64)
        {
            return false;
        }
        POINT clientOrigin = new POINT();
        clientOrigin.X = 0;
        clientOrigin.Y = 0;
        if (!ClientToScreen(windowHandle, ref clientOrigin))
        {
            return false;
        }
        int offsetX = clientOrigin.X - windowRectangle.Left;
        int offsetY = clientOrigin.Y - windowRectangle.Top;
        if (offsetX < 0 || offsetY < 0 || offsetX + clientWidth > windowBitmap.Width || offsetY + clientHeight > windowBitmap.Height)
        {
            return false;
        }
        BitmapData bitmapData = windowBitmap.LockBits(new Rectangle(offsetX, offsetY, clientWidth, clientHeight), ImageLockMode.ReadOnly, PixelFormat.Format32bppRgb);
        try
        {
            byte[] rowBuffer = new byte[clientWidth * 4];
            for (int rowIndex = 0; rowIndex < clientHeight; rowIndex++)
            {
                Marshal.Copy(new IntPtr(bitmapData.Scan0.ToInt64() + (long)rowIndex * bitmapData.Stride), rowBuffer, 0, rowBuffer.Length);
                for (int columnIndex = 0; columnIndex < rowBuffer.Length; columnIndex += 4)
                {
                    if (rowBuffer[columnIndex] > 4 || rowBuffer[columnIndex + 1] > 4 || rowBuffer[columnIndex + 2] > 4)
                    {
                        return false;
                    }
                }
            }
            return true;
        }
        finally
        {
            windowBitmap.UnlockBits(bitmapData);
        }
    }

    /// <summary>判断显示器名称/描述/设备 ID 是否命中虚拟显示器关键词(仅诊断用)。</summary>
    private static bool ContainsVirtualDisplayKeyword(string text)
    {
        if (String.IsNullOrEmpty(text))
        {
            return false;
        }
        string lowerText = text.ToLowerInvariant();
        for (int keywordIndex = 0; keywordIndex < VirtualDisplayKeywords.Length; keywordIndex++)
        {
            if (lowerText.IndexOf(VirtualDisplayKeywords[keywordIndex], StringComparison.Ordinal) >= 0)
            {
                return true;
            }
        }
        return false;
    }

    /// <summary>
    /// 枚举当前会话的显示器拓扑(设备名/描述/矩形/主屏标志)并给出虚拟显示器关键词启发式标记。
    /// 隐藏桌面与主桌面共享会话显示拓扑; 任何异常都返回空列表, 不影响快照抓取。
    /// </summary>
    private static List<SnapshotMonitorInfo> CollectSnapshotMonitors()
    {
        List<SnapshotMonitorInfo> monitors = new List<SnapshotMonitorInfo>();
        try
        {
            EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, delegate(IntPtr monitorHandle, IntPtr hdcMonitor, ref RECT monitorRectangle, IntPtr data)
            {
                try
                {
                    MONITORINFOEXW monitorInfo = new MONITORINFOEXW();
                    monitorInfo.cbSize = Marshal.SizeOf(typeof(MONITORINFOEXW));
                    monitorInfo.szDevice = "";
                    if (!GetMonitorInfoW(monitorHandle, ref monitorInfo))
                    {
                        return true;
                    }
                    SnapshotMonitorInfo info = new SnapshotMonitorInfo();
                    info.DeviceName = monitorInfo.szDevice ?? "";
                    info.DeviceString = "";
                    info.DeviceId = "";
                    if (info.DeviceName.Length > 0)
                    {
                        DISPLAY_DEVICEW displayDevice = new DISPLAY_DEVICEW();
                        displayDevice.cb = Marshal.SizeOf(typeof(DISPLAY_DEVICEW));
                        displayDevice.DeviceName = "";
                        displayDevice.DeviceString = "";
                        displayDevice.DeviceID = "";
                        displayDevice.DeviceKey = "";
                        if (EnumDisplayDevicesW(info.DeviceName, 0, ref displayDevice, 0))
                        {
                            info.DeviceString = displayDevice.DeviceString ?? "";
                            info.DeviceId = displayDevice.DeviceID ?? "";
                        }
                    }
                    info.Left = monitorInfo.rcMonitor.Left;
                    info.Top = monitorInfo.rcMonitor.Top;
                    info.Width = monitorInfo.rcMonitor.Right - monitorInfo.rcMonitor.Left;
                    info.Height = monitorInfo.rcMonitor.Bottom - monitorInfo.rcMonitor.Top;
                    info.Primary = (monitorInfo.dwFlags & MonitorInfoPrimaryFlag) != 0;
                    info.VirtualLikely = ContainsVirtualDisplayKeyword(info.DeviceName + " " + info.DeviceString + " " + info.DeviceId);
                    monitors.Add(info);
                }
                catch (Exception)
                {
                    // 单个显示器枚举失败不影响其它显示器与快照
                }
                return true;
            }, IntPtr.Zero);
        }
        catch (Exception)
        {
            // 显示拓扑枚举失败返回空列表, 不影响快照抓取
        }
        return monitors;
    }

    /// <summary>读取当前进程所在的 Windows 会话 ID(失败返回 -1), 供诊断与会话类后端对照。</summary>
    private static int GetCurrentSessionId()
    {
        try
        {
            uint sessionId;
            if (ProcessIdToSessionId(GetCurrentProcessId(), out sessionId))
            {
                return (int)sessionId;
            }
        }
        catch (Exception)
        {
            // 读取失败返回 -1
        }
        return -1;
    }

    /// <summary>枚举当前(隐藏)桌面上的可见顶层窗口, 按 z 序自底向上用 PrintWindow 合成到画布并编码为 PNG。</summary>
    private static string BuildDesktopSnapshotJson(int maxWidth)
    {
        int virtualLeft = GetSystemMetrics(SmXVirtualScreen);
        int virtualTop = GetSystemMetrics(SmYVirtualScreen);
        int virtualWidth = GetSystemMetrics(SmCxVirtualScreen);
        int virtualHeight = GetSystemMetrics(SmCyVirtualScreen);
        if (virtualWidth <= 0 || virtualHeight <= 0)
        {
            virtualLeft = 0;
            virtualTop = 0;
            virtualWidth = GetSystemMetrics(0);
            virtualHeight = GetSystemMetrics(1);
        }
        if (virtualWidth <= 0 || virtualHeight <= 0)
        {
            virtualWidth = 1280;
            virtualHeight = 720;
        }

        List<SnapshotWindowInfo> windows = new List<SnapshotWindowInfo>();
        // 最小化的窗口在隐藏桌面里会缩成屏幕角落的小图标, 无法参与合成也不在可见窗口列表里;
        // 这里单独收集给预览小窗显示恢复入口(隐藏桌面没有任务栏, 最小化后只能靠恢复入口找回窗口)。
        List<SnapshotWindowInfo> minimizedWindows = new List<SnapshotWindowInfo>();
        EnumWindows(delegate(IntPtr windowHandle, IntPtr lParam)
        {
            if (!IsWindowVisible(windowHandle))
            {
                return true;
            }
            StringBuilder titleBuilder = new StringBuilder(512);
            GetWindowTextW(windowHandle, titleBuilder, titleBuilder.Capacity);
            StringBuilder classBuilder = new StringBuilder(256);
            GetClassNameW(windowHandle, classBuilder, classBuilder.Capacity);
            string className = classBuilder.ToString();
            for (int classIndex = 0; classIndex < ExcludedSnapshotWindowClasses.Length; classIndex++)
            {
                if (String.Equals(className, ExcludedSnapshotWindowClasses[classIndex], StringComparison.Ordinal))
                {
                    return true;
                }
            }
            if (IsIconic(windowHandle))
            {
                string minimizedTitle = titleBuilder.ToString();
                if (minimizedTitle.Length > 0)
                {
                    SnapshotWindowInfo minimizedInfo = new SnapshotWindowInfo();
                    minimizedInfo.Handle = windowHandle;
                    minimizedInfo.Title = minimizedTitle;
                    minimizedInfo.ClassName = className;
                    minimizedWindows.Add(minimizedInfo);
                }
                return true;
            }
            RECT rectangle;
            if (!GetWindowRect(windowHandle, out rectangle))
            {
                return true;
            }
            int width = rectangle.Right - rectangle.Left;
            int height = rectangle.Bottom - rectangle.Top;
            if (width < 48 || height < 48)
            {
                return true;
            }
            if (rectangle.Right <= virtualLeft || rectangle.Bottom <= virtualTop
                || rectangle.Left >= virtualLeft + virtualWidth || rectangle.Top >= virtualTop + virtualHeight)
            {
                return true;
            }
            SnapshotWindowInfo info = new SnapshotWindowInfo();
            info.Handle = windowHandle;
            info.Rectangle = rectangle;
            info.Title = titleBuilder.ToString();
            info.ClassName = className;
            windows.Add(info);
            return true;
        }, IntPtr.Zero);

        // 捕获区域默认整张虚拟屏幕; 有可见窗口时裁剪到窗口并集包围盒(与虚拟屏幕求交后取并集),
        // 避免额外显示器/虚拟显示器把整张虚拟屏幕纳入画布后预览里的窗口被缩得很小。
        int regionLeft = virtualLeft;
        int regionTop = virtualTop;
        int regionWidth = virtualWidth;
        int regionHeight = virtualHeight;
        string captureRegion = "virtual-screen";
        if (windows.Count > 0)
        {
            int unionLeft = Int32.MaxValue;
            int unionTop = Int32.MaxValue;
            int unionRight = Int32.MinValue;
            int unionBottom = Int32.MinValue;
            for (int windowIndex = 0; windowIndex < windows.Count; windowIndex++)
            {
                RECT windowRectangle = windows[windowIndex].Rectangle;
                int clippedLeft = Math.Max(windowRectangle.Left, virtualLeft);
                int clippedTop = Math.Max(windowRectangle.Top, virtualTop);
                int clippedRight = Math.Min(windowRectangle.Right, virtualLeft + virtualWidth);
                int clippedBottom = Math.Min(windowRectangle.Bottom, virtualTop + virtualHeight);
                if (clippedRight <= clippedLeft || clippedBottom <= clippedTop)
                {
                    continue;
                }
                if (clippedLeft < unionLeft)
                {
                    unionLeft = clippedLeft;
                }
                if (clippedTop < unionTop)
                {
                    unionTop = clippedTop;
                }
                if (clippedRight > unionRight)
                {
                    unionRight = clippedRight;
                }
                if (clippedBottom > unionBottom)
                {
                    unionBottom = clippedBottom;
                }
            }
            if (unionRight > unionLeft && unionBottom > unionTop
                && (unionRight - unionLeft) >= 16 && (unionBottom - unionTop) >= 16)
            {
                regionLeft = unionLeft;
                regionTop = unionTop;
                regionWidth = unionRight - unionLeft;
                regionHeight = unionBottom - unionTop;
                captureRegion = "windows";
            }
        }
        double scale = (double)maxWidth / (double)regionWidth;
        if (scale > 1.0)
        {
            scale = 1.0;
        }
        int outputWidth = (int)Math.Round(regionWidth * scale);
        int outputHeight = (int)Math.Round(regionHeight * scale);
        if (outputWidth < 1)
        {
            outputWidth = 1;
        }
        if (outputHeight < 1)
        {
            outputHeight = 1;
        }

        Bitmap canvas = null;
        List<SnapshotWindowInfo> blankClientWindows = new List<SnapshotWindowInfo>();
        try
        {
            // 用 32bppRgb(不带 alpha) 创建画布与窗口位图: PrintWindow 不写 alpha 通道,
            // 若用 Argb, 合成时会被当成全透明; Rgb 编码成 PNG 后是不透明画面。
            canvas = new Bitmap(outputWidth, outputHeight, PixelFormat.Format32bppRgb);
            using (Graphics canvasGraphics = Graphics.FromImage(canvas))
            {
                canvasGraphics.Clear(Color.FromArgb(255, 22, 23, 28));
                canvasGraphics.InterpolationMode = InterpolationMode.HighQualityBicubic;
                canvasGraphics.PixelOffsetMode = PixelOffsetMode.HighQuality;
                // EnumWindows 按 z 序从上到下枚举; 反向绘制, 先画底层再画顶层。
                for (int windowIndex = windows.Count - 1; windowIndex >= 0; windowIndex--)
                {
                    SnapshotWindowInfo info = windows[windowIndex];
                    int windowWidth = info.Rectangle.Right - info.Rectangle.Left;
                    int windowHeight = info.Rectangle.Bottom - info.Rectangle.Top;
                    if (windowWidth <= 0 || windowHeight <= 0 || windowWidth > 16384 || windowHeight > 16384)
                    {
                        continue;
                    }
                    try
                    {
                        using (Bitmap windowBitmap = new Bitmap(windowWidth, windowHeight, PixelFormat.Format32bppRgb))
                        {
                            bool captured = false;
                            using (Graphics windowGraphics = Graphics.FromImage(windowBitmap))
                            {
                                IntPtr deviceContext = windowGraphics.GetHdc();
                                try
                                {
                                    captured = PrintWindow(info.Handle, deviceContext, 2u);
                                    if (!captured)
                                    {
                                        captured = PrintWindow(info.Handle, deviceContext, 0u);
                                    }
                                }
                                finally
                                {
                                    windowGraphics.ReleaseHdc(deviceContext);
                                }
                            }
                            if (!captured)
                            {
                                continue;
                            }
                            // 记录客户区全黑的窗口(常见于 OpenGL / Direct3D9 等隐藏桌面抓不到的 GPU 画面), 供预览提示。
                            if (HasUniformlyBlankClientArea(info.Handle, windowBitmap, info.Rectangle))
                            {
                                blankClientWindows.Add(info);
                            }
                            RectangleF destination = new RectangleF(
                                (float)((info.Rectangle.Left - regionLeft) * scale),
                                (float)((info.Rectangle.Top - regionTop) * scale),
                                (float)(windowWidth * scale),
                                (float)(windowHeight * scale));
                            canvasGraphics.DrawImage(windowBitmap, destination);
                        }
                    }
                    catch (Exception)
                    {
                        // 窗口可能在抓取期间关闭或尺寸变化: 跳过该窗口, 继续合成其余窗口
                    }
                }
            }
            byte[] pngBytes;
            using (MemoryStream memoryStream = new MemoryStream())
            {
                canvas.Save(memoryStream, ImageFormat.Png);
                pngBytes = memoryStream.ToArray();
            }
            StringBuilder builder = new StringBuilder(pngBytes.Length * 2 + 1024);
            builder.Append("{\"ok\":true");
            builder.Append(",\"mimeType\":\"image/png\"");
            builder.Append(",\"pixelWidth\":").Append(outputWidth);
            builder.Append(",\"pixelHeight\":").Append(outputHeight);
            // screenLeft/Top/Width/Height 表示当前捕获区域(与 pixelWidth/Height 同比例), 客户端据此做坐标映射。
            builder.Append(",\"screenWidth\":").Append(regionWidth);
            builder.Append(",\"screenHeight\":").Append(regionHeight);
            builder.Append(",\"screenLeft\":").Append(regionLeft);
            builder.Append(",\"screenTop\":").Append(regionTop);
            builder.Append(",\"captureRegion\":\"").Append(captureRegion).Append("\"");
            builder.Append(",\"virtualScreenWidth\":").Append(virtualWidth);
            builder.Append(",\"virtualScreenHeight\":").Append(virtualHeight);
            builder.Append(",\"virtualScreenLeft\":").Append(virtualLeft);
            builder.Append(",\"virtualScreenTop\":").Append(virtualTop);
            builder.Append(",\"sessionId\":").Append(GetCurrentSessionId());
            List<SnapshotMonitorInfo> monitors = CollectSnapshotMonitors();
            bool virtualDisplayLikely = false;
            builder.Append(",\"monitors\":[");
            for (int monitorIndex = 0; monitorIndex < monitors.Count; monitorIndex++)
            {
                SnapshotMonitorInfo monitor = monitors[monitorIndex];
                if (monitor.VirtualLikely)
                {
                    virtualDisplayLikely = true;
                }
                if (monitorIndex > 0)
                {
                    builder.Append(',');
                }
                builder.Append("{\"deviceName\":\"").Append(EscapeJson(monitor.DeviceName)).Append("\"");
                builder.Append(",\"deviceString\":\"").Append(EscapeJson(monitor.DeviceString)).Append("\"");
                builder.Append(",\"deviceId\":\"").Append(EscapeJson(monitor.DeviceId)).Append("\"");
                builder.Append(",\"left\":").Append(monitor.Left);
                builder.Append(",\"top\":").Append(monitor.Top);
                builder.Append(",\"width\":").Append(monitor.Width);
                builder.Append(",\"height\":").Append(monitor.Height);
                builder.Append(",\"primary\":").Append(monitor.Primary ? "true" : "false");
                builder.Append(",\"virtualLikely\":").Append(monitor.VirtualLikely ? "true" : "false").Append('}');
            }
            builder.Append("],\"virtualDisplayLikely\":").Append(virtualDisplayLikely ? "true" : "false");
            builder.Append(",\"windows\":[");
            for (int windowIndex = 0; windowIndex < windows.Count; windowIndex++)
            {
                SnapshotWindowInfo info = windows[windowIndex];
                if (windowIndex > 0)
                {
                    builder.Append(',');
                }
                builder.Append("{\"windowId\":\"").Append(info.Handle.ToInt64().ToString()).Append("\"");
                builder.Append(",\"title\":\"").Append(EscapeJson(info.Title)).Append("\"");
                builder.Append(",\"className\":\"").Append(EscapeJson(info.ClassName)).Append("\"");
                builder.Append(",\"x\":").Append(info.Rectangle.Left);
                builder.Append(",\"y\":").Append(info.Rectangle.Top);
                builder.Append(",\"width\":").Append(info.Rectangle.Right - info.Rectangle.Left);
                builder.Append(",\"height\":").Append(info.Rectangle.Bottom - info.Rectangle.Top).Append('}');
            }
            builder.Append("],\"minimizedWindows\":[");
            for (int windowIndex = 0; windowIndex < minimizedWindows.Count; windowIndex++)
            {
                SnapshotWindowInfo info = minimizedWindows[windowIndex];
                if (windowIndex > 0)
                {
                    builder.Append(',');
                }
                builder.Append("{\"windowId\":\"").Append(info.Handle.ToInt64().ToString()).Append("\"");
                builder.Append(",\"title\":\"").Append(EscapeJson(info.Title)).Append("\"");
                builder.Append(",\"className\":\"").Append(EscapeJson(info.ClassName)).Append("\"}");
            }
            builder.Append("],\"blankClientWindows\":[");
            for (int windowIndex = 0; windowIndex < blankClientWindows.Count; windowIndex++)
            {
                SnapshotWindowInfo info = blankClientWindows[windowIndex];
                if (windowIndex > 0)
                {
                    builder.Append(',');
                }
                builder.Append("{\"windowId\":\"").Append(info.Handle.ToInt64().ToString()).Append("\"");
                builder.Append(",\"title\":\"").Append(EscapeJson(info.Title)).Append("\"");
                builder.Append(",\"className\":\"").Append(EscapeJson(info.ClassName)).Append("\"}");
            }
            builder.Append("],\"data\":\"").Append(Convert.ToBase64String(pngBytes)).Append("\"}");
            return builder.ToString();
        }
        catch (Exception error)
        {
            return BuildScreenshotErrorJson("CAPTURE_FAILED", "虚拟桌面预览抓取失败: " + error.Message);
        }
        finally
        {
            if (canvas != null)
            {
                canvas.Dispose();
            }
        }
    }

    /// <summary>
    /// --input-serve 模式: 人工接管输入服务(主桌面侧父进程)。
    /// 创建/打开隐藏桌面后, 以隐藏桌面为 lpDesktop 启动自身 --input-here 子进程并转发 stdin/stdout,
    /// 这样输入注入全部发生在隐藏桌面上下文内(WindowFromPoint/ScreenToClient/PostMessage 跨桌面不可用)。
    /// </summary>
    private static int RunInputServeMode(string desktopName)
    {
        string selfPath = GetSelfExecutablePath();
        if (selfPath == null)
        {
            Console.Error.WriteLine("VdHelperWrapper: 无法确定包装器自身路径");
            return 2;
        }
        IntPtr desktopHandle = EnsureDesktop(desktopName);
        if (desktopHandle == IntPtr.Zero)
        {
            Console.Error.WriteLine("VdHelperWrapper: 无法创建或打开隐藏桌面");
            return 2;
        }
        StringBuilder commandLine = new StringBuilder();
        commandLine.Append(QuoteArgument(selfPath)).Append(" --input-here");

        STARTUPINFO startupInfo = new STARTUPINFO();
        startupInfo.cb = Marshal.SizeOf(typeof(STARTUPINFO));
        startupInfo.lpDesktop = WindowStationName + "\\" + desktopName;
        startupInfo.dwFlags = StartfUseStdHandles;
        startupInfo.hStdInput = GetStdHandle(StdInputHandle);
        startupInfo.hStdOutput = GetStdHandle(StdOutputHandle);
        startupInfo.hStdError = GetStdHandle(StdErrorHandle);

        PROCESS_INFORMATION processInformation;
        bool created = CreateProcessW(selfPath, commandLine, IntPtr.Zero, IntPtr.Zero, true, CreateNoWindow,
            IntPtr.Zero, null, ref startupInfo, out processInformation);
        if (!created)
        {
            Console.Error.WriteLine("VdHelperWrapper: 启动人工接管输入子进程失败: " + Marshal.GetLastWin32Error());
            CloseDesktop(desktopHandle);
            return 2;
        }
        WaitForSingleObject(processInformation.hProcess, Infinite);
        uint exitCode = 0;
        GetExitCodeProcess(processInformation.hProcess, out exitCode);
        CloseHandle(processInformation.hThread);
        CloseHandle(processInformation.hProcess);
        CloseDesktop(desktopHandle);
        return unchecked((int)exitCode);
    }

    /// <summary>
    /// --input-here 模式: 在隐藏桌面上下文内读取制表符分隔的输入命令并注入窗口消息。
    /// 协议(每行): id \t action \t args... ; 回复: id \t ok 或 id \t error \t message
    /// </summary>
    private static int RunInputHereMode()
    {
        StreamReader reader = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false), false, 4096);
        StreamWriter writer = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false));
        writer.AutoFlush = true;
        string line;
        while ((line = reader.ReadLine()) != null)
        {
            if (line.Length == 0)
            {
                continue;
            }
            string reply = ProcessInputCommand(line);
            writer.WriteLine(reply);
        }
        return 0;
    }

    /// <summary>解析并执行一条输入命令, 返回制表符分隔的回复行。</summary>
    private static string ProcessInputCommand(string line)
    {
        string[] parts = line.Split('\t');
        string requestId = parts.Length > 0 ? parts[0] : "";
        if (parts.Length < 2)
        {
            return requestId + "\terror\tempty command";
        }
        string action = parts[1];
        try
        {
            if (action == "ping")
            {
                return requestId + "\tok";
            }
            if (action == "click")
            {
                if (parts.Length < 6)
                {
                    throw new ArgumentException("click 参数不足");
                }
                int screenX = Int32.Parse(parts[2], CultureInfo.InvariantCulture);
                int screenY = Int32.Parse(parts[3], CultureInfo.InvariantCulture);
                string button = parts[4];
                int clickCount = Int32.Parse(parts[5], CultureInfo.InvariantCulture);
                string modifiersText = parts.Length > 6 ? parts[6] : "";
                DoInputClick(screenX, screenY, button, clickCount, modifiersText);
                return requestId + "\tok";
            }
            if (action == "wheel")
            {
                if (parts.Length < 5)
                {
                    throw new ArgumentException("wheel 参数不足");
                }
                int screenX = Int32.Parse(parts[2], CultureInfo.InvariantCulture);
                int screenY = Int32.Parse(parts[3], CultureInfo.InvariantCulture);
                int delta = Int32.Parse(parts[4], CultureInfo.InvariantCulture);
                DoInputWheel(screenX, screenY, delta);
                return requestId + "\tok";
            }
            if (action == "text")
            {
                if (parts.Length < 3)
                {
                    throw new ArgumentException("text 参数不足");
                }
                byte[] bytes = Convert.FromBase64String(parts[2]);
                string text = Encoding.UTF8.GetString(bytes);
                DoInputText(text);
                return requestId + "\tok";
            }
            if (action == "key")
            {
                if (parts.Length < 3)
                {
                    throw new ArgumentException("key 参数不足");
                }
                string keyName = parts[2];
                string modifiersText = parts.Length > 3 ? parts[3] : "";
                DoInputKey(keyName, modifiersText);
                return requestId + "\tok";
            }
            if (action == "drag")
            {
                if (parts.Length < 6)
                {
                    throw new ArgumentException("drag 参数不足");
                }
                int fromX = Int32.Parse(parts[2], CultureInfo.InvariantCulture);
                int fromY = Int32.Parse(parts[3], CultureInfo.InvariantCulture);
                int toX = Int32.Parse(parts[4], CultureInfo.InvariantCulture);
                int toY = Int32.Parse(parts[5], CultureInfo.InvariantCulture);
                DoInputDrag(fromX, fromY, toX, toY);
                return requestId + "\tok";
            }
            if (action == "restore")
            {
                if (parts.Length < 3)
                {
                    throw new ArgumentException("restore 参数不足");
                }
                long windowHandleValue = Int64.Parse(parts[2], CultureInfo.InvariantCulture);
                DoInputRestore(new IntPtr(windowHandleValue));
                return requestId + "\tok";
            }
            throw new ArgumentException("未知输入动作: " + action);
        }
        catch (Exception error)
        {
            string message = error.Message.Replace("\t", " ").Replace("\r", " ").Replace("\n", " ");
            return requestId + "\terror\t" + message;
        }
    }

    /// <summary>判断目标窗口是否已经在其所属线程上处于激活/聚焦状态(隐藏桌面内通过目标线程的 GUI 状态查询)。</summary>
    private static bool IsHiddenWindowAlreadyActive(IntPtr windowHandle, uint targetThread)
    {
        if (targetThread == 0)
        {
            return false;
        }
        GUITHREADINFO guiInfo = new GUITHREADINFO();
        guiInfo.cbSize = Marshal.SizeOf(typeof(GUITHREADINFO));
        if (!GetGUIThreadInfo(targetThread, ref guiInfo))
        {
            return false;
        }
        if (guiInfo.hwndActive == windowHandle || guiInfo.hwndFocus == windowHandle)
        {
            return true;
        }
        if (guiInfo.hwndActive != IntPtr.Zero && GetAncestor(guiInfo.hwndActive, GaRoot) == windowHandle)
        {
            return true;
        }
        if (guiInfo.hwndFocus != IntPtr.Zero && GetAncestor(guiInfo.hwndFocus, GaRoot) == windowHandle)
        {
            return true;
        }
        return false;
    }

    /// <summary>
    /// 在隐藏桌面内把焦点切到指定顶层窗口(仅影响隐藏桌面, 不影响主桌面)。
    /// 目标窗口已激活时直接返回, 避免每次点击都 AttachThreadInput + SetForegroundWindow/SetFocus
    /// 导致窗口激活态反复变化、标题栏边框颜色闪烁。
    /// </summary>
    private static void FocusHiddenWindow(IntPtr windowHandle)
    {
        if (windowHandle == IntPtr.Zero)
        {
            return;
        }
        uint processId;
        uint targetThread = GetWindowThreadProcessId(windowHandle, out processId);
        if (IsHiddenWindowAlreadyActive(windowHandle, targetThread))
        {
            return;
        }
        uint currentThread = GetCurrentThreadId();
        bool attached = false;
        if (targetThread != 0 && targetThread != currentThread)
        {
            attached = AttachThreadInput(currentThread, targetThread, true);
        }
        try
        {
            SetForegroundWindow(windowHandle);
            SetFocus(windowHandle);
        }
        finally
        {
            if (attached)
            {
                AttachThreadInput(currentThread, targetThread, false);
            }
        }
    }

    /// <summary>解析点击修饰键(shift/ctrl/alt)为鼠标消息 wParam 标志。</summary>
    private static int MouseModifierFlags(string modifiersText)
    {
        int flags = 0;
        if (String.IsNullOrEmpty(modifiersText))
        {
            return flags;
        }
        string[] parts = modifiersText.Split(new char[] { ',' }, StringSplitOptions.RemoveEmptyEntries);
        for (int index = 0; index < parts.Length; index++)
        {
            string name = parts[index].Trim().ToLowerInvariant();
            if (name == "shift")
            {
                flags |= 0x0004;
            }
            else if (name == "ctrl" || name == "control")
            {
                flags |= 0x0008;
            }
        }
        return flags;
    }

    /// <summary>解析按键名称到虚拟键码; 不支持时返回 0。</summary>
    private static int ResolveVirtualKey(string keyName)
    {
        if (String.IsNullOrEmpty(keyName))
        {
            return 0;
        }
        string lowerName = keyName.ToLowerInvariant();
        switch (lowerName)
        {
            case "backspace": return 0x08;
            case "tab": return 0x09;
            case "enter":
            case "return": return 0x0D;
            case "escape":
            case "esc": return 0x1B;
            case "space": return 0x20;
            case "pageup": return 0x21;
            case "pagedown": return 0x22;
            case "end": return 0x23;
            case "home": return 0x24;
            case "arrowleft":
            case "left": return 0x25;
            case "arrowup":
            case "up": return 0x26;
            case "arrowright":
            case "right": return 0x27;
            case "arrowdown":
            case "down": return 0x28;
            case "insert": return 0x2D;
            case "delete":
            case "del": return 0x2E;
            case "win":
            case "meta":
            case "cmd": return 0x5B;
        }
        if (lowerName.Length >= 2 && lowerName[0] == 'f')
        {
            int functionNumber;
            if (Int32.TryParse(lowerName.Substring(1), out functionNumber) && functionNumber >= 1 && functionNumber <= 12)
            {
                return 0x70 + functionNumber - 1;
            }
        }
        if (keyName.Length == 1)
        {
            char character = keyName[0];
            if (character >= 'a' && character <= 'z')
            {
                return 0x41 + (character - 'a');
            }
            if (character >= 'A' && character <= 'Z')
            {
                return 0x41 + (character - 'A');
            }
            if (character >= '0' && character <= '9')
            {
                return 0x30 + (character - '0');
            }
            switch (character)
            {
                case ' ': return 0x20;
                case '-': return 0xBD;
                case '=': return 0xBB;
                case '[': return 0xDB;
                case ']': return 0xDD;
                case '\\': return 0xDC;
                case ';': return 0xBA;
                case '\'': return 0xDE;
                case ',': return 0xBC;
                case '.': return 0xBE;
                case '/': return 0xBF;
                case '`': return 0xC0;
            }
        }
        return 0;
    }

    /// <summary>
    /// 向隐藏桌面的目标窗口投递输入消息, 并检查 PostMessageW 的返回值。
    /// 窗口卡死导致消息队列已满时 PostMessageW 会失败(Win32 错误 1816), 不能静默当作成功;
    /// 否则预览会显示一次输入完成, 用户却只看到悬停高亮而看不到任何实际动作。
    /// </summary>
    private static void PostInputMessageOrThrow(IntPtr targetHandle, uint message, IntPtr wParam, IntPtr lParam)
    {
        if (PostMessageW(targetHandle, message, wParam, lParam))
        {
            return;
        }
        int errorCode = Marshal.GetLastWin32Error();
        if (errorCode == ErrorNotEnoughQuota)
        {
            throw new InvalidOperationException("目标窗口没有响应：消息队列已满（Win32 错误 1816）。该窗口可能已卡住，请重新打开应用后再试");
        }
        throw new InvalidOperationException("无法向目标窗口投递输入消息（Win32 错误 " + errorCode.ToString(CultureInfo.InvariantCulture) + "）");
    }

    /// <summary>发送一次键盘按下/抬起消息(带扫描码 lParam)。</summary>
    private static void PostKeyMessage(IntPtr targetHandle, int virtualKey, bool keyDown)
    {
        uint scanCode = MapVirtualKeyW((uint)virtualKey, 0);
        uint lParamValue = 1u | (scanCode << 16);
        if (!keyDown)
        {
            lParamValue |= 0xC0000000u;
        }
        PostInputMessageOrThrow(targetHandle, keyDown ? WmKeyDown : WmKeyUp, new IntPtr(virtualKey), new IntPtr(unchecked((long)lParamValue)));
    }

    /// <summary>按下或抬起一组修饰键(按给定顺序或反序)。</summary>
    private static void SendModifierKeys(IntPtr targetHandle, string modifiersText, bool keyDown)
    {
        if (String.IsNullOrEmpty(modifiersText))
        {
            return;
        }
        string[] parts = modifiersText.Split(new char[] { ',' }, StringSplitOptions.RemoveEmptyEntries);
        for (int step = 0; step < parts.Length; step++)
        {
            int index = keyDown ? step : parts.Length - 1 - step;
            string name = parts[index].Trim().ToLowerInvariant();
            int virtualKey = 0;
            if (name == "ctrl" || name == "control")
            {
                virtualKey = 0x11;
            }
            else if (name == "shift")
            {
                virtualKey = 0x10;
            }
            else if (name == "alt")
            {
                virtualKey = 0x12;
            }
            else if (name == "win" || name == "meta")
            {
                virtualKey = 0x5B;
            }
            if (virtualKey != 0)
            {
                PostKeyMessage(targetHandle, virtualKey, keyDown);
                Thread.Sleep(10);
            }
        }
    }

    /// <summary>确保有可用的输入目标窗口: 优先上次点击命中的窗口, 其次按上次点击坐标重新命中。</summary>
    private static IntPtr EnsureInputTarget()
    {
        if (inputHasTarget && inputTargetHandle != IntPtr.Zero && IsWindow(inputTargetHandle))
        {
            return inputTargetHandle;
        }
        if (inputHasTarget)
        {
            IntPtr hit = WindowFromPoint(inputLastScreenPoint);
            if (hit != IntPtr.Zero)
            {
                inputTargetHandle = hit;
                return hit;
            }
        }
        throw new InvalidOperationException("请先在虚拟桌面预览中点击要操作的目标位置");
    }

    /// <summary>向窗口查询指定屏幕坐标的命中测试结果(WM_NCHITTEST); 超时或失败返回 0。</summary>
    private static int QueryWindowHitTest(IntPtr windowHandle, POINT screenPoint)
    {
        if (windowHandle == IntPtr.Zero)
        {
            return 0;
        }
        IntPtr result;
        IntPtr succeeded = SendMessageTimeoutW(windowHandle, WmNcHitTest, IntPtr.Zero, MakeLParam(screenPoint.X, screenPoint.Y), SmtoAbortIfHung, 500, out result);
        if (succeeded == IntPtr.Zero)
        {
            return 0;
        }
        return unchecked((int)result.ToInt64());
    }

    /// <summary>判断命中测试结果是否属于标题栏系统按钮(最小化/最大化/关闭/帮助)。</summary>
    private static bool IsCaptionButtonHitTest(int hitTestCode)
    {
        return hitTestCode == HitTestMinButton || hitTestCode == HitTestMaxButton
            || hitTestCode == HitTestClose || hitTestCode == HitTestHelp;
    }

    /// <summary>
    /// 点击标题栏系统按钮(最小化/最大化/关闭): 这些按钮位于窗口非客户区, 客户区鼠标消息
    /// 不会触发系统按钮; 实测仅 PostMessage WM_NCLBUTTONDOWN/UP 也不生效(DefWindowProc
    /// 的非客户区按钮处理依赖真实鼠标状态), 因此按命中码直接投递对应的 WM_SYSCOMMAND:
    /// 关闭=SC_CLOSE, 最小化=SC_MINIMIZE, 最大化按钮已最大化时发 SC_RESTORE 否则 SC_MAXIMIZE。
    /// 不额外切换窗口焦点, 避免标题栏激活态闪烁。
    /// </summary>
    private static void SendCaptionButtonClick(IntPtr rootHandle, int hitTestCode)
    {
        int systemCommand = 0;
        if (hitTestCode == HitTestClose)
        {
            systemCommand = ScClose;
        }
        else if (hitTestCode == HitTestMinButton)
        {
            systemCommand = ScMinimize;
        }
        else if (hitTestCode == HitTestMaxButton)
        {
            systemCommand = IsZoomed(rootHandle) ? ScRestore : ScMaximize;
        }
        else if (hitTestCode == HitTestHelp)
        {
            systemCommand = ScContextHelp;
        }
        if (systemCommand == 0)
        {
            return;
        }
        PostInputMessageOrThrow(rootHandle, WmSysCommand, new IntPtr(systemCommand), IntPtr.Zero);
        Thread.Sleep(40);
    }

    /// <summary>读取窗口类名, 失败返回空字符串。</summary>
    private static string ReadWindowClassName(IntPtr windowHandle)
    {
        StringBuilder classBuilder = new StringBuilder(256);
        GetClassNameW(windowHandle, classBuilder, classBuilder.Capacity);
        return classBuilder.ToString();
    }

    /// <summary>判断窗口是否为系统弹出菜单窗口(类名 #32768)。</summary>
    private static bool IsMenuPopupWindow(IntPtr windowHandle)
    {
        if (windowHandle == IntPtr.Zero)
        {
            return false;
        }
        return String.Equals(ReadWindowClassName(windowHandle), "#32768", StringComparison.Ordinal);
    }

    /// <summary>枚举当前隐藏桌面上可见的弹出菜单窗口(类名 #32768), 按 z 序从上到下。</summary>
    private static List<IntPtr> CollectVisibleMenuPopups()
    {
        List<IntPtr> popupHandles = new List<IntPtr>();
        EnumWindows(delegate(IntPtr windowHandle, IntPtr lParam)
        {
            if (!IsWindowVisible(windowHandle))
            {
                return true;
            }
            if (IsMenuPopupWindow(windowHandle))
            {
                popupHandles.Add(windowHandle);
            }
            return true;
        }, IntPtr.Zero);
        return popupHandles;
    }

    /// <summary>通过弹出菜单窗口的 MN_GETHMENU 消息取到对应的菜单句柄, 失败返回 IntPtr.Zero。</summary>
    private static IntPtr ReadPopupMenuHandle(IntPtr popupHandle)
    {
        if (popupHandle == IntPtr.Zero)
        {
            return IntPtr.Zero;
        }
        IntPtr reply;
        IntPtr succeeded = SendMessageTimeoutW(popupHandle, MnGetHMenu, IntPtr.Zero, IntPtr.Zero, SmtoAbortIfHung, 500, out reply);
        if (succeeded == IntPtr.Zero)
        {
            return IntPtr.Zero;
        }
        return reply;
    }

    /// <summary>判断屏幕坐标是否落在矩形内(右、下边界按半开区间处理, 避免点中相邻菜单项)。</summary>
    private static bool RectangleContainsPoint(RECT rectangle, POINT point)
    {
        return point.X >= rectangle.Left && point.X < rectangle.Right
            && point.Y >= rectangle.Top && point.Y < rectangle.Bottom;
    }

    /// <summary>向菜单/弹出菜单窗口投递一次虚拟按键(附带扫描码), 用于键盘导航与关闭菜单。</summary>
    private static void PostMenuVirtualKey(IntPtr targetHandle, int virtualKey, int holdMilliseconds)
    {
        uint scanCode = MapVirtualKeyW((uint)virtualKey, 0);
        uint downLParamValue = 1u | (scanCode << 16);
        uint upLParamValue = downLParamValue | 0xC0000000u;
        PostMessageW(targetHandle, WmKeyDown, new IntPtr(virtualKey), new IntPtr(unchecked((long)downLParamValue)));
        Thread.Sleep(holdMilliseconds);
        PostMessageW(targetHandle, WmKeyUp, new IntPtr(virtualKey), new IntPtr(unchecked((long)upLParamValue)));
    }

    /// <summary>关闭当前隐藏桌面上所有可见的弹出菜单(含子菜单); 返回关闭前是否存在弹出菜单。</summary>
    private static bool CloseVisibleMenuPopups(IntPtr fallbackOwnerHandle)
    {
        List<IntPtr> popupHandles = CollectVisibleMenuPopups();
        if (popupHandles.Count == 0)
        {
            return false;
        }
        // 实测向 #32768 弹出窗口投递 ESC 虽能关掉菜单, 却会让所有者窗口的菜单模态循环残留,
        // 之后再用 SC_KEYMENU 打不开任何菜单; 改为向弹出菜单的所有者窗口投递 WM_CANCELMODE,
        // 菜单可干净关闭, 且后续菜单仍能正常打开。
        for (int popupIndex = 0; popupIndex < popupHandles.Count; popupIndex++)
        {
            IntPtr ownerHandle = GetWindow(popupHandles[popupIndex], GwOwner);
            if (ownerHandle == IntPtr.Zero)
            {
                ownerHandle = fallbackOwnerHandle;
            }
            if (ownerHandle != IntPtr.Zero)
            {
                PostMessageW(ownerHandle, WmCancelMode, IntPtr.Zero, IntPtr.Zero);
            }
        }
        // 等弹出菜单窗口全部消失(最多约 1 秒)
        for (int waitStep = 0; waitStep < 20; waitStep++)
        {
            Thread.Sleep(50);
            if (CollectVisibleMenuPopups().Count == 0)
            {
                break;
            }
        }
        // 个别窗口的所有者句柄取不到或未响应时, 再向点击命中的回退窗口补发一次
        if (CollectVisibleMenuPopups().Count > 0 && fallbackOwnerHandle != IntPtr.Zero)
        {
            PostMessageW(fallbackOwnerHandle, WmCancelMode, IntPtr.Zero, IntPtr.Zero);
            for (int waitStep = 0; waitStep < 10; waitStep++)
            {
                Thread.Sleep(50);
                if (CollectVisibleMenuPopups().Count == 0)
                {
                    break;
                }
            }
        }
        Thread.Sleep(40);
        return true;
    }

    /// <summary>读取菜单当前的显式高亮项索引(MFS_HILITE), 无显式高亮返回 -1。</summary>
    private static int FindHighlightedMenuItem(IntPtr menuHandle)
    {
        int itemCount = GetMenuItemCount(menuHandle);
        for (int index = 0; index < itemCount; index++)
        {
            uint state = GetMenuState(menuHandle, (uint)index, MfByPosition);
            if (state == 0xFFFFFFFFu)
            {
                continue;
            }
            if ((state & MfsHilite) != 0)
            {
                return index;
            }
        }
        return -1;
    }

    /// <summary>判断菜单项是否为不可选中的分隔符或禁用项(真实点击不触发任何动作)。</summary>
    private static bool IsMenuItemUnselectable(IntPtr menuHandle, int itemIndex)
    {
        uint state = GetMenuState(menuHandle, (uint)itemIndex, MfByPosition);
        if (state == 0xFFFFFFFFu)
        {
            return true;
        }
        if ((state & MfSeparator) != 0)
        {
            return true;
        }
        if ((state & (MfGrayed | MfDisabled)) != 0)
        {
            return true;
        }
        return false;
    }

    /// <summary>
    /// 判断顶级菜单栏项是否处于禁用(灰显)状态。
    /// 注意: 带下拉子菜单的顶级项, GetMenuState 返回值会带上子菜单相关高位标志(如 0x800),
    /// 不能套用弹出菜单项的「分隔符」判断, 否则会把正常顶级菜单误判为分隔符而点不开。
    /// </summary>
    private static bool IsMenuBarItemDisabled(IntPtr mainMenuHandle, int itemIndex)
    {
        uint state = GetMenuState(mainMenuHandle, (uint)itemIndex, MfByPosition);
        if (state == 0xFFFFFFFFu)
        {
            return true;
        }
        return (state & (MfGrayed | MfDisabled)) != 0;
    }

    /// <summary>从菜单项文本中解析 &amp; 后的助记字符(跳过 &amp;&amp; 字面量), 没有助记符返回 '\0'。</summary>
    private static char ExtractMenuMnemonicCharacter(IntPtr menuHandle, int itemIndex)
    {
        StringBuilder textBuilder = new StringBuilder(256);
        GetMenuStringW(menuHandle, (uint)itemIndex, textBuilder, textBuilder.Capacity, MfByPosition);
        string rawText = textBuilder.ToString();
        for (int index = 0; index < rawText.Length; index++)
        {
            if (rawText[index] != '&')
            {
                continue;
            }
            if (index + 1 < rawText.Length && rawText[index + 1] == '&')
            {
                index++;
                continue;
            }
            if (index + 1 < rawText.Length)
            {
                return Char.ToUpperInvariant(rawText[index + 1]);
            }
        }
        return '\0';
    }

    /// <summary>
    /// 判断指定助记字符在菜单栏所有顶级项中是否唯一。
    /// 部分应用多个顶级菜单使用同一助记符(或没有 &amp; 助记符), 此时 SC_KEYMENU 加字符不可靠, 需要走键盘导航。
    /// </summary>
    private static bool IsTopLevelMnemonicUnique(IntPtr mainMenuHandle, int menuCount, int clickedIndex, char mnemonicCharacter)
    {
        if (mnemonicCharacter == '\0')
        {
            return false;
        }
        for (int index = 0; index < menuCount; index++)
        {
            if (index == clickedIndex)
            {
                continue;
            }
            char otherMnemonic = ExtractMenuMnemonicCharacter(mainMenuHandle, index);
            if (otherMnemonic != '\0' && Char.ToUpperInvariant(otherMnemonic) == Char.ToUpperInvariant(mnemonicCharacter))
            {
                return false;
            }
        }
        return true;
    }

    /// <summary>轮询等待指定 HMENU 对应的 #32768 弹出菜单窗口出现; 出现返回 true, 超时返回 false。</summary>
    private static bool WaitForPopupMenuHandle(IntPtr expectedMenuHandle, int timeoutMilliseconds)
    {
        if (expectedMenuHandle == IntPtr.Zero)
        {
            return false;
        }
        int waitedMilliseconds = 0;
        while (waitedMilliseconds <= timeoutMilliseconds)
        {
            List<IntPtr> popupHandles = CollectVisibleMenuPopups();
            for (int popupIndex = 0; popupIndex < popupHandles.Count; popupIndex++)
            {
                if (ReadPopupMenuHandle(popupHandles[popupIndex]) == expectedMenuHandle)
                {
                    return true;
                }
            }
            Thread.Sleep(25);
            waitedMilliseconds += 25;
        }
        return false;
    }

    /// <summary>
    /// 通用菜单栏打开方式(不依赖助记符): WM_SYSCOMMAND / SC_KEYMENU 的 lParam 传 0 进入菜单栏键盘选择模式,
    /// 再用向右键在当前高亮的顶级项间移动(用 GetMenuState 的 MFS_HILITE 判断高亮位置), 到位后按向下键展开下拉菜单。
    /// 这样没有 &amp; 助记符或助记符重复的顶级菜单也能打开, 对任意标准 Win32 菜单栏应用都适用。
    /// </summary>
    private static bool OpenMenuBarByNavigation(IntPtr rootHandle, IntPtr mainMenuHandle, int menuCount, int clickedIndex, IntPtr expectedPopupMenuHandle)
    {
        PostMessageW(rootHandle, WmSysCommand, new IntPtr(ScKeyMenu), IntPtr.Zero);
        // 等菜单栏进入键盘选择模式并出现高亮项(跨进程查询顶级项 state 的 MFS_HILITE)
        int currentHighlight = -1;
        for (int waitStep = 0; waitStep < 20; waitStep++)
        {
            Thread.Sleep(25);
            currentHighlight = FindHighlightedMenuItem(mainMenuHandle);
            if (currentHighlight >= 0)
            {
                break;
            }
        }
        if (currentHighlight < 0)
        {
            return false;
        }
        // 向右键会按顺序循环经过所有顶级项(含禁用项), 步数上限留出回绕余量
        int maximumMoves = menuCount + 2;
        for (int move = 0; move < maximumMoves; move++)
        {
            if (currentHighlight == clickedIndex)
            {
                break;
            }
            int previousHighlight = currentHighlight;
            PostMenuVirtualKey(rootHandle, VkRight, 30);
            currentHighlight = -1;
            for (int waitStep = 0; waitStep < 12; waitStep++)
            {
                Thread.Sleep(25);
                int nowHighlight = FindHighlightedMenuItem(mainMenuHandle);
                if (nowHighlight >= 0 && nowHighlight != previousHighlight)
                {
                    currentHighlight = nowHighlight;
                    break;
                }
            }
            if (currentHighlight < 0)
            {
                return false;
            }
        }
        if (currentHighlight != clickedIndex)
        {
            return false;
        }
        PostMenuVirtualKey(rootHandle, VkDown, 30);
        return WaitForPopupMenuHandle(expectedPopupMenuHandle, 500);
    }

    /// <summary>
    /// 点击窗口原生菜单栏(WM_NCHITTEST 返回 HTMENU)的顶级菜单项。
    /// 菜单栏属于窗口非客户区, 客户区鼠标消息点不到; 这里用 GetMenuItemRect 定位点击的顶级项:
    /// 已打开的同一菜单再次点击则关闭(切换); 否则优先用 WM_SYSCOMMAND / SC_KEYMENU 加助记字符打开下拉菜单,
    /// 助记符缺失、重复或打开失败时回退到菜单栏键盘导航(SC_KEYMENU lParam=0 + 向右键 + 向下键), 兼容不同应用。
    /// </summary>
    private static void HandleMenuBarClick(IntPtr rootHandle, POINT point)
    {
        IntPtr mainMenuHandle = GetMenu(rootHandle);
        if (mainMenuHandle == IntPtr.Zero)
        {
            return;
        }
        int menuCount = GetMenuItemCount(mainMenuHandle);
        int clickedIndex = -1;
        for (int index = 0; index < menuCount; index++)
        {
            RECT itemRectangle;
            if (!GetMenuItemRect(rootHandle, mainMenuHandle, (uint)index, out itemRectangle))
            {
                continue;
            }
            if (RectangleContainsPoint(itemRectangle, point))
            {
                clickedIndex = index;
                break;
            }
        }
        if (clickedIndex < 0)
        {
            // 点在菜单栏空白处: 与真实行为一致, 只收起已打开的菜单
            CloseVisibleMenuPopups(rootHandle);
            return;
        }
        IntPtr clickedSubMenuHandle = GetSubMenu(mainMenuHandle, clickedIndex);
        // 记录当前打开菜单对应的菜单句柄, 用于判断「再次点击同一顶级项 = 关闭」
        bool sameMenuWasOpen = false;
        List<IntPtr> openPopups = CollectVisibleMenuPopups();
        for (int popupIndex = 0; popupIndex < openPopups.Count; popupIndex++)
        {
            IntPtr openMenuHandle = ReadPopupMenuHandle(openPopups[popupIndex]);
            if (openMenuHandle != IntPtr.Zero && openMenuHandle == clickedSubMenuHandle)
            {
                sameMenuWasOpen = true;
                break;
            }
        }
        CloseVisibleMenuPopups(rootHandle);
        if (sameMenuWasOpen)
        {
            return;
        }
        if (clickedSubMenuHandle == IntPtr.Zero)
        {
            return;
        }
        if (IsMenuBarItemDisabled(mainMenuHandle, clickedIndex))
        {
            // 顶级菜单整体不可用(灰显)时与真实点击一致, 不弹出菜单也不报错
            return;
        }
        FocusHiddenWindow(rootHandle);
        bool menuOpened = false;
        char mnemonicCharacter = ExtractMenuMnemonicCharacter(mainMenuHandle, clickedIndex);
        if (IsTopLevelMnemonicUnique(mainMenuHandle, menuCount, clickedIndex, mnemonicCharacter))
        {
            PostInputMessageOrThrow(rootHandle, WmSysCommand, new IntPtr(ScKeyMenu), new IntPtr((int)mnemonicCharacter));
            menuOpened = WaitForPopupMenuHandle(clickedSubMenuHandle, 400);
        }
        if (!menuOpened)
        {
            // 助记符缺失、重复或未生效: 清理可能残留的菜单与菜单栏键盘模式, 再改用通用键盘导航打开
            CloseVisibleMenuPopups(rootHandle);
            if (FindHighlightedMenuItem(mainMenuHandle) >= 0)
            {
                PostMessageW(rootHandle, WmCancelMode, IntPtr.Zero, IntPtr.Zero);
                Thread.Sleep(40);
            }
            menuOpened = OpenMenuBarByNavigation(rootHandle, mainMenuHandle, menuCount, clickedIndex, clickedSubMenuHandle);
        }
        if (!menuOpened)
        {
            // 仍未打开时收起菜单栏键盘模式, 避免留下高亮状态
            PostMessageW(rootHandle, WmCancelMode, IntPtr.Zero, IntPtr.Zero);
        }
        Thread.Sleep(40);
    }

    /// <summary>
    /// 点击原生弹出菜单(#32768)中的菜单项: 用 GetMenuItemRect 定位点击项, 用方向键把高亮移到目标项,
    /// 再按回车/向右键激活(带子菜单的项按向右键展开子菜单)。
    /// 实测对 #32768 投递客户区鼠标消息只会让菜单关闭而不激活, 必须向弹出窗口投递键盘消息;
    /// 方向键会依次经过禁用项(也会高亮), 只跳过分隔符, 因此导航步数要按全部非分隔符项计算。
    /// </summary>
    private static void HandleMenuPopupClick(IntPtr popupHandle, POINT point)
    {
        IntPtr popupMenuHandle = ReadPopupMenuHandle(popupHandle);
        if (popupMenuHandle == IntPtr.Zero)
        {
            return;
        }
        int itemCount = GetMenuItemCount(popupMenuHandle);
        if (itemCount <= 0)
        {
            return;
        }
        int clickedIndex = -1;
        for (int index = 0; index < itemCount; index++)
        {
            RECT itemRectangle;
            if (!GetMenuItemRect(IntPtr.Zero, popupMenuHandle, (uint)index, out itemRectangle))
            {
                continue;
            }
            if (RectangleContainsPoint(itemRectangle, point))
            {
                clickedIndex = index;
                break;
            }
        }
        if (clickedIndex < 0)
        {
            return;
        }
        // 禁用项与分隔符按真实行为忽略, 保持菜单打开
        if (IsMenuItemUnselectable(popupMenuHandle, clickedIndex))
        {
            return;
        }
        // 收集全部非分隔符项(含禁用项): 方向键导航会经过它们, 步数上限要和实际可达序列一致
        List<int> navigableIndexes = new List<int>();
        for (int index = 0; index < itemCount; index++)
        {
            uint state = GetMenuState(popupMenuHandle, (uint)index, MfByPosition);
            if (state == 0xFFFFFFFFu)
            {
                continue;
            }
            if ((state & MfSeparator) != 0)
            {
                continue;
            }
            navigableIndexes.Add(index);
        }
        if (navigableIndexes.Count == 0)
        {
            return;
        }
        int currentHighlight = FindHighlightedMenuItem(popupMenuHandle);
        bool targetHighlighted = currentHighlight == clickedIndex;
        if (!targetHighlighted && currentHighlight < 0 && clickedIndex == navigableIndexes[0])
        {
            // 菜单刚弹出时第一项处于隐式高亮状态(跨进程查不到 MFS_HILITE), 按回车即可激活
            targetHighlighted = true;
        }
        if (!targetHighlighted)
        {
            int maximumSteps = navigableIndexes.Count + 2;
            for (int step = 0; step < maximumSteps; step++)
            {
                int highlightBeforeMove = FindHighlightedMenuItem(popupMenuHandle);
                PostMenuVirtualKey(popupHandle, VkDown, 30);
                // 等菜单处理方向键并更新高亮状态(每轮最多等 300 毫秒)
                for (int waitStep = 0; waitStep < 15; waitStep++)
                {
                    Thread.Sleep(20);
                    int highlightNow = FindHighlightedMenuItem(popupMenuHandle);
                    if (highlightNow >= 0 && highlightNow == clickedIndex)
                    {
                        targetHighlighted = true;
                        break;
                    }
                    if (highlightNow >= 0 && highlightNow != highlightBeforeMove)
                    {
                        break;
                    }
                }
                if (targetHighlighted)
                {
                    break;
                }
            }
        }
        if (!targetHighlighted)
        {
            // 未能把高亮移到目标项时按兵不动, 避免误触发其他菜单项(例如退出)
            return;
        }
        bool hasSubMenu = GetSubMenu(popupMenuHandle, clickedIndex) != IntPtr.Zero;
        PostMenuVirtualKey(popupHandle, hasSubMenu ? VkRight : VkReturn, 30);
        // 等菜单执行命令(关闭弹出菜单)或展开子菜单
        Thread.Sleep(120);
    }

    private static void DoInputClick(int screenX, int screenY, string button, int clickCount, string modifiersText)
    {
        if (clickCount < 1)
        {
            clickCount = 1;
        }
        if (clickCount > 2)
        {
            clickCount = 2;
        }
        string normalizedButton = (button ?? "left").Trim().ToLowerInvariant();
        if (normalizedButton != "left" && normalizedButton != "right" && normalizedButton != "middle")
        {
            throw new ArgumentException("不支持的鼠标按键: " + button);
        }
        POINT point = new POINT();
        point.X = screenX;
        point.Y = screenY;
        IntPtr targetHandle = WindowFromPoint(point);
        if (targetHandle == IntPtr.Zero)
        {
            throw new InvalidOperationException("该坐标位置没有可操作的窗口");
        }
        IntPtr rootHandle = GetAncestor(targetHandle, GaRoot);
        if (rootHandle == IntPtr.Zero)
        {
            rootHandle = targetHandle;
        }
        // 先做非客户区命中测试: 标题栏的最小化/最大化/关闭按钮属于非客户区, 必须走 NC 消息。
        int hitTestCode = QueryWindowHitTest(rootHandle, point);
        // 原生弹出菜单(#32768): 点击菜单项走键盘消息激活, 客户区鼠标消息只会让菜单关闭而不激活
        if (normalizedButton == "left" && IsMenuPopupWindow(rootHandle))
        {
            HandleMenuPopupClick(rootHandle, point);
            return;
        }
        // 原生菜单栏(WM_NCHITTEST 返回 HTMENU): 点击顶级菜单项打开/切换/关闭下拉菜单
        if (normalizedButton == "left" && hitTestCode == HitTestMenu && GetMenu(rootHandle) != IntPtr.Zero)
        {
            inputTargetHandle = rootHandle;
            inputRootHandle = rootHandle;
            inputLastScreenPoint = point;
            inputHasTarget = true;
            HandleMenuBarClick(rootHandle, point);
            return;
        }
        // 已有弹出菜单打开时点击菜单外区域: 与真实行为一致, 收起菜单并吞掉这次点击
        if (CloseVisibleMenuPopups(rootHandle))
        {
            return;
        }
        if (normalizedButton == "left" && clickCount == 1 && IsCaptionButtonHitTest(hitTestCode))
        {
            inputRootHandle = rootHandle;
            inputLastScreenPoint = point;
            SendCaptionButtonClick(rootHandle, hitTestCode);
            return;
        }
        if (normalizedButton == "left" && hitTestCode == HitTestCaption)
        {
            // 点击标题栏空白处: 只激活窗口; 不发送客户区鼠标消息(负坐标会被窗口误判为内容区点击)。
            inputRootHandle = rootHandle;
            inputLastScreenPoint = point;
            FocusHiddenWindow(rootHandle);
            return;
        }
        inputTargetHandle = targetHandle;
        inputRootHandle = rootHandle;
        inputLastScreenPoint = point;
        inputHasTarget = true;
        FocusHiddenWindow(rootHandle);

        POINT clientPoint = point;
        ScreenToClient(targetHandle, ref clientPoint);
        IntPtr lparam = MakeLParam(clientPoint.X, clientPoint.Y);
        uint downMessage = WmLButtonDown;
        uint upMessage = WmLButtonUp;
        int downWParamValue = 1 | MouseModifierFlags(modifiersText);
        if (normalizedButton == "right")
        {
            downMessage = WmRButtonDown;
            upMessage = WmRButtonUp;
            downWParamValue = 2 | MouseModifierFlags(modifiersText);
        }
        else if (normalizedButton == "middle")
        {
            downMessage = WmMButtonDown;
            upMessage = WmMButtonUp;
            downWParamValue = 0x10 | MouseModifierFlags(modifiersText);
        }
        IntPtr downWParam = new IntPtr(downWParamValue);
        PostInputMessageOrThrow(targetHandle, WmMouseMove, IntPtr.Zero, lparam);
        for (int index = 0; index < clickCount; index++)
        {
            if (index > 0 && normalizedButton == "left")
            {
                PostInputMessageOrThrow(targetHandle, WmLButtonDblClk, downWParam, lparam);
            }
            else
            {
                PostInputMessageOrThrow(targetHandle, downMessage, downWParam, lparam);
            }
            Thread.Sleep(20);
            PostInputMessageOrThrow(targetHandle, upMessage, IntPtr.Zero, lparam);
            if (index + 1 < clickCount)
            {
                Thread.Sleep(40);
            }
        }
        // 点击前已激活过目标窗口, 这里不再重复切换焦点: 重复 SetForegroundWindow/SetFocus 会让标题栏激活态闪烁并抢走被点击控件的焦点。
        Thread.Sleep(30);
    }

    private static void DoInputWheel(int screenX, int screenY, int delta)
    {
        POINT point = new POINT();
        point.X = screenX;
        point.Y = screenY;
        IntPtr targetHandle = WindowFromPoint(point);
        if (targetHandle == IntPtr.Zero)
        {
            throw new InvalidOperationException("该坐标位置没有可操作的窗口");
        }
        inputTargetHandle = targetHandle;
        IntPtr rootHandle = GetAncestor(targetHandle, GaRoot);
        if (rootHandle != IntPtr.Zero)
        {
            inputRootHandle = rootHandle;
        }
        inputLastScreenPoint = point;
        inputHasTarget = true;
        // WM_MOUSEWHEEL 的 lParam 是屏幕坐标, wParam 高字为有符号滚动量。
        IntPtr wparam = new IntPtr(unchecked((long)(uint)(delta << 16)));
        IntPtr lparam = MakeLParam(screenX, screenY);
        PostInputMessageOrThrow(targetHandle, WmMouseWheel, wparam, lparam);
    }

    private static void DoInputText(string text)
    {
        if (String.IsNullOrEmpty(text))
        {
            return;
        }
        IntPtr targetHandle = EnsureInputTarget();
        for (int index = 0; index < text.Length; index++)
        {
            char character = text[index];
            if (character == '\r')
            {
                continue;
            }
            if (character == '\n')
            {
                PostKeyMessage(targetHandle, 0x0D, true);
                Thread.Sleep(10);
                PostKeyMessage(targetHandle, 0x0D, false);
                continue;
            }
            PostInputMessageOrThrow(targetHandle, WmChar, new IntPtr((long)character), new IntPtr(1));
            if ((index & 15) == 15)
            {
                Thread.Sleep(1);
            }
        }
    }

    private static void DoInputKey(string keyName, string modifiersText)
    {
        int virtualKey = ResolveVirtualKey(keyName);
        if (virtualKey == 0)
        {
            throw new ArgumentException("不支持的按键: " + keyName);
        }
        IntPtr targetHandle = EnsureInputTarget();
        SendModifierKeys(targetHandle, modifiersText, true);
        PostKeyMessage(targetHandle, virtualKey, true);
        Thread.Sleep(25);
        PostKeyMessage(targetHandle, virtualKey, false);
        SendModifierKeys(targetHandle, modifiersText, false);
    }

    private static void DoInputDrag(int fromX, int fromY, int toX, int toY)
    {
        POINT startPoint = new POINT();
        startPoint.X = fromX;
        startPoint.Y = fromY;
        IntPtr targetHandle = WindowFromPoint(startPoint);
        if (targetHandle == IntPtr.Zero)
        {
            throw new InvalidOperationException("起点位置没有可操作的窗口");
        }
        IntPtr rootHandle = GetAncestor(targetHandle, GaRoot);
        if (rootHandle == IntPtr.Zero)
        {
            rootHandle = targetHandle;
        }
        inputTargetHandle = targetHandle;
        inputRootHandle = rootHandle;
        inputLastScreenPoint = startPoint;
        inputHasTarget = true;
        FocusHiddenWindow(rootHandle);

        POINT startClient = startPoint;
        ScreenToClient(targetHandle, ref startClient);
        PostInputMessageOrThrow(targetHandle, WmMouseMove, IntPtr.Zero, MakeLParam(startClient.X, startClient.Y));
        PostInputMessageOrThrow(targetHandle, WmLButtonDown, new IntPtr(1), MakeLParam(startClient.X, startClient.Y));
        int steps = 12;
        for (int step = 1; step <= steps; step++)
        {
            POINT movePoint = new POINT();
            movePoint.X = fromX + (toX - fromX) * step / steps;
            movePoint.Y = fromY + (toY - fromY) * step / steps;
            ScreenToClient(targetHandle, ref movePoint);
            PostInputMessageOrThrow(targetHandle, WmMouseMove, new IntPtr(1), MakeLParam(movePoint.X, movePoint.Y));
            Thread.Sleep(15);
        }
        POINT endPoint = new POINT();
        endPoint.X = toX;
        endPoint.Y = toY;
        ScreenToClient(targetHandle, ref endPoint);
        PostInputMessageOrThrow(targetHandle, WmLButtonUp, IntPtr.Zero, MakeLParam(endPoint.X, endPoint.Y));
        // 与点击一致: 拖动前已激活目标窗口, 拖动结束不再重复切换焦点, 避免标题栏激活态闪烁。
        Thread.Sleep(30);
    }

    /// <summary>
    /// 恢复隐藏桌面内已最小化的窗口: 发送 WM_SYSCOMMAND SC_RESTORE。
    /// 隐藏桌面没有任务栏, 最小化后的窗口无法通过点击找回, 由预览小窗的恢复入口调用。
    /// </summary>
    private static void DoInputRestore(IntPtr windowHandle)
    {
        if (windowHandle == IntPtr.Zero || !IsWindow(windowHandle))
        {
            throw new InvalidOperationException("要恢复的窗口不存在或已关闭");
        }
        if (!PostMessageW(windowHandle, WmSysCommand, new IntPtr(ScRestore), IntPtr.Zero))
        {
            int errorCode = Marshal.GetLastWin32Error();
            throw new InvalidOperationException("无法恢复最小化窗口（Win32 错误 " + errorCode.ToString(CultureInfo.InvariantCulture) + "）");
        }
        Thread.Sleep(40);
    }

    private static void WriteLaunchResult(bool ok, int processId, string desktopName, string errorMessage)
    {
        StringBuilder builder = new StringBuilder();
        builder.Append("{\"ok\":").Append(ok ? "true" : "false");
        builder.Append(",\"pid\":").Append(processId);
        builder.Append(",\"desktop\":\"").Append(desktopName.Replace("\\", "\\\\").Replace("\"", "\\\"")).Append("\"");
        if (!ok)
        {
            builder.Append(",\"error\":\"").Append((errorMessage ?? "unknown").Replace("\\", "\\\\").Replace("\"", "\\\"")).Append("\"");
        }
        builder.Append("}");
        Console.WriteLine(builder.ToString());
    }

    public static int Main(string[] arguments)
    {
        try
        {
            Console.OutputEncoding = new UTF8Encoding(false);
        }
        catch (Exception)
        {
            // 某些无控制台宿主可能拒绝设置编码, 忽略即可
        }
        EnableDpiAwareness();
        try
        {
            string desktopName = ResolveDesktopName();
            if (arguments.Length > 0 && String.Equals(arguments[0], "--launch", StringComparison.Ordinal))
            {
                return RunLaunchMode(desktopName, arguments, 1);
            }
            if (arguments.Length > 0 && String.Equals(arguments[0], "--screenshot", StringComparison.Ordinal))
            {
                return RunScreenshotMode(desktopName, arguments, 1);
            }
            if (arguments.Length > 0 && String.Equals(arguments[0], "--screenshot-here", StringComparison.Ordinal))
            {
                return RunScreenshotHereMode(arguments, 1);
            }
            if (arguments.Length > 0 && String.Equals(arguments[0], "--desktop-snapshot", StringComparison.Ordinal))
            {
                return RunDesktopSnapshotMode(desktopName, arguments, 1);
            }
            if (arguments.Length > 0 && String.Equals(arguments[0], "--desktop-snapshot-here", StringComparison.Ordinal))
            {
                return RunDesktopSnapshotHereMode(arguments, 1);
            }
            if (arguments.Length > 0 && String.Equals(arguments[0], "--pick-exe", StringComparison.Ordinal))
            {
                return RunPickExecutableMode();
            }
            if (arguments.Length > 0 && String.Equals(arguments[0], "--input-serve", StringComparison.Ordinal))
            {
                return RunInputServeMode(desktopName);
            }
            if (arguments.Length > 0 && String.Equals(arguments[0], "--input-here", StringComparison.Ordinal))
            {
                return RunInputHereMode();
            }
            return RunServeMode(desktopName, arguments, 0);
        }
        catch (Exception error)
        {
            Console.Error.WriteLine("VdHelperWrapper: 未处理异常: " + error.ToString());
            return 4;
        }
    }
}
