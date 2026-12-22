using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace PortfolioNepseTray
{
    internal sealed class NotificationEvent
    {
        public string Title = "Portfolio Nepse";
        public string Message = "";
        public string Url = "http://localhost:5175";
        public string Severity = "info";
    }

    internal static class MiniJson
    {
        public static Dictionary<string, string> ParseFlatObject(string json)
        {
            if (string.IsNullOrEmpty(json)) return null;
            int idx = 0;
            SkipWhitespace(json, ref idx);
            if (idx >= json.Length || json[idx] != '{') return null;
            idx++;

            Dictionary<string, string> map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            while (idx < json.Length)
            {
                SkipWhitespace(json, ref idx);
                if (idx >= json.Length) break;
                if (json[idx] == '}')
                {
                    return map;
                }
                if (json[idx] == ',')
                {
                    idx++;
                    continue;
                }
                if (json[idx] != '"')
                {
                    return null;
                }

                string key = ReadString(json, ref idx);
                if (key == null) return null;

                SkipWhitespace(json, ref idx);
                if (idx >= json.Length || json[idx] != ':') return null;
                idx++;
                SkipWhitespace(json, ref idx);

                string val = ReadValueAsString(json, ref idx);
                map[key] = val ?? "";
            }
            return map;
        }

        private static void SkipWhitespace(string s, ref int idx)
        {
            while (idx < s.Length && char.IsWhiteSpace(s[idx]))
            {
                idx++;
            }
        }

        private static string ReadString(string s, ref int idx)
        {
            if (idx >= s.Length || s[idx] != '"') return null;
            idx++;
            StringBuilder sb = new StringBuilder();
            while (idx < s.Length)
            {
                char c = s[idx++];
                if (c == '"')
                {
                    return sb.ToString();
                }
                if (c == '\\')
                {
                    if (idx >= s.Length) return null;
                    char esc = s[idx++];
                    switch (esc)
                    {
                        case '"': sb.Append('"'); break;
                        case '\\': sb.Append('\\'); break;
                        case '/': sb.Append('/'); break;
                        case 'b': sb.Append('\b'); break;
                        case 'f': sb.Append('\f'); break;
                        case 'n': sb.Append('\n'); break;
                        case 'r': sb.Append('\r'); break;
                        case 't': sb.Append('\t'); break;
                        case 'u':
                            if (idx + 4 <= s.Length)
                            {
                                string hex = s.Substring(idx, 4);
                                int code;
                                if (int.TryParse(hex, System.Globalization.NumberStyles.HexNumber, null, out code))
                                {
                                    sb.Append((char)code);
                                }
                                idx += 4;
                            }
                            break;
                        default:
                            sb.Append(esc);
                            break;
                    }
                }
                else
                {
                    sb.Append(c);
                }
            }
            return null;
        }

        private static string ReadValueAsString(string s, ref int idx)
        {
            if (idx >= s.Length) return "";
            char c = s[idx];
            if (c == '"')
            {
                return ReadString(s, ref idx);
            }
            if (c == '{' || c == '[')
            {
                char open = c;
                char close = (c == '{') ? '}' : ']';
                int start = idx;
                int depth = 0;
                bool inString = false;
                while (idx < s.Length)
                {
                    char ch = s[idx++];
                    if (inString)
                    {
                        if (ch == '\\' && idx < s.Length)
                        {
                            idx++;
                        }
                        else if (ch == '"')
                        {
                            inString = false;
                        }
                    }
                    else
                    {
                        if (ch == '"') inString = true;
                        else if (ch == open) depth++;
                        else if (ch == close)
                        {
                            depth--;
                            if (depth == 0) break;
                        }
                    }
                }
                return s.Substring(start, idx - start);
            }

            int litStart = idx;
            while (idx < s.Length && s[idx] != ',' && s[idx] != '}' && !char.IsWhiteSpace(s[idx]))
            {
                idx++;
            }
            string lit = s.Substring(litStart, idx - litStart);
            if (string.Equals(lit, "null", StringComparison.OrdinalIgnoreCase))
            {
                return "";
            }
            return lit;
        }
    }

    internal sealed class TrayContext : ApplicationContext
    {
        private const string BaseDashboardUrl = "http://localhost:5175";
        private readonly string _projectRoot;
        private readonly string _pythonExe;
        private readonly string _notifierScript;
        private readonly string _logFile;
        private readonly bool _initialSimulate;
        private readonly object _logLock = new object();
        private readonly object _procLock = new object();

        private readonly Control _invoker;
        private readonly NotifyIcon _trayIcon;
        private readonly ContextMenuStrip _menu;
        private readonly ToolStripMenuItem _miOpenDashboard;
        private readonly ToolStripMenuItem _miCheckNow;
        private readonly ToolStripMenuItem _miSimulate;
        private readonly ToolStripMenuItem _miPauseToday;
        private readonly ToolStripMenuItem _miStatus;
        private readonly ToolStripMenuItem _miExit;

        private readonly Queue<NotificationEvent> _balloonQueue = new Queue<NotificationEvent>();
        private readonly System.Windows.Forms.Timer _balloonTimer;
        private readonly System.Windows.Forms.Timer _statusTimer;

        private Process _daemonProc;
        private Process _actionProc;
        private volatile bool _exiting;
        private bool _manualActionRunning;
        private string _activeActionLabel = "";
        private DateTime? _pausedDate;
        private string _lastBalloonUrl = BaseDashboardUrl;
        private int _daemonRestarts;

        public TrayContext(string projectRoot, bool initialSimulate)
        {
            _projectRoot = projectRoot;
            _pythonExe = Path.Combine(_projectRoot, ".venv", "Scripts", "python.exe");
            _notifierScript = Path.Combine(_projectRoot, "tools", "nepse_notifier.py");
            _initialSimulate = initialSimulate;

            string logDir = Path.Combine(_projectRoot, "logs");
            try
            {
                if (!Directory.Exists(logDir)) Directory.CreateDirectory(logDir);
            }
            catch { }
            _logFile = Path.Combine(logDir, "nepse_tray.log");

            _invoker = new Control();
            _invoker.CreateControl();

            _menu = new ContextMenuStrip();
            _miOpenDashboard = new ToolStripMenuItem("Open Dashboard", null, OnOpenDashboardClick);
            _miOpenDashboard.Font = new Font(_miOpenDashboard.Font, FontStyle.Bold);
            _miCheckNow = new ToolStripMenuItem("Check Market & Dividends Now", null, OnCheckNowClick);
            _miSimulate = new ToolStripMenuItem("Run Simulation Demo", null, OnSimulateClick);
            _miPauseToday = new ToolStripMenuItem("Pause Alerts Today", null, OnPauseToggleClick);
            _miStatus = new ToolStripMenuItem("Status: Watching (Mon-Fri)");
            _miStatus.Enabled = false;
            _miExit = new ToolStripMenuItem("Exit", null, OnExitClick);

            _menu.Items.Add(_miOpenDashboard);
            _menu.Items.Add(_miCheckNow);
            _menu.Items.Add(_miSimulate);
            _menu.Items.Add(_miPauseToday);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(_miStatus);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(_miExit);

            _trayIcon = new NotifyIcon();
            _trayIcon.Icon = LoadTrayIcon();
            _trayIcon.Text = "Portfolio Nepse Monitor";
            _trayIcon.ContextMenuStrip = _menu;
            _trayIcon.Visible = true;
            _trayIcon.DoubleClick += OnTrayDoubleClick;
            _trayIcon.BalloonTipClicked += OnBalloonTipClicked;

            _balloonTimer = new System.Windows.Forms.Timer { Interval = 2600 };
            _balloonTimer.Tick += OnBalloonTimerTick;

            _statusTimer = new System.Windows.Forms.Timer { Interval = 60000 };
            _statusTimer.Tick += delegate { UpdateStatusUi(); };
            _statusTimer.Start();

            UpdateStatusUi();
            Log("Tray monitor initialized. ProjectRoot=" + _projectRoot);
            SyncInitialPauseState();

            if (_initialSimulate)
            {
                EnqueueBalloon(new NotificationEvent
                {
                    Title = "Portfolio Nepse Simulation",
                    Message = "Tray monitor active. Running simulated NEPSE trading-day alerts...",
                    Url = BaseDashboardUrl,
                    Severity = "info"
                }, true);
                RunOneShotNotifier("--simulate", "Simulating...", true);
            }

            StartDaemonLoop();
        }

        private Icon LoadTrayIcon()
        {
            try
            {
                string icoPath = Path.Combine(_projectRoot, "assets", "icon.ico");
                if (File.Exists(icoPath))
                {
                    return new Icon(icoPath);
                }
            }
            catch (Exception ex)
            {
                Log("Could not load assets\\icon.ico: " + ex.Message);
            }

            try
            {
                Icon exeIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                if (exeIcon != null) return exeIcon;
            }
            catch { }

            return SystemIcons.Application;
        }

        private bool IsPausedToday()
        {
            if (!_pausedDate.HasValue) return false;
            if (_pausedDate.Value.Date != DateTime.Today)
            {
                _pausedDate = null;
                return false;
            }
            return true;
        }

        private static bool IsNepseTradingWeekday(DateTime dt)
        {
            return dt.DayOfWeek >= DayOfWeek.Monday && dt.DayOfWeek <= DayOfWeek.Friday;
        }

        private void UpdateStatusUi()
        {
            bool paused = IsPausedToday();
            _miPauseToday.Text = paused ? "Resume Alerts" : "Pause Alerts Today";

            string statusText;
            if (!File.Exists(_pythonExe) || !File.Exists(_notifierScript))
            {
                statusText = !File.Exists(_pythonExe)
                    ? "Status: Python .venv Missing"
                    : "Status: Notifier Script Missing";
            }
            else if (_manualActionRunning && !string.IsNullOrEmpty(_activeActionLabel))
            {
                statusText = "Status: " + _activeActionLabel;
            }
            else if (paused)
            {
                statusText = "Status: Paused Today";
            }
            else if (!IsNepseTradingWeekday(DateTime.Now))
            {
                statusText = "Status: Weekend (Mon-Fri)";
            }
            else
            {
                statusText = "Status: Watching (Mon-Fri)";
            }

            _miStatus.Text = statusText;
            string tooltip = paused
                ? "Portfolio Nepse - Paused Today"
                : (IsNepseTradingWeekday(DateTime.Now)
                    ? "Portfolio Nepse - Watching (Mon-Fri)"
                    : "Portfolio Nepse - Weekend (Mon-Fri)");
            if (tooltip.Length > 63) tooltip = tooltip.Substring(0, 63);
            _trayIcon.Text = tooltip;
        }

        private void StartDaemonLoop()
        {
            if (_exiting) return;
            if (!File.Exists(_pythonExe) || !File.Exists(_notifierScript))
            {
                Log("Daemon not started; missing python or notifier script.");
                return;
            }

            Thread t = new Thread(delegate()
            {
                while (!_exiting)
                {
                    Process proc = null;
                    try
                    {
                        proc = SpawnPythonProcess("--daemon --json-events");
                        if (proc == null)
                        {
                            Thread.Sleep(15000);
                            continue;
                        }

                        lock (_procLock)
                        {
                            if (_exiting)
                            {
                                SafeKillProcess(proc);
                                break;
                            }
                            _daemonProc = proc;
                        }

                        Log("Daemon started (PID=" + proc.Id + ").");
                        ReadProcessStreams(proc, false);
                        proc.WaitForExit();
                        int code = proc.ExitCode;
                        Log("Daemon exited with code " + code + ".");

                        lock (_procLock)
                        {
                            if (ReferenceEquals(_daemonProc, proc)) _daemonProc = null;
                        }
                        proc.Dispose();
                        proc = null;

                        if (_exiting) break;
                        if (code == 0)
                        {
                            // Clean exit (e.g. outside schedule if notifier decides to stop)
                            break;
                        }

                        _daemonRestarts++;
                        int backoffMs = Math.Min(60000, 5000 * _daemonRestarts);
                        Thread.Sleep(backoffMs);
                    }
                    catch (Exception ex)
                    {
                        Log("Daemon loop error: " + ex.Message);
                        if (proc != null)
                        {
                            try { proc.Dispose(); } catch { }
                        }
                        if (_exiting) break;
                        Thread.Sleep(15000);
                    }
                }
            });
            t.IsBackground = true;
            t.Start();
        }

        private Process SpawnPythonProcess(string notifierArgs)
        {
            if (!File.Exists(_pythonExe))
            {
                Log("Missing Python executable: " + _pythonExe);
                return null;
            }
            if (!File.Exists(_notifierScript))
            {
                Log("Missing notifier script: " + _notifierScript);
                return null;
            }

            ProcessStartInfo psi = new ProcessStartInfo
            {
                FileName = _pythonExe,
                Arguments = "-u \"" + _notifierScript + "\" " + notifierArgs,
                WorkingDirectory = _projectRoot,
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            psi.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
            return Process.Start(psi);
        }

        private void ReadProcessStreams(Process proc, bool bypassPause)
        {
            Thread errThread = new Thread(delegate()
            {
                try
                {
                    string errLine;
                    while ((errLine = proc.StandardError.ReadLine()) != null)
                    {
                        if (!string.IsNullOrWhiteSpace(errLine))
                        {
                            Log("[py:err] " + errLine);
                        }
                    }
                }
                catch { }
            });
            errThread.IsBackground = true;
            errThread.Start();

            int emittedCount = 0;
            try
            {
                string line;
                while ((line = proc.StandardOutput.ReadLine()) != null)
                {
                    string trimmed = line.Trim();
                    if (string.IsNullOrEmpty(trimmed)) continue;
                    if (!trimmed.StartsWith("{"))
                    {
                        Log("[py:out] " + trimmed);
                        continue;
                    }

                    NotificationEvent ev = ParseNotificationEvent(trimmed);
                    if (ev != null)
                    {
                        emittedCount++;
                        NotificationEvent captured = ev;
                        InvokeOnUi(delegate { EnqueueBalloon(captured, bypassPause); });
                    }
                    else
                    {
                        Log("[py:json] " + trimmed);
                    }
                }
            }
            catch (Exception ex)
            {
                if (!_exiting) Log("Error reading notifier stdout: " + ex.Message);
            }

            try { errThread.Join(1000); } catch { }

            if (bypassPause && emittedCount == 0 && !_exiting)
            {
                // Manual check/simulate finished without emitting events
                Log("One-shot notifier run emitted 0 events.");
            }
        }

        private static NotificationEvent ParseNotificationEvent(string jsonLine)
        {
            Dictionary<string, string> obj = MiniJson.ParseFlatObject(jsonLine);
            if (obj == null) return null;

            string msg;
            if (!obj.TryGetValue("message", out msg) || string.IsNullOrWhiteSpace(msg))
            {
                if (!obj.TryGetValue("body", out msg) || string.IsNullOrWhiteSpace(msg))
                {
                    return null;
                }
            }

            string title;
            if (!obj.TryGetValue("title", out title) || string.IsNullOrWhiteSpace(title))
            {
                title = "Portfolio Nepse";
            }

            string url;
            if (!obj.TryGetValue("url", out url) || string.IsNullOrWhiteSpace(url))
            {
                url = BaseDashboardUrl;
            }

            string severity;
            if (!obj.TryGetValue("severity", out severity) || string.IsNullOrWhiteSpace(severity))
            {
                severity = "info";
            }

            return new NotificationEvent
            {
                Title = title.Trim(),
                Message = msg.Trim(),
                Url = url.Trim(),
                Severity = severity.Trim().ToLowerInvariant()
            };
        }

        private void RunOneShotNotifier(string modeFlag, string statusLabel, bool notifyIfEmpty)
        {
            if (_manualActionRunning)
            {
                EnqueueBalloon(new NotificationEvent
                {
                    Title = "Portfolio Nepse",
                    Message = "A market check or simulation is already running.",
                    Url = BaseDashboardUrl,
                    Severity = "info"
                }, true);
                return;
            }

            if (!File.Exists(_pythonExe) || !File.Exists(_notifierScript))
            {
                EnqueueBalloon(new NotificationEvent
                {
                    Title = "Portfolio Nepse",
                    Message = !File.Exists(_pythonExe)
                        ? "Python .venv was not found. Run setup first."
                        : "Notifier script tools/nepse_notifier.py was not found.",
                    Url = BaseDashboardUrl,
                    Severity = "warning"
                }, true);
                return;
            }

            _manualActionRunning = true;
            _activeActionLabel = statusLabel;
            UpdateStatusUi();

            Thread t = new Thread(delegate()
            {
                Process proc = null;
                int count = 0;
                try
                {
                    proc = SpawnPythonProcess(modeFlag + " --json-events");
                    if (proc != null)
                    {
                        lock (_procLock)
                        {
                            _actionProc = proc;
                        }

                        Thread errThread = new Thread(delegate()
                        {
                            try
                            {
                                string errLine;
                                while ((errLine = proc.StandardError.ReadLine()) != null)
                                {
                                    if (!string.IsNullOrWhiteSpace(errLine)) Log("[py:err] " + errLine);
                                }
                            }
                            catch { }
                        });
                        errThread.IsBackground = true;
                        errThread.Start();

                        string line;
                        while ((line = proc.StandardOutput.ReadLine()) != null)
                        {
                            string trimmed = line.Trim();
                            if (string.IsNullOrEmpty(trimmed)) continue;
                            if (!trimmed.StartsWith("{"))
                            {
                                Log("[py:out] " + trimmed);
                                continue;
                            }
                            NotificationEvent ev = ParseNotificationEvent(trimmed);
                            if (ev != null)
                            {
                                count++;
                                NotificationEvent captured = ev;
                                InvokeOnUi(delegate { EnqueueBalloon(captured, true); });
                            }
                        }

                        proc.WaitForExit();
                        try { errThread.Join(1000); } catch { }
                    }
                }
                catch (Exception ex)
                {
                    Log("Manual notifier run failed: " + ex.Message);
                }
                finally
                {
                    lock (_procLock)
                    {
                        if (proc != null && ReferenceEquals(_actionProc, proc)) _actionProc = null;
                    }
                    if (proc != null) { try { proc.Dispose(); } catch { } }

                    InvokeOnUi(delegate
                    {
                        _manualActionRunning = false;
                        _activeActionLabel = "";
                        UpdateStatusUi();
                        if (notifyIfEmpty && count == 0 && !_exiting)
                        {
                            EnqueueBalloon(new NotificationEvent
                            {
                                Title = "Portfolio Nepse",
                                Message = "Check complete. No new market or dividend alerts right now.",
                                Url = BaseDashboardUrl,
                                Severity = "info"
                            }, true);
                        }
                    });
                }
            });
            t.IsBackground = true;
            t.Start();
        }

        private void EnqueueBalloon(NotificationEvent ev, bool bypassPause)
        {
            if (_exiting || ev == null || string.IsNullOrWhiteSpace(ev.Message)) return;
            if (!bypassPause && IsPausedToday())
            {
                Log("Suppressed balloon while paused: " + ev.Title + " - " + ev.Message);
                return;
            }

            if (!_balloonTimer.Enabled && _balloonQueue.Count == 0)
            {
                DisplayBalloonNow(ev);
                _balloonTimer.Start();
            }
            else
            {
                _balloonQueue.Enqueue(ev);
                if (!_balloonTimer.Enabled) _balloonTimer.Start();
            }
        }

        private void OnBalloonTimerTick(object sender, EventArgs e)
        {
            if (_exiting || _balloonQueue.Count == 0)
            {
                _balloonTimer.Stop();
                return;
            }
            NotificationEvent next = _balloonQueue.Dequeue();
            DisplayBalloonNow(next);
        }

        private void DisplayBalloonNow(NotificationEvent ev)
        {
            if (_exiting) return;
            string title = string.IsNullOrEmpty(ev.Title) ? "Portfolio Nepse" : ev.Title;
            if (title.Length > 63) title = title.Substring(0, 60) + "...";

            string msg = ev.Message ?? "";
            if (msg.Length > 250) msg = msg.Substring(0, 247) + "...";

            ToolTipIcon icon = ToolTipIcon.Info;
            if (ev.Severity == "warning" || ev.Severity == "warn")
            {
                icon = ToolTipIcon.Warning;
            }
            else if (ev.Severity == "alert" || ev.Severity == "error" || ev.Severity == "critical" || ev.Severity == "high")
            {
                icon = ToolTipIcon.Error;
            }

            _lastBalloonUrl = NormalizeTargetUrl(ev.Url);
            Log("Balloon [" + ev.Severity + "] " + title + ": " + msg + " -> " + _lastBalloonUrl);
            _trayIcon.ShowBalloonTip(8000, title, msg, icon);
        }

        private static string NormalizeTargetUrl(string rawUrl)
        {
            if (string.IsNullOrWhiteSpace(rawUrl)) return BaseDashboardUrl;
            string u = rawUrl.Trim();
            if (u.StartsWith("/")) return BaseDashboardUrl + u;
            if (u.StartsWith("http://localhost", StringComparison.OrdinalIgnoreCase) ||
                u.StartsWith("http://127.0.0.1", StringComparison.OrdinalIgnoreCase))
            {
                return u;
            }
            return BaseDashboardUrl;
        }

        private void OnOpenDashboardClick(object sender, EventArgs e)
        {
            OpenDashboard(BaseDashboardUrl);
        }

        private void OnTrayDoubleClick(object sender, EventArgs e)
        {
            OpenDashboard(BaseDashboardUrl);
        }

        private void OnBalloonTipClicked(object sender, EventArgs e)
        {
            OpenDashboard(string.IsNullOrEmpty(_lastBalloonUrl) ? BaseDashboardUrl : _lastBalloonUrl);
        }

        private void OnCheckNowClick(object sender, EventArgs e)
        {
            RunOneShotNotifier("--once --force", "Checking Now...", true);
        }

        private void OnSimulateClick(object sender, EventArgs e)
        {
            RunOneShotNotifier("--simulate", "Simulating...", true);
        }

        private void OnPauseToggleClick(object sender, EventArgs e)
        {
            if (IsPausedToday())
            {
                _pausedDate = null;
                Log("Alerts resumed by user.");
                RunSilentNotifierControl("--resume");
            }
            else
            {
                _pausedDate = DateTime.Today;
                Log("Alerts paused for today by user.");
                RunSilentNotifierControl("--pause-today");
            }
            UpdateStatusUi();
        }

        private void SyncInitialPauseState()
        {
            if (!File.Exists(_pythonExe) || !File.Exists(_notifierScript)) return;
            Thread t = new Thread(delegate()
            {
                Process proc = null;
                try
                {
                    proc = SpawnPythonProcess("--status");
                    if (proc == null) return;
                    string output = proc.StandardOutput.ReadToEnd();
                    proc.WaitForExit(5000);
                    Dictionary<string, string> statusMap = MiniJson.ParseFlatObject(output);
                    string pausedVal;
                    if (statusMap != null && statusMap.TryGetValue("paused", out pausedVal) &&
                        string.Equals(pausedVal, "true", StringComparison.OrdinalIgnoreCase))
                    {
                        InvokeOnUi(delegate
                        {
                            _pausedDate = DateTime.Today;
                            UpdateStatusUi();
                        });
                    }
                }
                catch { }
                finally
                {
                    if (proc != null) { try { proc.Dispose(); } catch { } }
                }
            });
            t.IsBackground = true;
            t.Start();
        }

        private void RunSilentNotifierControl(string flag)
        {
            if (!File.Exists(_pythonExe) || !File.Exists(_notifierScript)) return;
            Thread t = new Thread(delegate()
            {
                Process proc = null;
                try
                {
                    proc = SpawnPythonProcess(flag);
                    if (proc != null)
                    {
                        proc.WaitForExit(5000);
                    }
                }
                catch (Exception ex)
                {
                    Log("Notifier control '" + flag + "' failed: " + ex.Message);
                }
                finally
                {
                    if (proc != null) { try { proc.Dispose(); } catch { } }
                }
            });
            t.IsBackground = true;
            t.Start();
        }

        private void OnExitClick(object sender, EventArgs e)
        {
            ShutdownAndExit();
        }

        public void ShutdownAndExit()
        {
            if (_exiting) return;
            _exiting = true;
            Log("Shutting down tray monitor...");

            try { _balloonTimer.Stop(); _balloonTimer.Dispose(); } catch { }
            try { _statusTimer.Stop(); _statusTimer.Dispose(); } catch { }

            lock (_procLock)
            {
                SafeKillProcess(_actionProc);
                _actionProc = null;
                SafeKillProcess(_daemonProc);
                _daemonProc = null;
            }

            try
            {
                _trayIcon.Visible = false;
                _trayIcon.Dispose();
            }
            catch { }

            try { _menu.Dispose(); } catch { }
            ExitThread();
        }

        private static void SafeKillProcess(Process proc)
        {
            if (proc == null) return;
            try
            {
                if (!proc.HasExited)
                {
                    proc.Kill();
                    proc.WaitForExit(1500);
                }
            }
            catch { }
            try { proc.Dispose(); } catch { }
        }

        private void OpenDashboard(string targetUrl)
        {
            string url = NormalizeTargetUrl(targetUrl);
            Thread t = new Thread(delegate()
            {
                try
                {
                    if (IsPortOpen(5175, 80))
                    {
                        OpenInBrowser(url);
                        return;
                    }

                    string exePath = Path.Combine(_projectRoot, "scripts", "PortfolioNepse.exe");
                    if (File.Exists(exePath))
                    {
                        Log("Dashboard :5175 not listening; launching PortfolioNepse.exe --no-splash");
                        ProcessStartInfo psi = new ProcessStartInfo
                        {
                            FileName = exePath,
                            Arguments = "--no-splash",
                            WorkingDirectory = _projectRoot,
                            UseShellExecute = false,
                            CreateNoWindow = true,
                            WindowStyle = ProcessWindowStyle.Hidden
                        };
                        Process.Start(psi);
                    }
                    else
                    {
                        string psPath = Path.Combine(_projectRoot, "scripts", "launch.ps1");
                        if (File.Exists(psPath))
                        {
                            Log("Dashboard :5175 not listening; launching launch.ps1 -NoSplash");
                            ProcessStartInfo psi = new ProcessStartInfo
                            {
                                FileName = "powershell.exe",
                                Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + psPath + "\" -NoSplash",
                                WorkingDirectory = _projectRoot,
                                UseShellExecute = false,
                                CreateNoWindow = true,
                                WindowStyle = ProcessWindowStyle.Hidden
                            };
                            Process.Start(psi);
                        }
                    }

                    // If a deep link was clicked, wait until :5175 is ready and open the exact route
                    string trimmed = url.TrimEnd('/');
                    if (!string.Equals(trimmed, BaseDashboardUrl, StringComparison.OrdinalIgnoreCase))
                    {
                        Stopwatch sw = Stopwatch.StartNew();
                        while (sw.Elapsed.TotalSeconds < 40 && !_exiting)
                        {
                            if (IsPortOpen(5175, 80))
                            {
                                Thread.Sleep(400);
                                OpenInBrowser(url);
                                break;
                            }
                            Thread.Sleep(500);
                        }
                    }
                }
                catch (Exception ex)
                {
                    Log("Error opening dashboard: " + ex.Message);
                }
            });
            t.IsBackground = true;
            t.Start();
        }

        private static bool IsPortOpen(int port, int timeoutMs)
        {
            IPAddress[] addrs = { IPAddress.Loopback, IPAddress.IPv6Loopback };
            for (int i = 0; i < addrs.Length; i++)
            {
                TcpClient tcp = null;
                try
                {
                    tcp = new TcpClient(addrs[i].AddressFamily);
                    IAsyncResult ar = tcp.BeginConnect(addrs[i], port, null, null);
                    if (ar.AsyncWaitHandle.WaitOne(timeoutMs) && tcp.Connected)
                    {
                        tcp.EndConnect(ar);
                        return true;
                    }
                }
                catch { }
                finally
                {
                    if (tcp != null) { try { tcp.Close(); } catch { } }
                }
            }
            return false;
        }

        private static string FindOnPath(string exeName)
        {
            string pathEnv = Environment.GetEnvironmentVariable("Path") ?? "";
            string[] parts = pathEnv.Split(';');
            for (int i = 0; i < parts.Length; i++)
            {
                string dir = parts[i].Trim().Trim('"');
                if (string.IsNullOrEmpty(dir)) continue;
                try
                {
                    string candidate = Path.Combine(dir, exeName);
                    if (File.Exists(candidate)) return candidate;
                }
                catch { }
            }
            return null;
        }

        private static void OpenInBrowser(string url)
        {
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string progFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            string progFilesX86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);

            string[] candidates =
            {
                FindOnPath("chrome.exe"),
                Path.Combine(progFiles, @"Google\Chrome\Application\chrome.exe"),
                Path.Combine(progFilesX86, @"Google\Chrome\Application\chrome.exe"),
                Path.Combine(localAppData, @"Google\Chrome\Application\chrome.exe"),
                FindOnPath("msedge.exe"),
                Path.Combine(progFilesX86, @"Microsoft\Edge\Application\msedge.exe"),
                Path.Combine(progFiles, @"Microsoft\Edge\Application\msedge.exe"),
                Path.Combine(localAppData, @"Microsoft\Edge\Application\msedge.exe")
            };

            for (int i = 0; i < candidates.Length; i++)
            {
                string path = candidates[i];
                if (!string.IsNullOrEmpty(path) && File.Exists(path))
                {
                    Process.Start(new ProcessStartInfo
                    {
                        FileName = path,
                        Arguments = "\"" + url + "\"",
                        UseShellExecute = true
                    });
                    return;
                }
            }

            Process.Start(new ProcessStartInfo
            {
                FileName = url,
                UseShellExecute = true
            });
        }

        private void InvokeOnUi(MethodInvoker action)
        {
            if (_exiting) return;
            try
            {
                if (_invoker.IsHandleCreated && !_invoker.IsDisposed)
                {
                    _invoker.BeginInvoke(action);
                }
            }
            catch { }
        }

        private void Log(string msg)
        {
            if (string.IsNullOrEmpty(_logFile)) return;
            try
            {
                string line = "[" + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + "] " + msg + Environment.NewLine;
                lock (_logLock)
                {
                    File.AppendAllText(_logFile, line, new UTF8Encoding(false));
                }
            }
            catch { }
        }
    }

    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            bool simulate = false;
            for (int i = 0; i < args.Length; i++)
            {
                if (string.Equals(args[i], "--simulate", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(args[i], "-Simulate", StringComparison.OrdinalIgnoreCase))
                {
                    simulate = true;
                }
            }

            bool createdNew;
            using (Mutex mutex = new Mutex(true, @"Local\PortfolioNepseTrayMutex", out createdNew))
            {
                if (!createdNew)
                {
                    return 0;
                }

                string projectRoot = ResolveProjectRoot();
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);

                TrayContext ctx = new TrayContext(projectRoot, simulate);
                Microsoft.Win32.SystemEvents.SessionEnding += delegate
                {
                    ctx.ShutdownAndExit();
                };

                Application.Run(ctx);
                GC.KeepAlive(mutex);
                return 0;
            }
        }

        private static string ResolveProjectRoot()
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            if (File.Exists(Path.Combine(baseDir, "package.json")))
            {
                return baseDir;
            }
            string parent = Path.GetDirectoryName(baseDir);
            if (!string.IsNullOrEmpty(parent) && File.Exists(Path.Combine(parent, "package.json")))
            {
                return parent;
            }
            return Environment.CurrentDirectory;
        }
    }
}
