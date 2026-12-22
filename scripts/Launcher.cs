using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace PortfolioNepse
{
    internal static class NativeMethods
    {
        [DllImport("user32.dll")]
        public static extern short GetAsyncKeyState(int vKey);

        [DllImport("iphlpapi.dll", SetLastError = true)]
        public static extern uint GetExtendedTcpTable(
            IntPtr pTcpTable,
            ref int dwOutBufLen,
            bool sort,
            int ipVersion,
            int tblClass,
            uint reserved);

        public const int AF_INET = 2;
        public const int AF_INET6 = 23;
        public const int TCP_TABLE_OWNER_PID_LISTENER = 3;

        [StructLayout(LayoutKind.Sequential)]
        public struct MIB_TCPROW_OWNER_PID
        {
            public uint dwState;
            public uint dwLocalAddr;
            public uint dwLocalPort;
            public uint dwRemoteAddr;
            public uint dwRemotePort;
            public uint dwOwningPid;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct MIB_TCP6ROW_OWNER_PID
        {
            [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)]
            public byte[] ucLocalAddr;
            public uint dwLocalScopeId;
            public uint dwLocalPort;
            [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)]
            public byte[] ucRemoteAddr;
            public uint dwRemoteScopeId;
            public uint dwRemotePort;
            public uint dwState;
            public uint dwOwningPid;
        }
    }

    internal sealed class SplashState
    {
        private readonly object _lock = new object();
        private string _status = "Starting Portfolio Nepse...";
        private double _progress = 0.03;
        private bool _close;

        public string Status
        {
            get { lock (_lock) { return _status; } }
        }

        public double Progress
        {
            get { lock (_lock) { return _progress; } }
        }

        public bool CloseRequested
        {
            get { lock (_lock) { return _close; } }
        }

        public void Update(string status, double progress)
        {
            lock (_lock)
            {
                if (!string.IsNullOrEmpty(status))
                {
                    _status = status;
                }
                if (progress >= 0.0 && progress > _progress)
                {
                    _progress = progress;
                }
            }
        }

        public void RequestClose()
        {
            lock (_lock)
            {
                _close = true;
            }
        }
    }

    internal sealed class TipLabel
    {
        public PointF Pt;
        public string Value;
        public string Tag;
        public Brush Brush;
    }

    internal sealed class Scene
    {
        public string Kicker;
        public string Headline;
        public string Caption;
        public Action<Graphics, double> Draw;
    }

    internal sealed class SplashForm : Form
    {
        private const int W = 600;
        private const int H = 340;
        private const int LEFT = 24;
        private const int RIGHT = W - 24;
        private const int PL = 40;
        private const int PR = 488;
        private const int PT = 134;
        private const int PB = 248;
        private const int CHART_TOP = 66;
        private const int CHART_BOTTOM = 292;
        private const int TOTAL_SCENES = 5;
        private const double SCENE_LEN = 4.6;
        private const double DRAW_LEN = 2.9;
        private const double FADE_IN = 0.3;
        private const double FADE_OUT = 0.4;

        private readonly SplashState _state;
        private readonly string _projectRoot;
        private readonly Action<string> _log;
        private readonly Stopwatch _animClock = Stopwatch.StartNew();
        private readonly System.Windows.Forms.Timer _timer;
        private readonly PictureBox _pic;
        private readonly Bitmap _bmp;
        private readonly Graphics _gfx;
        private readonly Image _logo;

        private readonly Color _colBg = ColorTranslator.FromHtml("#FFFFFF");
        private readonly Color _colBorder = ColorTranslator.FromHtml("#CBD5E1");
        private readonly Color _colRule = ColorTranslator.FromHtml("#E2E8F0");
        private readonly Color _colGrid = ColorTranslator.FromHtml("#EEF2F6");
        private readonly Color _colText = ColorTranslator.FromHtml("#0F172A");
        private readonly Color _colMuted = ColorTranslator.FromHtml("#64748B");
        private readonly Color _colPrimary = ColorTranslator.FromHtml("#1842B4");
        private readonly Color _colSecond = ColorTranslator.FromHtml("#94A3B8");
        private readonly Color _colFaint = ColorTranslator.FromHtml("#CBD5E1");

        private readonly Font _fntTitle;
        private readonly Font _fntSub;
        private readonly Font _fntKicker;
        private readonly Font _fntHeadline;
        private readonly Font _fntCaption;
        private readonly Font _fntAxis;
        private readonly Font _fntValue;
        private readonly Font _fntTag;
        private readonly Font _fntStatus;

        private readonly SolidBrush _brBg;
        private readonly SolidBrush _brText;
        private readonly SolidBrush _brMuted;
        private readonly SolidBrush _brPrimary;
        private readonly SolidBrush _brSecond;
        private readonly SolidBrush _brTrack;
        private readonly SolidBrush _brFaint;
        private readonly SolidBrush _minHoverBrush;

        private readonly Pen _pnBorder;
        private readonly Pen _pnRule;
        private readonly Pen _pnGrid;
        private readonly Pen _pnAxis;
        private readonly Pen _pnPrimary;
        private readonly Pen _pnSecond;
        private readonly Pen _pnThin;
        private readonly Pen _pnTrend;
        private readonly Pen _minGlyphPen;

        private readonly StringFormat _farFmt;
        private readonly StringFormat _centerFmt;
        private readonly Rectangle _minBtn = new Rectangle(W - 46, 12, 32, 28);

        private readonly List<Scene> _scenes = new List<Scene>();
        private PointF[] _cPtsComp;
        private PointF[] _cPtsSimp;
        private PointF[] _sPtsA;
        private PointF[] _sPtsB;
        private double[] _pValues;
        private PointF[] _pPts;
        private PointF[] _pPtsTrend;
        private int[] _rYears;
        private double[] _rVals;
        private List<PointF[]> _dPts;
        private PointF[] _dPtsBasket;

        private bool _deferredInitialized;
        private double _shownProgress;
        private bool _hoverMin;
        private bool _mouseWasDown;
        private int _tickCount;

        public SplashForm(SplashState state, string projectRoot, Action<string> log)
        {
            _state = state;
            _projectRoot = projectRoot;
            _log = log;

            _fntTitle = NewFont("Segoe UI Semibold", 20f, FontStyle.Regular);
            _fntSub = NewFont("Segoe UI", 12f, FontStyle.Regular);
            _fntKicker = NewFont("Segoe UI", 11f, FontStyle.Bold);
            _fntHeadline = NewFont("Segoe UI Semibold", 15f, FontStyle.Regular);
            _fntCaption = NewFont("Segoe UI", 12f, FontStyle.Regular);
            _fntAxis = NewFont("Segoe UI", 10.5f, FontStyle.Regular);
            _fntValue = NewFont("Segoe UI Semibold", 11.5f, FontStyle.Regular);
            _fntTag = NewFont("Segoe UI", 10.5f, FontStyle.Regular);
            _fntStatus = NewFont("Segoe UI", 12f, FontStyle.Regular);

            _brBg = new SolidBrush(_colBg);
            _brText = new SolidBrush(_colText);
            _brMuted = new SolidBrush(_colMuted);
            _brPrimary = new SolidBrush(_colPrimary);
            _brSecond = new SolidBrush(_colSecond);
            _brTrack = new SolidBrush(_colRule);
            _brFaint = new SolidBrush(_colFaint);
            _minHoverBrush = new SolidBrush(ColorTranslator.FromHtml("#F1F5F9"));

            _pnBorder = new Pen(_colBorder, 1f);
            _pnRule = new Pen(_colRule, 1f);
            _pnGrid = new Pen(_colGrid, 1f);
            _pnAxis = new Pen(_colFaint, 1f);
            _pnPrimary = NewRoundPen(_colPrimary, 2.5f);
            _pnSecond = NewRoundPen(_colSecond, 2f);
            _pnThin = NewRoundPen(ColorTranslator.FromHtml("#B8C2D0"), 1.2f);
            _pnTrend = NewRoundPen(_colText, 1.2f);
            _pnTrend.DashStyle = DashStyle.Dash;
            _minGlyphPen = new Pen(_colMuted, 1.5f);

            _farFmt = new StringFormat { Alignment = StringAlignment.Far };
            _centerFmt = new StringFormat { Alignment = StringAlignment.Center };

            _logo = LoadLogo();
            InitScene1();

            _bmp = new Bitmap(W, H);
            _gfx = Graphics.FromImage(_bmp);
            _gfx.SmoothingMode = SmoothingMode.AntiAlias;
            _gfx.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;
            _gfx.InterpolationMode = InterpolationMode.HighQualityBicubic;

            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(W, H);
            BackColor = _colBg;
            TopMost = true;
            ShowInTaskbar = true;
            KeyPreview = true;
            Text = "Portfolio Nepse - starting";

            try
            {
                string icoPath = Path.Combine(_projectRoot, "assets", "icon.ico");
                if (File.Exists(icoPath))
                {
                    Icon = new Icon(icoPath);
                }
                else if (_logo != null)
                {
                    using (Bitmap bm = new Bitmap(_logo, 64, 64))
                    {
                        Icon = Icon.FromHandle(bm.GetHicon());
                    }
                }
            }
            catch { }

            _pic = new PictureBox
            {
                Dock = DockStyle.Fill,
                Image = _bmp
            };
            _pic.MouseMove += OnPicMouseMove;
            _pic.MouseLeave += OnPicMouseLeave;
            _pic.MouseClick += OnPicMouseClick;
            Controls.Add(_pic);

            KeyDown += delegate(object sender, KeyEventArgs e)
            {
                if (e.KeyCode == Keys.Escape && WindowState != FormWindowState.Minimized)
                {
                    _hoverMin = false;
                    WindowState = FormWindowState.Minimized;
                }
            };

            RenderFrame(0.0, _state.Progress, _state.Status);

            _timer = new System.Windows.Forms.Timer { Interval = 30 };
            _timer.Tick += OnTick;
            _timer.Start();
        }

        private Image LoadLogo()
        {
            try
            {
                string iconPath = Path.Combine(_projectRoot, "assets", "icon.png");
                if (File.Exists(iconPath))
                {
                    return Image.FromFile(iconPath);
                }
            }
            catch { }

            try
            {
                Icon exeIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                if (exeIcon != null)
                {
                    return exeIcon.ToBitmap();
                }
            }
            catch { }

            return null;
        }

        private static Font NewFont(string family, float px, FontStyle style)
        {
            try
            {
                return new Font(family, px, style, GraphicsUnit.Pixel);
            }
            catch
            {
                return new Font("Segoe UI", px, style, GraphicsUnit.Pixel);
            }
        }

        private static Pen NewRoundPen(Color color, float width)
        {
            return new Pen(color, width)
            {
                StartCap = LineCap.Round,
                EndCap = LineCap.Round,
                LineJoin = LineJoin.Round
            };
        }

        private static double Clamp01(double x)
        {
            if (x < 0.0) return 0.0;
            if (x > 1.0) return 1.0;
            return x;
        }

        private static double Ease(double x)
        {
            double c = Clamp01(x);
            return 1.0 - Math.Pow(1.0 - c, 3.0);
        }

        private static string FormatLakh(double v)
        {
            if (v >= 100.0)
            {
                return string.Format("{0:0.00} crore", v / 100.0);
            }
            return string.Format("{0:0.0} lakh", v);
        }

        private static double SipValue(double months)
        {
            if (months <= 0.0) return 0.0;
            return 0.1 * (Math.Pow(1.01, months) - 1.0) / 0.01;
        }

        private static PointF[] GetPoints(double[] xs, double[] ys, double x0, double x1, double y0, double y1)
        {
            PointF[] pts = new PointF[xs.Length];
            for (int i = 0; i < xs.Length; i++)
            {
                float px = (float)(PL + (xs[i] - x0) / (x1 - x0) * (PR - PL));
                float py = (float)(PB - (ys[i] - y0) / (y1 - y0) * (PB - PT));
                pts[i] = new PointF(px, py);
            }
            return pts;
        }

        private static PointF[] GetPrefix(PointF[] pts, double p)
        {
            int n = pts.Length;
            double f = Clamp01(p) * (n - 1);
            int i = (int)Math.Floor(f);
            if (i >= n - 1) return pts;
            double fr = f - i;
            PointF[] outPts = new PointF[i + 2];
            Array.Copy(pts, outPts, i + 1);
            PointF a = pts[i];
            PointF b = pts[i + 1];
            outPts[i + 1] = new PointF(
                (float)(a.X + (b.X - a.X) * fr),
                (float)(a.Y + (b.Y - a.Y) * fr));
            return outPts;
        }

        private static void DrawLine(Graphics g, Pen pen, PointF[] pts)
        {
            if (pts != null && pts.Length >= 2)
            {
                g.DrawLines(pen, pts);
            }
        }

        private void DrawDot(Graphics g, Brush brush, PointF pt)
        {
            g.FillEllipse(_brBg, pt.X - 5f, pt.Y - 5f, 10f, 10f);
            g.FillEllipse(brush, pt.X - 3.5f, pt.Y - 3.5f, 7f, 7f);
        }

        private void DrawTipLabels(Graphics g, TipLabel[] labels)
        {
            Array.Sort(labels, delegate(TipLabel a, TipLabel b) { return a.Pt.Y.CompareTo(b.Pt.Y); });
            float lastY = -1000f;
            for (int i = 0; i < labels.Length; i++)
            {
                TipLabel l = labels[i];
                float y = Math.Max(l.Pt.Y - 14f, lastY + 30f);
                float x = Math.Max(l.Pt.X + 9f, PR + 6f);
                g.DrawString(l.Value, _fntValue, l.Brush, x, y);
                g.DrawString(l.Tag, _fntTag, _brMuted, x, y + 14f);
                lastY = y;
            }
        }

        private void DrawGrid(Graphics g, int rows)
        {
            for (int r = 0; r < rows; r++)
            {
                float y = PT + (PB - PT) * (float)r / rows;
                g.DrawLine(_pnGrid, PL, y, PR, y);
            }
            g.DrawLine(_pnAxis, PL, PB, PR, PB);
        }

        private void DrawXLabels(Graphics g, double x0, double x1, int[] ticks, string suffix)
        {
            int last = ticks[ticks.Length - 1];
            for (int i = 0; i < ticks.Length; i++)
            {
                int t = ticks[i];
                float x = (float)(PL + (t - x0) / (x1 - x0) * (PR - PL));
                string txt = (t == last && !string.IsNullOrEmpty(suffix)) ? (t + " " + suffix) : t.ToString();
                g.DrawString(txt, _fntAxis, _brMuted, x, PB + 4f, _centerFmt);
            }
        }

        private static double[] NewRandomWalk(int seed, int steps, double drift, double vol)
        {
            Random rng = new Random(seed);
            double[] v = new double[steps + 1];
            v[0] = 100.0;
            for (int i = 1; i <= steps; i++)
            {
                double u1 = 1.0 - rng.NextDouble();
                double u2 = rng.NextDouble();
                double z = Math.Sqrt(-2.0 * Math.Log(u1)) * Math.Cos(2.0 * Math.PI * u2);
                v[i] = v[i - 1] * Math.Exp(drift - 0.5 * vol * vol + vol * z);
            }
            return v;
        }

        private void InitScene1()
        {
            const int cn = 100;
            double[] ct = new double[cn + 1];
            double[] cComp = new double[cn + 1];
            double[] cSimp = new double[cn + 1];
            for (int i = 0; i <= cn; i++)
            {
                double tVal = i * 0.25;
                ct[i] = tVal;
                cComp[i] = Math.Pow(1.12, tVal);
                cSimp[i] = 1.0 + 0.12 * tVal;
            }
            _cPtsComp = GetPoints(ct, cComp, 0.0, 25.0, 0.0, 18.0);
            _cPtsSimp = GetPoints(ct, cSimp, 0.0, 25.0, 0.0, 18.0);

            _scenes.Add(new Scene
            {
                Kicker = "COMPOUNDING",
                Headline = "Rs 1 lakh at 12% a year for 25 years",
                Caption = "Simple interest grows in a straight line. Reinvested returns earn returns of their own.",
                Draw = delegate(Graphics g, double p)
                {
                    DrawGrid(g, 3);
                    DrawXLabels(g, 0.0, 25.0, new[] { 0, 5, 10, 15, 20, 25 }, "yrs");
                    PointF[] a = GetPrefix(_cPtsSimp, p);
                    PointF[] b = GetPrefix(_cPtsComp, p);
                    DrawLine(g, _pnSecond, a);
                    DrawLine(g, _pnPrimary, b);
                    double t = 25.0 * Clamp01(p);
                    DrawDot(g, _brSecond, a[a.Length - 1]);
                    DrawDot(g, _brPrimary, b[b.Length - 1]);
                    DrawTipLabels(g, new[]
                    {
                        new TipLabel { Pt = b[b.Length - 1], Value = FormatLakh(Math.Pow(1.12, t)), Tag = "compounded", Brush = _brPrimary },
                        new TipLabel { Pt = a[a.Length - 1], Value = FormatLakh(1.0 + 0.12 * t), Tag = "simple interest", Brush = _brText }
                    });
                }
            });
        }

        private void InitializeDeferredScenes()
        {
            if (_deferredInitialized) return;
            _deferredInitialized = true;

            // 2. Starting early
            const int sn = 140;
            double[] sAge = new double[sn + 1];
            double[] sa = new double[sn + 1];
            double[] sb = new double[sn + 1];
            for (int i = 0; i <= sn; i++)
            {
                double age = 25.0 + i * 0.25;
                sAge[i] = age;
                sa[i] = SipValue((age - 25.0) * 12.0);
                sb[i] = SipValue((age - 35.0) * 12.0);
            }
            _sPtsA = GetPoints(sAge, sa, 25.0, 60.0, 0.0, 700.0);
            _sPtsB = GetPoints(sAge, sb, 25.0, 60.0, 0.0, 700.0);

            // 3. Patience
            _pValues = NewRandomWalk(11, 180, 0.009, 0.065);
            double[] px = new double[181];
            double[] pLog = new double[181];
            double pSum = 0.0;
            for (int i = 0; i <= 180; i++)
            {
                px[i] = i / 12.0;
                double lv = Math.Log(_pValues[i]);
                pLog[i] = lv;
                pSum += lv;
            }
            const double pmx = 90.0;
            double pmy = pSum / 181.0;
            double psxy = 0.0;
            double psxx = 0.0;
            for (int i = 0; i <= 180; i++)
            {
                psxy += (i - pmx) * (pLog[i] - pmy);
                psxx += (i - pmx) * (i - pmx);
            }
            double pb = psxy / psxx;
            double pa = pmy - pb * pmx;
            double[] pTrend = new double[181];
            double plo = double.PositiveInfinity;
            double phi = double.NegativeInfinity;
            for (int i = 0; i <= 180; i++)
            {
                double tv = pa + pb * i;
                pTrend[i] = tv;
                if (pLog[i] < plo) plo = pLog[i];
                if (pLog[i] > phi) phi = pLog[i];
                if (tv < plo) plo = tv;
                if (tv > phi) phi = tv;
            }
            double ppad = (phi - plo) * 0.06;
            _pPts = GetPoints(px, pLog, 0.0, 15.0, plo - ppad, phi + ppad);
            _pPtsTrend = GetPoints(px, pTrend, 0.0, 15.0, plo - ppad, phi + ppad);

            // 4. Rule of 72
            _rYears = new[] { 0, 6, 12, 18, 24 };
            _rVals = new double[_rYears.Length];
            for (int i = 0; i < _rYears.Length; i++)
            {
                _rVals[i] = Math.Pow(1.12, _rYears[i]);
            }

            // 5. Diversification
            const int dn = 120;
            double[][] dPaths = new double[6][];
            double[][] dLogs = new double[6][];
            for (int k = 0; k < 6; k++)
            {
                dPaths[k] = NewRandomWalk(21 + k * 17, dn, 0.008, 0.085);
                dLogs[k] = new double[dn + 1];
            }
            double[] dLogBasket = new double[dn + 1];
            double[] dx = new double[dn + 1];
            double dlo = double.PositiveInfinity;
            double dhi = double.NegativeInfinity;
            for (int i = 0; i <= dn; i++)
            {
                dx[i] = i / 12.0;
                double s = 0.0;
                for (int k = 0; k < 6; k++)
                {
                    double val = dPaths[k][i];
                    s += val;
                    double lv = Math.Log(val);
                    dLogs[k][i] = lv;
                    if (lv < dlo) dlo = lv;
                    if (lv > dhi) dhi = lv;
                }
                dLogBasket[i] = Math.Log(s / 6.0);
            }
            double dpad = (dhi - dlo) * 0.05;
            _dPts = new List<PointF[]>(6);
            for (int k = 0; k < 6; k++)
            {
                _dPts.Add(GetPoints(dx, dLogs[k], 0.0, 10.0, dlo - dpad, dhi + dpad));
            }
            _dPtsBasket = GetPoints(dx, dLogBasket, 0.0, 10.0, dlo - dpad, dhi + dpad);

            _scenes.Add(new Scene
            {
                Kicker = "START EARLY",
                Headline = "Rs 10,000 a month at 12%: starting at age 25 vs. 35",
                Caption = "Rs 42 lakh paid in vs. Rs 30 lakh, yet the early start ends with over 3x the money.",
                Draw = delegate(Graphics g, double p)
                {
                    DrawGrid(g, 3);
                    DrawXLabels(g, 25.0, 60.0, new[] { 25, 30, 35, 40, 45, 50, 55, 60 }, "age");
                    PointF[] a = GetPrefix(_sPtsA, p);
                    PointF[] b = GetPrefix(_sPtsB, p);
                    DrawLine(g, _pnSecond, b);
                    DrawLine(g, _pnPrimary, a);
                    double age = 25.0 + 35.0 * Clamp01(p);
                    DrawDot(g, _brSecond, b[b.Length - 1]);
                    DrawDot(g, _brPrimary, a[a.Length - 1]);
                    DrawTipLabels(g, new[]
                    {
                        new TipLabel { Pt = a[a.Length - 1], Value = FormatLakh(SipValue((age - 25.0) * 12.0)), Tag = "from age 25", Brush = _brPrimary },
                        new TipLabel { Pt = b[b.Length - 1], Value = FormatLakh(SipValue((age - 35.0) * 12.0)), Tag = "from age 35", Brush = _brText }
                    });
                }
            });

            _scenes.Add(new Scene
            {
                Kicker = "PATIENCE",
                Headline = "A simulated 15-year price path, month by month",
                Caption = "Single months can drop sharply. Over long holding periods the trend outweighs the noise.",
                Draw = delegate(Graphics g, double p)
                {
                    DrawGrid(g, 3);
                    DrawXLabels(g, 0.0, 15.0, new[] { 0, 3, 6, 9, 12, 15 }, "yrs");
                    double trendP = Clamp01((p - 0.55) / 0.45);
                    if (trendP > 0.0)
                    {
                        DrawLine(g, _pnTrend, GetPrefix(_pPtsTrend, trendP));
                    }
                    PointF[] a = GetPrefix(_pPts, p);
                    DrawLine(g, _pnPrimary, a);
                    int idx = (int)Math.Floor(Clamp01(p) * 180.0);
                    double chg = (_pValues[idx] / _pValues[0] - 1.0) * 100.0;
                    DrawDot(g, _brPrimary, a[a.Length - 1]);
                    string chgStr = chg >= 0 ? string.Format("+{0:0}%", chg) : string.Format("{0:0}%", chg);
                    DrawTipLabels(g, new[]
                    {
                        new TipLabel { Pt = a[a.Length - 1], Value = chgStr, Tag = "since start", Brush = _brPrimary }
                    });
                }
            });

            _scenes.Add(new Scene
            {
                Kicker = "RULE OF 72",
                Headline = "At 12% a year, money roughly doubles every 6 years",
                Caption = "Divide 72 by the yearly return to estimate the doubling time: 72 / 12 = 6 years.",
                Draw = delegate(Graphics g, double p)
                {
                    DrawGrid(g, 3);
                    float slot = (PR - PL) / (float)_rYears.Length;
                    const float bw = 46f;
                    for (int i = 0; i < _rYears.Length; i++)
                    {
                        double local = Ease((p - i * 0.14) / 0.32);
                        float cx = PL + slot * (i + 0.5f);
                        float h = (float)(_rVals[i] / 17.0 * (PB - PT) * local);
                        if (h > 0.5f)
                        {
                            g.FillRectangle(_brPrimary, cx - bw / 2f, PB - h, bw, h);
                        }
                        if (local > 0.02)
                        {
                            g.DrawString(string.Format("{0:0.0} lakh", _rVals[i] * local), _fntValue, _brText, cx, PB - h - 18f, _centerFmt);
                        }
                        g.DrawString("Year " + _rYears[i], _fntAxis, _brMuted, cx, PB + 4f, _centerFmt);
                    }
                }
            });

            _scenes.Add(new Scene
            {
                Kicker = "DIVERSIFICATION",
                Headline = "Six simulated stocks vs. an equal-weight basket of all six",
                Caption = "Each stock swings on its own news. Holding all six together smooths the ride.",
                Draw = delegate(Graphics g, double p)
                {
                    DrawGrid(g, 3);
                    DrawXLabels(g, 0.0, 10.0, new[] { 0, 2, 4, 6, 8, 10 }, "yrs");
                    for (int k = 0; k < _dPts.Count; k++)
                    {
                        DrawLine(g, _pnThin, GetPrefix(_dPts[k], p));
                    }
                    PointF[] a = GetPrefix(_dPtsBasket, p);
                    DrawLine(g, _pnPrimary, a);
                    DrawDot(g, _brPrimary, a[a.Length - 1]);
                    DrawTipLabels(g, new[]
                    {
                        new TipLabel { Pt = a[a.Length - 1], Value = "Basket", Tag = "equal weight", Brush = _brPrimary }
                    });
                }
            });
        }

        private void DrawMinimizeButton(Graphics g, bool hover)
        {
            if (hover)
            {
                g.FillRectangle(_minHoverBrush, _minBtn);
            }
            float cx = _minBtn.X + _minBtn.Width / 2f;
            float cy = _minBtn.Y + _minBtn.Height / 2f + 1f;
            g.DrawLine(_minGlyphPen, cx - 6f, cy, cx + 6f, cy);
        }

        private void RenderFrame(double t, double progress, string status)
        {
            Graphics g = _gfx;
            g.Clear(_colBg);

            if (_logo != null)
            {
                g.DrawImage(_logo, LEFT, 18, 30, 30);
            }
            g.DrawString("Portfolio Nepse", _fntTitle, _brText, 62f, 12f);
            g.DrawString("NEPSE portfolio analysis", _fntSub, _brMuted, 64f, 38f);
            g.DrawLine(_pnRule, 0, CHART_TOP - 2, W, CHART_TOP - 2);
            DrawMinimizeButton(g, _hoverMin);

            int idx = ((int)Math.Floor(t / SCENE_LEN)) % _scenes.Count;
            double local = t - Math.Floor(t / SCENE_LEN) * SCENE_LEN;
            Scene scene = _scenes[idx];
            g.DrawString(scene.Kicker, _fntKicker, _brPrimary, LEFT, 80f);
            g.DrawString(scene.Headline, _fntHeadline, _brText, LEFT - 1f, 96f);
            scene.Draw(g, Ease((local - 0.15) / DRAW_LEN));
            g.DrawString(scene.Caption, _fntCaption, _brMuted, LEFT - 1f, 270f);

            double alpha = Math.Min(Clamp01(local / FADE_IN), Clamp01((SCENE_LEN - local) / FADE_OUT));
            if (alpha < 1.0)
            {
                using (SolidBrush wash = new SolidBrush(Color.FromArgb((int)(255.0 * (1.0 - alpha)), _colBg)))
                {
                    g.FillRectangle(wash, 0, CHART_TOP, W, CHART_BOTTOM - CHART_TOP);
                }
            }

            for (int i = 0; i < TOTAL_SCENES; i++)
            {
                float x = RIGHT - (TOTAL_SCENES - 1 - i) * 14 - 6;
                g.FillEllipse(i == idx ? _brPrimary : _brFaint, x, 83f, 6f, 6f);
            }

            double clampedProg = Clamp01(progress);
            g.FillRectangle(_brTrack, LEFT, 302, RIGHT - LEFT, 4);
            g.FillRectangle(_brPrimary, LEFT, 302f, (float)((RIGHT - LEFT) * clampedProg), 4f);
            g.DrawString(status ?? "", _fntStatus, _brText, LEFT - 1f, 312f);
            g.DrawString(string.Format("{0:0}%", 100.0 * clampedProg), _fntStatus, _brMuted,
                new RectangleF(LEFT, 312f, RIGHT - LEFT, 18f), _farFmt);

            g.DrawRectangle(_pnBorder, 0, 0, W - 1, H - 1);
        }

        private bool CheckOutsideClick()
        {
            bool down = ((NativeMethods.GetAsyncKeyState(0x01) & 0x8000) != 0) ||
                        ((NativeMethods.GetAsyncKeyState(0x02) & 0x8000) != 0);
            bool pressed = down && !_mouseWasDown;
            _mouseWasDown = down;
            return pressed && !Bounds.Contains(Cursor.Position);
        }

        private void OnPicMouseMove(object sender, MouseEventArgs e)
        {
            bool over = _minBtn.Contains(e.Location);
            if (over != _hoverMin)
            {
                _hoverMin = over;
                _pic.Cursor = over ? Cursors.Hand : Cursors.Default;
            }
        }

        private void OnPicMouseLeave(object sender, EventArgs e)
        {
            _hoverMin = false;
            _pic.Cursor = Cursors.Default;
        }

        private void OnPicMouseClick(object sender, MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Left && _minBtn.Contains(e.Location))
            {
                _hoverMin = false;
                WindowState = FormWindowState.Minimized;
            }
        }

        private void OnTick(object sender, EventArgs e)
        {
            try
            {
                _tickCount++;
                if (!_deferredInitialized && _tickCount >= 2)
                {
                    InitializeDeferredScenes();
                }

                double target = _state.Progress;
                if (target > _shownProgress)
                {
                    _shownProgress += (target - _shownProgress) * 0.12;
                }

                bool closing = _state.CloseRequested;
                if (WindowState != FormWindowState.Minimized && !closing && CheckOutsideClick())
                {
                    _hoverMin = false;
                    WindowState = FormWindowState.Minimized;
                }

                if (WindowState != FormWindowState.Minimized)
                {
                    RenderFrame(_animClock.Elapsed.TotalSeconds, _shownProgress, _state.Status);
                    _pic.Invalidate();
                }

                if (closing)
                {
                    Opacity = Math.Max(0.0, Opacity - 0.2);
                    if (Opacity <= 0.05)
                    {
                        _timer.Stop();
                        Close();
                    }
                }
            }
            catch (Exception ex)
            {
                if (_log != null)
                {
                    _log("Splash tick error: " + ex.Message);
                }
            }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                if (_timer != null) _timer.Dispose();
                if (_gfx != null) _gfx.Dispose();
                if (_bmp != null) _bmp.Dispose();
                if (_logo != null) _logo.Dispose();
                _fntTitle.Dispose();
                _fntSub.Dispose();
                _fntKicker.Dispose();
                _fntHeadline.Dispose();
                _fntCaption.Dispose();
                _fntAxis.Dispose();
                _fntValue.Dispose();
                _fntTag.Dispose();
                _fntStatus.Dispose();
                _brBg.Dispose();
                _brText.Dispose();
                _brMuted.Dispose();
                _brPrimary.Dispose();
                _brSecond.Dispose();
                _brTrack.Dispose();
                _brFaint.Dispose();
                _minHoverBrush.Dispose();
                _pnBorder.Dispose();
                _pnRule.Dispose();
                _pnGrid.Dispose();
                _pnAxis.Dispose();
                _pnPrimary.Dispose();
                _pnSecond.Dispose();
                _pnThin.Dispose();
                _pnTrend.Dispose();
                _minGlyphPen.Dispose();
                _farFmt.Dispose();
                _centerFmt.Dispose();
            }
            base.Dispose(disposing);
        }
    }

    internal static class Program
    {
        private static string _projectRoot;
        private static string _logDir;
        private static string _logFile;
        private static readonly object _logLock = new object();

        [STAThread]
        private static int Main(string[] args)
        {
            Stopwatch totalSw = Stopwatch.StartNew();
            bool noSplash = false;
            for (int i = 0; i < args.Length; i++)
            {
                if (string.Equals(args[i], "--no-splash", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(args[i], "-NoSplash", StringComparison.OrdinalIgnoreCase))
                {
                    noSplash = true;
                }
            }

            _projectRoot = ResolveProjectRoot();
            _logDir = Path.Combine(_projectRoot, "logs");
            try
            {
                if (!Directory.Exists(_logDir)) Directory.CreateDirectory(_logDir);
            }
            catch { }
            _logFile = Path.Combine(_logDir, "portfolio_nepse.log");

            Log("STEP 1: Performing fast warm check (native launcher)...");
            Dictionary<int, bool> warmMap = TestPortsOpen(new[] { 5001, 8002, 5175 }, 60);
            bool isWarmDb = warmMap[5001];
            bool isWarmServer = warmMap[8002];
            bool isWarmVite = warmMap[5175];
            Log(string.Format("Warm status: DB(:5001)={0}, Server(:8002)={1}, Vite(:5175)={2} ({3} ms)",
                isWarmDb, isWarmServer, isWarmVite, totalSw.ElapsedMilliseconds));

            if (isWarmDb && isWarmServer && isWarmVite)
            {
                if (TestBuildStale() && TestDashboardIsPreview())
                {
                    Log("Code changed since the running build; restarting the dashboard");
                    KillProcessesListeningOnPort(5175);
                    isWarmVite = false;
                }
                else
                {
                    Log("All services active - opening browser at http://localhost:5175");
                    OpenInChrome("http://localhost:5175");
                    return 0;
                }
            }

            if (noSplash)
            {
                SplashState headlessState = new SplashState();
                int rc = RunStartupWorker(headlessState, isWarmDb, isWarmServer, isWarmVite, totalSw);
                return rc;
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            SplashState state = new SplashState();
            int exitCode = 0;
            bool workerStarted = false;

            SplashForm form = new SplashForm(state, _projectRoot, Log);
            form.Shown += delegate
            {
                Log(string.Format("Splash window shown ({0} ms from launcher entry)", totalSw.ElapsedMilliseconds));
                if (workerStarted) return;
                workerStarted = true;
                Thread worker = new Thread(delegate()
                {
                    exitCode = RunStartupWorker(state, isWarmDb, isWarmServer, isWarmVite, totalSw);
                    state.RequestClose();
                });
                worker.IsBackground = true;
                worker.Start();
            };

            Application.Run(form);
            return exitCode;
        }

        private static int RunStartupWorker(SplashState state, bool isWarmDb, bool isWarmServer, bool isWarmVite, Stopwatch totalSw)
        {
            try
            {
                RefreshEnvironmentPath();

                Log("STEP 3: Checking dependencies...");
                state.Update("Checking environment (.venv & Node.js)...", 0.06);

                string venvPython = Path.Combine(_projectRoot, ".venv", "Scripts", "python.exe");
                if (!File.Exists(venvPython))
                {
                    Log("ERROR: Python .venv not found at " + venvPython);
                    state.RequestClose();
                    ShowErrorDialog("Portfolio Nepse - Virtual Environment Not Found",
                        "Python virtual environment (.venv) was not found at:\n" + venvPython + "\n\n" +
                        "Please set up the virtual environment before launching Portfolio Nepse.");
                    return 1;
                }

                string nodeExe = FindOnPath("node.exe") ?? FindOnPath("node");
                if (string.IsNullOrEmpty(nodeExe))
                {
                    Log("ERROR: Node.js command not found");
                    state.RequestClose();
                    ShowErrorDialog("Portfolio Nepse - Node.js Not Found",
                        "Portfolio Nepse needs Node.js to run the UI, but it was not found on this system.\n\n" +
                        "Please install Node.js from: https://nodejs.org");
                    return 1;
                }

                string nodeModulesPath = Path.Combine(_projectRoot, "node_modules");
                if (!Directory.Exists(nodeModulesPath))
                {
                    Log("node_modules missing, running npm install...");
                    state.Update("First-time setup: installing dependencies (1-2 min)...", -1.0);
                    Process npmProc = StartHiddenProcess("cmd.exe", "/c npm install", _projectRoot);
                    if (npmProc != null) npmProc.WaitForExit();
                    if (npmProc == null || npmProc.ExitCode != 0 || !Directory.Exists(nodeModulesPath))
                    {
                        Log("ERROR: npm install failed");
                        state.RequestClose();
                        ShowErrorDialog("Portfolio Nepse - Dependency Install Failed",
                            "npm install failed. Portfolio Nepse cannot start without its dependencies.");
                        return 1;
                    }
                }

                Log("STEP 4: Launching background services...");
                if (!isWarmDb)
                {
                    Log("Starting Portfolio Database (:5001)...");
                    state.Update("Starting portfolio database (:5001)...", 0.12);
                    Process pDb = StartHiddenProcess(venvPython, "\"" + Path.Combine(_projectRoot, "portfolio_db.py") + "\"", _projectRoot);
                    if (pDb != null) Log("Database launched with PID: " + pDb.Id);
                }

                if (!isWarmServer)
                {
                    Log("Starting NEPSE Market API (:8002)...");
                    state.Update("Starting NEPSE market API (:8002)...", 0.16);
                    Process pServer = StartHiddenProcess(venvPython, "\"" + Path.Combine(_projectRoot, "nepse_server.py") + "\"", _projectRoot);
                    if (pServer != null) Log("NEPSE Server launched with PID: " + pServer.Id);
                }

                string viteJs = Path.Combine(_projectRoot, "node_modules", "vite", "bin", "vite.js");
                string distIndex = Path.Combine(_projectRoot, "dist", "index.html");
                Process pBuild = null;
                if (!isWarmVite)
                {
                    if (TestBuildStale())
                    {
                        Log("Source changed since the last build; building the dashboard...");
                        state.Update("Updating the app after code changes (one time)...", 0.10);
                        pBuild = StartDashboardBuild(nodeExe, viteJs);
                    }
                    else
                    {
                        state.Update("Starting dashboard (:5175)...", 0.20);
                        StartDashboardServer(nodeExe, viteJs, false);
                    }
                }

                Log("STEP 5: Starting polling loop...");
                bool allReady = false;
                Stopwatch loopClock = Stopwatch.StartNew();
                Stopwatch buildClock = Stopwatch.StartNew();
                double limitSeconds = (pBuild != null) ? 240.0 : 40.0;
                bool primeStarted = false;
                int iter = 0;

                while (loopClock.Elapsed.TotalSeconds < limitSeconds)
                {
                    if (pBuild != null && pBuild.HasExited)
                    {
                        if (pBuild.ExitCode == 0 && File.Exists(distIndex))
                        {
                            Log("Dashboard built in " + (int)buildClock.Elapsed.TotalSeconds + " s");
                            StartDashboardServer(nodeExe, viteJs, false);
                        }
                        else
                        {
                            Log("Dashboard build failed (exit " + pBuild.ExitCode + "); see logs\\dashboard_build.log");
                            StartDashboardServer(nodeExe, viteJs, true);
                        }
                        pBuild = null;
                    }

                    List<int> checkPorts = new List<int>(3);
                    if (!isWarmDb) checkPorts.Add(5001);
                    if (!isWarmServer) checkPorts.Add(8002);
                    if (!isWarmVite && pBuild == null) checkPorts.Add(5175);

                    if (checkPorts.Count > 0)
                    {
                        Dictionary<int, bool> pollMap = TestPortsOpen(checkPorts.ToArray(), 60);
                        if (!isWarmDb && pollMap.ContainsKey(5001)) isWarmDb = pollMap[5001];
                        if (!isWarmServer && pollMap.ContainsKey(8002)) isWarmServer = pollMap[8002];
                        if (!isWarmVite && pBuild == null && pollMap.ContainsKey(5175)) isWarmVite = pollMap[5175];
                    }

                    if (isWarmServer && !primeStarted)
                    {
                        primeStarted = true;
                        ThreadPool.QueueUserWorkItem(delegate
                        {
                            try
                            {
                                HttpWebRequest req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:8002/api/live-market");
                                req.Timeout = 10000;
                                using (WebResponse res = req.GetResponse()) { }
                            }
                            catch { }
                        });
                    }

                    if (iter % 10 == 0)
                    {
                        Log(string.Format("Polling {0} s - DB(:5001)={1}, Server(:8002)={2}, Dashboard(:5175)={3}, Building={4}",
                            (int)loopClock.Elapsed.TotalSeconds, isWarmDb, isWarmServer, isWarmVite, pBuild != null));
                    }

                    if (isWarmDb && isWarmServer && isWarmVite)
                    {
                        Log("All services verified active after " + loopClock.ElapsedMilliseconds + " ms");
                        allReady = true;
                        break;
                    }

                    if (pBuild != null)
                    {
                        double p = 0.1 + 0.7 * (1.0 - Math.Exp(-buildClock.Elapsed.TotalSeconds / 25.0));
                        state.Update("Updating the app after code changes (one time)...", p);
                    }
                    else
                    {
                        int readyCount = (isWarmDb ? 1 : 0) + (isWarmServer ? 1 : 0) + (isWarmVite ? 1 : 0);
                        string waitingOn;
                        if (!isWarmDb) waitingOn = "Connecting to portfolio database (:5001)...";
                        else if (!isWarmServer) waitingOn = "Connecting to NEPSE market API (:8002)...";
                        else waitingOn = "Starting dashboard (:5175)...";

                        double p = Math.Min(0.85, 0.3 + 0.18 * readyCount);
                        state.Update(waitingOn, p);
                    }

                    iter++;
                    Thread.Sleep(150);
                }

                if (allReady)
                {
                    Log("STEP 6: Launching browser at http://localhost:5175...");
                    state.Update("Opening dashboard...", 0.90);
                    string token = Guid.NewGuid().ToString("N");
                    HttpListener listener = null;
                    try
                    {
                        listener = new HttpListener();
                        listener.Prefixes.Add("http://localhost:5189/");
                        listener.Start();
                    }
                    catch (Exception ex)
                    {
                        Log("Ready listener unavailable (:5189): " + ex.Message);
                        if (listener != null) { try { listener.Close(); } catch { } }
                        listener = null;
                    }

                    OpenInChrome("http://localhost:5175/?launch=" + token);
                    Log("Browser command sent.");

                    if (listener != null)
                    {
                        Stopwatch readySw = Stopwatch.StartNew();
                        bool gotReady = false;
                        IAsyncResult ar = listener.BeginGetContext(null, null);
                        int k = 0;
                        while (readySw.Elapsed.TotalSeconds < 60.0)
                        {
                            if (ar.AsyncWaitHandle.WaitOne(250))
                            {
                                HttpListenerContext ctx = null;
                                try
                                {
                                    ctx = listener.EndGetContext(ar);
                                }
                                catch
                                {
                                    break;
                                }

                                string reqToken = ctx.Request.QueryString["token"];
                                string marks = ctx.Request.QueryString["marks"];
                                bool match = string.Equals(reqToken, token, StringComparison.Ordinal);
                                if (match && !string.IsNullOrEmpty(marks))
                                {
                                    Log("Dashboard timings (ms since page start): " + marks);
                                }
                                try
                                {
                                    ctx.Response.AddHeader("Access-Control-Allow-Origin", "*");
                                    ctx.Response.StatusCode = 204;
                                    ctx.Response.Close();
                                }
                                catch { }

                                if (match)
                                {
                                    gotReady = true;
                                    break;
                                }
                                ar = listener.BeginGetContext(null, null);
                            }
                            k++;
                            state.Update("Loading your portfolio...", Math.Min(0.98, 0.9 + k * 0.004));
                        }
                        try { listener.Stop(); listener.Close(); } catch { }
                        if (gotReady)
                        {
                            Log("Dashboard reported ready after " + readySw.ElapsedMilliseconds + " ms");
                        }
                        else
                        {
                            Log("No ready signal within 60 s; closing splash anyway");
                        }
                    }
                    else
                    {
                        Thread.Sleep(3000);
                    }

                    state.Update("Ready", 1.0);
                    Thread.Sleep(100);
                    Log(string.Format("Session ended successfully (total {0} ms).", totalSw.ElapsedMilliseconds));
                    return 0;
                }
                else
                {
                    Log("STEP 6: Startup timed out.");
                    state.RequestClose();

                    List<string> missingParts = new List<string>();
                    if (!isWarmDb) missingParts.Add("Portfolio Database (port 5001)");
                    if (!isWarmServer) missingParts.Add("NEPSE Server (port 8002)");
                    if (!isWarmVite) missingParts.Add("Dashboard UI (port 5175)");
                    string missingText = string.Join(", ", missingParts.ToArray());
                    Log("Startup failed. Missing: " + missingText);

                    ShowErrorDialog("Portfolio Nepse - Startup Failed",
                        missingText + " did not become ready within the expected time.\n\n" +
                        "Please run 'Portfolio-Nepse-Setup.bat' or check the terminal logs.");
                    return 1;
                }
            }
            catch (Exception ex)
            {
                Log("Unhandled launcher error: " + ex);
                state.RequestClose();
                return 1;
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

        private static void Log(string msg)
        {
            if (string.IsNullOrEmpty(_logFile)) return;
            try
            {
                string line = "[" + DateTime.Now.ToString("HH:mm:ss.fff") + "] " + msg + Environment.NewLine;
                lock (_logLock)
                {
                    File.AppendAllText(_logFile, line, new UTF8Encoding(false));
                }
            }
            catch { }
        }

        private static void RefreshEnvironmentPath()
        {
            try
            {
                string machine = Environment.GetEnvironmentVariable("Path", EnvironmentVariableTarget.Machine) ?? "";
                string user = Environment.GetEnvironmentVariable("Path", EnvironmentVariableTarget.User) ?? "";
                if (!string.IsNullOrEmpty(machine) || !string.IsNullOrEmpty(user))
                {
                    Environment.SetEnvironmentVariable("Path", machine + ";" + user);
                }
            }
            catch { }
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
                    if (!exeName.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
                    {
                        string withExe = Path.Combine(dir, exeName + ".exe");
                        if (File.Exists(withExe)) return withExe;
                    }
                }
                catch { }
            }
            return null;
        }

        private static Dictionary<int, bool> TestPortsOpen(int[] ports, int timeoutMs)
        {
            Dictionary<int, bool> status = new Dictionary<int, bool>(ports.Length);
            List<PortProbe> pending = new List<PortProbe>(ports.Length * 2);
            IPAddress[] addrs = { IPAddress.Loopback, IPAddress.IPv6Loopback };

            for (int i = 0; i < ports.Length; i++)
            {
                int port = ports[i];
                status[port] = false;
                for (int a = 0; a < addrs.Length; a++)
                {
                    TcpClient tcp = null;
                    try
                    {
                        tcp = new TcpClient(addrs[a].AddressFamily);
                        IAsyncResult ar = tcp.BeginConnect(addrs[a], port, null, null);
                        pending.Add(new PortProbe { Port = port, Tcp = tcp, Async = ar });
                    }
                    catch
                    {
                        if (tcp != null) { try { tcp.Close(); } catch { } }
                    }
                }
            }

            Stopwatch sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < timeoutMs)
            {
                bool anyWaiting = false;
                for (int i = 0; i < pending.Count; i++)
                {
                    PortProbe item = pending[i];
                    if (status[item.Port]) continue;
                    if (item.Async.IsCompleted)
                    {
                        try
                        {
                            if (item.Tcp.Connected)
                            {
                                item.Tcp.EndConnect(item.Async);
                                status[item.Port] = true;
                            }
                        }
                        catch { }
                    }
                    else
                    {
                        anyWaiting = true;
                    }
                }
                if (!anyWaiting) break;
                Thread.Sleep(10);
            }

            for (int i = 0; i < pending.Count; i++)
            {
                PortProbe item = pending[i];
                if (!status[item.Port] && item.Async.IsCompleted)
                {
                    try
                    {
                        if (item.Tcp.Connected)
                        {
                            item.Tcp.EndConnect(item.Async);
                            status[item.Port] = true;
                        }
                    }
                    catch { }
                }
                try { item.Tcp.Close(); } catch { }
            }
            return status;
        }

        private sealed class PortProbe
        {
            public int Port;
            public TcpClient Tcp;
            public IAsyncResult Async;
        }

        private static bool TestBuildStale()
        {
            string distIndex = Path.Combine(_projectRoot, "dist", "index.html");
            if (!File.Exists(distIndex)) return true;
            DateTime builtAt = File.GetLastWriteTimeUtc(distIndex);

            string[] rootFiles =
            {
                "index.html", "vite.config.ts", "package.json", "package-lock.json",
                "tailwind.config.ts", "postcss.config.js", "tsconfig.json", "tsconfig.app.json"
            };
            for (int i = 0; i < rootFiles.Length; i++)
            {
                string p = Path.Combine(_projectRoot, rootFiles[i]);
                if (File.Exists(p) && File.GetLastWriteTimeUtc(p) > builtAt) return true;
            }

            if (HasNewerFileInDir(Path.Combine(_projectRoot, "src"), builtAt)) return true;
            if (HasNewerFileInDir(Path.Combine(_projectRoot, "public"), builtAt)) return true;
            return false;
        }

        private static bool HasNewerFileInDir(string dir, DateTime thresholdUtc)
        {
            if (!Directory.Exists(dir)) return false;
            try
            {
                string[] files = Directory.GetFiles(dir, "*", SearchOption.AllDirectories);
                for (int i = 0; i < files.Length; i++)
                {
                    if (File.GetLastWriteTimeUtc(files[i]) > thresholdUtc) return true;
                }
            }
            catch { }
            return false;
        }

        private static bool TestDashboardIsPreview()
        {
            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create("http://localhost:5175/@vite/client");
                req.Timeout = 2000;
                using (HttpWebResponse res = (HttpWebResponse)req.GetResponse())
                {
                    string ctype = res.ContentType ?? "";
                    return ctype.IndexOf("javascript", StringComparison.OrdinalIgnoreCase) < 0;
                }
            }
            catch
            {
                return false;
            }
        }

        private static void KillProcessesListeningOnPort(int port)
        {
            HashSet<int> pids = new HashSet<int>();
            CollectListeningPids(NativeMethods.AF_INET, port, pids);
            CollectListeningPids(NativeMethods.AF_INET6, port, pids);
            foreach (int pid in pids)
            {
                if (pid <= 4) continue;
                try
                {
                    Process p = Process.GetProcessById(pid);
                    p.Kill();
                }
                catch { }
            }
        }

        private static void CollectListeningPids(int af, int targetPort, HashSet<int> pids)
        {
            int bufSize = 0;
            NativeMethods.GetExtendedTcpTable(IntPtr.Zero, ref bufSize, false, af, NativeMethods.TCP_TABLE_OWNER_PID_LISTENER, 0);
            if (bufSize <= 0) return;

            IntPtr ptr = Marshal.AllocHGlobal(bufSize);
            try
            {
                if (NativeMethods.GetExtendedTcpTable(ptr, ref bufSize, false, af, NativeMethods.TCP_TABLE_OWNER_PID_LISTENER, 0) != 0)
                {
                    return;
                }
                int count = Marshal.ReadInt32(ptr);
                IntPtr rowPtr = IntPtr.Add(ptr, 4);
                int rowSize = (af == NativeMethods.AF_INET)
                    ? Marshal.SizeOf(typeof(NativeMethods.MIB_TCPROW_OWNER_PID))
                    : Marshal.SizeOf(typeof(NativeMethods.MIB_TCP6ROW_OWNER_PID));

                for (int i = 0; i < count; i++)
                {
                    if (af == NativeMethods.AF_INET)
                    {
                        NativeMethods.MIB_TCPROW_OWNER_PID row = (NativeMethods.MIB_TCPROW_OWNER_PID)Marshal.PtrToStructure(
                            rowPtr, typeof(NativeMethods.MIB_TCPROW_OWNER_PID));
                        int p = ((int)(row.dwLocalPort & 0xFF) << 8) | (int)((row.dwLocalPort >> 8) & 0xFF);
                        if (p == targetPort) pids.Add((int)row.dwOwningPid);
                    }
                    else
                    {
                        NativeMethods.MIB_TCP6ROW_OWNER_PID row = (NativeMethods.MIB_TCP6ROW_OWNER_PID)Marshal.PtrToStructure(
                            rowPtr, typeof(NativeMethods.MIB_TCP6ROW_OWNER_PID));
                        int p = ((int)(row.dwLocalPort & 0xFF) << 8) | (int)((row.dwLocalPort >> 8) & 0xFF);
                        if (p == targetPort) pids.Add((int)row.dwOwningPid);
                    }
                    rowPtr = IntPtr.Add(rowPtr, rowSize);
                }
            }
            finally
            {
                Marshal.FreeHGlobal(ptr);
            }
        }

        private static Process StartHiddenProcess(string fileName, string arguments, string workDir)
        {
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo
                {
                    FileName = fileName,
                    Arguments = arguments,
                    WorkingDirectory = workDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden
                };
                return Process.Start(psi);
            }
            catch (Exception ex)
            {
                Log("Failed to start " + fileName + ": " + ex.Message);
                return null;
            }
        }

        private static Process StartDashboardBuild(string nodeExe, string viteJs)
        {
            string buildLog = Path.Combine(_logDir, "dashboard_build.log");
            string args = string.Format("/c \"\"{0}\" \"{1}\" build > \"{2}\" 2>&1\"", nodeExe, viteJs, buildLog);
            return StartHiddenProcess("cmd.exe", args, _projectRoot);
        }

        private static Process StartDashboardServer(string nodeExe, string viteJs, bool devServer)
        {
            if (devServer)
            {
                Log("Starting dashboard dev server (:5175) as a fallback...");
                return StartHiddenProcess("cmd.exe", "/c cd /d \"" + _projectRoot + "\" && npm run dev", _projectRoot);
            }
            Log("Starting dashboard (:5175) from the production build...");
            return StartHiddenProcess(nodeExe, "\"" + viteJs + "\" preview --port 5175 --strictPort", _projectRoot);
        }

        private static void OpenInChrome(string url)
        {
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string progFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            string progFilesX86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);

            string[] chromeCandidates =
            {
                FindOnPath("chrome.exe"),
                Path.Combine(progFiles, @"Google\Chrome\Application\chrome.exe"),
                Path.Combine(progFilesX86, @"Google\Chrome\Application\chrome.exe"),
                Path.Combine(localAppData, @"Google\Chrome\Application\chrome.exe")
            };
            for (int i = 0; i < chromeCandidates.Length; i++)
            {
                if (!string.IsNullOrEmpty(chromeCandidates[i]) && File.Exists(chromeCandidates[i]))
                {
                    Process.Start(chromeCandidates[i], url);
                    return;
                }
            }

            string[] edgeCandidates =
            {
                FindOnPath("msedge.exe"),
                Path.Combine(progFilesX86, @"Microsoft\Edge\Application\msedge.exe"),
                Path.Combine(progFiles, @"Microsoft\Edge\Application\msedge.exe"),
                Path.Combine(localAppData, @"Microsoft\Edge\Application\msedge.exe")
            };
            for (int i = 0; i < edgeCandidates.Length; i++)
            {
                if (!string.IsNullOrEmpty(edgeCandidates[i]) && File.Exists(edgeCandidates[i]))
                {
                    Process.Start(edgeCandidates[i], url);
                    return;
                }
            }

            Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
        }

        private static void ShowErrorDialog(string title, string message)
        {
            MessageBox.Show(message, title, MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
