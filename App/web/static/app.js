(() => {
  const LWC = window.LightweightCharts;
  const CHART_FONT = '"Adwaita Sans", "Inter", "Sarasa UI SC", "Noto Sans CJK SC", sans-serif';

  const DEFAULT_WATCHLIST = [
    { code: "000001", name: "平安银行" },
    { code: "600519", name: "贵州茅台" },
    { code: "300750", name: "宁德时代" },
    { code: "600036", name: "招商银行" },
    { code: "300059", name: "东方财富" },
    { code: "603899", name: "晨光股份" },
    { code: "sh000001", name: "上证指数" },
  ];

  function loadJson(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch {
      return fallback;
    }
  }

  const state = {
    code: localStorage.getItem("chan.code") || "603899",
    period: localStorage.getItem("chan.period") || "day",
    src: localStorage.getItem("chan.src") || "tushare",
    adjust: localStorage.getItem("chan.adjust") || "qfq",
    biStrict: localStorage.getItem("chan.biStrict") !== "0",
    zsAlgo: localStorage.getItem("chan.zsAlgo") || "normal",
    candleStyle: "mono", // 固定黑白配色
    maMode: localStorage.getItem("chan.maMode") || "off", // off | ma20 | multi
    scale: localStorage.getItem("chan.scale") || "normal",
    themeMode: "light", // 固定浅色主题
    hideLeft: localStorage.getItem("chan.hideLeft") === "1",
    activeTab: localStorage.getItem("chan.activeTab") || "watchlist",
    layers: loadJson("chan.layers", {
      bi: true,
      seg: true,
      zs: true,
      bsp: true,
      segBsp: false,
      klc: false,
      macd: true,
    }),
    watchlist: loadJson("chan.watchlist", DEFAULT_WATCHLIST),
    omarchyTheme: null,
    palette: null,
    chanData: null,
    timeToIndex: new Map(),
    barsByTime: new Map(),
    bspByTime: new Map(),
    requestId: 0,
    searchOpen: false,
    searchResults: [],
    searchIdx: 0,
    scanPollTimer: null,
    scanState: null,
  };

  let chart = null;
  let mainSeries = null;
  let maSeries = {};
  let macdHistSeries = null;
  let macdDifSeries = null;
  let macdDeaSeries = null;
  let chanOverlay = null;

  const $ = (id) => document.getElementById(id);

  function hexToRgba(hex, alpha) {
    const clean = String(hex || "").replace("#", "").trim();
    if (clean.length !== 6) return `rgba(128, 128, 128, ${alpha})`;
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }

  function escapeHtml(str) {
    return String(str || "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function fmtPrice(v, dec = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    return Number(v).toFixed(dec);
  }

  function fmtSigned(v, dec = 2, suffix = "") {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    const n = Number(v);
    return `${n > 0 ? "+" : ""}${n.toFixed(dec)}${suffix}`;
  }

  function fmtVol(v) {
    if (!v && v !== 0) return "--";
    const n = Number(v);
    if (n >= 1e8) return (n / 1e8).toFixed(2) + "亿";
    if (n >= 1e4) return (n / 1e4).toFixed(1) + "万";
    return Math.round(n).toString();
  }

  function dirClass(val) {
    if (val > 0) return "up";
    if (val < 0) return "down";
    return "flat";
  }

  function pad2(n) {
    return String(n).padStart(2, "0");
  }

  function parseDateParts(time) {
    if (typeof time === "object" && time !== null && "year" in time) {
      return { year: time.year, month: time.month, day: time.day, hour: 0, minute: 0, isIntraday: false };
    }
    if (typeof time === "string") {
      const m = time.match(/^(\d{4})-(\d{2})-(\d{2})/);
      if (m) return { year: +m[1], month: +m[2], day: +m[3], hour: 0, minute: 0, isIntraday: false };
    }
    if (typeof time === "number") {
      const d = new Date(time * 1000);
      return {
        year: d.getUTCFullYear(),
        month: d.getUTCMonth() + 1,
        day: d.getUTCDate(),
        hour: d.getUTCHours(),
        minute: d.getUTCMinutes(),
        isIntraday: true,
      };
    }
    return null;
  }

  function formatCrosshairTime(time) {
    const p = parseDateParts(time);
    if (!p) return "";
    if (p.isIntraday) {
      return `${p.year}-${pad2(p.month)}-${pad2(p.day)} ${pad2(p.hour)}:${pad2(p.minute)}`;
    }
    return `${p.year}-${pad2(p.month)}-${pad2(p.day)}`;
  }

  function formatTimeTick(time, tickMarkType) {
    const p = parseDateParts(time);
    if (!p) return "";
    const T = LWC.TickMarkType;
    if (tickMarkType === T.Year) return `${p.year}`;
    if (tickMarkType === T.Month) return `${p.month}月`;
    if (tickMarkType === T.DayOfMonth) return p.isIntraday ? `${p.month}/${p.day}` : `${p.day}`;
    return `${pad2(p.hour)}:${pad2(p.minute)}`;
  }

  async function apiJSON(url, opts) {
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data;
  }

  // ---------- Fixed Light Monochrome Palette ----------
  function buildPalette() {
    return {
      isLight: true,
      gutter: "#ebebeb",
      surface: "#ffffff",
      surfaceSubtle: "#f5f6f8",
      surfaceElevated: "#ffffff",
      pillBg: "#f0f1f4",
      pillHover: "#e5e7ec",
      fg: "#131722",
      fgStrong: "#000000",
      fgSecondary: "#434651",
      fgDim: "#787b86",
      fgMuted: "#9598a1",
      accent: "#131722",
      hover: "rgba(19, 23, 34, 0.05)",
      activeRow: "#efefef",
      hairline: "rgba(19, 23, 34, 0.08)",
      hairlineStrong: "rgba(19, 23, 34, 0.16)",
      up: "#131722",
      down: "#6b7280",
      monoUpFill: "#ffffff",
      monoUpBorder: "#131722",
      monoDownFill: "#131722",
      monoDownBorder: "#131722",
      crosshair: "rgba(19, 23, 34, 0.30)",
      crosshairLabelBg: "#131722",
      biColor: "#6b7280",
      biDraftColor: "rgba(107, 114, 128, 0.55)",
      segColor: "#111827",
      segDraftColor: "rgba(17, 24, 39, 0.58)",
      zsFill: "rgba(19, 23, 34, 0.055)",
      zsDraftFill: "rgba(19, 23, 34, 0.03)",
      zsBorder: "rgba(19, 23, 34, 0.36)",
      zsDraftBorder: "rgba(19, 23, 34, 0.22)",
      zsText: "#525866",
      bspBuyBg: "#131722",
      bspBuyFg: "#ffffff",
      bspBuyBorder: "#131722",
      bspSellBg: "#ffffff",
      bspSellFg: "#131722",
      bspSellBorder: "#131722",
      klcTop: "rgba(19, 23, 34, 0.42)",
      klcTopFill: "rgba(19, 23, 34, 0.04)",
      klcBottom: "rgba(107, 114, 128, 0.42)",
      klcBottomFill: "rgba(107, 114, 128, 0.04)",
      klcNeutral: "rgba(148, 163, 184, 0.28)",
      macdPos: "rgba(19, 23, 34, 0.68)",
      macdNeg: "rgba(19, 23, 34, 0.22)",
      difColor: "#131722",
      deaColor: "#8a909e",
      maColors: { 5: "#131722", 10: "#525866", 20: "#787b86", 60: "#adb2bd" },
    };
  }

  function applyTheme() {
    const p = buildPalette();
    state.palette = p;
    const r = document.documentElement.style;
    r.setProperty("--gutter", p.gutter);
    r.setProperty("--surface", p.surface);
    r.setProperty("--surface-subtle", p.surfaceSubtle);
    r.setProperty("--surface-elevated", p.surfaceElevated);
    r.setProperty("--pill-bg", p.pillBg);
    r.setProperty("--pill-hover", p.pillHover);
    r.setProperty("--fg", p.fg);
    r.setProperty("--fg-strong", p.fgStrong);
    r.setProperty("--fg-secondary", p.fgSecondary);
    r.setProperty("--fg-dim", p.fgDim);
    r.setProperty("--fg-muted", p.fgMuted);
    r.setProperty("--accent", p.accent);
    r.setProperty("--hover", p.hover);
    r.setProperty("--active-row", p.activeRow);
    r.setProperty("--hairline", p.hairline);
    r.setProperty("--hairline-strong", p.hairlineStrong);
    r.setProperty("--up", p.up);
    r.setProperty("--down", p.down);

    if (chart) {
      chart.applyOptions({
        layout: {
          background: { type: LWC.ColorType.Solid, color: p.surface },
          textColor: p.fgDim,
        },
        grid: {
          vertLines: { color: p.hairline, visible: false },
          horzLines: { color: p.hairline, visible: true },
        },
        crosshair: {
          vertLine: { color: p.crosshair, labelBackgroundColor: p.crosshairLabelBg },
          horzLine: { color: p.crosshair, labelBackgroundColor: p.crosshairLabelBg },
        },
      });
    }
    if (mainSeries) {
      mainSeries.applyOptions(candleOptions());
    }
    if (macdDifSeries) macdDifSeries.applyOptions({ color: p.difColor });
    if (macdDeaSeries) macdDeaSeries.applyOptions({ color: p.deaColor });
    if (chanOverlay) chanOverlay.redraw();
  }

  function candleOptions() {
    const p = state.palette || buildPalette();
    return {
      upColor: p.monoUpFill,
      downColor: p.monoDownFill,
      borderUpColor: p.monoUpBorder,
      borderDownColor: p.monoDownBorder,
      wickUpColor: p.monoUpBorder,
      wickDownColor: p.monoDownBorder,
      lastValueVisible: true,
      priceLineVisible: true,
      priceLineColor: hexToRgba(p.fgDim, 0.45),
      priceLineStyle: LWC.LineStyle.Dotted,
    };
  }

  // ---------- Chart Init & Rendering ----------
  function initChart() {
    const container = $("chartContainer");
    chart = LWC.createChart(container, {
      width: container.clientWidth,
      height: container.clientHeight,
      layout: {
        attributionLogo: false,
        fontFamily: CHART_FONT,
        fontSize: 11,
      },
      grid: {
        vertLines: { visible: false },
        horzLines: { visible: true },
      },
      crosshair: {
        mode: LWC.CrosshairMode.Normal,
      },
      rightPriceScale: {
        autoScale: true,
        borderVisible: false,
        ticksVisible: false,
        entireTextOnly: true,
        alignLabels: true,
        minimumWidth: 68,
        scaleMargins: { top: 0.16, bottom: 0.12 },
      },
      timeScale: {
        borderVisible: false,
        ticksVisible: false,
        minimumHeight: 28,
        rightOffset: 10,
        barSpacing: 8,
        minBarSpacing: 2,
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: formatTimeTick,
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: true,
      },
      handleScale: {
        axisPressedMouseMove: { time: true, price: true },
        axisDoubleClickReset: { time: true, price: true },
        mouseWheel: true,
        pinch: true,
      },
      localization: {
        locale: "zh-CN",
        timeFormatter: formatCrosshairTime,
      },
    });

    chanOverlay = window.ChanOverlay.create(
      () => chart,
      () => mainSeries,
      () => ({
        chanData: state.chanData,
        layers: state.layers,
        palette: state.palette,
        timeToIndex: state.timeToIndex,
      })
    );

    applyTheme();

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const { width, height } = entry.contentRect;
        if (width > 0 && height > 0) {
          chart.resize(Math.floor(width), Math.floor(height));
          if (chanOverlay) chanOverlay.redraw();
        }
      }
    });
    ro.observe(container);

    chart.subscribeCrosshairMove((param) => {
      if (!param || param.time === undefined || param.time === null) {
        renderHud(null);
        return;
      }
      const key = typeof param.time === "number" || typeof param.time === "string"
        ? param.time
        : `${param.time.year}-${pad2(param.time.month)}-${pad2(param.time.day)}`;
      const bar = state.barsByTime.get(key) || null;
      renderHud(bar);
    });
  }

  function enforceMacdScaleLinear() {
    if (!chart || chart.panes().length < 2) return;
    try {
      chart.priceScale("right", 1).applyOptions({
        mode: LWC.PriceScaleMode.Normal,
        autoScale: true,
        ticksVisible: false,
        borderVisible: false,
        entireTextOnly: true,
        minimumWidth: 68,
        scaleMargins: { top: 0.14, bottom: 0.10 },
      });
    } catch {}
  }

  function clearChartSeries() {
    if (!chart) return;
    const toRemove = [mainSeries, macdHistSeries, macdDifSeries, macdDeaSeries, ...Object.values(maSeries)];
    for (const s of toRemove) {
      if (s) {
        try { chart.removeSeries(s); } catch {}
      }
    }
    mainSeries = null;
    macdHistSeries = null;
    macdDifSeries = null;
    macdDeaSeries = null;
    maSeries = {};
    while (chart.panes().length > 1) {
      try { chart.removePane(chart.panes().length - 1); } catch { break; }
    }
  }

  function applyScaleMode() {
    if (!chart) return;
    const modeMap = {
      normal: LWC.PriceScaleMode.Normal,
      log: LWC.PriceScaleMode.Logarithmic,
      percent: LWC.PriceScaleMode.Percentage,
    };
    try {
      chart.priceScale("right", 0).applyOptions({
        mode: modeMap[state.scale] ?? LWC.PriceScaleMode.Normal,
        autoScale: true,
      });
    } catch {}
    enforceMacdScaleLinear();
    $("pctScaleBtn").classList.toggle("active", state.scale === "percent");
    $("logScaleBtn").classList.toggle("active", state.scale === "log");
    if (chanOverlay) chanOverlay.redraw();
  }

  function renderChartData(data) {
    state.chanData = data;
    state.timeToIndex = new Map();
    state.barsByTime = new Map();
    state.bspByTime = new Map();

    const bars = data.bars || [];
    bars.forEach((b, i) => {
      state.timeToIndex.set(b.time, i);
      state.barsByTime.set(b.time, b);
    });
    for (const bsp of [...(data.bsp || []), ...(data.segBsp || [])]) {
      const list = state.bspByTime.get(bsp.time) || [];
      list.push(bsp);
      state.bspByTime.set(bsp.time, list);
    }

    clearChartSeries();
    const p = state.palette || buildPalette();

    // Pane 0: Main Candlesticks + Chan Primitive Overlay
    mainSeries = chart.addSeries(LWC.CandlestickSeries, candleOptions(), 0);
    mainSeries.setData(bars.map((b) => ({
      time: b.time,
      open: b.open,
      high: b.high,
      low: b.low,
      close: b.close,
    })));
    chanOverlay.attach(mainSeries);

    // Optional Moving Averages
    const maPeriods = state.maMode === "multi" ? [5, 10, 20, 60] : state.maMode === "ma20" ? [20] : [];
    for (const per of maPeriods) {
      const key = `ma${per}`;
      const line = chart.addSeries(LWC.LineSeries, {
        color: p.maColors[per] || p.accent,
        lineWidth: 1.25,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      }, 0);
      line.setData(bars.filter((b) => b[key] !== null && b[key] !== undefined).map((b) => ({
        time: b.time,
        value: b[key],
      })));
      maSeries[per] = line;
    }

    // Pane 1: MACD (optional)
    if (state.layers.macd) {
      macdHistSeries = chart.addSeries(LWC.HistogramSeries, {
        priceLineVisible: false,
        lastValueVisible: false,
      }, 1);
      macdHistSeries.setData(bars.map((b) => ({
        time: b.time,
        value: b.macd,
        color: b.macd >= 0 ? p.macdPos : p.macdNeg,
      })));

      macdDifSeries = chart.addSeries(LWC.LineSeries, {
        color: p.difColor,
        lineWidth: 1.3,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      }, 1);
      macdDifSeries.setData(bars.map((b) => ({ time: b.time, value: b.dif })));

      macdDeaSeries = chart.addSeries(LWC.LineSeries, {
        color: p.deaColor,
        lineWidth: 1.3,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      }, 1);
      macdDeaSeries.setData(bars.map((b) => ({ time: b.time, value: b.dea })));

      const panes = chart.panes();
      if (panes.length >= 2) {
        panes[0].setStretchFactor(3.8);
        panes[1].setStretchFactor(1.1);
      }
      enforceMacdScaleLinear();
    }

    applyScaleMode();

    const m = data.meta;
    chart.applyOptions({
      timeScale: {
        timeVisible: Boolean(m.isIntraday),
        secondsVisible: false,
      },
    });

    // Default visible range: last 180 bars so Chan structure is crisp & readable immediately
    if (bars.length > 0) {
      const from = Math.max(0, bars.length - 180);
      chart.timeScale().setVisibleLogicalRange({ from, to: bars.length + 8 });
    }

    // Header & Footer metadata
    $("hdrName").textContent = m.name || m.code;
    $("hdrCode").textContent = m.code;
    if (m.srcLabel) $("srcBadge").textContent = m.srcLabel;
    $("chanCounts").textContent = `${m.periodLabel} · ${m.barCount}K · ${m.biCount}笔 · ${m.segCount}段 · ${m.zsCount}中枢 · ${m.bspCount}买卖点`;
    updateStarBtn();
    renderHud(null);
    chanOverlay.redraw();
  }

  function renderHud(hoverBar) {
    const data = state.chanData;
    if (!data || !data.bars || data.bars.length === 0) {
      $("hudOhlcv").innerHTML = "";
      $("hudChan").innerHTML = "";
      return;
    }
    const bar = hoverBar || data.bars[data.bars.length - 1];
    const cls = dirClass(bar.changePct);
    const bsps = state.bspByTime.get(bar.time) || [];
    const bspHtml = bsps.map((x) => {
      const c = x.isBuy ? "up" : "down";
      return `<span class="hud-kv"><span class="hud-v ${c}">[${escapeHtml(x.desc)}]</span></span>`;
    }).join("");

    $("hudOhlcv").innerHTML = `
      <span class="hud-kv"><span class="hud-k">${escapeHtml(bar.timeStr || String(bar.time))}</span></span>
      <span class="hud-kv"><span class="hud-k">开</span><span class="hud-v num">${fmtPrice(bar.open)}</span></span>
      <span class="hud-kv"><span class="hud-k">高</span><span class="hud-v num">${fmtPrice(bar.high)}</span></span>
      <span class="hud-kv"><span class="hud-k">低</span><span class="hud-v num">${fmtPrice(bar.low)}</span></span>
      <span class="hud-kv"><span class="hud-k">收</span><span class="hud-v num ${cls}">${fmtPrice(bar.close)}</span></span>
      <span class="hud-kv"><span class="hud-v num ${cls}">${fmtSigned(bar.changePct, 2, "%")}</span></span>
      <span class="hud-kv"><span class="hud-k">量</span><span class="hud-v num">${fmtVol(bar.volume)}</span></span>
      ${bspHtml}
    `;

    const latestBsp = data.meta?.latestBsp;
    const latestBspStr = latestBsp
      ? `<span class="hud-kv"><span class="hud-k">最近信号</span><span class="hud-v ${latestBsp.isBuy ? "up" : "down"}">${escapeHtml(latestBsp.desc)} (${escapeHtml(latestBsp.timeStr || String(latestBsp.time))})</span></span>`
      : "";

    $("hudChan").innerHTML = `
      <span class="hud-kv"><span class="hud-k">DIF</span><span class="hud-v num">${fmtPrice(bar.dif, 3)}</span></span>
      <span class="hud-kv"><span class="hud-k">DEA</span><span class="hud-v num">${fmtPrice(bar.dea, 3)}</span></span>
      <span class="hud-kv"><span class="hud-k">MACD</span><span class="hud-v num ${dirClass(bar.macd)}">${fmtPrice(bar.macd, 3)}</span></span>
      ${latestBspStr}
    `;
  }

  // ---------- Data Loading ----------
  async function loadChart(code = state.code) {
    state.code = code.trim();
    localStorage.setItem("chan.code", state.code);
    renderWatchlist();

    const reqId = ++state.requestId;
    $("chartNotice").classList.add("hidden");
    $("chartLoading").classList.remove("hidden");

    const qs = new URLSearchParams({
      code: state.code,
      period: state.period,
      src: state.src,
      adjust: state.adjust,
      bi_strict: state.biStrict ? "1" : "0",
      zs_algo: state.zsAlgo,
    });

    try {
      const data = await apiJSON(`/api/chan?${qs.toString()}`);
      if (reqId !== state.requestId) return;
      // Keep watchlist item name fresh
      const wlItem = state.watchlist.find((x) => x.code.toLowerCase() === state.code.toLowerCase());
      if (wlItem && data.meta?.name && data.meta.name !== wlItem.code) {
        wlItem.name = data.meta.name;
        saveWatchlist();
        renderWatchlist();
      }
      renderChartData(data);
    } catch (err) {
      if (reqId !== state.requestId) return;
      $("chartNotice").textContent = `加载失败：${err.message}`;
      $("chartNotice").classList.remove("hidden");
    } finally {
      if (reqId === state.requestId) {
        $("chartLoading").classList.add("hidden");
      }
    }
  }

  // ---------- Watchlist ----------
  function saveWatchlist() {
    localStorage.setItem("chan.watchlist", JSON.stringify(state.watchlist));
  }

  function isStarred(code) {
    return state.watchlist.some((x) => x.code.toLowerCase() === String(code || "").toLowerCase());
  }

  function updateStarBtn() {
    $("starBtn").classList.toggle("starred", isStarred(state.code));
  }

  function toggleStar() {
    if (isStarred(state.code)) {
      state.watchlist = state.watchlist.filter((x) => x.code.toLowerCase() !== state.code.toLowerCase());
    } else {
      state.watchlist.unshift({
        code: state.code,
        name: state.chanData?.meta?.name || state.code,
      });
    }
    saveWatchlist();
    updateStarBtn();
    renderWatchlist();
  }

  function renderWatchlist() {
    const body = $("watchlistBody");
    if (!state.watchlist.length) {
      body.innerHTML = `<div class="empty-hint">暂无自选，按 / 搜索添加</div>`;
      return;
    }
    body.innerHTML = state.watchlist.map((item) => {
      const active = item.code.toLowerCase() === state.code.toLowerCase() ? "active" : "";
      return `
        <div class="wl-row ${active}" data-code="${escapeHtml(item.code)}">
          <span class="wl-name">${escapeHtml(item.name || item.code)}</span>
          <span class="wl-code num">${escapeHtml(item.code)}</span>
          <button class="wl-del" data-del="${escapeHtml(item.code)}" title="移除">×</button>
        </div>
      `;
    }).join("");
  }

  // ---------- Scanner ----------
  async function startScan() {
    try {
      const st = await apiJSON("/api/scan/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          period: state.period,
          src: state.src,
          adjust: state.adjust,
          bi_strict: state.biStrict ? "1" : "0",
          zs_algo: state.zsAlgo,
        }),
      });
      renderScanState(st);
      beginScanPoll();
    } catch (e) {
      alert(`启动扫描失败：${e.message}`);
    }
  }

  async function stopScan() {
    try {
      const st = await apiJSON("/api/scan/stop", { method: "POST" });
      renderScanState(st);
    } catch {}
  }

  function beginScanPoll() {
    if (state.scanPollTimer) clearInterval(state.scanPollTimer);
    state.scanPollTimer = setInterval(async () => {
      try {
        const st = await apiJSON("/api/scan/status");
        renderScanState(st);
        if (!st.running) {
          clearInterval(state.scanPollTimer);
          state.scanPollTimer = null;
        }
      } catch {}
    }, 900);
  }

  function renderScanState(st) {
    state.scanState = st;
    const running = Boolean(st.running);
    $("scanStartBtn").classList.toggle("hidden", running);
    $("scanStopBtn").classList.toggle("hidden", !running);
    $("scanProgressWrap").classList.toggle("hidden", !running && st.total === 0);

    const pct = st.total > 0 ? Math.min(100, (st.current / st.total) * 100) : 0;
    $("scanProgressFill").style.width = `${pct.toFixed(1)}%`;
    $("scanProgressText").textContent = running
      ? `${st.current}/${st.total} · ${st.currentStock}`
      : (st.error ? `失败：${st.error}` : `完成：扫描 ${st.success} 只，命中 ${st.results.length} 只`);

    const badge = $("scanHitBadge");
    if (st.results.length > 0) {
      badge.textContent = String(st.results.length);
      badge.classList.remove("hidden");
    } else {
      badge.classList.add("hidden");
    }

    $("copyCodesBtn").disabled = st.results.length === 0;

    const body = $("scanResultsBody");
    if (!st.results.length) {
      body.innerHTML = `<div class="empty-hint">${running ? "正在扫描全市场，命中后自动显示…" : "点击上方按钮扫描近期买点"}</div>`;
    } else {
      body.innerHTML = st.results.map((r) => {
        const active = r.code.toLowerCase() === state.code.toLowerCase() ? "active" : "";
        return `
          <div class="scan-row ${active}" data-code="${escapeHtml(r.code)}">
            <div class="scan-sym">
              <span class="scan-name">${escapeHtml(r.name)}</span>
              <span class="scan-sub num">${escapeHtml(r.code)} · ${escapeHtml(r.bspTime.slice(5))}</span>
            </div>
            <span class="scan-num num">${fmtPrice(r.price)}</span>
            <span class="scan-num num ${dirClass(r.change)}">${fmtSigned(r.change, 2, "%")}</span>
            <span class="bsp-pill">b${escapeHtml(r.bspType)}</span>
          </div>
        `;
      }).join("");
    }

    const logEl = $("scanLogPre");
    logEl.textContent = (st.logs || []).join("\n");
    logEl.scrollTop = logEl.scrollHeight;
  }

  // ---------- Search Overlay ----------
  function openSearch() {
    state.searchOpen = true;
    $("searchOverlay").classList.remove("hidden");
    const inp = $("searchInput");
    inp.value = "";
    inp.focus();
    runSearch("");
  }

  function closeSearch() {
    state.searchOpen = false;
    $("searchOverlay").classList.add("hidden");
  }

  let searchTimer = null;
  async function runSearch(q) {
    try {
      const res = await apiJSON(`/api/stocks?q=${encodeURIComponent(q)}&src=${encodeURIComponent(state.src)}`);
      state.searchResults = res.items || [];
      state.searchIdx = 0;
      renderSearchResults(q);
    } catch {
      state.searchResults = [];
      renderSearchResults(q);
    }
  }

  function renderSearchResults(q) {
    const box = $("searchDropdown");
    const list = state.searchResults;
    if (!list.length) {
      const trimmed = (q || "").trim();
      if (trimmed) {
        box.innerHTML = `
          <div class="search-item active" data-direct="${escapeHtml(trimmed)}">
            <div class="si-left">
              <span class="si-name">直接加载代码</span>
              <span class="si-code num">${escapeHtml(trimmed)}</span>
            </div>
            <span class="si-right">Enter</span>
          </div>
        `;
      } else {
        box.innerHTML = `<div class="empty-hint">输入股票代码或简称进行搜索</div>`;
      }
      return;
    }
    box.innerHTML = list.map((it, i) => `
      <div class="search-item ${i === state.searchIdx ? "active" : ""}" data-idx="${i}">
        <div class="si-left">
          <span class="si-name">${escapeHtml(it.name)}</span>
          <span class="si-code num">${escapeHtml(it.code)}</span>
        </div>
        <div class="si-right num">
          ${it.price !== null && it.price !== undefined ? `<span>${fmtPrice(it.price)}</span><span class="${dirClass(it.change)}">${fmtSigned(it.change, 2, "%")}</span>` : ""}
        </div>
      </div>
    `).join("");
  }

  function pickSearchItem(idx) {
    const item = state.searchResults[idx];
    const direct = $("searchInput").value.trim();
    const code = item ? item.code : direct;
    if (!code) return;
    closeSearch();
    loadChart(code);
  }

  // ---------- UI Sync ----------
  function syncUI() {
    $("workspace").classList.toggle("hide-left", state.hideLeft);

    // Period buttons
    document.querySelectorAll("#periodGroup .tb-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.period === state.period);
    });

    // Quick layer chips
    document.querySelectorAll("#layerQuickGroup .tb-chip").forEach((btn) => {
      btn.classList.toggle("active", Boolean(state.layers[btn.dataset.layer]));
    });

    // Source badge
    const isIntraday = ["5m", "15m", "30m", "60m"].includes(state.period);
    $("srcBadge").textContent = isIntraday
      ? "新浪分钟 · 实时"
      : (state.src === "tushare" ? "Tushare 直连" : "AkShare");

    // Settings popover checks
    document.querySelectorAll("#settingsMenu [data-src]").forEach((el) => {
      el.classList.toggle("checked", el.dataset.src === state.src);
    });
    $("popBiStrict").classList.toggle("checked", state.biStrict);
    document.querySelectorAll("#settingsMenu [data-zsalgo]").forEach((el) => {
      el.classList.toggle("checked", el.dataset.zsalgo === state.zsAlgo);
    });
    $("popKlcToggle").classList.toggle("checked", Boolean(state.layers.klc));
    $("popSegBspToggle").classList.toggle("checked", Boolean(state.layers.segBsp));
    document.querySelectorAll("#settingsMenu [data-ma]").forEach((el) => {
      el.classList.toggle("checked", el.dataset.ma === state.maMode);
    });
    document.querySelectorAll("#settingsMenu [data-adjust]").forEach((el) => {
      el.classList.toggle("checked", el.dataset.adjust === state.adjust);
    });

    // Sidebar tabs
    document.querySelectorAll(".side-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === state.activeTab);
    });
    $("tabWatchlist").classList.toggle("hidden", state.activeTab !== "watchlist");
    $("tabScanner").classList.toggle("hidden", state.activeTab !== "scanner");
  }

  function bindEvents() {
    $("toggleLeftBtn").addEventListener("click", () => {
      state.hideLeft = !state.hideLeft;
      localStorage.setItem("chan.hideLeft", state.hideLeft ? "1" : "0");
      syncUI();
    });

    $("symbolTrigger").addEventListener("click", openSearch);
    $("wlAddBtn").addEventListener("click", openSearch);
    $("starBtn").addEventListener("click", toggleStar);
    $("refreshBtn").addEventListener("click", () => loadChart(state.code));

    // Period tabs
    $("periodGroup").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-period]");
      if (!btn) return;
      state.period = btn.dataset.period;
      localStorage.setItem("chan.period", state.period);
      syncUI();
      loadChart(state.code);
    });

    // Quick layer chips
    $("layerQuickGroup").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-layer]");
      if (!btn) return;
      const key = btn.dataset.layer;
      state.layers[key] = !state.layers[key];
      localStorage.setItem("chan.layers", JSON.stringify(state.layers));
      syncUI();
      if (key === "macd") {
        if (state.chanData) renderChartData(state.chanData);
      } else if (chanOverlay) {
        chanOverlay.redraw();
      }
    });

    // Settings popover
    const menuBtn = $("settingsMenuBtn");
    const menu = $("settingsMenu");
    menuBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = menu.classList.contains("hidden");
      menu.classList.toggle("hidden", !willOpen);
      menuBtn.classList.toggle("open", willOpen);
    });
    document.addEventListener("click", (e) => {
      if (!e.target.closest(".menu-anchor")) {
        menu.classList.add("hidden");
        menuBtn.classList.remove("open");
      }
    });
    menu.addEventListener("click", (e) => {
      const item = e.target.closest(".pop-item");
      if (!item) return;
      let needReload = false;
      let needRerender = false;
      if (item.dataset.src) {
        state.src = item.dataset.src;
        localStorage.setItem("chan.src", state.src);
        needReload = true;
      } else if (item.id === "popBiStrict") {
        state.biStrict = !state.biStrict;
        localStorage.setItem("chan.biStrict", state.biStrict ? "1" : "0");
        needReload = true;
      } else if (item.dataset.zsalgo) {
        state.zsAlgo = item.dataset.zsalgo;
        localStorage.setItem("chan.zsAlgo", state.zsAlgo);
        needReload = true;
      } else if (item.id === "popKlcToggle") {
        state.layers.klc = !state.layers.klc;
        localStorage.setItem("chan.layers", JSON.stringify(state.layers));
        if (chanOverlay) chanOverlay.redraw();
      } else if (item.id === "popSegBspToggle") {
        state.layers.segBsp = !state.layers.segBsp;
        localStorage.setItem("chan.layers", JSON.stringify(state.layers));
        if (chanOverlay) chanOverlay.redraw();
      } else if (item.dataset.ma) {
        state.maMode = item.dataset.ma;
        localStorage.setItem("chan.maMode", state.maMode);
        needRerender = true;
      } else if (item.dataset.adjust) {
        state.adjust = item.dataset.adjust;
        localStorage.setItem("chan.adjust", state.adjust);
        needReload = true;
      }
      syncUI();
      if (needReload) loadChart(state.code);
      else if (needRerender && state.chanData) renderChartData(state.chanData);
    });

    // Sidebar tabs
    document.querySelector(".side-tabs").addEventListener("click", (e) => {
      const btn = e.target.closest(".side-tab");
      if (!btn) return;
      state.activeTab = btn.dataset.tab;
      localStorage.setItem("chan.activeTab", state.activeTab);
      syncUI();
    });

    // Watchlist clicks
    $("watchlistBody").addEventListener("click", (e) => {
      const del = e.target.closest("[data-del]");
      if (del) {
        e.stopPropagation();
        const code = del.dataset.del;
        state.watchlist = state.watchlist.filter((x) => x.code.toLowerCase() !== code.toLowerCase());
        saveWatchlist();
        updateStarBtn();
        renderWatchlist();
        return;
      }
      const row = e.target.closest(".wl-row");
      if (row) loadChart(row.dataset.code);
    });

    // Scanner buttons & table clicks
    $("scanStartBtn").addEventListener("click", startScan);
    $("scanStopBtn").addEventListener("click", stopScan);
    $("copyCodesBtn").addEventListener("click", async () => {
      const rows = state.scanState?.results || [];
      if (!rows.length) return;
      const text = rows.map((r) => r.code).join("\n");
      try {
        await navigator.clipboard.writeText(text);
        const btn = $("copyCodesBtn");
        btn.textContent = `已复制 ${rows.length}`;
        setTimeout(() => { btn.textContent = "复制代码"; }, 1600);
      } catch {}
    });
    $("scanResultsBody").addEventListener("click", (e) => {
      const row = e.target.closest(".scan-row");
      if (row) loadChart(row.dataset.code);
    });

    // Footer range & scale controls
    $("rangeGroup").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-range]");
      if (!btn || !chart || !state.chanData?.bars?.length) return;
      const total = state.chanData.bars.length;
      if (btn.dataset.range === "all") {
        chart.timeScale().fitContent();
      } else {
        const count = Number(btn.dataset.range);
        chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, total - count), to: total + 8 });
      }
    });

    $("pctScaleBtn").addEventListener("click", () => {
      state.scale = state.scale === "percent" ? "normal" : "percent";
      localStorage.setItem("chan.scale", state.scale);
      applyScaleMode();
    });
    $("logScaleBtn").addEventListener("click", () => {
      state.scale = state.scale === "log" ? "normal" : "log";
      localStorage.setItem("chan.scale", state.scale);
      applyScaleMode();
    });
    $("autoScaleBtn").addEventListener("click", () => {
      if (!chart) return;
      try {
        chart.priceScale("right", 0).applyOptions({ autoScale: true });
      } catch {}
    });

    // Search overlay events
    $("searchOverlay").addEventListener("click", (e) => {
      if (e.target === $("searchOverlay")) closeSearch();
    });
    $("searchInput").addEventListener("input", (e) => {
      clearTimeout(searchTimer);
      const val = e.target.value;
      searchTimer = setTimeout(() => runSearch(val), 120);
    });
    $("searchDropdown").addEventListener("click", (e) => {
      const el = e.target.closest(".search-item");
      if (!el) return;
      if (el.dataset.direct) {
        closeSearch();
        loadChart(el.dataset.direct);
      } else {
        pickSearchItem(Number(el.dataset.idx));
      }
    });

    // Global keyboard shortcuts (same muscle memory as Omatick)
    document.addEventListener("keydown", (e) => {
      if (state.searchOpen) {
        if (e.key === "Escape") {
          e.preventDefault();
          closeSearch();
        } else if (e.key === "ArrowDown") {
          e.preventDefault();
          if (state.searchResults.length) {
            state.searchIdx = (state.searchIdx + 1) % state.searchResults.length;
            renderSearchResults($("searchInput").value);
          }
        } else if (e.key === "ArrowUp") {
          e.preventDefault();
          if (state.searchResults.length) {
            state.searchIdx = (state.searchIdx - 1 + state.searchResults.length) % state.searchResults.length;
            renderSearchResults($("searchInput").value);
          }
        } else if (e.key === "Enter") {
          e.preventDefault();
          pickSearchItem(state.searchIdx);
        }
        return;
      }

      const tag = document.activeElement?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") return;

      if (e.key === "/" || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k")) {
        e.preventDefault();
        openSearch();
      } else if (e.key === "[") {
        e.preventDefault();
        $("toggleLeftBtn").click();
      } else if (e.key.toLowerCase() === "l") {
        $("logScaleBtn").click();
      } else if (e.key.toLowerCase() === "r") {
        loadChart(state.code);
      } else if (e.key === "1") {
        state.period = "5m"; localStorage.setItem("chan.period", "5m"); syncUI(); loadChart(state.code);
      } else if (e.key === "2") {
        state.period = "15m"; localStorage.setItem("chan.period", "15m"); syncUI(); loadChart(state.code);
      } else if (e.key === "3") {
        state.period = "30m"; localStorage.setItem("chan.period", "30m"); syncUI(); loadChart(state.code);
      } else if (e.key === "4") {
        state.period = "60m"; localStorage.setItem("chan.period", "60m"); syncUI(); loadChart(state.code);
      } else if (e.key === "5") {
        state.period = "day"; localStorage.setItem("chan.period", "day"); syncUI(); loadChart(state.code);
      } else if (e.key === "6") {
        state.period = "week"; localStorage.setItem("chan.period", "week"); syncUI(); loadChart(state.code);
      } else if (e.key === "7") {
        state.period = "month"; localStorage.setItem("chan.period", "month"); syncUI(); loadChart(state.code);
      }
    });
  }

  async function boot() {
    try {
      const [health, scan] = await Promise.all([
        apiJSON("/api/health").catch(() => ({ hasTushareToken: true })),
        apiJSON("/api/scan/status").catch(() => null),
      ]);
      if (!health.hasTushareToken && state.src === "tushare") {
        state.src = "akshare";
      }
      if (scan) {
        renderScanState(scan);
        if (scan.running) beginScanPoll();
      }
    } catch {}

    initChart();
    bindEvents();
    syncUI();
    renderWatchlist();
    await loadChart(state.code);
  }

  boot();
})();
