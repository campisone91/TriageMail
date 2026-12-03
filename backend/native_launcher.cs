using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("TriageMail")]
[assembly: AssemblyProduct("TriageMail")]
[assembly: AssemblyVersion("2.4.0.0")]

namespace TriageMailLauncher
{
    internal static class NativeMethods
    {
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern bool SetDllDirectory(string lpPathName);

        [DllImport("shell32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern int SetCurrentProcessExplicitAppUserModelID(string AppID);

        [DllImport("user32.dll")]
        public static extern bool SetProcessDPIAware();

        [DllImport("user32.dll")]
        public static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [DllImport("dwmapi.dll")]
        public static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        public static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string lpName);

        [DllImport("kernel32.dll")]
        public static extern bool SetInformationJobObject(IntPtr hJob, int infoType, IntPtr lpJobObjectInfo, uint cbJobObjectInfoLength);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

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

        public static IntPtr CreateKillOnCloseJob()
        {
            IntPtr hJob = CreateJobObject(IntPtr.Zero, null);
            if (hJob == IntPtr.Zero) return IntPtr.Zero;

            var info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            info.BasicLimitInformation.LimitFlags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            int length = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
            IntPtr ptr = Marshal.AllocHGlobal(length);
            try
            {
                Marshal.StructureToPtr(info, ptr, false);
                SetInformationJobObject(hJob, 9, ptr, (uint)length);
            }
            finally
            {
                Marshal.FreeHGlobal(ptr);
            }
            return hJob;
        }
    }

    internal sealed class MainForm : Form
    {
        private readonly string _baseDir;
        private readonly int _port;
        private readonly string _url;
        private Process _backendProc;
        private IntPtr _jobHandle;
        private WebView2 _webView;
        private Label _loadingLabel;
        private NotifyIcon _notifyIcon;

        public MainForm(string baseDir, int port)
        {
            _baseDir = baseDir;
            _port = port;
            _url = "http://127.0.0.1:" + port;

            Text = "TriageMail";
            StartPosition = FormStartPosition.CenterScreen;
            Size = new Size(1380, 870);
            MinimumSize = new Size(960, 620);
            BackColor = Color.FromArgb(11, 14, 20);
            ForeColor = Color.FromArgb(241, 245, 249);

            string iconPath = Path.Combine(_baseDir, "frontend", "app_icon.ico");
            if (File.Exists(iconPath))
            {
                Icon = new Icon(iconPath);
            }

            _notifyIcon = new NotifyIcon
            {
                Icon = Icon ?? SystemIcons.Application,
                Text = "TriageMail",
                Visible = true
            };
            EventHandler bringToFront = (s, e) =>
            {
                if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
                Show();
                Activate();
                NativeMethods.SetForegroundWindow(Handle);
            };
            _notifyIcon.DoubleClick += bringToFront;
            _notifyIcon.BalloonTipClicked += bringToFront;

            _loadingLabel = new Label
            {
                Text = "Avvio di TriageMail in corso...",
                Dock = DockStyle.Fill,
                TextAlign = ContentAlignment.MiddleCenter,
                Font = new Font("Segoe UI", 12f, FontStyle.Regular),
                ForeColor = Color.FromArgb(139, 152, 177),
                BackColor = Color.FromArgb(11, 14, 20)
            };
            Controls.Add(_loadingLabel);

            HandleCreated += (s, e) =>
            {
                int dark = 1;
                NativeMethods.DwmSetWindowAttribute(Handle, 20, ref dark, sizeof(int));
            };

            Shown += async (s, e) => await InitializeAsync();
            FormClosing += OnMainFormClosing;
        }

        private void StartPythonBackendIfNeeded()
        {
            if (Program.IsBackendReady(_port))
            {
                return;
            }

            string pythonw = Path.Combine(_baseDir, ".venv", "Scripts", "pythonw.exe");
            if (!File.Exists(pythonw))
            {
                pythonw = "pythonw.exe";
            }

            var psi = new ProcessStartInfo
            {
                FileName = pythonw,
                Arguments = string.Format("\"{0}\" --no-window --port {1}", Path.Combine(_baseDir, "app.py"), _port),
                WorkingDirectory = _baseDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden
            };

            _jobHandle = NativeMethods.CreateKillOnCloseJob();
            _backendProc = Process.Start(psi);
            if (_backendProc != null && _jobHandle != IntPtr.Zero)
            {
                try { NativeMethods.AssignProcessToJobObject(_jobHandle, _backendProc.Handle); } catch { }
            }
        }

        private async Task InitializeAsync()
        {
            try
            {
                await Task.Run(() => StartPythonBackendIfNeeded());

                _webView = new WebView2
                {
                    Dock = DockStyle.Fill,
                    DefaultBackgroundColor = Color.FromArgb(11, 14, 20),
                    Visible = false
                };
                Controls.Add(_webView);

                string userDataDir = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "TriageMail",
                    "WebView2Data"
                );
                var env = await CoreWebView2Environment.CreateAsync(null, userDataDir);
                await _webView.EnsureCoreWebView2Async(env);

                var settings = _webView.CoreWebView2.Settings;
                settings.AreDefaultContextMenusEnabled = false;
                settings.AreDevToolsEnabled = false;
                settings.IsStatusBarEnabled = false;
                settings.IsWebMessageEnabled = true;

                _webView.CoreWebView2.PermissionRequested += (s, e) =>
                {
                    if (e.PermissionKind == CoreWebView2PermissionKind.Notifications)
                    {
                        e.State = CoreWebView2PermissionState.Allow;
                    }
                };

                _webView.CoreWebView2.WebMessageReceived += (s, e) =>
                {
                    try
                    {
                        string msg = e.TryGetWebMessageAsString();
                        if (!string.IsNullOrEmpty(msg) && msg.StartsWith("NOTIFY|", StringComparison.Ordinal))
                        {
                            string[] parts = msg.Split(new[] { '|' }, 3);
                            string title = parts.Length > 1 && !string.IsNullOrWhiteSpace(parts[1]) ? parts[1] : "TriageMail";
                            string body = parts.Length > 2 ? parts[2] : "";
                            if (_notifyIcon != null)
                            {
                                _notifyIcon.ShowBalloonTip(4500, title, body, ToolTipIcon.None);
                            }
                        }
                    }
                    catch { }
                };

                _webView.CoreWebView2.DocumentTitleChanged += (s, e) =>
                {
                    string t = _webView.CoreWebView2.DocumentTitle;
                    if (!string.IsNullOrWhiteSpace(t)) Text = t;
                };

                _webView.CoreWebView2.WindowCloseRequested += (s, e) => Close();

                _webView.CoreWebView2.NewWindowRequested += (s, e) =>
                {
                    e.Handled = true;
                    if (!string.IsNullOrEmpty(e.Uri) &&
                        (e.Uri.StartsWith("http://", StringComparison.OrdinalIgnoreCase) ||
                         e.Uri.StartsWith("https://", StringComparison.OrdinalIgnoreCase)))
                    {
                        try { Process.Start(new ProcessStartInfo(e.Uri) { UseShellExecute = true }); } catch { }
                    }
                };

                bool ready = await Task.Run(() =>
                {
                    var sw = Stopwatch.StartNew();
                    while (sw.ElapsedMilliseconds < 15000)
                    {
                        if (Program.IsBackendReady(_port)) return true;
                        Thread.Sleep(100);
                    }
                    return false;
                });

                if (!ready)
                {
                    _loadingLabel.Text = "Impossibile avviare il servizio locale di TriageMail.";
                    return;
                }

                _webView.NavigationCompleted += (s, e) =>
                {
                    if (_loadingLabel != null)
                    {
                        Controls.Remove(_loadingLabel);
                        _loadingLabel.Dispose();
                        _loadingLabel = null;
                    }
                    _webView.Visible = true;
                };

                _webView.CoreWebView2.Navigate(_url);
            }
            catch (Exception ex)
            {
                if (_loadingLabel != null)
                {
                    _loadingLabel.Text = "Errore inizializzazione finestra WebView2: " + ex.Message;
                }
            }
        }

        private void OnMainFormClosing(object sender, FormClosingEventArgs e)
        {
            try
            {
                if (_notifyIcon != null)
                {
                    _notifyIcon.Visible = false;
                    _notifyIcon.Dispose();
                    _notifyIcon = null;
                }
            }
            catch { }

            try
            {
                if (_backendProc != null && !_backendProc.HasExited)
                {
                    try { _backendProc.Kill(); } catch { }
                }
            }
            catch { }
        }
    }

    internal static class Program
    {
        private static string BaseDir;
        private static string WebViewLibDir;

        [STAThread]
        public static void Main(string[] args)
        {
            BaseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            try { File.Delete(Path.Combine(BaseDir, "TriageMail.old.exe")); } catch { }
            WebViewLibDir = Path.Combine(BaseDir, ".venv", "Lib", "site-packages", "webview", "lib");

            string nativeLoaderDir = Path.Combine(WebViewLibDir, "runtimes", "win-x64", "native");
            if (Directory.Exists(nativeLoaderDir))
            {
                NativeMethods.SetDllDirectory(nativeLoaderDir);
            }

            AppDomain.CurrentDomain.AssemblyResolve += OnAssemblyResolve;

            NativeMethods.SetCurrentProcessExplicitAppUserModelID("Campisone.TriageMail.NativeApp");
            NativeMethods.SetProcessDPIAware();

            bool createdNew;
            using (var mutex = new Mutex(true, @"Local\CampisoneTriageMailSingleInstance", out createdNew))
            {
                if (!createdNew)
                {
                    FocusExistingProcess();
                    return;
                }

                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                RunApp();
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static void RunApp()
        {
            int port = PickPort(8765);
            Application.Run(new MainForm(BaseDir, port));
        }

        private static int PickPort(int preferred)
        {
            if (IsBackendReady(preferred)) return preferred;
            try
            {
                var l = new TcpListener(IPAddress.Loopback, preferred);
                l.Start();
                l.Stop();
                return preferred;
            }
            catch
            {
                var l = new TcpListener(IPAddress.Loopback, 0);
                l.Start();
                int free = ((IPEndPoint)l.LocalEndpoint).Port;
                l.Stop();
                return free;
            }
        }

        private static Assembly OnAssemblyResolve(object sender, ResolveEventArgs args)
        {
            string shortName = new AssemblyName(args.Name).Name + ".dll";
            string candidate = Path.Combine(WebViewLibDir, shortName);
            if (File.Exists(candidate))
            {
                return Assembly.LoadFrom(candidate);
            }
            return null;
        }

        private static void FocusExistingProcess()
        {
            try
            {
                var current = Process.GetCurrentProcess();
                foreach (var p in Process.GetProcessesByName(current.ProcessName))
                {
                    if (p.Id != current.Id && p.MainWindowHandle != IntPtr.Zero)
                    {
                        NativeMethods.ShowWindow(p.MainWindowHandle, 9); // SW_RESTORE
                        NativeMethods.SetForegroundWindow(p.MainWindowHandle);
                        break;
                    }
                }
            }
            catch { }
        }

        public static bool IsBackendReady(int port)
        {
            try
            {
                var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/api/status");
                req.Timeout = 500;
                using (var resp = (HttpWebResponse)req.GetResponse())
                {
                    if (resp.StatusCode != HttpStatusCode.OK) return false;
                    using (var reader = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                    {
                        string body = reader.ReadToEnd();
                        return body.Contains("triagemail");
                    }
                }
            }
            catch
            {
                return false;
            }
        }
    }
}
