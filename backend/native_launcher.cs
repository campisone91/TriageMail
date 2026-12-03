using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("TriageMail")]
[assembly: AssemblyProduct("TriageMail")]
[assembly: AssemblyVersion("2.6.0.0")]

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
        public const string ShowEventName = @"Local\CampisoneTriageMailShowEvent";

        private readonly string _baseDir;
        private int _port;
        private string _url;
        private Process _backendProc;
        private IntPtr _jobHandle;
        private WebView2 _webView;
        private Panel _loadingPanel;
        private Label _loadingLabel;
        private Button _retryButton;
        private NotifyIcon _notifyIcon;
        private ContextMenuStrip _trayMenu;
        private EventWaitHandle _showEvent;
        private System.Windows.Forms.Timer _bgNotifTimer;

        private readonly object _stderrLock = new object();
        private readonly StringBuilder _stderrBuffer = new StringBuilder();
        private readonly HashSet<string> _shownNotifIds = new HashSet<string>(StringComparer.Ordinal);
        private readonly Queue<string> _shownNotifOrder = new Queue<string>();

        private bool _initializing;
        private bool _forceExit;
        private bool _closeToTray = true;
        private bool _startMinimized;
        private bool _shownTrayHintOnce;
        private bool _backendReadyDone;
        private bool _pollingNotifications;
        private int _notifCursor;
        private string _lastBalloonEmail = "";

        public MainForm(string baseDir, int port, bool cliMinimized)
        {
            _baseDir = baseDir;
            _port = port;
            _url = "http://127.0.0.1:" + port;

            LoadInitialConfigFlags(cliMinimized);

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

            BuildTrayIconAndMenu();
            StartShowEventListener();

            _loadingPanel = new Panel
            {
                Dock = DockStyle.Fill,
                BackColor = Color.FromArgb(11, 14, 20)
            };

            _loadingLabel = new Label
            {
                Text = "Avvio di TriageMail in corso...",
                AutoSize = false,
                Size = new Size(760, 120),
                TextAlign = ContentAlignment.MiddleCenter,
                Font = new Font("Segoe UI", 11.5f, FontStyle.Regular),
                ForeColor = Color.FromArgb(139, 152, 177),
                BackColor = Color.FromArgb(11, 14, 20)
            };

            _retryButton = new Button
            {
                Text = "Riprova",
                Visible = false,
                Size = new Size(130, 36),
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(59, 130, 246),
                ForeColor = Color.White,
                Font = new Font("Segoe UI", 10f, FontStyle.Bold),
                Cursor = Cursors.Hand
            };
            _retryButton.FlatAppearance.BorderSize = 0;
            _retryButton.Click += async (s, e) => await RetryStartupAsync();

            _loadingPanel.Controls.Add(_loadingLabel);
            _loadingPanel.Controls.Add(_retryButton);
            _loadingPanel.Resize += (s, e) => LayoutLoadingControls();
            Controls.Add(_loadingPanel);
            LayoutLoadingControls();

            _bgNotifTimer = new System.Windows.Forms.Timer { Interval = 3500 };
            _bgNotifTimer.Tick += async (s, e) => await PollBackgroundNotificationsAsync();

            HandleCreated += (s, e) =>
            {
                int dark = 1;
                NativeMethods.DwmSetWindowAttribute(Handle, 20, ref dark, sizeof(int));
            };

            Shown += async (s, e) =>
            {
                if (_startMinimized)
                {
                    _startMinimized = false;
                    Hide();
                }
                await InitializeAsync();
            };
            FormClosing += OnMainFormClosing;
        }

        private void LoadInitialConfigFlags(bool cliMinimized)
        {
            _startMinimized = cliMinimized;
            try
            {
                string cfgPath = Path.Combine(_baseDir, ".triagemail_config.json");
                if (File.Exists(cfgPath))
                {
                    string json = File.ReadAllText(cfgPath, Encoding.UTF8);
                    var mClose = Regex.Match(json, "\"close_to_tray\"\\s*:\\s*(true|false)", RegexOptions.IgnoreCase);
                    if (mClose.Success)
                    {
                        _closeToTray = string.Equals(mClose.Groups[1].Value, "true", StringComparison.OrdinalIgnoreCase);
                    }
                    if (!cliMinimized)
                    {
                        var mMin = Regex.Match(json, "\"start_minimized\"\\s*:\\s*(true|false)", RegexOptions.IgnoreCase);
                        if (mMin.Success && string.Equals(mMin.Groups[1].Value, "true", StringComparison.OrdinalIgnoreCase))
                        {
                            _startMinimized = true;
                        }
                    }
                }
            }
            catch { }
        }

        private void BuildTrayIconAndMenu()
        {
            _trayMenu = new ContextMenuStrip();
            var openItem = new ToolStripMenuItem("Apri TriageMail")
            {
                Font = new Font("Segoe UI", 9f, FontStyle.Bold)
            };
            openItem.Click += (s, e) => RestoreFromTray();

            var settingsItem = new ToolStripMenuItem("Impostazioni generali...");
            settingsItem.Click += (s, e) =>
            {
                RestoreFromTray();
                PostCommandToWeb("OPEN_SETTINGS");
            };

            var checkNowItem = new ToolStripMenuItem("Controlla nuove email");
            checkNowItem.Click += (s, e) =>
            {
                PostCommandToWeb("REFRESH_MAIL");
            };

            var exitItem = new ToolStripMenuItem("Esci completamente");
            exitItem.Click += (s, e) =>
            {
                _forceExit = true;
                Close();
            };

            _trayMenu.Items.Add(openItem);
            _trayMenu.Items.Add(checkNowItem);
            _trayMenu.Items.Add(settingsItem);
            _trayMenu.Items.Add(new ToolStripSeparator());
            _trayMenu.Items.Add(exitItem);

            _notifyIcon = new NotifyIcon
            {
                Icon = Icon ?? SystemIcons.Application,
                Text = "TriageMail",
                ContextMenuStrip = _trayMenu,
                Visible = true
            };

            _notifyIcon.DoubleClick += (s, e) => RestoreFromTray();
            _notifyIcon.BalloonTipClicked += (s, e) =>
            {
                string targetEmail = _lastBalloonEmail;
                _lastBalloonEmail = "";
                RestoreFromTray();
                if (!string.IsNullOrEmpty(targetEmail))
                {
                    PostCommandToWeb("SWITCH_ACCOUNT|" + targetEmail);
                }
            };
        }

        private void StartShowEventListener()
        {
            try
            {
                _showEvent = new EventWaitHandle(false, EventResetMode.AutoReset, ShowEventName);
                var thread = new Thread(() =>
                {
                    while (!_forceExit)
                    {
                        try
                        {
                            if (_showEvent != null && _showEvent.WaitOne(1000))
                            {
                                if (_forceExit || IsDisposed) break;
                                BeginInvoke(new Action(RestoreFromTray));
                            }
                        }
                        catch { break; }
                    }
                })
                {
                    IsBackground = true,
                    Name = "TriageMailShowListener"
                };
                thread.Start();
            }
            catch { }
        }

        public void RestoreFromTray()
        {
            try
            {
                Show();
                if (WindowState == FormWindowState.Minimized)
                {
                    WindowState = FormWindowState.Normal;
                }
                Activate();
                NativeMethods.ShowWindow(Handle, 9); // SW_RESTORE
                NativeMethods.SetForegroundWindow(Handle);
            }
            catch { }
        }

        private void PostCommandToWeb(string command)
        {
            try
            {
                if (_webView != null && _webView.CoreWebView2 != null)
                {
                    _webView.CoreWebView2.PostWebMessageAsString(command);
                }
            }
            catch { }
        }

        private void ShowDeduplicatedBalloon(string notifId, string title, string body, string accountEmail = "")
        {
            if (_notifyIcon == null) return;
            if (!string.IsNullOrEmpty(notifId))
            {
                lock (_shownNotifIds)
                {
                    if (_shownNotifIds.Contains(notifId)) return;
                    _shownNotifIds.Add(notifId);
                    _shownNotifOrder.Enqueue(notifId);
                    while (_shownNotifOrder.Count > 200)
                    {
                        string old = _shownNotifOrder.Dequeue();
                        _shownNotifIds.Remove(old);
                    }
                }
            }
            _lastBalloonEmail = accountEmail ?? "";
            string safeTitle = string.IsNullOrWhiteSpace(title) ? "TriageMail" : title;
            string safeBody = string.IsNullOrWhiteSpace(body) ? "Nuova email ricevuta" : body;
            try
            {
                _notifyIcon.ShowBalloonTip(5000, safeTitle, safeBody, ToolTipIcon.Info);
            }
            catch { }
        }

        private async Task PollBackgroundNotificationsAsync()
        {
            if (!_backendReadyDone || _pollingNotifications || _forceExit) return;
            _pollingNotifications = true;
            try
            {
                int cursor = _notifCursor;
                int port = _port;
                string rawJson = await Task.Run(() => FetchPendingNotificationsJson(port, cursor));
                if (string.IsNullOrEmpty(rawJson)) return;

                var mClose = Regex.Match(rawJson, "\"close_to_tray\"\\s*:\\s*(true|false)", RegexOptions.IgnoreCase);
                if (mClose.Success)
                {
                    _closeToTray = string.Equals(mClose.Groups[1].Value, "true", StringComparison.OrdinalIgnoreCase);
                }

                var mCursor = Regex.Match(rawJson, "\"cursor\"\\s*:\\s*(\\d+)");
                int nextCursor = cursor;
                if (mCursor.Success)
                {
                    int.TryParse(mCursor.Groups[1].Value, out nextCursor);
                }

                if (nextCursor > _notifCursor)
                {
                    _notifCursor = nextCursor;
                    // Estrai singoli oggetti notifica dall'array JSON
                    var itemMatches = Regex.Matches(
                        rawJson,
                        "\\{\\s*\"seq\"\\s*:\\s*\\d+\\s*,\\s*\"id\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"\\s*,\\s*\"title\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"\\s*,\\s*\"body\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"\\s*,\\s*\"email\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\""
                    );
                    foreach (Match m in itemMatches)
                    {
                        string id = UnescapeJsonString(m.Groups[1].Value);
                        string title = UnescapeJsonString(m.Groups[2].Value);
                        string body = UnescapeJsonString(m.Groups[3].Value);
                        string email = UnescapeJsonString(m.Groups[4].Value);
                        ShowDeduplicatedBalloon(id, title, body, email);
                    }
                }
            }
            catch { }
            finally
            {
                _pollingNotifications = false;
            }
        }

        private static string UnescapeJsonString(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return "";
            try
            {
                return Regex.Unescape(raw);
            }
            catch
            {
                return raw.Replace("\\\"", "\"").Replace("\\\\", "\\");
            }
        }

        private static string FetchPendingNotificationsJson(int port, int afterCursor)
        {
            try
            {
                var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/api/notifications/pending?after=" + afterCursor);
                req.Proxy = null;
                req.Timeout = 1800;
                req.ReadWriteTimeout = 1800;
                using (var resp = (HttpWebResponse)req.GetResponse())
                {
                    if (resp.StatusCode != HttpStatusCode.OK) return null;
                    using (var reader = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                    {
                        return reader.ReadToEnd();
                    }
                }
            }
            catch
            {
                return null;
            }
        }

        private void LayoutLoadingControls()
        {
            if (_loadingPanel == null || _loadingLabel == null || _retryButton == null) return;
            int w = Math.Min(760, Math.Max(320, _loadingPanel.ClientSize.Width - 64));
            _loadingLabel.Size = new Size(w, 120);
            _loadingLabel.Left = (_loadingPanel.ClientSize.Width - _loadingLabel.Width) / 2;
            _loadingLabel.Top = (_loadingPanel.ClientSize.Height - _loadingLabel.Height) / 2 - 20;
            _retryButton.Left = (_loadingPanel.ClientSize.Width - _retryButton.Width) / 2;
            _retryButton.Top = _loadingLabel.Bottom + 12;
        }

        private void ShowStartupError(string message)
        {
            if (_loadingLabel != null)
            {
                _loadingLabel.ForeColor = Color.FromArgb(248, 113, 113);
                _loadingLabel.Text = message;
            }
            if (_retryButton != null)
            {
                _retryButton.Visible = true;
            }
            LayoutLoadingControls();
        }

        private string GetStderrTail()
        {
            lock (_stderrLock)
            {
                string raw = _stderrBuffer.ToString().Trim();
                if (string.IsNullOrEmpty(raw)) return "";
                string[] lines = raw.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
                if (lines.Length == 0) return "";
                string last = lines[lines.Length - 1].Trim();
                return last.Length > 220 ? last.Substring(0, 220) + "..." : last;
            }
        }

        private void StopBackendProcess()
        {
            try
            {
                if (_backendProc != null && !_backendProc.HasExited)
                {
                    try { _backendProc.Kill(); } catch { }
                    try { _backendProc.WaitForExit(1500); } catch { }
                }
            }
            catch { }
            _backendProc = null;
        }

        private async Task RetryStartupAsync()
        {
            if (_initializing) return;
            StopBackendProcess();
            _port = Program.PickPort(8765);
            _url = "http://127.0.0.1:" + _port;
            if (_retryButton != null) _retryButton.Visible = false;
            if (_loadingLabel != null)
            {
                _loadingLabel.ForeColor = Color.FromArgb(139, 152, 177);
                _loadingLabel.Text = "Riavvio del servizio locale di TriageMail in corso...";
            }
            await InitializeAsync();
        }

        private void StartPythonBackendIfNeeded()
        {
            if (Program.IsBackendReady(_port, 1000))
            {
                return;
            }

            lock (_stderrLock)
            {
                _stderrBuffer.Clear();
            }

            string pythonExe = Path.Combine(_baseDir, ".venv", "Scripts", "python.exe");
            if (!File.Exists(pythonExe))
            {
                pythonExe = Path.Combine(_baseDir, ".venv", "Scripts", "pythonw.exe");
            }
            if (!File.Exists(pythonExe))
            {
                pythonExe = "pythonw.exe";
            }

            var psi = new ProcessStartInfo
            {
                FileName = pythonExe,
                Arguments = string.Format("\"{0}\" --no-window --port {1}", Path.Combine(_baseDir, "app.py"), _port),
                WorkingDirectory = _baseDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden,
                RedirectStandardError = true
            };

            if (_jobHandle == IntPtr.Zero)
            {
                _jobHandle = NativeMethods.CreateKillOnCloseJob();
            }
            _backendProc = new Process { StartInfo = psi };
            _backendProc.ErrorDataReceived += (s, e) =>
            {
                if (!string.IsNullOrEmpty(e.Data))
                {
                    lock (_stderrLock)
                    {
                        if (_stderrBuffer.Length < 4096)
                        {
                            _stderrBuffer.AppendLine(e.Data);
                        }
                    }
                }
            };
            _backendProc.Start();
            try { _backendProc.BeginErrorReadLine(); } catch { }
            if (_backendProc != null && _jobHandle != IntPtr.Zero)
            {
                try { NativeMethods.AssignProcessToJobObject(_jobHandle, _backendProc.Handle); } catch { }
            }
        }

        private async Task InitializeAsync()
        {
            if (_initializing) return;
            _initializing = true;
            try
            {
                await Task.Run(() => StartPythonBackendIfNeeded());

                if (_webView == null)
                {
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
                            if (string.IsNullOrEmpty(msg)) return;

                            if (string.Equals(msg, "FORCE_EXIT", StringComparison.Ordinal))
                            {
                                _forceExit = true;
                                Close();
                                return;
                            }

                            if (msg.StartsWith("SET_CLOSE_TO_TRAY|", StringComparison.Ordinal))
                            {
                                string flag = msg.Substring("SET_CLOSE_TO_TRAY|".Length).Trim();
                                _closeToTray = string.Equals(flag, "true", StringComparison.OrdinalIgnoreCase);
                                return;
                            }

                            if (msg.StartsWith("NOTIFYID|", StringComparison.Ordinal))
                            {
                                string[] parts = msg.Split(new[] { '|' }, 5);
                                string nid = parts.Length > 1 ? parts[1] : "";
                                string accEmail = parts.Length > 2 ? parts[2] : "";
                                string title = parts.Length > 3 ? parts[3] : "TriageMail";
                                string body = parts.Length > 4 ? parts[4] : "";
                                ShowDeduplicatedBalloon(nid, title, body, accEmail);
                                return;
                            }

                            if (msg.StartsWith("NOTIFY|", StringComparison.Ordinal))
                            {
                                string[] parts = msg.Split(new[] { '|' }, 3);
                                string title = parts.Length > 1 && !string.IsNullOrWhiteSpace(parts[1]) ? parts[1] : "TriageMail";
                                string body = parts.Length > 2 ? parts[2] : "";
                                ShowDeduplicatedBalloon("", title, body, "");
                            }
                        }
                        catch { }
                    };

                    _webView.CoreWebView2.DocumentTitleChanged += (s, e) =>
                    {
                        string t = _webView.CoreWebView2.DocumentTitle;
                        if (!string.IsNullOrWhiteSpace(t))
                        {
                            Text = t;
                            if (_notifyIcon != null && t.Length <= 63)
                            {
                                _notifyIcon.Text = t;
                            }
                        }
                    };

                    _webView.CoreWebView2.WindowCloseRequested += (s, e) =>
                    {
                        _forceExit = true;
                        Close();
                    };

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

                    _webView.NavigationCompleted += (s, e) =>
                    {
                        if (_loadingPanel != null)
                        {
                            Controls.Remove(_loadingPanel);
                            _loadingPanel.Dispose();
                            _loadingPanel = null;
                            _loadingLabel = null;
                            _retryButton = null;
                        }
                        _webView.Visible = true;
                    };
                }

                string failureReason = null;
                bool ready = await Task.Run(() =>
                {
                    var sw = Stopwatch.StartNew();
                    while (sw.ElapsedMilliseconds < 45000)
                    {
                        if (Program.IsBackendReady(_port, 1500)) return true;

                        if (_backendProc != null && _backendProc.HasExited)
                        {
                            if (Program.IsBackendReady(_port, 1000)) return true;
                            int code = _backendProc.ExitCode;
                            string tail = GetStderrTail();
                            failureReason = string.IsNullOrEmpty(tail)
                                ? string.Format("Il processo backend si è chiuso inattesamente (codice {0}).", code)
                                : string.Format("Il processo backend si è chiuso (codice {0}): {1}", code, tail);
                            return false;
                        }

                        Thread.Sleep(150);
                    }
                    failureReason = "Timeout di avvio del servizio locale (45s). Verifica che Python/.venv non sia bloccato.";
                    return false;
                });

                if (!ready)
                {
                    ShowStartupError(string.Format("Impossibile avviare il servizio locale di TriageMail.\n{0}", failureReason ?? ""));
                    return;
                }

                _backendReadyDone = true;
                _bgNotifTimer.Start();
                _webView.CoreWebView2.Navigate(_url);
            }
            catch (Exception ex)
            {
                ShowStartupError("Errore inizializzazione finestra WebView2: " + ex.Message);
            }
            finally
            {
                _initializing = false;
            }
        }

        private void OnMainFormClosing(object sender, FormClosingEventArgs e)
        {
            if (!_forceExit && e.CloseReason == CloseReason.UserClosing && _closeToTray)
            {
                e.Cancel = true;
                Hide();
                if (!_shownTrayHintOnce && _notifyIcon != null)
                {
                    _shownTrayHintOnce = true;
                    try
                    {
                        _notifyIcon.ShowBalloonTip(
                            3500,
                            "TriageMail è attivo in background",
                            "Continuerai a ricevere qui le notifiche delle nuove email. Doppio clic sull'icona per riaprire.",
                            ToolTipIcon.Info
                        );
                    }
                    catch { }
                }
                return;
            }

            _forceExit = true;
            try { if (_bgNotifTimer != null) _bgNotifTimer.Stop(); } catch { }
            try { if (_showEvent != null) _showEvent.Set(); } catch { }

            try
            {
                if (_notifyIcon != null)
                {
                    _notifyIcon.Visible = false;
                    _notifyIcon.Dispose();
                    _notifyIcon = null;
                }
                if (_trayMenu != null)
                {
                    _trayMenu.Dispose();
                    _trayMenu = null;
                }
            }
            catch { }

            StopBackendProcess();
        }
    }

    internal sealed class DependencyStatus
    {
        public string SystemPythonPath;
        public bool PythonOk;
        public bool WebView2Ok;
        public bool VenvOk;
        public bool PackagesOk;

        public bool AllReady
        {
            get { return PythonOk && WebView2Ok && VenvOk && PackagesOk; }
        }
    }

    internal static class DependencySetupHelper
    {
        private const string WebView2ClientGuid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
        public const string PythonInstallerUrl = "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe";
        public const string WebView2BootstrapperUrl = "https://go.microsoft.com/fwlink/p/?LinkId=2124703";

        public static string ComputeRequirementsHash(string baseDir)
        {
            string reqFile = Path.Combine(baseDir, "requirements.txt");
            if (!File.Exists(reqFile)) return "default";
            using (var sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(File.ReadAllBytes(reqFile));
                var sb = new StringBuilder();
                for (int i = 0; i < 12 && i < hash.Length; i++)
                {
                    sb.Append(hash[i].ToString("x2"));
                }
                return sb.ToString();
            }
        }

        public static bool IsWebView2RuntimeInstalled()
        {
            string[] subKeys = new[]
            {
                @"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\" + WebView2ClientGuid,
                @"SOFTWARE\Microsoft\EdgeUpdate\Clients\" + WebView2ClientGuid
            };

            foreach (string sub in subKeys)
            {
                try
                {
                    using (var k = Registry.LocalMachine.OpenSubKey(sub))
                    {
                        if (k != null)
                        {
                            string pv = Convert.ToString(k.GetValue("pv") ?? "").Trim();
                            if (!string.IsNullOrEmpty(pv) && pv != "0.0.0.0") return true;
                        }
                    }
                }
                catch { }
            }

            try
            {
                using (var k = Registry.CurrentUser.OpenSubKey(@"SOFTWARE\Microsoft\EdgeUpdate\Clients\" + WebView2ClientGuid))
                {
                    if (k != null)
                    {
                        string pv = Convert.ToString(k.GetValue("pv") ?? "").Trim();
                        if (!string.IsNullOrEmpty(pv) && pv != "0.0.0.0") return true;
                    }
                }
            }
            catch { }

            return false;
        }

        public static bool IsValidPython310Plus(string exePath, out string resolvedExe)
        {
            resolvedExe = null;
            if (string.IsNullOrEmpty(exePath)) return false;
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = exePath,
                    Arguments = "-c \"import sys; assert sys.version_info >= (3, 10); print(sys.executable)\"",
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true
                };
                using (var p = Process.Start(psi))
                {
                    string output = p.StandardOutput.ReadToEnd().Trim();
                    if (!p.WaitForExit(5000))
                    {
                        try { p.Kill(); } catch { }
                        return false;
                    }
                    if (p.ExitCode == 0 && !string.IsNullOrEmpty(output))
                    {
                        string[] lines = output.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
                        resolvedExe = lines[lines.Length - 1].Trim();
                        return File.Exists(resolvedExe);
                    }
                }
            }
            catch { }
            return false;
        }

        public static string FindWorkingSystemPython(string baseDir)
        {
            string venvPy = Path.Combine(baseDir, ".venv", "Scripts", "python.exe");
            string resolved;
            if (File.Exists(venvPy) && IsValidPython310Plus(venvPy, out resolved))
            {
                return resolved;
            }

            // Prova py launcher (-3)
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = "py.exe",
                    Arguments = "-3 -c \"import sys; assert sys.version_info >= (3, 10); print(sys.executable)\"",
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true
                };
                using (var p = Process.Start(psi))
                {
                    string output = p.StandardOutput.ReadToEnd().Trim();
                    if (p.WaitForExit(5000) && p.ExitCode == 0 && !string.IsNullOrEmpty(output))
                    {
                        string[] lines = output.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
                        string candidate = lines[lines.Length - 1].Trim();
                        if (File.Exists(candidate)) return candidate;
                    }
                }
            }
            catch { }

            // Percorsi standard utente e sistema
            var roots = new List<string>
            {
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Python"),
                Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles)
            };
            foreach (string root in roots)
            {
                try
                {
                    if (!Directory.Exists(root)) continue;
                    string[] dirs = Directory.GetDirectories(root, "Python3*");
                    Array.Sort(dirs);
                    Array.Reverse(dirs);
                    foreach (string dir in dirs)
                    {
                        string py = Path.Combine(dir, "python.exe");
                        if (File.Exists(py) && IsValidPython310Plus(py, out resolved))
                        {
                            return resolved;
                        }
                    }
                }
                catch { }
            }

            // Fallback su python.exe in PATH (ignorando lo stub vuoto WindowsApps)
            if (IsValidPython310Plus("python.exe", out resolved))
            {
                return resolved;
            }
            return null;
        }

        public static bool CheckVenvPackagesReady(string baseDir)
        {
            string venvDir = Path.Combine(baseDir, ".venv");
            string venvPy = Path.Combine(venvDir, "Scripts", "python.exe");
            string wvCoreDll = Path.Combine(venvDir, "Lib", "site-packages", "webview", "lib", "Microsoft.Web.WebView2.Core.dll");
            string wvWinFormsDll = Path.Combine(venvDir, "Lib", "site-packages", "webview", "lib", "Microsoft.Web.WebView2.WinForms.dll");
            if (!File.Exists(venvPy) || !File.Exists(wvCoreDll) || !File.Exists(wvWinFormsDll))
            {
                return false;
            }

            string stampFile = Path.Combine(venvDir, ".triagemail_deps_ok");
            string expectedHash = ComputeRequirementsHash(baseDir);
            if (File.Exists(stampFile))
            {
                try
                {
                    string saved = File.ReadAllText(stampFile, Encoding.UTF8).Trim();
                    if (string.Equals(saved, expectedHash, StringComparison.OrdinalIgnoreCase))
                    {
                        return true;
                    }
                }
                catch { }
            }

            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = venvPy,
                    Arguments = "-c \"import fastapi, uvicorn, multipart, pydantic, webview\"",
                    WorkingDirectory = baseDir,
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                using (var p = Process.Start(psi))
                {
                    if (p.WaitForExit(12000) && p.ExitCode == 0)
                    {
                        WriteStamp(baseDir);
                        return true;
                    }
                }
            }
            catch { }

            return false;
        }

        public static void WriteStamp(string baseDir)
        {
            try
            {
                string stampFile = Path.Combine(baseDir, ".venv", ".triagemail_deps_ok");
                File.WriteAllText(stampFile, ComputeRequirementsHash(baseDir), Encoding.UTF8);
            }
            catch { }
        }

        public static DependencyStatus Inspect(string baseDir)
        {
            string venvPy = Path.Combine(baseDir, ".venv", "Scripts", "python.exe");
            bool venvExists = File.Exists(venvPy);
            bool packagesReady = venvExists && CheckVenvPackagesReady(baseDir);
            bool wvReady = IsWebView2RuntimeInstalled();

            // Se .venv e pacchetti sono già pronti, Python è sicuramente presente
            string sysPy = packagesReady ? venvPy : FindWorkingSystemPython(baseDir);
            return new DependencyStatus
            {
                SystemPythonPath = sysPy,
                PythonOk = !string.IsNullOrEmpty(sysPy),
                WebView2Ok = wvReady,
                VenvOk = venvExists,
                PackagesOk = packagesReady
            };
        }
    }

    internal sealed class SetupWizardForm : Form
    {
        private readonly string _baseDir;
        private DependencyStatus _status;
        private readonly Label[] _stepBadges = new Label[4];
        private ProgressBar _progressBar;
        private TextBox _logBox;
        private Button _installBtn;
        private Button _cancelBtn;
        private bool _isInstalling;
        private volatile bool _cancelRequested;
        private Process _currentProc;

        public bool CompletedSuccessfully { get; private set; }

        public SetupWizardForm(string baseDir, DependencyStatus initialStatus)
        {
            _baseDir = baseDir;
            _status = initialStatus ?? DependencySetupHelper.Inspect(baseDir);

            Text = "TriageMail — Installazione Guidata Primo Avvio";
            StartPosition = FormStartPosition.CenterScreen;
            Size = new Size(680, 545);
            MinimumSize = new Size(620, 500);
            BackColor = Color.FromArgb(11, 14, 20);
            ForeColor = Color.FromArgb(241, 245, 249);
            Font = new Font("Segoe UI", 9.5f, FontStyle.Regular);

            string iconPath = Path.Combine(_baseDir, "frontend", "app_icon.ico");
            if (File.Exists(iconPath))
            {
                try { Icon = new Icon(iconPath); } catch { }
            }

            HandleCreated += (s, e) =>
            {
                int dark = 1;
                NativeMethods.DwmSetWindowAttribute(Handle, 20, ref dark, sizeof(int));
            };

            BuildUi();
            RefreshBadgesFromStatus();
            FormClosing += OnWizardClosing;
        }

        private void BuildUi()
        {
            var titleLabel = new Label
            {
                Text = "Configurazione iniziale di TriageMail",
                Font = new Font("Segoe UI", 15f, FontStyle.Bold),
                ForeColor = Color.FromArgb(241, 245, 249),
                Location = new Point(24, 18),
                Size = new Size(610, 30),
                Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right
            };

            var subLabel = new Label
            {
                Text = "Al primo avvio verranno verificati e installati automaticamente tutti i componenti necessari all'esecuzione.",
                Font = new Font("Segoe UI", 9.5f, FontStyle.Regular),
                ForeColor = Color.FromArgb(139, 152, 177),
                Location = new Point(24, 50),
                Size = new Size(615, 24),
                Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right
            };

            var card = new Panel
            {
                Location = new Point(24, 82),
                Size = new Size(616, 152),
                BackColor = Color.FromArgb(18, 22, 32),
                BorderStyle = BorderStyle.FixedSingle,
                Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right
            };

            string[] stepTitles = new[]
            {
                "1. Runtime Python 3 (3.10+) per motore IMAP/SMTP e cifratura DPAPI",
                "2. Microsoft Edge WebView2 Runtime per interfaccia desktop nativa",
                "3. Ambiente virtuale isolato locale (.venv)",
                "4. Librerie applicative (FastAPI, Uvicorn, Pydantic, PyWebView)"
            };

            for (int i = 0; i < 4; i++)
            {
                int topY = 12 + i * 33;
                var nameLbl = new Label
                {
                    Text = stepTitles[i],
                    Location = new Point(14, topY),
                    Size = new Size(440, 22),
                    ForeColor = Color.FromArgb(226, 232, 240),
                    Font = new Font("Segoe UI", 9.5f, FontStyle.Regular),
                    TextAlign = ContentAlignment.MiddleLeft
                };
                var badgeLbl = new Label
                {
                    Text = "Verifica...",
                    Location = new Point(460, topY),
                    Size = new Size(140, 22),
                    Font = new Font("Segoe UI", 9f, FontStyle.Bold),
                    TextAlign = ContentAlignment.MiddleRight,
                    Anchor = AnchorStyles.Top | AnchorStyles.Right
                };
                _stepBadges[i] = badgeLbl;
                card.Controls.Add(nameLbl);
                card.Controls.Add(badgeLbl);
            }

            _progressBar = new ProgressBar
            {
                Location = new Point(24, 248),
                Size = new Size(616, 16),
                Minimum = 0,
                Maximum = 100,
                Value = 0,
                Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right
            };

            _logBox = new TextBox
            {
                Multiline = true,
                ReadOnly = true,
                ScrollBars = ScrollBars.Vertical,
                BackColor = Color.FromArgb(15, 19, 28),
                ForeColor = Color.FromArgb(203, 213, 225),
                BorderStyle = BorderStyle.FixedSingle,
                Font = new Font("Consolas", 9f, FontStyle.Regular),
                Location = new Point(24, 276),
                Size = new Size(616, 165),
                Anchor = AnchorStyles.Top | AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right
            };

            _cancelBtn = new Button
            {
                Text = "Esci",
                Location = new Point(24, 456),
                Size = new Size(110, 36),
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(26, 32, 48),
                ForeColor = Color.FromArgb(203, 213, 225),
                Cursor = Cursors.Hand,
                Anchor = AnchorStyles.Bottom | AnchorStyles.Left
            };
            _cancelBtn.FlatAppearance.BorderColor = Color.FromArgb(42, 52, 74);
            _cancelBtn.Click += (s, e) => Close();

            _installBtn = new Button
            {
                Text = _status.AllReady ? "Verifica e Avvia TriageMail" : "Installa dipendenze e avvia",
                Location = new Point(410, 456),
                Size = new Size(230, 36),
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(79, 140, 255),
                ForeColor = Color.White,
                Font = new Font("Segoe UI", 9.8f, FontStyle.Bold),
                Cursor = Cursors.Hand,
                Anchor = AnchorStyles.Bottom | AnchorStyles.Right
            };
            _installBtn.FlatAppearance.BorderSize = 0;
            _installBtn.Click += async (s, e) => await StartGuidedInstallAsync();

            Controls.Add(titleLabel);
            Controls.Add(subLabel);
            Controls.Add(card);
            Controls.Add(_progressBar);
            Controls.Add(_logBox);
            Controls.Add(_cancelBtn);
            Controls.Add(_installBtn);

            AppendLog("Benvenuto nell'installazione guidata di TriageMail.");
            AppendLog(_status.AllReady
                ? "Tutti i componenti risultano già presenti. Clicca il pulsante in basso per verificare e avviare."
                : "Clicca 'Installa dipendenze e avvia' per installare automaticamente i componenti mancanti.");
        }

        private void RefreshBadgesFromStatus()
        {
            SetStepBadge(0, _status.PythonOk ? "done" : "pending");
            SetStepBadge(1, _status.WebView2Ok ? "done" : "pending");
            SetStepBadge(2, _status.VenvOk ? "done" : "pending");
            SetStepBadge(3, _status.PackagesOk ? "done" : "pending");
        }

        private void SetStepBadge(int index, string state)
        {
            if (InvokeRequired)
            {
                BeginInvoke(new Action(() => SetStepBadge(index, state)));
                return;
            }
            var lbl = _stepBadges[index];
            if (lbl == null) return;
            if (state == "done")
            {
                lbl.Text = "✓ Già pronto";
                lbl.ForeColor = Color.FromArgb(52, 211, 153);
            }
            else if (state == "running")
            {
                lbl.Text = "↻ Installazione...";
                lbl.ForeColor = Color.FromArgb(79, 140, 255);
            }
            else if (state == "error")
            {
                lbl.Text = "✖ Errore";
                lbl.ForeColor = Color.FromArgb(248, 113, 113);
            }
            else
            {
                lbl.Text = "● Da installare";
                lbl.ForeColor = Color.FromArgb(245, 158, 11);
            }
        }

        private void SetProgress(int value)
        {
            if (InvokeRequired)
            {
                BeginInvoke(new Action(() => SetProgress(value)));
                return;
            }
            _progressBar.Value = Math.Max(0, Math.Min(100, value));
        }

        private void AppendLog(string line)
        {
            if (string.IsNullOrWhiteSpace(line)) return;
            if (InvokeRequired)
            {
                BeginInvoke(new Action(() => AppendLog(line)));
                return;
            }
            _logBox.AppendText(line.TrimEnd() + Environment.NewLine);
        }

        private int RunCommandLogged(string fileName, string arguments)
        {
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = fileName,
                    Arguments = arguments,
                    WorkingDirectory = _baseDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8
                };
                using (var p = new Process { StartInfo = psi })
                {
                    _currentProc = p;
                    p.OutputDataReceived += (s, e) => { if (!string.IsNullOrEmpty(e.Data)) AppendLog(e.Data); };
                    p.ErrorDataReceived += (s, e) => { if (!string.IsNullOrEmpty(e.Data)) AppendLog(e.Data); };
                    p.Start();
                    p.BeginOutputReadLine();
                    p.BeginErrorReadLine();
                    while (!p.WaitForExit(250))
                    {
                        if (_cancelRequested)
                        {
                            try { p.Kill(); } catch { }
                            return -1;
                        }
                    }
                    return p.ExitCode;
                }
            }
            catch (Exception ex)
            {
                AppendLog("Errore esecuzione comando (" + fileName + "): " + ex.Message);
                return -1;
            }
            finally
            {
                _currentProc = null;
            }
        }

        private bool DownloadFileTls12(string url, string destPath)
        {
            try
            {
                ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072 | SecurityProtocolType.Tls;
                using (var wc = new WebClient())
                {
                    wc.Proxy = null;
                    wc.DownloadFile(url, destPath);
                }
                return File.Exists(destPath) && new FileInfo(destPath).Length > 1024;
            }
            catch (Exception ex)
            {
                AppendLog("Errore download da " + url + ": " + ex.Message);
                return false;
            }
        }

        private async Task StartGuidedInstallAsync()
        {
            if (CompletedSuccessfully)
            {
                DialogResult = DialogResult.OK;
                Close();
                return;
            }
            if (_isInstalling) return;

            _isInstalling = true;
            _cancelRequested = false;
            _installBtn.Enabled = false;
            _installBtn.Text = "Installazione in corso...";

            bool ok = await Task.Run(() => ExecuteAllInstallSteps());

            _isInstalling = false;
            if (ok)
            {
                CompletedSuccessfully = true;
                SetProgress(100);
                AppendLog("✓ Tutte le dipendenze sono installate! Avvio di TriageMail...");
                _installBtn.BackColor = Color.FromArgb(16, 185, 129);
                _installBtn.Text = "Avvia TriageMail →";
                _installBtn.Enabled = true;
                await Task.Delay(750);
                DialogResult = DialogResult.OK;
                Close();
            }
            else
            {
                _installBtn.Enabled = true;
                _installBtn.Text = "Riprova installazione";
            }
        }

        private bool ExecuteAllInstallSteps()
        {
            // STEP 1: Python 3.10+
            string sysPy = DependencySetupHelper.FindWorkingSystemPython(_baseDir);
            if (string.IsNullOrEmpty(sysPy))
            {
                SetStepBadge(0, "running");
                SetProgress(8);
                AppendLog("→ Python 3 non rilevato. Avvio installazione automatica di Python 3.12...");
                int rcWg = RunCommandLogged(
                    "winget.exe",
                    "install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements"
                );
                sysPy = DependencySetupHelper.FindWorkingSystemPython(_baseDir);
                if (string.IsNullOrEmpty(sysPy))
                {
                    if (_cancelRequested) return false;
                    AppendLog("→ Scaricamento installer ufficiale Python 3.12 da python.org...");
                    string tmpPy = Path.Combine(Path.GetTempPath(), "triagemail_python312_setup.exe");
                    if (DownloadFileTls12(DependencySetupHelper.PythonInstallerUrl, tmpPy))
                    {
                        RunCommandLogged(tmpPy, "/quiet InstallAllUsers=0 PrependPath=1 Include_test=0 Include_pip=1");
                        sysPy = DependencySetupHelper.FindWorkingSystemPython(_baseDir);
                    }
                }
                if (string.IsNullOrEmpty(sysPy))
                {
                    SetStepBadge(0, "error");
                    AppendLog("✖ Impossibile trovare o installare Python 3.10+. Verifica la connessione Internet.");
                    return false;
                }
            }
            SetStepBadge(0, "done");
            SetProgress(25);
            AppendLog("✓ Python 3 rilevato: " + sysPy);
            if (_cancelRequested) return false;

            // STEP 2: Microsoft Edge WebView2 Runtime
            if (!DependencySetupHelper.IsWebView2RuntimeInstalled())
            {
                SetStepBadge(1, "running");
                SetProgress(35);
                AppendLog("→ Installazione di Microsoft Edge WebView2 Runtime...");
                RunCommandLogged(
                    "winget.exe",
                    "install -e --id Microsoft.EdgeWebView2Runtime --accept-package-agreements --accept-source-agreements"
                );
                if (!DependencySetupHelper.IsWebView2RuntimeInstalled() && !_cancelRequested)
                {
                    string tmpWv = Path.Combine(Path.GetTempPath(), "MicrosoftEdgeWebview2Setup.exe");
                    AppendLog("→ Scaricamento Evergreen Bootstrapper WebView2 da Microsoft...");
                    if (DownloadFileTls12(DependencySetupHelper.WebView2BootstrapperUrl, tmpWv))
                    {
                        RunCommandLogged(tmpWv, "/silent /install");
                    }
                }
                if (!DependencySetupHelper.IsWebView2RuntimeInstalled())
                {
                    SetStepBadge(1, "error");
                    AppendLog("✖ Microsoft Edge WebView2 Runtime non risulta installato.");
                    return false;
                }
            }
            SetStepBadge(1, "done");
            SetProgress(45);
            AppendLog("✓ Microsoft Edge WebView2 Runtime pronto.");
            if (_cancelRequested) return false;

            // STEP 3: Creazione .venv
            string venvPy = Path.Combine(_baseDir, ".venv", "Scripts", "python.exe");
            if (!File.Exists(venvPy))
            {
                SetStepBadge(2, "running");
                SetProgress(55);
                AppendLog("→ Creazione ambiente virtuale isolato (.venv)...");
                int rcVenv = RunCommandLogged(sysPy, "-m venv \".venv\"");
                if (rcVenv != 0 || !File.Exists(venvPy))
                {
                    SetStepBadge(2, "error");
                    AppendLog("✖ Errore nella creazione dell'ambiente virtuale .venv.");
                    return false;
                }
            }
            SetStepBadge(2, "done");
            SetProgress(65);
            AppendLog("✓ Ambiente virtuale .venv pronto.");
            if (_cancelRequested) return false;

            // STEP 4: Installazione pacchetti requirements.txt
            if (!DependencySetupHelper.CheckVenvPackagesReady(_baseDir))
            {
                SetStepBadge(3, "running");
                SetProgress(75);
                AppendLog("→ Installazione librerie Python da requirements.txt (potrebbe richiedere 30-60 secondi)...");
                RunCommandLogged(venvPy, "-m pip install --upgrade pip");
                int rcPip = RunCommandLogged(venvPy, "-m pip install -r \"requirements.txt\"");
                if (rcPip != 0 || !DependencySetupHelper.CheckVenvPackagesReady(_baseDir))
                {
                    SetStepBadge(3, "error");
                    AppendLog("✖ Installazione librerie da requirements.txt non riuscita.");
                    return false;
                }
            }
            DependencySetupHelper.WriteStamp(_baseDir);
            SetStepBadge(3, "done");
            SetProgress(100);
            AppendLog("✓ Tutte le librerie Python e WebView2 sono installate e verificate.");
            return true;
        }

        private void OnWizardClosing(object sender, FormClosingEventArgs e)
        {
            if (_isInstalling)
            {
                _cancelRequested = true;
                try
                {
                    if (_currentProc != null && !_currentProc.HasExited)
                    {
                        _currentProc.Kill();
                    }
                }
                catch { }
            }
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

            ConfigureNativeWebViewLoaderDir();
            AppDomain.CurrentDomain.AssemblyResolve += OnAssemblyResolve;

            NativeMethods.SetCurrentProcessExplicitAppUserModelID("Campisone.TriageMail.NativeApp");
            NativeMethods.SetProcessDPIAware();

            bool cliMinimized = false;
            bool forceSetup = false;
            if (args != null)
            {
                foreach (string a in args)
                {
                    if (string.Equals(a, "--minimized", StringComparison.OrdinalIgnoreCase))
                    {
                        cliMinimized = true;
                    }
                    else if (string.Equals(a, "--setup", StringComparison.OrdinalIgnoreCase))
                    {
                        forceSetup = true;
                    }
                }
            }

            bool createdNew;
            using (var mutex = new Mutex(true, @"Local\CampisoneTriageMailSingleInstance", out createdNew))
            {
                if (!createdNew)
                {
                    SignalExistingInstanceToShow();
                    FocusExistingProcess();
                    return;
                }

                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);

                // Controlla se è il primo avvio (dipendenze mancanti) o se è stato richiesto --setup
                var depStatus = DependencySetupHelper.Inspect(BaseDir);
                if (!depStatus.AllReady || forceSetup)
                {
                    using (var wizard = new SetupWizardForm(BaseDir, depStatus))
                    {
                        if (wizard.ShowDialog() != DialogResult.OK && !wizard.CompletedSuccessfully)
                        {
                            return;
                        }
                    }
                    ConfigureNativeWebViewLoaderDir();
                }

                RunApp(cliMinimized);
            }
        }

        private static void ConfigureNativeWebViewLoaderDir()
        {
            string nativeLoaderDir = Path.Combine(WebViewLibDir, "runtimes", "win-x64", "native");
            if (Directory.Exists(nativeLoaderDir))
            {
                NativeMethods.SetDllDirectory(nativeLoaderDir);
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static void RunApp(bool cliMinimized)
        {
            int port = PickPort(8765);
            Application.Run(new MainForm(BaseDir, port, cliMinimized));
        }

        private static void SignalExistingInstanceToShow()
        {
            try
            {
                using (var ev = EventWaitHandle.OpenExisting(MainForm.ShowEventName))
                {
                    ev.Set();
                }
            }
            catch { }
        }

        public static int PickPort(int preferred)
        {
            if (IsBackendReady(preferred, 600)) return preferred;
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

        public static bool IsBackendReady(int port, int timeoutMs = 1500)
        {
            try
            {
                var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/api/status");
                req.Proxy = null;
                req.Timeout = timeoutMs;
                req.ReadWriteTimeout = timeoutMs;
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
