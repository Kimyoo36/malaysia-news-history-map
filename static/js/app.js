/* ==========================================================================
   Malaysia News History Map — Frontend Application (v3: 13 Categories in 3 Groups,
   Secondary Tags, Color-Blind Pin Icons, Dominant-Category Clusters, Top Category
   Map Shading, District Breakdown Bar, Food-Only Toggle, Live 30s + SSE Updates)
   Reads exclusively from the backend REST API (never hardcoded news files).
   ========================================================================== */
(function () {
  "use strict";

  const PAGE_SIZE = 20;

  // --------------------------------------------------------------------------
  // State
  // --------------------------------------------------------------------------
  const state = {
    groups: [],
    categories: [],
    categoryById: new Map(),
    districts: [],
    districtById: new Map(),
    districtByRef: new Map(),
    states: [],
    stateByName: new Map(),
    weatherByDistrict: new Map(),
    dateBounds: { min: "2021-11-25", max: "2026-11-25" },
    allPins: [],
    districtNews: [],
    districtPagination: { total: 0, offset: 0, hasMore: false, loading: false, query: "" },
    selectedDistrictId: null,
    selectedStateName: null,
    selectedNewsId: null,
    mapLevel: "district", // 'district' (160 Daerah) | 'state' (16 Negeri)
    mapColorMode: "volume", // 'volume' | 'weather' | 'category'
    allPlaces: [],
    panelPlaces: [],
    showPlacesLayer: false,
    showStateFlags: true,
    panelTab: "news", // 'news' | 'places'
    placeTypeFilter: "all", // 'all' | 'tourism' | 'food' | 'culture'
    bookmarks: [],
    filters: {
      categories: new Set(),
      primaryOnly: false,
      foodOnly: false,
      stateFilter: "", // "" (All 16 states) or exact state name e.g. "Kedah", "Terengganu"
      sourceType: "all", // 'all' | 'real' | 'sample'
      dateFrom: "2021-11-25",
      dateTo: "2026-11-25",
      sort: "newest",
      globalQuery: "",
      districtQuery: "",
    },
    trending: {
      scope: "all", // 'all' | 'district'
      window: "24h", // '24h' | '7d' | '30d'
      data: null,
    },
    live: {
      lastCheckedIso: null,
      pulsingNewsIds: new Set(),
      importStatus: null,
    },
    openedCardsThisSession: new Set(),
    userWeather: null,
    weatherFxEnabled: true,
    geojson: null,
    statesGeojson: null,
  };

  let map = null;
  let geoLayer = null;
  let pinsCluster = null;
  let placesLayer = null;
  let stateFlagsLayer = null;
  const layerByDistrictId = new Map();
  const layerByStateName = new Map();
  const pinByNewsId = new Map();

  let globalSearchDebounce = null;
  let districtSearchDebounce = null;
  let globalLogDebounce = null;
  let districtLogDebounce = null;
  let toastTimer = null;
  let sseSource = null;

  const REGION_BOUNDS = {
    all: [[0.85, 99.6], [7.4, 119.3]],
    peninsular: [[1.2, 99.6], [6.8, 104.5]],
    sabah: [[4.1, 115.1], [7.4, 119.3]],
    sarawak: [[0.85, 109.5], [5.0, 115.6]],
  };

  // --------------------------------------------------------------------------
  // Helpers & 13 Unique Color-Blind Accessible Category SVG Icons
  // --------------------------------------------------------------------------
  function escHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function escapeRegex(str) {
    return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function highlightText(text, terms) {
    const safe = escHtml(text);
    if (!terms || !terms.length) return safe;
    const unique = Array.from(
      new Set(terms.map((t) => String(t || "").trim()).filter((t) => t.length >= 2))
    ).sort((a, b) => b.length - a.length);
    if (!unique.length) return safe;
    const pattern = new RegExp(`(${unique.map(escapeRegex).join("|")})`, "gi");
    return safe.replace(pattern, '<mark class="search-hl">$1</mark>');
  }

  function formatDate(iso) {
    if (!iso) return "";
    const parts = iso.split("-");
    if (parts.length !== 3) return iso;
    const d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
    return d.toLocaleDateString("en-MY", { day: "numeric", month: "short", year: "numeric" });
  }

  function formatRelativeTime(isoString) {
    if (!isoString) return "just now";
    const dt = new Date(isoString);
    if (isNaN(dt.getTime())) return "recently";
    const diffSec = Math.max(0, Math.floor((Date.now() - dt.getTime()) / 1000));
    if (diffSec < 60) return "just now";
    const mins = Math.floor(diffSec / 60);
    if (mins < 60) return `${mins} min ago`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `${hrs}h ago`;
    const days = Math.floor(hrs / 24);
    return `${days}d ago`;
  }

  function categorySvg(icon, size = 12) {
    const c = `width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"`;
    switch (icon) {
      case "trophy":
        return `<svg ${c}><path d="M6 9H4.5a2.5 2.5 0 0 1 0-5H6"/><path d="M18 9h1.5a2.5 2.5 0 0 0 0-5H18"/><path d="M4 22h16"/><path d="M10 14.66V17c0 .55-.47.98-.97 1.21C7.85 18.75 7 20.24 7 22"/><path d="M14 14.66V17c0 .55.47.98.97 1.21C16.15 18.75 17 20.24 17 22"/><path d="M18 2H6v7a6 6 0 0 0 12 0V2Z"/></svg>`;
      case "shield":
        return `<svg ${c}><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>`;
      case "rocket":
        return `<svg ${c}><path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z"/><path d="m12 15-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 2z"/></svg>`;
      case "landmark":
        return `<svg ${c}><line x1="3" y1="22" x2="21" y2="22"/><line x1="6" y1="18" x2="6" y2="11"/><line x1="10" y1="18" x2="10" y2="11"/><line x1="14" y1="18" x2="14" y2="11"/><line x1="18" y1="18" x2="18" y2="11"/><polygon points="12 2 20 7 4 7"/></svg>`;
      case "book":
        return `<svg ${c}><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>`;
      case "leaf":
        return `<svg ${c}><path d="M11 20A7 7 0 0 1 9.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10Z"/><path d="M2 21c0-3 1.85-5.36 5.08-6C9.5 14.52 12 13 13 12"/></svg>`;
      case "sparkles":
        return `<svg ${c}><path d="m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z"/></svg>`;
      case "utensils":
        return `<svg ${c}><path d="M3 2v7c0 1.1.9 2 2 2h4a2 2 0 0 0 2-2V2"/><path d="M7 2v20"/><path d="M21 15V2v0a5 5 0 0 0-5 5v6c0 1.1.9 2 2 2h3Zm0 0v7"/></svg>`;
      case "heart":
        return `<svg ${c}><path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/></svg>`;
      case "star":
        return `<svg ${c}><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>`;
      case "briefcase":
        return `<svg ${c}><rect width="20" height="14" x="2" y="7" rx="2" ry="2"/><path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"/></svg>`;
      case "smile":
        return `<svg ${c}><circle cx="12" cy="12" r="10"/><path d="M8 14s1.5 2 4 2 4-2 4-2"/><line x1="9" y1="9" x2="9.01" y2="9"/><line x1="15" y1="9" x2="15.01" y2="9"/></svg>`;
      case "compass":
        return `<svg ${c}><circle cx="12" cy="12" r="10"/><polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76"/></svg>`;
      case "train":
        return `<svg ${c}><rect width="16" height="16" x="4" y="3" rx="2"/><path d="M4 11h16"/><path d="M12 3v8"/><path d="m8 19-2 3"/><path d="m18 22-2-3"/><path d="M8 15h.01"/><path d="M16 15h.01"/></svg>`;
      default:
        return `<svg ${c}><circle cx="12" cy="10" r="3"/><path d="M12 21.7C17.3 17 20 13 20 10a8 8 0 1 0-16 0c0 3 2.7 7 8 11.7z"/></svg>`;
    }
  }

  function showToast(msg, options = {}) {
    const { actionLabel = null, onAction = null, duration = 3500 } = options;
    const el = document.getElementById("toastEl");
    const textEl = document.getElementById("toastText");
    const actionBtn = document.getElementById("toastActionBtn");

    textEl.textContent = msg;
    if (actionLabel && typeof onAction === "function") {
      actionBtn.textContent = actionLabel;
      actionBtn.classList.remove("hidden");
      actionBtn.onclick = () => {
        el.classList.add("hidden");
        onAction();
      };
    } else {
      actionBtn.classList.add("hidden");
      actionBtn.onclick = null;
    }

    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), duration);
  }

  async function apiGet(path, params = {}) {
    const url = new URL(path, window.location.origin);
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v).trim() !== "") {
        url.searchParams.set(k, String(v));
      }
    });
    const res = await fetch(url.toString());
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.error || `Request failed (${res.status})`);
    }
    return res.json();
  }

  async function apiPost(path, body) {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  function weatherSvg(icon, size = 18) {
    const common = `width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"`;
    switch (icon) {
      case "sunny":
        return `<svg ${common}><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/></svg>`;
      case "clear-night":
        return `<svg ${common}><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>`;
      case "cloudy":
      case "cloudy-night":
        return `<svg ${common}><path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/></svg>`;
      case "rain":
        return `<svg ${common}><path d="M16 13v8"/><path d="M8 13v8"/><path d="M12 15v8"/><path d="M20 16.58A5 5 0 0 0 18 7h-1.26A8 8 0 1 0 4 15.25"/></svg>`;
      case "thunderstorm":
        return `<svg ${common}><path d="M19 16.9A5 5 0 0 0 18 7h-1.26a8 8 0 1 0-11.62 9"/><polyline points="13 11 9 17 15 17 11 23"/></svg>`;
      default:
        return `<svg ${common}><circle cx="12" cy="12" r="9"/><line x1="9" y1="12" x2="15" y2="12"/></svg>`;
    }
  }

  // --------------------------------------------------------------------------
  // Weather UI Theme & FX
  // --------------------------------------------------------------------------
  function applyWeatherTheme(weatherObj, sourceLabel) {
    const root = document.documentElement;
    const pillIcon = document.getElementById("globalWeatherIcon");
    const pillText = document.getElementById("globalWeatherText");

    if (!weatherObj || weatherObj.unavailable) {
      root.dataset.weatherTheme = "default";
      pillIcon.innerHTML = weatherSvg("unavailable", 15);
      pillText.textContent = sourceLabel
        ? `${sourceLabel} · Weather unavailable`
        : "Neutral theme";
      return;
    }

    root.dataset.weatherTheme = weatherObj.theme || "default";
    pillIcon.innerHTML = weatherSvg(weatherObj.icon, 15);
    const tempTxt = `${weatherObj.temperature}°C`;
    const timeSuffix = weatherObj.is_day ? "" : " (Night)";
    pillText.textContent = sourceLabel
      ? `${sourceLabel} · ${tempTxt} ${weatherObj.condition}${timeSuffix}`
      : `${tempTxt} ${weatherObj.condition}${timeSuffix}`;
  }

  function initWeatherFxToggle() {
    const prefersReduced =
      window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    state.weatherFxEnabled = !prefersReduced;
    syncWeatherFxUI();

    document.getElementById("weatherFxToggle").addEventListener("click", () => {
      state.weatherFxEnabled = !state.weatherFxEnabled;
      syncWeatherFxUI();
    });
  }

  function syncWeatherFxUI() {
    document.documentElement.dataset.weatherFx = state.weatherFxEnabled ? "on" : "off";
    const btn = document.getElementById("weatherFxToggle");
    const label = document.getElementById("weatherFxLabel");
    btn.setAttribute("aria-pressed", String(state.weatherFxEnabled));
    label.textContent = state.weatherFxEnabled ? "FX On" : "FX Off";
  }

  function detectInitialUserWeather() {
    if (!navigator.geolocation) return;
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        if (state.selectedDistrictId !== null) return;
        try {
          const data = await apiGet("/api/weather/coords", {
            lat: pos.coords.latitude.toFixed(4),
            lon: pos.coords.longitude.toFixed(4),
          });
          if (data.weather && !data.weather.unavailable && state.selectedDistrictId === null) {
            state.userWeather = data.weather;
            applyWeatherTheme(data.weather, "Your area");
          }
        } catch (_err) {}
      },
      () => {},
      { timeout: 4500, maximumAge: 600000 }
    );
  }

  // --------------------------------------------------------------------------
  // Map Styling (News Volume, Weather, Top Category), Tooltips & Legends
  // --------------------------------------------------------------------------
  function getVolumeColor(count) {
    if (count >= 15) return "#0b3d59";
    if (count >= 10) return "#125c82";
    if (count >= 6) return "#277ea8";
    if (count >= 3) return "#5aa8cc";
    if (count >= 1) return "#9fd0e6";
    return "#dce5ea";
  }

  function getStateVolumeColor(count) {
    if (count >= 150) return "#0b3d59";
    if (count >= 100) return "#125c82";
    if (count >= 60) return "#277ea8";
    if (count >= 30) return "#5aa8cc";
    if (count >= 1) return "#9fd0e6";
    return "#dce5ea";
  }

  function getStateWeatherObj(st) {
    if (!st) return null;
    if (st.representative_district_id && state.weatherByDistrict.has(st.representative_district_id)) {
      return state.weatherByDistrict.get(st.representative_district_id);
    }
    return st.weather || null;
  }

  function getStateStyle(stateName, isHovered = false) {
    const st = state.stateByName.get(stateName);
    const isSelected = state.selectedStateName === stateName;
    let fillColor = "#dce5ea";

    if (state.mapColorMode === "weather") {
      fillColor = getWeatherMapColor(getStateWeatherObj(st));
    } else if (state.mapColorMode === "category") {
      fillColor = st && st.top_category ? st.top_category.color : "#dce5ea";
    } else {
      fillColor = getStateVolumeColor(st ? st.news_count : 0);
    }

    return {
      fillColor,
      fillOpacity: isSelected ? 0.84 : isHovered ? 0.78 : 0.62,
      color: isSelected ? "#111827" : isHovered ? "#1f2937" : "#334155",
      weight: isSelected ? 3.2 : isHovered ? 2.4 : 1.5,
    };
  }

  function buildStateTooltipHtml(stateName) {
    const st = state.stateByName.get(stateName);
    if (!st) return "";
    const w = getStateWeatherObj(st);
    const weatherHtml =
      w && !w.unavailable
        ? `<span class="tt-weather">${weatherSvg(w.icon, 14)} ${w.temperature}°C</span>`
        : `<span class="tt-weather" style="opacity:0.65">${weatherSvg("unavailable", 13)} --</span>`;
    const isSelected = state.selectedStateName === stateName;
    const subLine = isSelected
      ? `Negeri · ${st.district_count} districts · ${st.news_count === 1 ? "1 article" : `${st.news_count} articles`}`
      : `Negeri · Click to view news`;
    const topCatHtml =
      isSelected && st.top_category
        ? `<div><span class="tt-topcat" style="background:${escHtml(st.top_category.color)}">${categorySvg(st.top_category.icon, 11)} Top: ${escHtml(st.top_category.name)}</span></div>`
        : "";
    return `
      <div class="tt-top">
        <span class="tt-name">${escHtml(st.state)}</span>
        ${weatherHtml}
      </div>
      <div class="tt-sub">${subLine}</div>
      ${topCatHtml}
    `;
  }

  function updateStateLayerTooltip(layer, stateName) {
    const html = buildStateTooltipHtml(stateName);
    if (layer.getTooltip()) {
      layer.setTooltipContent(html);
    } else {
      layer.bindTooltip(html, {
        sticky: true,
        direction: "top",
        offset: [0, -10],
        className: "district-tooltip",
      });
    }
  }

  function getWeatherMapColor(weather) {
    if (!weather || weather.unavailable) return "#cbd5e1";
    switch (weather.group) {
      case "sunny":
        return weather.is_day ? "#f59e0b" : "#3b4c7a";
      case "cloudy":
        return weather.is_day ? "#94a3b8" : "#475569";
      case "rain":
        return "#0ea5a4";
      case "thunderstorm":
        return "#4f46e5";
      default:
        return "#cbd5e1";
    }
  }

  function getDistrictStyle(districtId, isHovered = false) {
    const d = state.districtById.get(districtId);
    const isSelected = state.selectedDistrictId === districtId;
    let fillColor = "#dce5ea";

    if (state.mapColorMode === "weather") {
      fillColor = getWeatherMapColor(state.weatherByDistrict.get(districtId) || (d && d.weather));
    } else if (state.mapColorMode === "category") {
      fillColor = d && d.top_category ? d.top_category.color : "#dce5ea";
    } else {
      fillColor = getVolumeColor(d ? d.news_count : 0);
    }

    return {
      fillColor,
      fillOpacity: isSelected ? 0.86 : isHovered ? 0.8 : 0.64,
      color: isSelected ? "#111827" : isHovered ? "#1f2937" : "#475569",
      weight: isSelected ? 2.6 : isHovered ? 2 : 0.85,
    };
  }

  function refreshMapShading() {
    if (!geoLayer) return;
    geoLayer.eachLayer((layer) => {
      if (state.mapLevel === "state") {
        const stName = layer._stateName;
        if (stName) {
          layer.setStyle(getStateStyle(stName, false));
          updateStateLayerTooltip(layer, stName);
        }
      } else {
        const did = layer._districtId;
        if (did) {
          layer.setStyle(getDistrictStyle(did, false));
          updateLayerTooltip(layer, did);
        }
      }
    });
    renderMapLegend();
  }

  function renderMapLegend() {
    const el = document.getElementById("mapLegend");
    if (state.mapColorMode === "weather") {
      el.innerHTML = `
        <span class="legend-title">Weather:</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#f59e0b"></span>Sunny</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#94a3b8"></span>Cloudy</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#0ea5a4"></span>Rain</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#4f46e5"></span>Storm</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#cbd5e1"></span>N/A</span>
      `;
    } else if (state.mapColorMode === "category") {
      const topCats = state.categories.slice(0, 6);
      el.innerHTML =
        `<span class="legend-title">Top category:</span>` +
        topCats
          .map(
            (c) =>
              `<span class="legend-item"><span class="legend-swatch" style="background:${escHtml(c.color)}"></span>${escHtml(c.name.split(" / ")[0])}</span>`
          )
          .join("") +
        `<span class="legend-item" style="font-weight:700">+${Math.max(0, state.categories.length - 6)} more</span>`;
    } else if (state.mapLevel === "state") {
      el.innerHTML = `
        <span class="legend-title">Negeri volume:</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#dce5ea"></span>0</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#9fd0e6"></span>1–29</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#5aa8cc"></span>30–59</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#277ea8"></span>60–99</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#125c82"></span>100–149</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#0b3d59"></span>150+</span>
      `;
    } else {
      el.innerHTML = `
        <span class="legend-title">District volume:</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#dce5ea"></span>0</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#9fd0e6"></span>1–2</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#5aa8cc"></span>3–5</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#277ea8"></span>6–9</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#125c82"></span>10–14</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#0b3d59"></span>15+</span>
      `;
    }
  }

  function renderFull13CategoryLegend() {
    const grid = document.getElementById("categoryLegendGrid");
    grid.innerHTML = state.categories
      .map(
        (c) => `
        <div class="cat-legend-row" title="${escHtml(c.description)}">
          <span class="cat-legend-badge" style="background:${escHtml(c.color)}">${categorySvg(c.icon, 13)}</span>
          <span>${escHtml(c.name)}</span>
        </div>
      `
      )
      .join("");
  }

  function buildTooltipHtml(districtId) {
    const d = state.districtById.get(districtId);
    if (!d) return "";
    const w = state.weatherByDistrict.get(districtId) || d.weather;
    const weatherHtml =
      w && !w.unavailable
        ? `<span class="tt-weather">${weatherSvg(w.icon, 14)} ${w.temperature}°C</span>`
        : `<span class="tt-weather" style="opacity:0.65">${weatherSvg("unavailable", 13)} --</span>`;
    const isSelected = state.selectedDistrictId === districtId;
    const subLine = isSelected
      ? `${escHtml(d.state)} · ${d.news_count === 1 ? "1 article" : `${d.news_count} articles`}`
      : `${escHtml(d.state)} · Click to view news`;
    const topCatHtml =
      isSelected && d.top_category
        ? `<div><span class="tt-topcat" style="background:${escHtml(d.top_category.color)}">${categorySvg(d.top_category.icon, 11)} Top: ${escHtml(d.top_category.name)}</span></div>`
        : "";
    return `
      <div class="tt-top">
        <span class="tt-name">${escHtml(d.name)}</span>
        ${weatherHtml}
      </div>
      <div class="tt-sub">${subLine}</div>
      ${topCatHtml}
    `;
  }

  function updateLayerTooltip(layer, districtId) {
    const html = buildTooltipHtml(districtId);
    if (layer.getTooltip()) {
      layer.setTooltipContent(html);
    } else {
      layer.bindTooltip(html, {
        sticky: true,
        direction: "top",
        offset: [0, -10],
        className: "district-tooltip",
      });
    }
  }

  // --------------------------------------------------------------------------
  // Map Initialization & Dominant-Category Clustered Pins (Color + Unique Icon)
  // --------------------------------------------------------------------------
  function initMap() {
    map = L.map("malaysiaMap", {
      center: [4.1, 108.5],
      zoom: 6,
      minZoom: 5,
      maxZoom: 17,
      zoomControl: true,
    });

    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · DOSM Boundaries',
      maxZoom: 18,
    }).addTo(map);

    pinsCluster = L.markerClusterGroup({
      chunkedLoading: true,
      maxClusterRadius: 46,
      spiderfyOnMaxZoom: true,
      showCoverageOnHover: false,
      disableClusteringAtZoom: 14,
      iconCreateFunction: (cluster) => {
        const children = cluster.getAllChildMarkers();
        const cnt = children.length;
        // Dominant category color among child markers
        const colorCounts = {};
        let domColor = "#1d5b79";
        let maxC = 0;
        for (let i = 0; i < cnt; i++) {
          const col = children[i].options._catColor || "#1d5b79";
          colorCounts[col] = (colorCounts[col] || 0) + 1;
          if (colorCounts[col] > maxC) {
            maxC = colorCounts[col];
            domColor = col;
          }
        }
        const cls = cnt >= 50 ? "marker-cluster-custom cluster-lg" : "marker-cluster-custom";
        const size = cnt >= 50 ? 44 : 36;
        return L.divIcon({
          html: `<div style="background:${escHtml(domColor)}"><span>${cnt}</span></div>`,
          className: cls,
          iconSize: L.point(size, size),
        });
      },
    });
    map.addLayer(pinsCluster);
    placesLayer = L.markerClusterGroup({
      maxClusterRadius: 42,
      spiderfyOnMaxZoom: true,
      showCoverageOnHover: false,
      disableClusteringAtZoom: 11,
      iconCreateFunction(cluster) {
        const cnt = cluster.getChildCount();
        const size = cnt >= 30 ? 40 : 34;
        return L.divIcon({
          html: `<div style="background:#b45309"><span>&#9733;${cnt}</span></div>`,
          className: "marker-cluster-custom",
          iconSize: L.point(size, size),
        });
      },
    });
    map.addLayer(placesLayer);
    stateFlagsLayer = L.layerGroup().addTo(map);
    map.on("zoomend", () => {
      renderStateFlagPins();
    });

    map.fitBounds(REGION_BOUNDS.all, { padding: [24, 24] });

    const mapContainer = document.getElementById("malaysiaMap");
    if (window.ResizeObserver && mapContainer) {
      const ro = new ResizeObserver(() => {
        if (map) map.invalidateSize({ animate: false });
      });
      ro.observe(mapContainer);
    }

    document.querySelectorAll("[data-region]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const reg = btn.dataset.region;
        if (REGION_BOUNDS[reg]) {
          map.invalidateSize({ animate: false });
          map.stop();
          map.fitBounds(REGION_BOUNDS[reg], { padding: [24, 24], animate: true });
        }
      });
    });

    document.querySelectorAll("[data-map-level]").forEach((btn) => {
      btn.addEventListener("click", () => {
        setMapLevel(btn.dataset.mapLevel);
      });
    });

    document.querySelectorAll("[data-map-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.mapColorMode = btn.dataset.mapMode;
        document.querySelectorAll("[data-map-mode]").forEach((b) => {
          b.classList.toggle("active", b.dataset.mapMode === state.mapColorMode);
        });
        refreshMapShading();
        if (state.mapColorMode === "weather") {
          loadBatchWeather(true);
        }
      });
    });
  }

  function setMapLevel(level, options = {}) {
    if (level !== "district" && level !== "state") return;
    const prevLevel = state.mapLevel;
    state.mapLevel = level;

    document.querySelectorAll("[data-map-level]").forEach((b) => {
      b.classList.toggle("active", b.dataset.mapLevel === level);
    });

    const scopeBtn = document.getElementById("scopeDistrictBtn");

    if (level === "state") {
      const prevDist = state.selectedDistrictId !== null ? state.districtById.get(state.selectedDistrictId) : null;
      state.selectedDistrictId = null;
      renderGeoJSON();
      updateMapStatsPill();
      if (prevDist && !options.skipAutoSelect) {
        selectState(prevDist.state, { zoomToState: true });
      } else if (state.selectedStateName) {
        refreshMapShading();
      } else {
        scopeBtn.textContent = "Selected state";
        scopeBtn.disabled = true;
      }
      if (prevLevel !== level) {
        showToast("Switched to States (Negeri) map — click Kedah, Terengganu, or any state");
      }
    } else {
      const prevStateName = state.selectedStateName;
      const prevStateLayer = prevStateName ? layerByStateName.get(prevStateName) : null;
      const prevBounds = prevStateLayer && prevStateLayer.getBounds ? prevStateLayer.getBounds() : null;
      state.selectedStateName = null;
      document.getElementById("stateDistrictsBox").classList.add("hidden");
      renderGeoJSON();
      updateMapStatsPill();

      if (!options.keepPanelOpen) {
        if (prevStateName) {
          closeDistrictPanel({ keepZoom: true });
          if (prevBounds && map && !options.skipZoom) {
            map.fitBounds(prevBounds, { padding: [36, 36], maxZoom: 10, animate: true });
          }
        } else {
          scopeBtn.textContent = "Selected district";
          scopeBtn.disabled = state.selectedDistrictId === null;
        }
      }
      if (prevLevel !== level && !options.silent) {
        showToast("Switched to Districts (Daerah) map — click any of 160 districts");
      }
    }
  }

  function renderGeoJSON() {
    if (!map) return;
    if (geoLayer) map.removeLayer(geoLayer);
    layerByDistrictId.clear();
    layerByStateName.clear();

    if (state.mapLevel === "state") {
      if (!state.statesGeojson) return;
      const stFilter = state.filters.stateFilter;
      geoLayer = L.geoJSON(state.statesGeojson, {
        filter: (feature) => !stFilter || String(feature.properties.state || "") === stFilter,
        style: (feature) => {
          const stName = String(feature.properties.state || "");
          return getStateStyle(stName, false);
        },
        onEachFeature: (feature, layer) => {
          const stName = String(feature.properties.state || "");
          if (!stName) return;
          layer._stateName = stName;
          layerByStateName.set(stName, layer);
          updateStateLayerTooltip(layer, stName);

          layer.on({
            mouseover: () => {
              layer.setStyle(getStateStyle(stName, true));
              if (layer.bringToFront) layer.bringToFront();
              const st = state.stateByName.get(stName);
              if (st && st.representative_district_id && !state.weatherByDistrict.has(st.representative_district_id)) {
                fetchSingleDistrictWeatherSilently(st.representative_district_id);
              }
            },
            mouseout: () => {
              layer.setStyle(getStateStyle(stName, false));
            },
            click: () => {
              selectState(stName, { zoomToState: true });
            },
          });
        },
      }).addTo(map);
      renderMapLegend();
      return;
    }

    if (!state.geojson) return;
    const stFilter = state.filters.stateFilter;
    geoLayer = L.geoJSON(state.geojson, {
      filter: (feature) => !stFilter || String(feature.properties.state || "") === stFilter,
      style: (feature) => {
        const ref = String(feature.properties.code_state_district || "");
        const d = state.districtByRef.get(ref);
        return d ? getDistrictStyle(d.id, false) : { fillColor: "#dce5ea", weight: 0.8, color: "#64748b", fillOpacity: 0.5 };
      },
      onEachFeature: (feature, layer) => {
        const ref = String(feature.properties.code_state_district || "");
        const d = state.districtByRef.get(ref);
        if (!d) return;
        layer._districtId = d.id;
        layerByDistrictId.set(d.id, layer);
        updateLayerTooltip(layer, d.id);

        layer.on({
          mouseover: () => {
            layer.setStyle(getDistrictStyle(d.id, true));
            if (layer.bringToFront) layer.bringToFront();
            if (!state.weatherByDistrict.has(d.id)) {
              fetchSingleDistrictWeatherSilently(d.id);
            }
          },
          mouseout: () => {
            layer.setStyle(getDistrictStyle(d.id, false));
          },
          click: () => {
            selectDistrict(d.id, { zoomToDistrict: true });
          },
        });
      },
    }).addTo(map);

    renderMapLegend();
  }

  function createPinMarker(item) {
    const isSelected = state.selectedNewsId === item.id;
    const isPulsing = state.live.pulsingNewsIds.has(item.id);
    const glyphSize = isSelected ? 13 : 11;
    const icon = L.divIcon({
      className: "news-pin-icon",
      html: `<div class="pin-dot ${isSelected ? "selected" : ""} ${isPulsing ? "pulse-new" : ""}" style="background:${escHtml(item.category_color)}"><span class="pin-glyph">${categorySvg(item.category_icon, glyphSize)}</span></div>`,
      iconSize: isSelected ? [30, 30] : [24, 24],
      iconAnchor: isSelected ? [15, 30] : [12, 24],
    });

    const marker = L.marker([item.latitude, item.longitude], {
      icon,
      zIndexOffset: isSelected ? 900 : isPulsing ? 700 : 100,
      _catColor: item.category_color,
    });

    const approxNote = item.location_accuracy === "district_center" ? " (Approx.)" : "";
    const sampleNote = item.is_sample ? " · Sample" : "";
    marker.bindTooltip(
      `<strong>${escHtml(item.title)}</strong><br/><span>${escHtml(item.place_name)}${approxNote} · ${escHtml(item.category_name)}${sampleNote}</span>`,
      { direction: "top", offset: [0, -18] }
    );

    marker.on("click", () => {
      focusNewsItem(item.id, item.district_id, item.latitude, item.longitude, { openCard: true, stateName: item.state });
    });

    return marker;
  }

  function renderPins(pins) {
    if (!pinsCluster) return;
    pinsCluster.clearLayers();
    pinByNewsId.clear();

    const markers = [];
    for (let i = 0; i < pins.length; i++) {
      const item = pins[i];
      if (item.latitude == null || item.longitude == null) continue;
      const m = createPinMarker(item);
      markers.push(m);
      pinByNewsId.set(item.id, m);
    }
    pinsCluster.addLayers(markers);
  }

  // --------------------------------------------------------------------------
  // Official Malaysian State Flag Teardrop Map Pins (All 16 States & FTs)
  // --------------------------------------------------------------------------
  const STATE_FLAG_META = {
    "Perlis":            { slug: "perlis",          label: "Perlis",          pinFill: "#EAB308", pinStroke: "#A16207", coords: [6.46, 100.22],  side: "right", minZoom: 0 },
    "Kedah":             { slug: "kedah",           label: "Kedah",           pinFill: "#C81E2B", pinStroke: "#881337", coords: [5.92, 100.62],  side: "right", minZoom: 0 },
    "Pulau Pinang":      { slug: "pulau_pinang",    label: "Penang",          pinFill: "#2582C6", pinStroke: "#1E40AF", coords: [5.38, 100.24],  side: "left",  minZoom: 0 },
    "Perak":             { slug: "perak",           label: "Perak",           pinFill: "#F8FAFC", pinStroke: "#64748B", coords: [4.62, 100.92],  side: "left",  minZoom: 0 },
    "Kelantan":          { slug: "kelantan",        label: "Kelantan",        pinFill: "#DC2626", pinStroke: "#991B1B", coords: [5.48, 102.08],  side: "right", minZoom: 0 },
    "Terengganu":        { slug: "terengganu",      label: "Terengganu",      pinFill: "#111827", pinStroke: "#000000", coords: [4.95, 103.05],  side: "right", minZoom: 0 },
    "Pahang":            { slug: "pahang",          label: "Pahang",          pinFill: "#1F2937", pinStroke: "#0F172A", coords: [3.75, 102.52],  side: "right", minZoom: 0 },
    "Selangor":          { slug: "selangor",        label: "Selangor",        pinFill: "#DC2626", pinStroke: "#991B1B", coords: [3.34, 101.25],  side: "left",  minZoom: 0 },
    "W.P. Kuala Lumpur": { slug: "kuala_lumpur",    label: "Kuala Lumpur",    pinFill: "#1D4ED8", pinStroke: "#1E3A8A", coords: [3.15, 101.70],  side: "right", minZoom: 7 },
    "W.P. Putrajaya":    { slug: "putrajaya",       label: "Putrajaya",       pinFill: "#1E40AF", pinStroke: "#1E3A8A", coords: [2.92, 101.69],  side: "left",  minZoom: 8 },
    "Negeri Sembilan":   { slug: "negeri_sembilan", label: "Negeri Sembilan", pinFill: "#EAB308", pinStroke: "#A16207", coords: [2.75, 102.22],  side: "right", minZoom: 0 },
    "Melaka":            { slug: "melaka",          label: "Melaka",          pinFill: "#1D4ED8", pinStroke: "#1E3A8A", coords: [2.23, 102.28],  side: "left",  minZoom: 0 },
    "Johor":             { slug: "johor",           label: "Johor",           pinFill: "#1E3A8A", pinStroke: "#172554", coords: [1.92, 103.52],  side: "right", minZoom: 0 },
    "Sarawak":           { slug: "sarawak",         label: "Sarawak",         pinFill: "#EAB308", pinStroke: "#A16207", coords: [2.52, 113.05],  side: "right", minZoom: 0 },
    "W.P. Labuan":       { slug: "labuan",          label: "Labuan",          pinFill: "#0284C7", pinStroke: "#0369A1", coords: [5.30, 115.23],  side: "left",  minZoom: 0 },
    "Sabah":             { slug: "sabah",           label: "Sabah",           pinFill: "#2582C6", pinStroke: "#1E40AF", coords: [5.52, 117.20],  side: "right", minZoom: 0 },
  };

  function getStateFlagUrl(stateName) {
    const meta = STATE_FLAG_META[stateName];
    return meta ? `/static/flags/${meta.slug}.svg` : "";
  }

  function updatePanelStateFlag(stateName) {
    const img = document.getElementById("panelStateFlag");
    if (!img) return;
    const url = getStateFlagUrl(stateName);
    if (url) {
      img.src = url;
      img.alt = `${stateName} flag`;
      img.classList.remove("hidden");
    } else {
      img.classList.add("hidden");
    }
  }

  function renderStateFlagPins() {
    if (!stateFlagsLayer || !map) return;
    stateFlagsLayer.clearLayers();
    if (!state.showStateFlags) return;

    const zoom = map.getZoom();
    const stFilter = state.filters.stateFilter;
    // When zoomed deep into an individual district (>= 10), keep district view unobstructed unless filtered
    if (zoom >= 10 && !stFilter && state.mapLevel === "district") return;

    const compactCls = zoom <= 5 ? "compact" : "";

    Object.entries(STATE_FLAG_META).forEach(([stateName, meta]) => {
      if (stFilter && stFilter !== stateName) return;
      if (!stFilter && zoom < meta.minZoom) return;

      const flagUrl = `/static/flags/${meta.slug}.svg`;
      const iconHtml = `
        <div class="state-flag-pin-wrap ${compactCls}" title="${escHtml(stateName)} — Click to view state news &amp; top places">
          <svg class="state-flag-teardrop" viewBox="0 0 38 48" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
            <path d="M19 1.5C9.3 1.5 1.5 9.3 1.5 19c0 12.1 15.6 25.4 16.8 26.4a1.1 1.1 0 0 0 1.4 0C20.9 44.4 36.5 31.1 36.5 19 36.5 9.3 28.7 1.5 19 1.5z"
                  fill="${meta.pinFill}" stroke="${meta.pinStroke}" stroke-width="1.6"/>
          </svg>
          <div class="state-flag-circle">
            <img src="${flagUrl}" alt="${escHtml(meta.label)} flag" loading="eager" />
          </div>
          <span class="state-flag-label ${meta.side}">${escHtml(meta.label)}</span>
        </div>
      `;

      const icon = L.divIcon({
        className: "state-flag-marker",
        html: iconHtml,
        iconSize: [38, 48],
        iconAnchor: [19, 47],
      });

      const marker = L.marker(meta.coords, {
        icon,
        zIndexOffset: state.selectedStateName === stateName ? 850 : 620,
      });

      marker.on("click", (e) => {
        L.DomEvent.stopPropagation(e);
        selectState(stateName, { zoomToState: true });
      });

      stateFlagsLayer.addLayer(marker);
    });
  }

  // --------------------------------------------------------------------------
  // Top Places Layer & Panel Tab (Tourism, Food & Culture Highlights)
  // --------------------------------------------------------------------------
  const PLACE_TYPE_META = {
    tourism: { label: "Tourism", color: "#0369a1", badgeCls: "place-type-tourism" },
    food: { label: "Food", color: "#c2410c", badgeCls: "place-type-food" },
    culture: { label: "Culture & Heritage", color: "#7c3aed", badgeCls: "place-type-culture" },
  };

  function renderPlaceMarkers(places) {
    if (!placesLayer) return;
    placesLayer.clearLayers();
    if (!state.showPlacesLayer || !Array.isArray(places)) return;

    const stFilter = state.filters.stateFilter;
    const visiblePlaces = stFilter ? places.filter((p) => p.state === stFilter) : places;

    const placeMarkers = [];
    visiblePlaces.forEach((p) => {
      if (p.latitude == null || p.longitude == null) return;
      const meta = PLACE_TYPE_META[p.place_type] || PLACE_TYPE_META.tourism;
      const icon = L.divIcon({
        className: "place-pin-icon",
        html: `<div class="place-pin-star" style="background:${meta.color}" title="${escHtml(p.name)}">&#9733;</div>`,
        iconSize: [26, 26],
        iconAnchor: [13, 13],
      });
      const marker = L.marker([p.latitude, p.longitude], { icon, zIndexOffset: 500 });
      marker.bindTooltip(
        `<strong>&#9733; ${escHtml(p.name)}</strong><br/><span>${meta.label} · ${p.rating}&#9733; (${p.review_count.toLocaleString()}) · ${escHtml(p.district_name)}, ${escHtml(p.state)}</span>`,
        { direction: "top", offset: [0, -14] }
      );
      marker.on("click", async () => {
        if (state.mapLevel === "state") {
          await selectState(p.state, { zoomToState: false });
        } else {
          await selectDistrict(p.district_id, { zoomToDistrict: false });
        }
        setPanelTab("places");
        if (map) map.flyTo([p.latitude, p.longitude], 12, { duration: 0.7 });
      });
      placeMarkers.push(marker);
    });
    placesLayer.addLayers(placeMarkers);
  }

  function setPanelTab(tab) {
    state.panelTab = tab === "places" ? "places" : "news";
    document.querySelectorAll("[data-panel-tab]").forEach((b) => {
      const active = b.dataset.panelTab === state.panelTab;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", String(active));
    });
    document.getElementById("panelNewsTabContent").classList.toggle("hidden", state.panelTab !== "news");
    document.getElementById("panelPlacesTabContent").classList.toggle("hidden", state.panelTab !== "places");
    syncUrlFromState();
  }

  async function loadPanelPlaces({ districtId = null, stateName = null }) {
    const params = {};
    if (districtId !== null) params.district_id = districtId;
    else if (stateName) params.state = stateName;
    try {
      const res = await apiGet("/api/places", params);
      state.panelPlaces = res.places || [];
      const badge = document.getElementById("panelPlacesCountBadge");
      badge.textContent = state.panelPlaces.length ? `(${state.panelPlaces.length})` : "";
      renderPanelPlacesList();
    } catch (_err) {
      state.panelPlaces = [];
      renderPanelPlacesList();
    }
  }

  function renderPanelPlacesList() {
    const listEl = document.getElementById("panelPlacesList");
    const filtered =
      state.placeTypeFilter === "all"
        ? state.panelPlaces
        : state.panelPlaces.filter((p) => p.place_type === state.placeTypeFilter);

    if (!filtered.length) {
      const areaLabel = state.selectedStateName || (state.selectedDistrictId && state.districtById.get(state.selectedDistrictId)?.name) || "this area";
      listEl.innerHTML = `
        <div class="empty-state">
          <h4>No curated places for this filter in ${escHtml(areaLabel)}</h4>
          <p>Switch to <strong>All</strong> types or switch to the <strong>States (Negeri)</strong> map to browse top Tourism, Food &amp; Culture highlights across the entire state.</p>
        </div>
      `;
      return;
    }

    listEl.innerHTML = filtered
      .map((p) => {
        const meta = PLACE_TYPE_META[p.place_type] || PLACE_TYPE_META.tourism;
        const hlHtml = (p.highlights || [])
          .map((h) => `<span class="place-hl-chip">${escHtml(h)}</span>`)
          .join("");
        const firstTerm = (p.highlights && p.highlights[0]) || p.name.split(" ")[0];
        return `
          <article class="place-card">
            <div class="place-card-top">
              <span class="place-type-badge ${meta.badgeCls}">${meta.label}</span>
              <span class="place-rating-pill">&#9733; ${p.rating.toFixed(1)} (${p.review_count.toLocaleString()})</span>
            </div>
            <h4>${escHtml(p.name)}</h4>
            <p class="place-card-summary">${escHtml(p.summary)}</p>
            <div class="place-highlights">${hlHtml}</div>
            <div class="place-card-meta">
              <strong>Location:</strong> ${escHtml(p.district_name)}, ${escHtml(p.state)} · <strong>Best time:</strong> ${escHtml(p.best_time)}
            </div>
            <div class="place-card-actions">
              <button type="button" class="btn btn-outline btn-sm" data-place-zoom="${p.id}" data-lat="${p.latitude}" data-lon="${p.longitude}">Zoom on map</button>
              <button type="button" class="btn btn-accent btn-sm" data-place-news="${escHtml(firstTerm)}">Related local news</button>
            </div>
          </article>
        `;
      })
      .join("");

    listEl.querySelectorAll("[data-place-zoom]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const lat = Number(btn.dataset.lat);
        const lon = Number(btn.dataset.lon);
        if (!state.showPlacesLayer) {
          state.showPlacesLayer = true;
          document.getElementById("togglePlacesLayerBtn").classList.add("active");
          document.getElementById("togglePlacesLayerBtn").setAttribute("aria-pressed", "true");
          renderPlaceMarkers(state.allPlaces);
        }
        if (map && lat && lon) map.flyTo([lat, lon], 13, { duration: 0.7 });
      });
    });

    listEl.querySelectorAll("[data-place-news]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const kw = btn.dataset.placeNews;
        setPanelTab("news");
        runDistrictSearchQuery(kw, false);
      });
    });
  }

  // --------------------------------------------------------------------------
  // Researcher Tools: 5-Year Timeline Chart, Export CSV/JSON, Bookmarks, URL Sync
  // --------------------------------------------------------------------------
  async function loadPanelTimeline({ districtId = null, stateName = null }) {
    const box = document.getElementById("panelTimelineBox");
    const barsEl = document.getElementById("panelTimelineBars");
    const metaEl = document.getElementById("panelTimelineMeta");
    const params = {
      ...getCommonFilterParams(),
      q: state.filters.districtQuery || state.filters.globalQuery,
    };
    if (districtId !== null) params.district_id = districtId;
    else if (stateName) params.state = stateName;

    try {
      const res = await apiGet("/api/timeline", params);
      const years = res.by_year || [];
      if (!years.length || res.total === 0) {
        box.classList.add("hidden");
        return;
      }
      box.classList.remove("hidden");
      const maxVal = Math.max(1, ...years.map((y) => y.total));
      metaEl.textContent = `${res.total} total`;
      barsEl.innerHTML = years
        .map((y) => {
          const pct = Math.max(y.total > 0 ? 10 : 0, Math.round((y.total / maxVal) * 100));
          return `
            <div class="tl-col" title="${y.year}: ${y.total} articles (${y.real} real, ${y.sample} sample)">
              <span class="tl-val">${y.total}</span>
              <div class="tl-bar-track">
                <div class="tl-bar-fill" style="height:${pct}%"></div>
              </div>
              <span class="tl-yr">${y.year}</span>
            </div>
          `;
        })
        .join("");
    } catch (_err) {
      box.classList.add("hidden");
    }
  }

  function triggerExport(format) {
    const url = new URL("/api/export", window.location.origin);
    url.searchParams.set("format", format);
    const common = getCommonFilterParams();
    Object.entries(common).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v).trim() !== "") url.searchParams.set(k, String(v));
    });
    const q = state.selectedDistrictId !== null || state.selectedStateName !== null
      ? state.filters.districtQuery || state.filters.globalQuery
      : state.filters.globalQuery;
    if (q) url.searchParams.set("q", q);
    if (state.selectedDistrictId !== null) url.searchParams.set("district_id", String(state.selectedDistrictId));
    else if (state.selectedStateName) url.searchParams.set("state", state.selectedStateName);
    window.location.href = url.toString();
    showToast(`Exporting filtered Malaysia news (${format.toUpperCase()})…`);
  }

  const BOOKMARKS_KEY = "malaysia_news_map_bookmarks_v1";
  function loadBookmarks() {
    try {
      const raw = localStorage.getItem(BOOKMARKS_KEY);
      state.bookmarks = raw ? JSON.parse(raw) : [];
    } catch (_err) {
      state.bookmarks = [];
    }
    syncBookmarksBadge();
  }

  function saveBookmarks() {
    try {
      localStorage.setItem(BOOKMARKS_KEY, JSON.stringify(state.bookmarks));
    } catch (_err) {}
    syncBookmarksBadge();
  }

  function isBookmarked(newsId) {
    return state.bookmarks.some((b) => b.id === newsId);
  }

  function toggleBookmark(item) {
    if (!item || !item.id) return;
    const idx = state.bookmarks.findIndex((b) => b.id === item.id);
    if (idx >= 0) {
      state.bookmarks.splice(idx, 1);
      showToast("Removed from saved bookmarks");
    } else {
      state.bookmarks.unshift({
        id: item.id,
        title: item.title,
        district_id: item.district_id,
        district_name: item.district_name,
        state: item.state,
        latitude: item.latitude,
        longitude: item.longitude,
        published_date: item.published_date,
        category_name: item.category_name,
      });
      showToast("Saved to research bookmarks");
    }
    saveBookmarks();
    document.querySelectorAll(`[data-bookmark-btn="${item.id}"]`).forEach((btn) => {
      const saved = isBookmarked(item.id);
      btn.classList.toggle("saved", saved);
      btn.innerHTML = saved ? "&#9733;" : "&#9734;";
    });
  }

  function syncBookmarksBadge() {
    const badge = document.getElementById("bookmarksCountBadge");
    if (!badge) return;
    badge.textContent = String(state.bookmarks.length);
    badge.classList.toggle("hidden", state.bookmarks.length === 0);
  }

  function renderBookmarksModal() {
    const listEl = document.getElementById("bookmarksList");
    if (!state.bookmarks.length) {
      listEl.innerHTML = `<div class="empty-mini">No saved articles yet. Click the &#9734; icon on any news card to bookmark it for research.</div>`;
      return;
    }
    listEl.innerHTML = state.bookmarks
      .map(
        (b) => `
          <div class="bookmark-row">
            <div class="bookmark-row-body" data-bm-open="${b.id}">
              <p class="bookmark-row-title">${escHtml(b.title)}</p>
              <div class="bookmark-row-meta">${escHtml(b.district_name)}, ${escHtml(b.state)} · ${escHtml(b.category_name)} · ${formatDate(b.published_date)}</div>
            </div>
            <button type="button" class="btn btn-outline btn-sm" data-bm-rm="${b.id}" title="Remove">&times;</button>
          </div>
        `
      )
      .join("");

    listEl.querySelectorAll("[data-bm-open]").forEach((el) => {
      el.addEventListener("click", () => {
        const nid = Number(el.dataset.bmOpen);
        const bm = state.bookmarks.find((x) => x.id === nid);
        document.getElementById("bookmarksModal").classList.add("hidden");
        if (bm) focusNewsItem(bm.id, bm.district_id, bm.latitude, bm.longitude, { openCard: true });
      });
    });

    listEl.querySelectorAll("[data-bm-rm]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nid = Number(btn.dataset.bmRm);
        state.bookmarks = state.bookmarks.filter((x) => x.id !== nid);
        saveBookmarks();
        renderBookmarksModal();
      });
    });
  }

  function syncUrlFromState() {
    if (!window.history || !window.history.replaceState) return;
    const p = new URLSearchParams();
    if (state.mapLevel === "state") p.set("map", "state");
    if (state.selectedDistrictId !== null) p.set("district", String(state.selectedDistrictId));
    else if (state.selectedStateName) p.set("state", state.selectedStateName);
    if (state.panelTab === "places") p.set("tab", "places");
    if (state.filters.foodOnly) p.set("food", "1");
    if (state.filters.stateFilter) p.set("filter_state", state.filters.stateFilter);
    if (state.filters.sourceType !== "all") p.set("src", state.filters.sourceType);
    if (state.filters.globalQuery.trim()) p.set("q", state.filters.globalQuery.trim());
    if (state.filters.categories.size > 0) p.set("cats", Array.from(state.filters.categories).join(","));
    const qs = p.toString();
    window.history.replaceState(null, "", qs ? `?${qs}` : window.location.pathname);
  }

  // --------------------------------------------------------------------------
  // Data Fetching & Synchronization
  // --------------------------------------------------------------------------
  function getCommonFilterParams() {
    const params = {
      date_from: state.filters.dateFrom,
      date_to: state.filters.dateTo,
      sort: state.filters.sort,
      source_type: state.filters.sourceType,
    };
    if (state.filters.categories.size > 0) {
      params.categories = Array.from(state.filters.categories).join(",");
    }
    if (state.filters.primaryOnly) {
      params.primary_only = "1";
    }
    if (state.filters.foodOnly) {
      params.food_only = "1";
    }
    if (state.filters.stateFilter) {
      params.state = state.filters.stateFilter;
    }
    return params;
  }

  function populateStateFilterSelect() {
    const sel = document.getElementById("stateFilterSelect");
    if (!sel) return;
    const cur = state.filters.stateFilter || "";
    const names = state.states.map((s) => s.state).sort((a, b) => a.localeCompare(b));
    sel.innerHTML =
      `<option value="">All states (${names.length || 16})</option>` +
      names.map((st) => `<option value="${escHtml(st)}">${escHtml(st)}</option>`).join("");
    sel.value = cur;
  }

  async function applyStateFilter(stateName, options = {}) {
    const { zoomToFit = true } = options;
    state.filters.stateFilter = stateName || "";
    const sel = document.getElementById("stateFilterSelect");
    if (sel) sel.value = state.filters.stateFilter;

    // Close panel if currently viewing a district/state outside the newly selected state
    if (state.filters.stateFilter) {
      if (state.selectedDistrictId !== null) {
        const curDist = state.districtById.get(state.selectedDistrictId);
        if (curDist && curDist.state !== state.filters.stateFilter) {
          closeDistrictPanel();
        }
      } else if (state.selectedStateName && state.selectedStateName !== state.filters.stateFilter) {
        closeDistrictPanel();
      }
    }

    renderGeoJSON();
    renderPlaceMarkers(state.allPlaces);
    renderStateFlagPins();
    await refreshAllViews();
    syncUrlFromState();

    if (zoomToFit && map) {
      if (state.filters.stateFilter && geoLayer && geoLayer.getBounds && geoLayer.getBounds().isValid()) {
        map.fitBounds(geoLayer.getBounds(), { padding: [36, 36], maxZoom: 10, animate: true });
      } else if (!state.filters.stateFilter) {
        map.fitBounds(REGION_BOUNDS.all, { padding: [24, 24], animate: true });
      }
    }

    if (state.filters.stateFilter) {
      showToast(`Showing only ${state.filters.stateFilter}`);
    }
  }

  async function refreshAllViews() {
    const common = getCommonFilterParams();
    const globalParams = { ...common, q: state.filters.globalQuery };

    try {
      const [distRes, statesRes, pinsRes] = await Promise.all([
        apiGet("/api/districts", globalParams),
        apiGet("/api/states", globalParams),
        apiGet("/api/map/pins", globalParams),
      ]);

      state.districts = distRes.districts;
      state.districtById.clear();
      state.districtByRef.clear();
      state.districts.forEach((d) => {
        state.districtById.set(d.id, d);
        state.districtByRef.set(d.boundary_ref, d);
        if (d.weather && !d.weather.unavailable) {
          state.weatherByDistrict.set(d.id, d.weather);
        }
      });

      state.states = statesRes.states || [];
      state.stateByName.clear();
      state.states.forEach((s) => state.stateByName.set(s.state, s));

      state.allPins = pinsRes.pins || [];
      if (!state.live.lastCheckedIso && pinsRes.server_time) {
        state.live.lastCheckedIso = pinsRes.server_time;
      }

      updateMapStatsPill();
      refreshMapShading();

      if (state.selectedDistrictId !== null) {
        await loadSelectedDistrictNews(true);
      } else if (state.selectedStateName !== null) {
        await loadSelectedStateNews(true);
      } else if (state.filters.globalQuery.trim()) {
        // Show matching pins when user actively searches globally
        renderPins(state.allPins);
      } else {
        // Keep map clean without whole-Malaysia numbered clusters until user clicks a district or state
        renderPins([]);
      }

      await loadTrendingSidebar();
    } catch (err) {
      console.error(err);
      showToast("Could not load news data from server.");
    }
  }

  function updateMapStatsPill() {
    const pill = document.getElementById("mapStatsPill");
    const srcNote =
      state.filters.sourceType === "real"
        ? " real"
        : state.filters.sourceType === "sample"
        ? " sample"
        : "";
    const foodNote = state.filters.foodOnly ? " food" : "";
    const qNote = state.filters.globalQuery.trim() ? ` for "${state.filters.globalQuery.trim()}"` : "";

    // Show numbers only after clicking a district/state (or running an explicit search)
    if (state.selectedDistrictId !== null) {
      const d = state.districtById.get(state.selectedDistrictId);
      const cnt = state.districtPagination.total || (d ? d.news_count : 0);
      pill.textContent = d
        ? `${cnt.toLocaleString()}${srcNote}${foodNote} ${cnt === 1 ? "article" : "articles"} in ${d.name}, ${d.state}${qNote}`
        : `${cnt.toLocaleString()} articles`;
    } else if (state.selectedStateName !== null) {
      const st = state.stateByName.get(state.selectedStateName);
      const cnt = state.districtPagination.total || (st ? st.news_count : 0);
      pill.textContent = `${cnt.toLocaleString()}${srcNote}${foodNote} ${cnt === 1 ? "article" : "articles"} in ${state.selectedStateName}${qNote}`;
    } else if (state.filters.globalQuery.trim()) {
      const totalArticles = state.allPins.length;
      pill.textContent = `${totalArticles.toLocaleString()}${srcNote}${foodNote} matching ${totalArticles === 1 ? "article" : "articles"}${qNote}`;
    } else if (state.filters.stateFilter) {
      pill.textContent =
        state.mapLevel === "state"
          ? `Click ${state.filters.stateFilter} on the map to view news & count`
          : `Click any district in ${state.filters.stateFilter} to view news & count`;
    } else {
      pill.textContent =
        state.mapLevel === "state"
          ? "Click any state (Negeri) to view news & count"
          : "Click any district (Daerah) to view news & count";
    }
  }

  function updateImportStatusUI(importStatus) {
    if (!importStatus) return;
    state.live.importStatus = importStatus;

    const pill = document.getElementById("mapLastUpdatedPill");
    const textEl = document.getElementById("mapLastUpdatedText");
    if (importStatus.updates_delayed) {
      pill.classList.add("delayed");
      textEl.textContent = "Updates delayed";
    } else {
      pill.classList.remove("delayed");
      textEl.textContent = importStatus.last_success_at
        ? `Updated ${formatRelativeTime(importStatus.last_success_at)}`
        : "Auto-updates every 15 min";
    }

    const badge = document.getElementById("adminQueueBadge");
    const pendingTotal =
      Number(importStatus.needs_location_count || 0) + Number(importStatus.low_confidence_count || 0);
    badge.textContent = String(pendingTotal);
    badge.classList.toggle("hidden", pendingTotal <= 0);
  }

  // --------------------------------------------------------------------------
  // Live Updates (30s Poll + Instant SSE Push)
  // --------------------------------------------------------------------------
  async function checkLiveUpdates() {
    if (!state.live.lastCheckedIso) return;
    const params = {
      since: state.live.lastCheckedIso,
      ...getCommonFilterParams(),
      q:
        state.selectedDistrictId !== null || state.selectedStateName !== null
          ? state.filters.districtQuery || state.filters.globalQuery
          : state.filters.globalQuery,
    };
    if (state.selectedDistrictId !== null) {
      params.district_id = state.selectedDistrictId;
    } else if (state.selectedStateName !== null) {
      params.state = state.selectedStateName;
    }

    try {
      const res = await apiGet("/api/news/since", params);
      if (res.server_time) state.live.lastCheckedIso = res.server_time;
      if (res.import_status) updateImportStatusUI(res.import_status);

      const matching = res.items || [];
      const hiddenCount = Number(res.hidden_by_filters_count || 0);

      if (matching.length > 0) {
        matching.forEach((item) => state.live.pulsingNewsIds.add(item.id));
        setTimeout(() => {
          matching.forEach((item) => state.live.pulsingNewsIds.delete(item.id));
        }, 12000);

        await refreshAllViews();

        const hiddenNote = hiddenCount > 0 ? ` (${hiddenCount} hidden by filters)` : "";
        const label = matching.length === 1 ? "1 new news item" : `${matching.length} new news items`;
        showToast(`${label}.${hiddenNote}`, {
          actionLabel: "Show me",
          duration: 9000,
          onAction: () => {
            const target = matching[0];
            if (matching.length === 1) {
              focusNewsItem(target.id, target.district_id, target.latitude, target.longitude, { openCard: true });
            } else {
              const bounds = L.latLngBounds(matching.map((m) => [m.latitude, m.longitude]));
              map.fitBounds(bounds, { padding: [60, 60], maxZoom: 12, animate: true });
              focusNewsItem(target.id, target.district_id, target.latitude, target.longitude, { openCard: false });
            }
          },
        });
      } else if (hiddenCount > 0) {
        showToast(`${hiddenCount} new ${hiddenCount === 1 ? "item" : "items"} hidden by filters`, {
          duration: 4500,
        });
        await loadTrendingSidebar();
      } else {
        await loadTrendingSidebar();
        if (state.selectedDistrictId !== null) {
          loadDistrictTrending(state.selectedDistrictId);
        }
      }
    } catch (_err) {}
  }

  function connectLiveStream() {
    if (!window.EventSource) return;
    try {
      sseSource = new EventSource("/api/stream");
      sseSource.addEventListener("news_update", () => {
        checkLiveUpdates();
      });
      window.addEventListener("beforeunload", () => {
        if (sseSource) sseSource.close();
      });
    } catch (_err) {}
  }

  async function loadBatchWeather(refresh = true) {
    try {
      const data = await apiGet("/api/weather/batch", { refresh: refresh ? "1" : "0" });
      if (data && data.weather) {
        Object.entries(data.weather).forEach(([idStr, w]) => {
          state.weatherByDistrict.set(Number(idStr), w);
        });
        refreshMapShading();
      }
    } catch (_err) {}
  }

  const _pendingSingleWeather = new Set();
  async function fetchSingleDistrictWeatherSilently(districtId) {
    if (_pendingSingleWeather.has(districtId)) return;
    _pendingSingleWeather.add(districtId);
    try {
      const res = await apiGet(`/api/weather/${districtId}`);
      if (res && res.weather) {
        state.weatherByDistrict.set(districtId, res.weather);
        const layer = layerByDistrictId.get(districtId);
        if (layer) {
          updateLayerTooltip(layer, districtId);
          if (state.mapColorMode === "weather") {
            layer.setStyle(getDistrictStyle(districtId, false));
          }
        }
      }
    } catch (_err) {
    } finally {
      _pendingSingleWeather.delete(districtId);
    }
  }

  // --------------------------------------------------------------------------
  // Selected District Panel, Breakdown Bar, Pagination & District Search
  // --------------------------------------------------------------------------
  async function selectDistrict(districtId, options = {}) {
    const { zoomToDistrict = true, clearDistrictSearch = false, targetNewsId = null } = options;
    if (state.mapLevel !== "district") {
      setMapLevel("district", { keepPanelOpen: true, silent: true, skipZoom: true });
    }
    const prevId = state.selectedDistrictId;
    state.selectedDistrictId = districtId;
    state.selectedStateName = null;
    document.getElementById("stateDistrictsBox").classList.add("hidden");

    if (clearDistrictSearch || prevId !== districtId) {
      if (clearDistrictSearch || !options.preserveDistrictSearch) {
        state.filters.districtQuery = options.districtQuery || "";
        document.getElementById("districtSearchInput").value = state.filters.districtQuery;
        syncDistrictSearchClearButtons();
      }
    }

    if (targetNewsId !== null) {
      state.selectedNewsId = targetNewsId;
    } else if (prevId !== districtId) {
      state.selectedNewsId = null;
    }

    const panel = document.getElementById("districtPanel");
    panel.classList.remove("closed");

    const d = state.districtById.get(districtId);
    const scopeDistrictBtn = document.getElementById("scopeDistrictBtn");
    scopeDistrictBtn.disabled = false;
    if (d) {
      scopeDistrictBtn.textContent = d.name;
      document.getElementById("panelDistrictName").textContent = d.name;
      document.getElementById("panelStateName").textContent = d.state;
      updatePanelStateFlag(d.state);
      document.getElementById("districtTrendingName").textContent = d.name;
      document.getElementById("districtSearchInput").placeholder = `Search in ${d.name} (e.g. flood, satay, mukbang, startup)...`;
    }

    refreshMapShading();

    if (zoomToDistrict && map) {
      const layer = layerByDistrictId.get(districtId);
      if (layer && layer.getBounds) {
        map.fitBounds(layer.getBounds(), { padding: [45, 45], maxZoom: 11, animate: true });
      } else if (d) {
        map.flyTo([d.latitude, d.longitude], 10, { duration: 0.7 });
      }
    }

    setTimeout(() => map && map.invalidateSize(), 280);

    await Promise.all([
      loadSelectedDistrictNews(true),
      loadDistrictTrending(districtId),
      loadPanelPlaces({ districtId }),
      loadPanelTimeline({ districtId }),
      state.trending.scope === "district" ? loadTrendingSidebar() : Promise.resolve(),
    ]);
    syncUrlFromState();
  }

  async function selectState(stateName, options = {}) {
    const { zoomToState = true, clearSearch = false, targetNewsId = null } = options;
    if (state.mapLevel !== "state") {
      state.mapLevel = "state";
      document.querySelectorAll("[data-map-level]").forEach((b) => {
        b.classList.toggle("active", b.dataset.mapLevel === "state");
      });
      renderGeoJSON();
      updateMapStatsPill();
    }

    const prevState = state.selectedStateName;
    state.selectedStateName = stateName;
    state.selectedDistrictId = null;

    if (clearSearch || prevState !== stateName) {
      if (clearSearch || !options.preserveSearch) {
        state.filters.districtQuery = options.stateQuery || "";
        document.getElementById("districtSearchInput").value = state.filters.districtQuery;
        syncDistrictSearchClearButtons();
      }
    }

    if (targetNewsId !== null) {
      state.selectedNewsId = targetNewsId;
    } else if (prevState !== stateName) {
      state.selectedNewsId = null;
    }

    const panel = document.getElementById("districtPanel");
    panel.classList.remove("closed");

    const st = state.stateByName.get(stateName);
    const scopeDistrictBtn = document.getElementById("scopeDistrictBtn");
    scopeDistrictBtn.disabled = false;
    scopeDistrictBtn.textContent = stateName;

    const distCnt = st ? st.district_count : 0;
    document.getElementById("panelStateName").textContent = `Malaysia · Negeri (${distCnt} ${distCnt === 1 ? "district" : "districts"})`;
    document.getElementById("panelDistrictName").textContent = stateName;
    updatePanelStateFlag(stateName);
    document.getElementById("districtTrendingName").textContent = stateName;
    document.getElementById("stateDistrictsTitle").textContent = stateName;
    document.getElementById("districtSearchInput").placeholder = `Search across ${stateName} (e.g. flood, food, startup)...`;

    refreshMapShading();

    if (zoomToState && map) {
      const layer = layerByStateName.get(stateName);
      if (layer && layer.getBounds) {
        map.fitBounds(layer.getBounds(), { padding: [40, 40], maxZoom: 10, animate: true });
      } else if (st) {
        map.flyTo([st.latitude, st.longitude], 8, { duration: 0.7 });
      }
    }

    setTimeout(() => map && map.invalidateSize(), 280);

    await Promise.all([
      loadSelectedStateNews(true),
      loadStateTrending(stateName),
      loadPanelPlaces({ stateName }),
      loadPanelTimeline({ stateName }),
      state.trending.scope === "district" ? loadTrendingSidebar() : Promise.resolve(),
    ]);
    syncUrlFromState();
  }

  function renderStateDistrictChips(districtBreakdown, stateName, statewideCount = 0) {
    const box = document.getElementById("stateDistrictsBox");
    const chipsEl = document.getElementById("stateDistrictChips");
    if ((!districtBreakdown || !districtBreakdown.length) && !statewideCount) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    const swChip =
      statewideCount > 0
        ? `<span class="state-district-chip" style="background:var(--accent-soft);border-color:var(--accent);cursor:default" title="State-wide articles assigned directly to ${escHtml(stateName)} (not tied to a single district)"><span>State-wide</span><span class="state-district-chip-cnt">${statewideCount}</span></span>`
        : "";
    chipsEl.innerHTML =
      swChip +
      (districtBreakdown || [])
        .map(
          (d) => `
          <button type="button" class="state-district-chip" data-drill-district="${d.id}" title="Switch to Districts map & open ${escHtml(d.name)}">
            <span>${escHtml(d.name)}</span>
            <span class="state-district-chip-cnt">${d.count}</span>
          </button>
        `
        )
        .join("");

    chipsEl.querySelectorAll("[data-drill-district]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const did = Number(btn.dataset.drillDistrict);
        selectDistrict(did, { zoomToDistrict: true });
      });
    });

    const exploreBtn = document.getElementById("switchToDistrictsInStateBtn");
    exploreBtn.onclick = () => {
      setMapLevel("district");
    };
  }

  async function loadSelectedStateNews(reset = true) {
    if (!state.selectedStateName) return;
    if (!reset && (state.districtPagination.loading || !state.districtPagination.hasMore)) return;

    const stName = state.selectedStateName;
    const offset = reset ? 0 : state.districtPagination.offset;
    const common = getCommonFilterParams();
    const effectiveQuery = state.filters.districtQuery || state.filters.globalQuery;
    const params = { ...common, q: effectiveQuery, limit: PAGE_SIZE, offset };

    state.districtPagination.loading = true;
    const loadMoreBtn = document.getElementById("loadMoreDistrictBtn");
    if (!reset && loadMoreBtn) loadMoreBtn.textContent = "Loading…";

    try {
      const res = await apiGet(`/api/states/${encodeURIComponent(stName)}/news`, params);
      if (state.selectedStateName !== stName) return;

      if (reset) {
        state.districtNews = res.items;
        document.getElementById("districtPanelScroll").scrollTop = 0;
        renderDistrictCategoryBreakdown(res.category_breakdown || []);
        renderStateDistrictChips(res.district_breakdown || [], stName, res.statewide_count || 0);
      } else {
        const existingIds = new Set(state.districtNews.map((n) => n.id));
        res.items.forEach((item) => {
          if (!existingIds.has(item.id)) state.districtNews.push(item);
        });
      }

      state.districtPagination = {
        total: res.total,
        offset: offset + res.items.length,
        hasMore: Boolean(res.has_more),
        loading: false,
        query: effectiveQuery,
      };

      if (reset && res.weather) {
        if (res.state && res.state.representative_district_id) {
          state.weatherByDistrict.set(res.state.representative_district_id, res.weather);
        }
        renderPanelWeatherBadge(res.weather);
        applyWeatherTheme(res.weather, res.state.name);
        const layer = layerByStateName.get(stName);
        if (layer) updateStateLayerTooltip(layer, stName);
      }

      renderDistrictNewsList({ name: res.state.name }, state.districtNews, res.total, effectiveQuery);
      updateMapStatsPill();

      if (reset && Array.isArray(res.pins)) {
        renderPins(res.pins);
      }

      if (state.selectedNewsId !== null) {
        scrollAndHighlightCard(state.selectedNewsId);
      }
    } catch (err) {
      console.error(err);
      state.districtPagination.loading = false;
      showToast("Failed to load state news.");
    } finally {
      if (loadMoreBtn) loadMoreBtn.textContent = "Load more articles";
    }
  }

  async function loadStateTrending(stateName) {
    const contentEl = document.getElementById("districtTrendingContent");
    const statusEl = document.getElementById("districtTrendingStatus");
    contentEl.innerHTML = `<div class="skeleton-row">Loading state trends…</div>`;
    try {
      const data = await apiGet("/api/trending", {
        scope: "state",
        state: stateName,
        window: "7d",
        ...getCommonFilterParams(),
      });
      if (state.selectedStateName !== stateName) return;

      if (!data.has_enough_activity && (!data.popular_searches || !data.popular_searches.length)) {
        statusEl.textContent = "Low activity";
        contentEl.innerHTML = `<div class="empty-mini">Not enough activity yet in ${escHtml(stateName)}.</div>`;
        return;
      }

      statusEl.textContent = data.has_enough_activity ? "Last 7d" : "Newest";
      const topItems = (data.most_read || []).slice(0, 3);
      const topSearches = (data.popular_searches || []).slice(0, 4);

      let html = "";
      if (!data.has_enough_activity) {
        html += `<div class="empty-mini" style="padding:0 0 4px">Not enough activity yet — showing newest:</div>`;
      }
      topItems.forEach((item) => {
        html += `
          <div class="dt-row" data-dt-news="${item.id}">
            <span class="dt-row-title">${escHtml(item.title)}</span>
            <span class="views-badge">${item.window_views} views</span>
          </div>
        `;
      });
      if (topSearches.length) {
        html +=
          `<div class="popular-searches-list" style="margin-top:4px">` +
          topSearches
            .map(
              (s) =>
                `<button type="button" class="search-pill" data-dt-search="${escHtml(s.keyword)}"><span class="search-pill-kw">${escHtml(s.keyword)}</span><span class="search-pill-cnt">${s.count}</span></button>`
            )
            .join("") +
          `</div>`;
      }
      contentEl.innerHTML = html || `<div class="empty-mini">Not enough activity yet.</div>`;

      contentEl.querySelectorAll("[data-dt-news]").forEach((row) => {
        row.addEventListener("click", () => {
          const nid = Number(row.dataset.dtNews);
          const item = topItems.find((x) => x.id === nid);
          if (item) {
            focusNewsItem(item.id, item.district_id, item.latitude, item.longitude, { openCard: true });
          }
        });
      });

      contentEl.querySelectorAll("[data-dt-search]").forEach((btn) => {
        btn.addEventListener("click", () => {
          runDistrictSearchQuery(btn.dataset.dtSearch, false);
        });
      });
    } catch (_err) {
      contentEl.innerHTML = `<div class="empty-mini">Could not load state trends.</div>`;
    }
  }

  function closeDistrictPanel(options = {}) {
    state.selectedDistrictId = null;
    state.selectedStateName = null;
    state.selectedNewsId = null;
    state.districtNews = [];
    state.filters.districtQuery = "";
    document.getElementById("districtSearchInput").value = "";
    syncDistrictSearchClearButtons();
    document.getElementById("districtPanel").classList.add("closed");
    document.getElementById("districtPanel").classList.remove("expanded");
    document.getElementById("stateDistrictsBox").classList.add("hidden");

    const scopeDistrictBtn = document.getElementById("scopeDistrictBtn");
    scopeDistrictBtn.textContent = state.mapLevel === "state" ? "Selected state" : "Selected district";
    scopeDistrictBtn.disabled = true;
    if (state.trending.scope === "district") {
      setTrendingScope("all");
    }

    applyWeatherTheme(state.userWeather, state.userWeather ? "Your area" : null);
    refreshMapShading();
    updateMapStatsPill();
    // Return map to clean view without whole-Malaysia numbered clusters (unless global search is active)
    renderPins(state.filters.globalQuery.trim() ? state.allPins : []);
    syncUrlFromState();
    setTimeout(() => map && map.invalidateSize(), 280);
  }

  function renderDistrictCategoryBreakdown(breakdown) {
    const wrap = document.getElementById("districtCategoryBreakdown");
    const barEl = document.getElementById("districtBreakdownBar");
    const labelsEl = document.getElementById("districtBreakdownLabels");

    if (!breakdown || !breakdown.length) {
      wrap.classList.add("hidden");
      return;
    }

    wrap.classList.remove("hidden");
    barEl.innerHTML = breakdown
      .map(
        (b) =>
          `<div class="breakdown-seg" style="width:${b.pct}%;background:${escHtml(b.color)}" title="${escHtml(b.name)}: ${b.pct}% (${b.count})"></div>`
      )
      .join("");

    labelsEl.innerHTML = breakdown
      .slice(0, 4)
      .map(
        (b) => `
        <span class="breakdown-lbl-item">
          <span class="secondary-tag-dot" style="background:${escHtml(b.color)}"></span>
          <span>${b.pct}% ${escHtml(b.name.split(" / ")[0])}</span>
        </span>
      `
      )
      .join("");
  }

  async function loadSelectedDistrictNews(reset = true) {
    if (state.selectedDistrictId === null) return;
    if (!reset && (state.districtPagination.loading || !state.districtPagination.hasMore)) return;

    const dId = state.selectedDistrictId;
    const offset = reset ? 0 : state.districtPagination.offset;
    const common = getCommonFilterParams();
    const effectiveQuery = state.filters.districtQuery || state.filters.globalQuery;
    const params = { ...common, q: effectiveQuery, limit: PAGE_SIZE, offset };

    state.districtPagination.loading = true;
    const loadMoreBtn = document.getElementById("loadMoreDistrictBtn");
    if (!reset && loadMoreBtn) loadMoreBtn.textContent = "Loading…";

    try {
      const res = await apiGet(`/api/districts/${dId}/news`, params);
      if (state.selectedDistrictId !== dId) return;

      if (reset) {
        state.districtNews = res.items;
        document.getElementById("districtPanelScroll").scrollTop = 0;
        renderDistrictCategoryBreakdown(res.category_breakdown || []);
      } else {
        const existingIds = new Set(state.districtNews.map((n) => n.id));
        res.items.forEach((item) => {
          if (!existingIds.has(item.id)) state.districtNews.push(item);
        });
      }

      state.districtPagination = {
        total: res.total,
        offset: offset + res.items.length,
        hasMore: Boolean(res.has_more),
        loading: false,
        query: effectiveQuery,
      };

      if (reset && res.weather) {
        state.weatherByDistrict.set(dId, res.weather);
        renderPanelWeatherBadge(res.weather);
        applyWeatherTheme(res.weather, res.district.name);
        const layer = layerByDistrictId.get(dId);
        if (layer) updateLayerTooltip(layer, dId);
      }

      renderDistrictNewsList(res.district, state.districtNews, res.total, effectiveQuery);
      updateMapStatsPill();

      if (reset && Array.isArray(res.pins)) {
        renderPins(res.pins);
      }

      if (state.selectedNewsId !== null) {
        scrollAndHighlightCard(state.selectedNewsId);
      }
    } catch (err) {
      console.error(err);
      state.districtPagination.loading = false;
      showToast("Failed to load district news.");
    } finally {
      if (loadMoreBtn) loadMoreBtn.textContent = "Load more articles";
    }
  }

  function renderPanelWeatherBadge(w) {
    const iconEl = document.getElementById("panelWeatherIcon");
    const tempEl = document.getElementById("panelWeatherTemp");
    const condEl = document.getElementById("panelWeatherCondition");

    if (!w || w.unavailable) {
      iconEl.innerHTML = weatherSvg("unavailable", 20);
      tempEl.textContent = "";
      condEl.innerHTML = `<span class="weather-unavail-note">Weather unavailable</span>`;
      return;
    }

    iconEl.innerHTML = weatherSvg(w.icon, 20);
    tempEl.textContent = `${w.temperature}°C`;
    const nightTag = w.is_day ? "Day" : "Night";
    condEl.textContent = `${w.condition} · ${nightTag}`;
  }

  function renderDistrictNewsList(district, items, total, query) {
    const countEl = document.getElementById("districtResultCount");
    const listEl = document.getElementById("districtNewsList");
    const loadMoreWrap = document.getElementById("districtLoadMoreWrap");
    const noun = total === 1 ? "result" : "results";
    countEl.textContent = `${total} ${noun} in ${district.name}`;

    if (!items.length) {
      loadMoreWrap.classList.add("hidden");
      if (state.filters.districtQuery) {
        listEl.innerHTML = `
          <div class="empty-state">
            <h4>No matching articles in ${escHtml(district.name)}</h4>
            <p>Nothing matched <strong>"${escHtml(state.filters.districtQuery)}"</strong> with the active filters.</p>
            <button type="button" class="btn btn-accent btn-sm" id="emptyClearDistrictSearchBtn">Clear search</button>
          </div>
        `;
        document.getElementById("emptyClearDistrictSearchBtn").addEventListener("click", clearDistrictSearch);
      } else {
        listEl.innerHTML = `
          <div class="empty-state">
            <h4>No news in ${escHtml(district.name)} for these filters</h4>
            <p>Try widening the date range, adjusting category or Food-only filters, or clearing filters to explore more articles.</p>
            <button type="button" class="btn btn-outline btn-sm" id="emptyClearAllFiltersBtn">Clear filters</button>
          </div>
        `;
        document.getElementById("emptyClearAllFiltersBtn").addEventListener("click", clearAllFilters);
      }
      return;
    }

    listEl.innerHTML = items
      .map((item) => {
        const hlTerms =
          item.matched_terms && item.matched_terms.length
            ? item.matched_terms
            : query
            ? query.split(/\s+/)
            : [];
        const isHighlighted = state.selectedNewsId === item.id;
        const newBadge = item.is_new ? `<span class="badge-new">New</span>` : "";
        const sampleBadge = item.is_sample ? `<span class="badge-sample">Sample</span>` : "";
        const approxBadge =
          item.location_accuracy === "state_wide"
            ? `<span class="approx-loc-note" style="background:var(--accent-soft);color:var(--accent-soft-text)">State-wide</span>`
            : item.location_accuracy === "district_center"
            ? `<span class="approx-loc-note">Approximate location</span>`
            : "";

        const secondaryTagsHtml = (item.tags || [])
          .map(
            (t) =>
              `<span class="secondary-tag"><span class="secondary-tag-dot" style="background:${escHtml(t.color)}"></span>${highlightText(t.name, hlTerms)}</span>`
          )
          .join("");

        const actionHtml = item.is_sample
          ? `<span class="sample-no-link" title="Demo sample entry">Sample article (no real link)</span>`
          : `<a href="${escHtml(item.article_url)}" target="_blank" rel="noopener noreferrer" class="read-article-btn" data-action="read-full" data-news-id="${item.id}">Read full article &#8599;</a>`;

        const fallbackBannerHtml = `
          <div class="news-card-fallback-media" style="background:linear-gradient(135deg, ${escHtml(item.category_color)} 0%, #0f172a 140%)">
            <div class="fb-icon">${categorySvg(item.category_icon, 20)}</div>
            <div class="fb-label">${escHtml(item.place_name || item.district_name)}</div>
            <div class="fb-sub">${escHtml(item.category_name)}${item.is_sample ? " · Sample illustration" : ""}</div>
          </div>
        `;

        const mediaHtml = item.image_url
          ? `
            <div class="news-card-media" data-action="open-card" data-news-id="${item.id}">
              <img
                src="${escHtml(item.image_url)}"
                alt="${escHtml(item.title)}"
                class="news-card-img"
                loading="lazy"
                referrerpolicy="no-referrer"
              />
              <div class="news-card-fallback-media hidden" style="background:linear-gradient(135deg, ${escHtml(item.category_color)} 0%, #0f172a 140%)">
                <div class="fb-icon">${categorySvg(item.category_icon, 20)}</div>
                <div class="fb-label">${escHtml(item.place_name || item.district_name)}</div>
                <div class="fb-sub">${escHtml(item.category_name)}</div>
              </div>
              <span class="news-card-media-caption">${escHtml(item.source_name)}</span>
            </div>
          `
          : `
            <div class="news-card-media" data-action="open-card" data-news-id="${item.id}">
              ${fallbackBannerHtml}
            </div>
          `;

        return `
          <article class="news-card ${isHighlighted ? "highlighted" : ""}" data-news-id="${item.id}">
            ${mediaHtml}
            <div class="news-card-top">
              <div class="card-tags-row">
                <span class="cat-tag" style="background:${escHtml(item.category_color)}">${categorySvg(item.category_icon, 11)} ${highlightText(item.category_name, hlTerms)}</span>
                ${secondaryTagsHtml}
                ${newBadge}
                ${sampleBadge}
              </div>
              <span class="news-card-date">${formatDate(item.published_date)}</span>
              <span class="views-badge" data-views-for="${item.id}">${item.view_count} views</span>
            </div>
            <h4 class="news-card-title" data-action="open-card" data-news-id="${item.id}">
              ${highlightText(item.title, hlTerms)}
            </h4>
            <div class="loc-row-wrap">
              <button type="button" class="news-card-loc" data-action="zoom-pin" data-lat="${item.latitude}" data-lon="${item.longitude}" data-news-id="${item.id}" title="Zoom map to pin">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/></svg>
                <span>${highlightText(item.place_name, hlTerms)}</span>
              </button>
              ${approxBadge}
            </div>
            <p class="news-card-summary">${highlightText(item.summary, hlTerms)}</p>
            <div class="news-card-footer">
              <span class="news-source">${escHtml(item.source_name)}</span>
              <div style="display:flex;align-items:center;gap:6px">
                <button type="button" class="bookmark-btn ${isBookmarked(item.id) ? "saved" : ""}" data-bookmark-btn="${item.id}" title="Bookmark article for research">${isBookmarked(item.id) ? "&#9733;" : "&#9734;"}</button>
                ${actionHtml}
              </div>
            </div>
          </article>
        `;
      })
      .join("");

    loadMoreWrap.classList.toggle("hidden", !state.districtPagination.hasMore);

    // Graceful fallback if a remote news image blocks hotlinking or fails to load
    listEl.querySelectorAll(".news-card-img").forEach((img) => {
      img.addEventListener("error", () => {
        img.classList.add("hidden");
        const fb = img.nextElementSibling;
        if (fb && fb.classList.contains("news-card-fallback-media")) {
          fb.classList.remove("hidden");
        }
      });
    });

    listEl.querySelectorAll('[data-action="open-card"]').forEach((el) => {
      el.addEventListener("click", () => {
        const nid = Number(el.dataset.newsId);
        const item = state.districtNews.find((n) => n.id === nid);
        if (item) {
          focusNewsItem(item.id, item.district_id, item.latitude, item.longitude, { openCard: true });
        }
      });
    });

    listEl.querySelectorAll('[data-action="zoom-pin"]').forEach((el) => {
      el.addEventListener("click", () => {
        const nid = Number(el.dataset.newsId);
        const lat = Number(el.dataset.lat);
        const lon = Number(el.dataset.lon);
        state.selectedNewsId = nid;
        map.flyTo([lat, lon], 14, { duration: 0.7 });
        const marker = pinByNewsId.get(nid);
        if (marker && pinsCluster) {
          pinsCluster.zoomToShowLayer(marker, () => marker.openTooltip());
        }
        scrollAndHighlightCard(nid);
      });
    });

    listEl.querySelectorAll('[data-action="read-full"]').forEach((el) => {
      el.addEventListener("click", () => {
        recordView(Number(el.dataset.newsId));
      });
    });

    listEl.querySelectorAll("[data-bookmark-btn]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nid = Number(btn.dataset.bookmarkBtn);
        const item = state.districtNews.find((n) => n.id === nid);
        if (item) toggleBookmark(item);
      });
    });
  }

  function scrollAndHighlightCard(newsId) {
    document.querySelectorAll(".news-card.highlighted").forEach((el) => el.classList.remove("highlighted"));
    const card = document.querySelector(`.news-card[data-news-id="${newsId}"]`);
    if (card) {
      card.classList.add("highlighted");
      card.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  async function loadDistrictTrending(districtId) {
    const contentEl = document.getElementById("districtTrendingContent");
    const statusEl = document.getElementById("districtTrendingStatus");
    contentEl.innerHTML = `<div class="skeleton-row">Loading district trends…</div>`;
    try {
      const data = await apiGet("/api/trending", {
        scope: "district",
        district_id: districtId,
        window: "7d",
        ...getCommonFilterParams(),
      });
      if (state.selectedDistrictId !== districtId) return;

      if (!data.has_enough_activity && (!data.popular_searches || !data.popular_searches.length)) {
        statusEl.textContent = "Low activity";
        contentEl.innerHTML = `<div class="empty-mini">Not enough activity yet in this district.</div>`;
        return;
      }

      statusEl.textContent = data.has_enough_activity ? "Last 7d" : "Newest";
      const topItems = (data.most_read || []).slice(0, 3);
      const topSearches = (data.popular_searches || []).slice(0, 4);

      let html = "";
      if (!data.has_enough_activity) {
        html += `<div class="empty-mini" style="padding:0 0 4px">Not enough activity yet — showing newest:</div>`;
      }
      topItems.forEach((item) => {
        html += `
          <div class="dt-row" data-dt-news="${item.id}">
            <span class="dt-row-title">${escHtml(item.title)}</span>
            <span class="views-badge">${item.window_views} views</span>
          </div>
        `;
      });
      if (topSearches.length) {
        html +=
          `<div class="popular-searches-list" style="margin-top:4px">` +
          topSearches
            .map(
              (s) =>
                `<button type="button" class="search-pill" data-dt-search="${escHtml(s.keyword)}"><span class="search-pill-kw">${escHtml(s.keyword)}</span><span class="search-pill-cnt">${s.count}</span></button>`
            )
            .join("") +
          `</div>`;
      }
      contentEl.innerHTML = html || `<div class="empty-mini">Not enough activity yet.</div>`;

      contentEl.querySelectorAll("[data-dt-news]").forEach((row) => {
        row.addEventListener("click", () => {
          const nid = Number(row.dataset.dtNews);
          const item = topItems.find((x) => x.id === nid);
          if (item) {
            focusNewsItem(item.id, item.district_id, item.latitude, item.longitude, { openCard: true });
          }
        });
      });

      contentEl.querySelectorAll("[data-dt-search]").forEach((btn) => {
        btn.addEventListener("click", () => {
          runDistrictSearchQuery(btn.dataset.dtSearch, true);
        });
      });
    } catch (_err) {
      contentEl.innerHTML = `<div class="empty-mini">Could not load district trends.</div>`;
    }
  }

  // --------------------------------------------------------------------------
  // Trending Now Sidebar (4 Sections)
  // --------------------------------------------------------------------------
  function setTrendingScope(scope) {
    if (scope === "district" && state.selectedDistrictId === null && state.selectedStateName === null) {
      showToast(state.mapLevel === "state" ? "Click a state (Negeri) on the map first." : "Click a district on the map first.");
      return;
    }
    state.trending.scope = scope;
    document.querySelectorAll(".scope-toggle .seg-btn").forEach((b) => {
      const active = b.dataset.scope === scope;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", String(active));
    });
    loadTrendingSidebar();
  }

  async function loadTrendingSidebar() {
    const params = {
      window: state.trending.window,
      scope: state.trending.scope,
      ...getCommonFilterParams(),
      q: state.filters.globalQuery,
    };
    if (state.trending.scope === "district") {
      if (state.selectedDistrictId !== null) {
        params.scope = "district";
        params.district_id = state.selectedDistrictId;
      } else if (state.selectedStateName !== null) {
        params.scope = "state";
        params.state = state.selectedStateName;
      } else {
        params.scope = "all";
      }
    }

    try {
      const data = await apiGet("/api/trending", params);
      state.trending.data = data;
      renderTrendingSidebar(data);
    } catch (err) {
      console.error("Trending load failed:", err);
    }
  }

  function renderTrendingSidebar(data) {
    const updatedEl = document.getElementById("trendingUpdatedText");
    const nowLabel = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    updatedEl.textContent = `Updated ${nowLabel} · live 30s sync`;

    const fallbackNote = document.getElementById("mostReadFallbackNote");
    fallbackNote.classList.toggle("hidden", Boolean(data.has_enough_activity));

    const mostReadList = document.getElementById("mostReadList");
    if (!data.most_read || !data.most_read.length) {
      mostReadList.innerHTML = `<li class="empty-mini">No matching articles for the current filters.</li>`;
    } else {
      mostReadList.innerHTML = data.most_read
        .map(
          (item, idx) => `
          <li class="trending-item" data-trend-news="${item.id}" data-trend-district="${item.district_id ?? ""}" data-trend-state="${escHtml(item.state || "")}" data-lat="${item.latitude}" data-lon="${item.longitude}">
            <span class="trending-rank">${idx + 1}</span>
            ${
              item.image_url
                ? `<img src="${escHtml(item.image_url)}" alt="" class="trending-thumb" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.display='none'" />`
                : ""
            }
            <div class="trending-body">
              <p class="trending-title">${escHtml(item.title)}</p>
              <div class="trending-meta">
                <span class="cat-tag" style="background:${escHtml(item.category_color)}">${categorySvg(item.category_icon, 10)} ${escHtml(item.category_name)}</span>
                <span>${escHtml(item.district_name)}</span>
                <span class="views-badge">${data.has_enough_activity ? `${item.window_views} views` : formatDate(item.published_date)}</span>
              </div>
            </div>
          </li>
        `
        )
        .join("");

      mostReadList.querySelectorAll(".trending-item").forEach((el) => {
        el.addEventListener("click", () => {
          closeMobileTrendingDrawer();
          focusNewsItem(
            Number(el.dataset.trendNews),
            el.dataset.trendDistrict ? Number(el.dataset.trendDistrict) : null,
            Number(el.dataset.lat),
            Number(el.dataset.lon),
            { openCard: true, stateName: el.dataset.trendState || null }
          );
        });
      });
    }

    const popEl = document.getElementById("popularSearchesList");
    if (!data.popular_searches || !data.popular_searches.length) {
      popEl.innerHTML = `<div class="empty-mini">Not enough activity yet.</div>`;
    } else {
      popEl.innerHTML = data.popular_searches
        .map(
          (s) => `
          <button type="button" class="search-pill" data-pop-kw="${escHtml(s.keyword)}" data-pop-did="${s.district_id ?? ""}">
            <span class="search-pill-kw">${escHtml(s.keyword)}</span>
            <span class="search-pill-loc">${escHtml(s.district_name || "All Malaysia")}</span>
            <span class="search-pill-cnt">${s.count}</span>
          </button>
        `
        )
        .join("");

      popEl.querySelectorAll(".search-pill").forEach((btn) => {
        btn.addEventListener("click", () => {
          closeMobileTrendingDrawer();
          const kw = btn.dataset.popKw;
          const did = btn.dataset.popDid ? Number(btn.dataset.popDid) : null;
          runPopularSearch(kw, did);
        });
      });
    }

    const risingEl = document.getElementById("risingList");
    if (!data.rising || !data.rising.length) {
      risingEl.innerHTML = `<li class="empty-mini">Not enough activity yet to compute rising trends.</li>`;
    } else {
      risingEl.innerHTML = data.rising
        .map((r) => {
          if (r.type === "news") {
            return `
              <li class="rising-item" data-rise-type="news" data-id="${r.id}" data-did="${r.district_id}" data-lat="${r.latitude}" data-lon="${r.longitude}">
                <div class="rising-info">
                  <div class="rising-label">${escHtml(r.title)}</div>
                  <div class="rising-sub">${escHtml(r.district_name)} · ${escHtml(r.category_name)}</div>
                </div>
                <span class="rising-badge">&#9650; ${escHtml(r.badge)}</span>
              </li>
            `;
          }
          return `
            <li class="rising-item" data-rise-type="search" data-kw="${escHtml(r.keyword)}" data-did="${r.district_id ?? ""}">
              <div class="rising-info">
                <div class="rising-label">Search: "${escHtml(r.keyword)}"</div>
                <div class="rising-sub">${escHtml(r.district_name || "All Malaysia")} · ${r.current_count} searches</div>
              </div>
              <span class="rising-badge">&#9650; ${escHtml(r.badge)}</span>
            </li>
          `;
        })
        .join("");

      risingEl.querySelectorAll(".rising-item").forEach((el) => {
        el.addEventListener("click", () => {
          closeMobileTrendingDrawer();
          if (el.dataset.riseType === "news") {
            focusNewsItem(
              Number(el.dataset.id),
              Number(el.dataset.did),
              Number(el.dataset.lat),
              Number(el.dataset.lon),
              { openCard: true }
            );
          } else {
            const did = el.dataset.did ? Number(el.dataset.did) : null;
            runPopularSearch(el.dataset.kw, did);
          }
        });
      });
    }

    const latestEl = document.getElementById("latestUpdatesList");
    const latest = data.latest_updates || [];
    if (!latest.length) {
      latestEl.innerHTML = `<li class="empty-mini">No new articles added in the last 24 hours for these filters.</li>`;
    } else {
      latestEl.innerHTML = latest
        .map(
          (item) => `
          <li class="latest-item" data-latest-id="${item.id}" data-latest-did="${item.district_id}" data-lat="${item.latitude}" data-lon="${item.longitude}">
            <div class="latest-row-flex">
              ${
                item.image_url
                  ? `<img src="${escHtml(item.image_url)}" alt="" class="trending-thumb" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.display='none'" />`
                  : ""
              }
              <div class="latest-row-body">
                <div class="latest-top">
                  <span><strong>${escHtml(item.district_name)}</strong> · ${escHtml(item.category_name)}</span>
                  <span class="latest-time">${formatRelativeTime(item.created_at)}</span>
                </div>
                <p class="latest-title">${escHtml(item.title)}</p>
              </div>
            </div>
          </li>
        `
        )
        .join("");

      latestEl.querySelectorAll(".latest-item").forEach((el) => {
        el.addEventListener("click", () => {
          closeMobileTrendingDrawer();
          focusNewsItem(
            Number(el.dataset.latestId),
            Number(el.dataset.latestDid),
            Number(el.dataset.lat),
            Number(el.dataset.lon),
            { openCard: true }
          );
        });
      });
    }
  }

  // --------------------------------------------------------------------------
  // Grouped Category Filter UI (3 Groups + Select All + Primary Only + Food Only)
  // --------------------------------------------------------------------------
  function renderGroupedCategoryPopover() {
    const grid = document.getElementById("categoryGroupsGrid");
    grid.innerHTML = state.groups
      .map((grp) => {
        const groupCats = state.categories.filter((c) => c.group_id === grp.id);
        const allSelected =
          groupCats.length > 0 && groupCats.every((c) => state.filters.categories.has(c.id));

        return `
          <div class="cat-group-col">
            <div class="cat-group-head">
              <h4>${escHtml(grp.name)}</h4>
              <button type="button" class="link-btn" data-group-select="${grp.id}">
                ${allSelected ? "Deselect all" : "Select all"}
              </button>
            </div>
            <div class="cat-group-list">
              ${groupCats
                .map((c) => {
                  const active = state.filters.categories.has(c.id);
                  const styleAttr = active ? `background:${escHtml(c.color)};` : "";
                  return `
                    <button
                      type="button"
                      class="cat-option-btn ${active ? "active" : ""}"
                      data-cat-id="${c.id}"
                      style="${styleAttr}"
                      title="${escHtml(c.description)}"
                    >
                      <span class="cat-opt-icon" style="background:${escHtml(c.color)}">${categorySvg(c.icon, 12)}</span>
                      <span class="cat-opt-name">${escHtml(c.name)}</span>
                      <span class="cat-opt-cnt">${c.count ?? ""}</span>
                    </button>
                  `;
                })
                .join("")}
            </div>
          </div>
        `;
      })
      .join("");

    grid.querySelectorAll(".cat-option-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const cid = Number(btn.dataset.catId);
        state.filters.foodOnly = false;
        syncFoodOnlyButton();
        if (state.filters.categories.has(cid)) {
          state.filters.categories.delete(cid);
        } else {
          state.filters.categories.add(cid);
        }
        renderGroupedCategoryPopover();
        renderActiveCategorySummary();
        refreshAllViews();
      });
    });

    grid.querySelectorAll("[data-group-select]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const gid = Number(btn.dataset.groupSelect);
        const groupCats = state.categories.filter((c) => c.group_id === gid);
        const allSelected = groupCats.every((c) => state.filters.categories.has(c.id));
        state.filters.foodOnly = false;
        syncFoodOnlyButton();
        if (allSelected) {
          groupCats.forEach((c) => state.filters.categories.delete(c.id));
        } else {
          groupCats.forEach((c) => state.filters.categories.add(c.id));
        }
        renderGroupedCategoryPopover();
        renderActiveCategorySummary();
        refreshAllViews();
      });
    });

    renderActiveCategorySummary();
  }

  function renderActiveCategorySummary() {
    const labelEl = document.getElementById("categoryDropdownLabel");
    const summaryEl = document.getElementById("activeCatSummary");
    const count = state.filters.categories.size;

    if (count === 0) {
      labelEl.textContent = `Categories (All ${state.categories.length || 14})`;
      summaryEl.innerHTML = "";
    } else {
      const modeSuffix = state.filters.primaryOnly ? " · primary" : "";
      labelEl.textContent = `Categories (${count} selected${modeSuffix})`;
      const selectedCats = Array.from(state.filters.categories)
        .map((id) => state.categoryById.get(id))
        .filter(Boolean);
      summaryEl.innerHTML =
        selectedCats
          .slice(0, 3)
          .map(
            (c) =>
              `<span class="mini-cat-pill" style="background:${escHtml(c.color)}">${categorySvg(c.icon, 10)} ${escHtml(c.name.split(" / ")[0])}</span>`
          )
          .join("") +
        (selectedCats.length > 3
          ? `<span class="tiny-pill">+${selectedCats.length - 3} more</span>`
          : "");
    }
  }

  function syncFoodOnlyButton() {
    const btn = document.getElementById("foodOnlyToggleBtn");
    btn.classList.toggle("active", state.filters.foodOnly);
    btn.setAttribute("aria-pressed", String(state.filters.foodOnly));
  }

  // --------------------------------------------------------------------------
  // Cross-Component Actions
  // --------------------------------------------------------------------------
  async function focusNewsItem(newsId, districtId, lat, lon, options = {}) {
    state.selectedNewsId = newsId;
    const validDistId = districtId && !Number.isNaN(Number(districtId)) ? Number(districtId) : null;
    const dObj = validDistId ? state.districtById.get(validDistId) : null;
    const targetState = options.stateName || (dObj && dObj.state) || null;

    if (!validDistId && targetState) {
      // State-wide news item (no single district) -> open in States (Negeri) view
      await selectState(targetState, {
        zoomToState: false,
        targetNewsId: newsId,
        preserveSearch: false,
      });
    } else if (state.mapLevel === "state" && targetState) {
      if (state.selectedStateName !== targetState) {
        await selectState(targetState, {
          zoomToState: false,
          targetNewsId: newsId,
          preserveSearch: false,
        });
      }
    } else if (validDistId) {
      await selectDistrict(validDistId, {
        zoomToDistrict: false,
        targetNewsId: newsId,
        preserveDistrictSearch: false,
      });
    }
    if (map && lat && lon) {
      map.flyTo([lat, lon], 14, { duration: 0.75 });
    }
    const marker = pinByNewsId.get(newsId);
    if (marker && pinsCluster) {
      pinsCluster.zoomToShowLayer(marker, () => marker.openTooltip());
    }
    scrollAndHighlightCard(newsId);

    if (options.openCard && !state.openedCardsThisSession.has(newsId)) {
      state.openedCardsThisSession.add(newsId);
      recordView(newsId);
    }
  }

  async function recordView(newsId) {
    try {
      const res = await apiPost("/api/views", { news_id: newsId });
      document.querySelectorAll(`[data-views-for="${newsId}"]`).forEach((el) => {
        el.textContent = `${res.view_count} views`;
      });
      const inDist = state.districtNews.find((n) => n.id === newsId);
      if (inDist) inDist.view_count = res.view_count;
      loadTrendingSidebar();
      if (state.selectedDistrictId !== null) {
        loadDistrictTrending(state.selectedDistrictId);
      } else if (state.selectedStateName !== null) {
        loadStateTrending(state.selectedStateName);
      }
    } catch (_err) {}
  }

  async function recordSearch(keyword, districtId) {
    const clean = (keyword || "").trim();
    if (clean.length < 2) return;
    try {
      await apiPost("/api/searches", { keyword: clean, district_id: districtId });
      loadTrendingSidebar();
      if (districtId !== null && state.selectedDistrictId === districtId) {
        loadDistrictTrending(districtId);
      }
    } catch (_err) {}
  }

  async function runPopularSearch(keyword, districtId) {
    if (districtId !== null) {
      await selectDistrict(districtId, {
        zoomToDistrict: true,
        districtQuery: keyword,
        preserveDistrictSearch: false,
      });
      document.getElementById("districtSearchInput").value = keyword;
      state.filters.districtQuery = keyword;
      syncDistrictSearchClearButtons();
      await loadSelectedDistrictNews(true);
      recordSearch(keyword, districtId);
    } else {
      state.filters.globalQuery = keyword;
      document.getElementById("globalSearchInput").value = keyword;
      document.getElementById("clearGlobalSearchBtn").classList.remove("hidden");
      await refreshAllViews();
      recordSearch(keyword, null);
    }
  }

  function runDistrictSearchQuery(query, logImmediately = false) {
    state.filters.districtQuery = query;
    document.getElementById("districtSearchInput").value = query;
    syncDistrictSearchClearButtons();
    if (state.selectedStateName !== null && state.selectedDistrictId === null) {
      loadSelectedStateNews(true);
    } else {
      loadSelectedDistrictNews(true);
    }
    if (logImmediately && state.selectedDistrictId !== null) {
      recordSearch(query, state.selectedDistrictId);
    }
  }

  function clearDistrictSearch() {
    state.filters.districtQuery = "";
    document.getElementById("districtSearchInput").value = "";
    syncDistrictSearchClearButtons();
    if (state.selectedStateName !== null && state.selectedDistrictId === null) {
      loadSelectedStateNews(true);
    } else {
      loadSelectedDistrictNews(true);
    }
  }

  function syncDistrictSearchClearButtons() {
    const hasVal = state.filters.districtQuery.trim().length > 0;
    document.getElementById("clearDistrictSearchBtn").classList.toggle("hidden", !hasVal);
    document.getElementById("districtClearSearchTextBtn").classList.toggle("hidden", !hasVal);
  }

  function clearAllFilters() {
    const hadStateFilter = Boolean(state.filters.stateFilter);
    state.filters.categories.clear();
    state.filters.primaryOnly = false;
    state.filters.foodOnly = false;
    state.filters.stateFilter = "";
    state.filters.sourceType = "all";
    state.filters.dateFrom = state.dateBounds.min;
    state.filters.dateTo = state.dateBounds.max;
    state.filters.sort = "newest";
    state.filters.globalQuery = "";
    state.filters.districtQuery = "";

    document.getElementById("primaryOnlyCheckbox").checked = false;
    syncFoodOnlyButton();
    document.getElementById("stateFilterSelect").value = "";
    document.getElementById("sourceTypeSelect").value = "all";
    document.getElementById("globalSearchInput").value = "";
    document.getElementById("clearGlobalSearchBtn").classList.add("hidden");
    document.getElementById("districtSearchInput").value = "";
    syncDistrictSearchClearButtons();
    document.getElementById("datePresetSelect").value = "all";
    document.getElementById("customDateGroup").classList.add("hidden");
    document.getElementById("dateFromInput").value = state.dateBounds.min;
    document.getElementById("dateToInput").value = state.dateBounds.max;
    document.getElementById("sortSelect").value = "newest";

    renderGroupedCategoryPopover();
    if (hadStateFilter) {
      renderGeoJSON();
      renderPlaceMarkers(state.allPlaces);
      if (map) map.fitBounds(REGION_BOUNDS.all, { padding: [24, 24], animate: true });
    }
    syncUrlFromState();
    refreshAllViews();
    showToast("Filters cleared");
  }

  // --------------------------------------------------------------------------
  // Controls & Event Binding
  // --------------------------------------------------------------------------
  function bindControls() {
    document.getElementById("foodToggleIcon").innerHTML = categorySvg("utensils", 13);

    document.getElementById("toastCloseBtn").addEventListener("click", () => {
      document.getElementById("toastEl").classList.add("hidden");
    });

    // Category grouped popover toggle
    const catBtn = document.getElementById("categoryDropdownBtn");
    const catPop = document.getElementById("categoryPopover");
    const toggleCatPop = (force) => {
      const open = force !== undefined ? force : catPop.classList.contains("hidden");
      catPop.classList.toggle("hidden", !open);
      catBtn.setAttribute("aria-expanded", String(open));
    };
    catBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleCatPop();
    });
    document.getElementById("closeCategoryPopBtn").addEventListener("click", () => toggleCatPop(false));
    document.getElementById("clearCategoriesInPopBtn").addEventListener("click", () => {
      state.filters.categories.clear();
      state.filters.primaryOnly = false;
      document.getElementById("primaryOnlyCheckbox").checked = false;
      renderGroupedCategoryPopover();
      refreshAllViews();
    });
    document.addEventListener("click", (e) => {
      if (!catPop.classList.contains("hidden") && !catPop.contains(e.target) && !catBtn.contains(e.target)) {
        toggleCatPop(false);
      }
    });

    // Primary category only checkbox
    document.getElementById("primaryOnlyCheckbox").addEventListener("change", (e) => {
      state.filters.primaryOnly = e.target.checked;
      renderActiveCategorySummary();
      refreshAllViews();
    });

    // Quick toggle: Food only
    document.getElementById("foodOnlyToggleBtn").addEventListener("click", () => {
      state.filters.foodOnly = !state.filters.foodOnly;
      if (state.filters.foodOnly) {
        state.filters.categories.clear();
        renderGroupedCategoryPopover();
      }
      syncFoodOnlyButton();
      refreshAllViews();
    });

    // Expandable 13-category legend panel
    const legendBtn = document.getElementById("toggleCategoryLegendBtn");
    const legendPanel = document.getElementById("categoryLegendPanel");
    legendBtn.addEventListener("click", () => {
      const isHidden = legendPanel.classList.toggle("hidden");
      legendBtn.setAttribute("aria-expanded", String(!isHidden));
    });
    document.getElementById("closeLegendPanelBtn").addEventListener("click", () => {
      legendPanel.classList.add("hidden");
      legendBtn.setAttribute("aria-expanded", "false");
    });

    // State (Negeri) isolation filter
    document.getElementById("stateFilterSelect").addEventListener("change", (e) => {
      applyStateFilter(e.target.value, { zoomToFit: true });
    });

    // Source type filter
    document.getElementById("sourceTypeSelect").addEventListener("change", (e) => {
      state.filters.sourceType = e.target.value;
      refreshAllViews();
    });

    // Global search
    const globalInput = document.getElementById("globalSearchInput");
    const clearGlobalBtn = document.getElementById("clearGlobalSearchBtn");

    globalInput.addEventListener("input", () => {
      const val = globalInput.value;
      state.filters.globalQuery = val;
      clearGlobalBtn.classList.toggle("hidden", !val.trim());
      clearTimeout(globalSearchDebounce);
      globalSearchDebounce = setTimeout(() => refreshAllViews(), 180);
      clearTimeout(globalLogDebounce);
      if (val.trim().length >= 2) {
        globalLogDebounce = setTimeout(() => recordSearch(val.trim(), null), 850);
      }
    });

    globalInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && globalInput.value.trim().length >= 2) {
        clearTimeout(globalLogDebounce);
        recordSearch(globalInput.value.trim(), null);
      }
    });

    clearGlobalBtn.addEventListener("click", () => {
      globalInput.value = "";
      state.filters.globalQuery = "";
      clearGlobalBtn.classList.add("hidden");
      refreshAllViews();
    });

    // District / State search
    const distInput = document.getElementById("districtSearchInput");
    distInput.addEventListener("input", () => {
      const val = distInput.value;
      state.filters.districtQuery = val;
      syncDistrictSearchClearButtons();
      clearTimeout(districtSearchDebounce);
      districtSearchDebounce = setTimeout(() => {
        if (state.selectedStateName !== null && state.selectedDistrictId === null) {
          loadSelectedStateNews(true);
        } else {
          loadSelectedDistrictNews(true);
        }
      }, 160);
      clearTimeout(districtLogDebounce);
      if (val.trim().length >= 2 && state.selectedDistrictId !== null) {
        const targetDistrict = state.selectedDistrictId;
        districtLogDebounce = setTimeout(() => recordSearch(val.trim(), targetDistrict), 800);
      }
    });

    distInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && distInput.value.trim().length >= 2 && state.selectedDistrictId !== null) {
        clearTimeout(districtLogDebounce);
        recordSearch(distInput.value.trim(), state.selectedDistrictId);
      }
    });

    document.getElementById("clearDistrictSearchBtn").addEventListener("click", clearDistrictSearch);
    document.getElementById("districtClearSearchTextBtn").addEventListener("click", clearDistrictSearch);

    // Infinite scroll / Load More inside District or State Panel
    const scrollBox = document.getElementById("districtPanelScroll");
    scrollBox.addEventListener("scroll", () => {
      if (
        state.districtPagination.hasMore &&
        !state.districtPagination.loading &&
        scrollBox.scrollTop + scrollBox.clientHeight >= scrollBox.scrollHeight - 120
      ) {
        if (state.selectedStateName !== null && state.selectedDistrictId === null) {
          loadSelectedStateNews(false);
        } else {
          loadSelectedDistrictNews(false);
        }
      }
    });
    document.getElementById("loadMoreDistrictBtn").addEventListener("click", () => {
      if (state.selectedStateName !== null && state.selectedDistrictId === null) {
        loadSelectedStateNews(false);
      } else {
        loadSelectedDistrictNews(false);
      }
    });

    // Date presets & custom range
    const presetSel = document.getElementById("datePresetSelect");
    const customGroup = document.getElementById("customDateGroup");
    const fromIn = document.getElementById("dateFromInput");
    const toIn = document.getElementById("dateToInput");

    presetSel.addEventListener("change", () => {
      const val = presetSel.value;
      customGroup.classList.toggle("hidden", val !== "custom");
      const maxD = new Date(state.dateBounds.max + "T00:00:00");
      const fmt = (d) => d.toISOString().slice(0, 10);

      if (val === "all") {
        state.filters.dateFrom = state.dateBounds.min;
        state.filters.dateTo = state.dateBounds.max;
      } else if (val === "30d") {
        const d30 = new Date(maxD);
        d30.setDate(d30.getDate() - 30);
        state.filters.dateFrom = fmt(d30);
        state.filters.dateTo = state.dateBounds.max;
      } else if (val === "1y") {
        const d1y = new Date(maxD);
        d1y.setFullYear(d1y.getFullYear() - 1);
        state.filters.dateFrom = fmt(d1y);
        state.filters.dateTo = state.dateBounds.max;
      } else if (val === "2024_2026") {
        state.filters.dateFrom = "2024-01-01";
        state.filters.dateTo = state.dateBounds.max;
      } else if (val === "2021_2023") {
        state.filters.dateFrom = state.dateBounds.min;
        state.filters.dateTo = "2023-12-31";
      }
      fromIn.value = state.filters.dateFrom;
      toIn.value = state.filters.dateTo;
      refreshAllViews();
    });

    const onCustomDateChange = () => {
      state.filters.dateFrom = fromIn.value || state.dateBounds.min;
      state.filters.dateTo = toIn.value || state.dateBounds.max;
      refreshAllViews();
    };
    fromIn.addEventListener("change", onCustomDateChange);
    toIn.addEventListener("change", onCustomDateChange);

    document.getElementById("sortSelect").addEventListener("change", (e) => {
      state.filters.sort = e.target.value;
      refreshAllViews();
    });

    document.getElementById("clearFiltersBtn").addEventListener("click", clearAllFilters);
    document.getElementById("closeDistrictPanelBtn").addEventListener("click", closeDistrictPanel);

    document.getElementById("sheetHandle").addEventListener("click", () => {
      document.getElementById("districtPanel").classList.toggle("expanded");
    });

    document.querySelectorAll(".scope-toggle .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => setTrendingScope(btn.dataset.scope));
    });

    document.querySelectorAll(".window-switch .win-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.trending.window = btn.dataset.window;
        document.querySelectorAll(".window-switch .win-btn").forEach((b) => {
          b.classList.toggle("active", b.dataset.window === state.trending.window);
        });
        loadTrendingSidebar();
      });
    });

    document.getElementById("mobileTrendingToggle").addEventListener("click", openMobileTrendingDrawer);
    document.getElementById("closeTrendingDrawerBtn").addEventListener("click", closeMobileTrendingDrawer);
    document.getElementById("drawerBackdrop").addEventListener("click", closeMobileTrendingDrawer);

    // State Flags teardrop pins toggle on map
    const flagsBtn = document.getElementById("toggleFlagsLayerBtn");
    if (flagsBtn) {
      flagsBtn.addEventListener("click", () => {
        state.showStateFlags = !state.showStateFlags;
        flagsBtn.classList.toggle("active", state.showStateFlags);
        flagsBtn.setAttribute("aria-pressed", String(state.showStateFlags));
        renderStateFlagPins();
      });
    }

    // Top Places layer toggle on map
    document.getElementById("togglePlacesLayerBtn").addEventListener("click", () => {
      state.showPlacesLayer = !state.showPlacesLayer;
      const btn = document.getElementById("togglePlacesLayerBtn");
      btn.classList.toggle("active", state.showPlacesLayer);
      btn.setAttribute("aria-pressed", String(state.showPlacesLayer));
      renderPlaceMarkers(state.allPlaces);
    });

    // Side panel tabs (News History vs Top Places)
    document.querySelectorAll("[data-panel-tab]").forEach((btn) => {
      btn.addEventListener("click", () => setPanelTab(btn.dataset.panelTab));
    });

    // Top Places type filter chips
    document.querySelectorAll("[data-place-type]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.placeTypeFilter = btn.dataset.placeType;
        document.querySelectorAll("[data-place-type]").forEach((b) => {
          b.classList.toggle("active", b.dataset.placeType === state.placeTypeFilter);
        });
        renderPanelPlacesList();
      });
    });

    // Researcher CSV / JSON Export buttons
    document.getElementById("exportCsvBtn").addEventListener("click", () => triggerExport("csv"));
    document.getElementById("exportJsonBtn").addEventListener("click", () => triggerExport("json"));

    // Saved Bookmarks modal
    const bmModal = document.getElementById("bookmarksModal");
    document.getElementById("openBookmarksBtn").addEventListener("click", () => {
      renderBookmarksModal();
      bmModal.classList.remove("hidden");
    });
    document.getElementById("closeBookmarksModal").addEventListener("click", () => bmModal.classList.add("hidden"));
    document.getElementById("doneBookmarksBtn").addEventListener("click", () => bmModal.classList.add("hidden"));
    bmModal.addEventListener("click", (e) => {
      if (e.target === bmModal) bmModal.classList.add("hidden");
    });
    document.getElementById("clearAllBookmarksBtn").addEventListener("click", () => {
      state.bookmarks = [];
      saveBookmarks();
      renderBookmarksModal();
      showToast("Cleared all saved bookmarks");
    });

    bindAddNewsModal();
  }

  function openMobileTrendingDrawer() {
    document.getElementById("trendingSidebar").classList.add("open");
    document.getElementById("drawerBackdrop").classList.remove("hidden");
  }

  function closeMobileTrendingDrawer() {
    document.getElementById("trendingSidebar").classList.remove("open");
    document.getElementById("drawerBackdrop").classList.add("hidden");
  }

  function bindAddNewsModal() {
    const modal = document.getElementById("addNewsModal");
    const form = document.getElementById("addNewsForm");
    const alertBox = document.getElementById("addNewsAlert");
    const distSel = document.getElementById("addNewsDistrictSelect");
    const latIn = document.getElementById("addNewsLat");
    const lonIn = document.getElementById("addNewsLon");

    const openModal = () => {
      alertBox.classList.add("hidden");
      if (state.selectedDistrictId !== null) {
        distSel.value = String(state.selectedDistrictId);
        const d = state.districtById.get(state.selectedDistrictId);
        if (d) {
          latIn.value = d.latitude.toFixed(4);
          lonIn.value = d.longitude.toFixed(4);
        }
      }
      modal.classList.remove("hidden");
    };

    const closeModal = () => modal.classList.add("hidden");

    document.getElementById("openAddNewsBtn").addEventListener("click", openModal);
    document.getElementById("closeAddNewsModal").addEventListener("click", closeModal);
    document.getElementById("cancelAddNewsBtn").addEventListener("click", closeModal);
    modal.addEventListener("click", (e) => {
      if (e.target === modal) closeModal();
    });

    distSel.addEventListener("change", () => {
      if (!distSel.value) {
        latIn.value = "";
        lonIn.value = "";
        return;
      }
      const d = state.districtById.get(Number(distSel.value));
      if (d) {
        latIn.value = d.latitude.toFixed(4);
        lonIn.value = d.longitude.toFixed(4);
      }
    });

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      alertBox.classList.add("hidden");
      const fd = new FormData(form);
      const payload = Object.fromEntries(fd.entries());
      payload.primary_category_id = Number(payload.primary_category_id);
      const secTags = [];
      if (payload.secondary_tag_1) secTags.push(Number(payload.secondary_tag_1));
      if (payload.secondary_tag_2) secTags.push(Number(payload.secondary_tag_2));
      delete payload.secondary_tag_1;
      delete payload.secondary_tag_2;
      payload.secondary_tag_ids = secTags;
      payload.allow_needs_location = true;

      if (payload.district_id) {
        payload.district_id = Number(payload.district_id);
        if (payload.latitude && payload.longitude) {
          payload.latitude = Number(payload.latitude);
          payload.longitude = Number(payload.longitude);
        } else {
          delete payload.latitude;
          delete payload.longitude;
        }
      } else {
        delete payload.district_id;
        delete payload.latitude;
        delete payload.longitude;
      }

      const submitBtn = document.getElementById("submitAddNewsBtn");
      submitBtn.disabled = true;
      submitBtn.textContent = "Saving…";
      try {
        const res = await apiPost("/api/news", payload);
        form.reset();
        document.getElementById("addNewsDate").value = state.dateBounds.max;
        closeModal();
        if (res.item && res.item.status === "needs_location") {
          showToast("Saved to Admin Needs-Location Queue for review.");
          const st = await apiGet("/api/import/status", { coverage: "0" });
          updateImportStatusUI(st);
        } else {
          showToast("Article published to the map!");
          await refreshAllViews();
          if (res.item) {
            focusNewsItem(res.item.id, res.item.district_id, res.item.latitude, res.item.longitude);
          }
        }
      } catch (err) {
        alertBox.textContent = err.message;
        alertBox.classList.remove("hidden");
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = "Save to Database";
      }
    });
  }

  function populateAddNewsSelects() {
    const groupedOptions = state.groups
      .map((grp) => {
        const opts = state.categories
          .filter((c) => c.group_id === grp.id)
          .map((c) => `<option value="${c.id}">${escHtml(c.name)}</option>`)
          .join("");
        return `<optgroup label="${escHtml(grp.name)}">${opts}</optgroup>`;
      })
      .join("");

    document.getElementById("addNewsCategorySelect").innerHTML = groupedOptions;
    document.getElementById("addNewsTag1Select").innerHTML = `<option value="">— None —</option>` + groupedOptions;
    document.getElementById("addNewsTag2Select").innerHTML = `<option value="">— None —</option>` + groupedOptions;

    const distSel = document.getElementById("addNewsDistrictSelect");
    distSel.innerHTML =
      `<option value="">— No location (send to review queue) —</option>` +
      state.districts
        .map((d) => `<option value="${d.id}">${escHtml(d.state)} — ${escHtml(d.name)}</option>`)
        .join("");

    if (state.districts.length) {
      distSel.value = String(state.districts[0].id);
      document.getElementById("addNewsLat").value = state.districts[0].latitude.toFixed(4);
      document.getElementById("addNewsLon").value = state.districts[0].longitude.toFixed(4);
    }
  }

  function applyRollingDateBounds(bounds) {
    if (!bounds || !bounds.min || !bounds.max) return;
    state.dateBounds = bounds;
    state.filters.dateFrom = bounds.min;
    state.filters.dateTo = bounds.max;

    const fromIn = document.getElementById("dateFromInput");
    const toIn = document.getElementById("dateToInput");
    fromIn.min = bounds.min;
    fromIn.max = bounds.max;
    fromIn.value = bounds.min;
    toIn.min = bounds.min;
    toIn.max = bounds.max;
    toIn.value = bounds.max;

    const addDate = document.getElementById("addNewsDate");
    addDate.min = bounds.min;
    addDate.max = bounds.max;
    addDate.value = bounds.max;

    document.getElementById("brandWindowSub").textContent =
      `Discover local history by district & state · ${state.categories.length || 14} categories · ${formatDate(bounds.min)} – ${formatDate(bounds.max)}`;
    document.getElementById("addNewsWindowHelp").textContent =
      `Every real article requires a valid URL and a date within the rolling 5-year window (${bounds.min} to ${bounds.max}). Leave District empty to route to the Admin review queue.`;
  }

  async function loadCurrentUserAccount() {
    try {
      const me = await apiGet("/api/auth/me");
      const chip = document.getElementById("userAccountChip");
      const nameEl = document.getElementById("userAccountName");
      const roleEl = document.getElementById("userRoleTag");
      const adminBtn = document.getElementById("adminLinkBtn");
      if (me && me.authenticated && me.user) {
        if (nameEl) nameEl.textContent = me.user.full_name || me.user.email || "User";
        const isAdmin = me.user.role === "admin" || me.is_admin;
        if (roleEl) {
          roleEl.textContent = isAdmin ? "Admin" : "User";
          roleEl.classList.toggle("admin", isAdmin);
        }
        if (chip) chip.classList.remove("hidden");
        if (adminBtn) adminBtn.classList.toggle("hidden", !isAdmin);
      }
    } catch (_err) {
      // Non-fatal UI enhancement
    }
    const signOutBtn = document.getElementById("signOutBtn");
    if (signOutBtn && !signOutBtn.dataset.bound) {
      signOutBtn.dataset.bound = "1";
      signOutBtn.addEventListener("click", async () => {
        signOutBtn.disabled = true;
        try {
          await fetch("/api/auth/logout", { method: "POST" });
        } catch (_err) {}
        window.location.href = "/login";
      });
    }
  }

  // --------------------------------------------------------------------------
  // Bootstrap
  // --------------------------------------------------------------------------
  async function init() {
    loadBookmarks();
    initWeatherFxToggle();
    initMap();
    bindControls();
    loadCurrentUserAccount();

    document.getElementById("scopeDistrictBtn").disabled = true;

    try {
      const [catRes, geoRes, statesGeoRes, distRes, statesRes, placesRes, pinsRes, statusRes] = await Promise.all([
        apiGet("/api/categories"),
        fetch("/api/geojson").then((r) => r.json()),
        fetch("/api/geojson/states").then((r) => r.json()),
        apiGet("/api/districts"),
        apiGet("/api/states"),
        apiGet("/api/places"),
        apiGet("/api/map/pins"),
        apiGet("/api/import/status", { coverage: "0" }),
      ]);

      state.groups = catRes.groups || [];
      state.categories = catRes.categories || [];
      state.categoryById.clear();
      state.categories.forEach((c) => state.categoryById.set(c.id, c));
      applyRollingDateBounds(catRes.date_bounds);

      state.geojson = geoRes;
      state.statesGeojson = statesGeoRes;
      state.districts = distRes.districts;
      state.states = statesRes.states || [];
      state.stateByName.clear();
      state.states.forEach((s) => state.stateByName.set(s.state, s));
      state.allPlaces = placesRes.places || [];
      state.allPins = pinsRes.pins || [];
      state.live.lastCheckedIso = pinsRes.server_time || statusRes.server_time;

      state.districts.forEach((d) => {
        state.districtById.set(d.id, d);
        state.districtByRef.set(d.boundary_ref, d);
        if (d.weather && !d.weather.unavailable) {
          state.weatherByDistrict.set(d.id, d.weather);
        }
      });

      renderGroupedCategoryPopover();
      renderFull13CategoryLegend();
      populateStateFilterSelect();
      populateAddNewsSelects();
      renderGeoJSON();
      // Keep initial map uncluttered — pins & counts appear when the user clicks a district or state
      renderPins([]);
      renderPlaceMarkers(state.allPlaces);
      renderStateFlagPins();
      updateMapStatsPill();
      updateImportStatusUI(statusRes);
      await loadTrendingSidebar();

      // Restore shareable URL state (?map=state&filter_state=Kedah&state=Kedah&district=...&q=...&food=1&src=real&tab=places)
      const urlParams = new URLSearchParams(window.location.search);
      let needsRefresh = false;
      if (urlParams.get("filter_state") && state.stateByName.has(urlParams.get("filter_state"))) {
        state.filters.stateFilter = urlParams.get("filter_state");
        document.getElementById("stateFilterSelect").value = state.filters.stateFilter;
        renderGeoJSON();
        renderPlaceMarkers(state.allPlaces);
        needsRefresh = true;
      }
      if (urlParams.get("food") === "1") {
        state.filters.foodOnly = true;
        syncFoodOnlyButton();
        needsRefresh = true;
      }
      if (urlParams.get("src") && ["all", "real", "sample"].includes(urlParams.get("src"))) {
        state.filters.sourceType = urlParams.get("src");
        document.getElementById("sourceTypeSelect").value = state.filters.sourceType;
        needsRefresh = true;
      }
      if (urlParams.get("q")) {
        state.filters.globalQuery = urlParams.get("q");
        document.getElementById("globalSearchInput").value = state.filters.globalQuery;
        document.getElementById("clearGlobalSearchBtn").classList.remove("hidden");
        needsRefresh = true;
      }
      if (urlParams.get("cats")) {
        urlParams.get("cats").split(",").map(Number).filter(Boolean).forEach((cid) => state.filters.categories.add(cid));
        renderGroupedCategoryPopover();
        needsRefresh = true;
      }
      if (needsRefresh) {
        await refreshAllViews();
      }
      if (urlParams.get("map") === "state") {
        setMapLevel("state", { skipAutoSelect: true });
      }
      if (urlParams.get("district") && state.districtById.has(Number(urlParams.get("district")))) {
        await selectDistrict(Number(urlParams.get("district")), { zoomToDistrict: true });
      } else if (urlParams.get("state") && state.stateByName.has(urlParams.get("state"))) {
        await selectState(urlParams.get("state"), { zoomToState: true });
      }
      if (urlParams.get("tab") === "places") {
        setPanelTab("places");
      }

      detectInitialUserWeather();
      loadBatchWeather(true);
      connectLiveStream();

      setInterval(() => {
        checkLiveUpdates();
      }, 30000);
    } catch (err) {
      console.error("App init failed:", err);
      showToast("Failed to initialize application.");
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
