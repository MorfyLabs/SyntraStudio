/* Syntra Mobile: a tela do celular. Lê /api/state e manda /api/action; nada é guardado aqui além da chave. */
"use strict";

const $ = s => document.querySelector(s);
const store = {
  get(k) { try { return localStorage.getItem("syntra." + k) || ""; } catch (e) { return ""; } },
  set(k, v) { try { v ? localStorage.setItem("syntra." + k, v) : localStorage.removeItem("syntra." + k); } catch (e) { /* aba privada */ } }
};

let token = store.get("token");
let assets = null, data = null, screen = "home", target = "all", tab = "fx", offline = false;
let drawn = "", holding = false, request = 0, polling = false, painted = "";
const images = new Map();
const chosen = new Map();  // caixas da limpeza marcadas/desmarcadas neste celular
const checked = c => chosen.has(c.id) ? chosen.get(c.id) : c.checked;

/* ---------------------------------------------------------------- texto seguro */
const esc = v => String(v == null ? "" : v).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const col = (c, other = "#3a3d55") => /^#[0-9a-f]{6}$/i.test(c || "") ? c : other;
const show = (v, unit = "") => v == null ? "—" : `${String(v).replace(".", ",")}${unit}`;

/* No app Android o seletor de cor do navegador pode não abrir (WebView): vira uma barra de matiz. */
const inApp = /SyntraMobileApp/.test(navigator.userAgent);
const appVersion = (/SyntraMobileApp\/([\d.]+)/.exec(navigator.userAgent) || [])[1] || "";  // app novo: lê QR e se atualiza
function hueHex(h) {
  const f = n => { const k = (n + h / 60) % 6; return Math.round(255 * (1 - Math.max(0, Math.min(k, 4 - k, 1)))).toString(16).padStart(2, "0"); };
  return "#" + f(5) + f(3) + f(1);
}
function hueOf(hex) {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
  const max = Math.max(r, g, b), d = max - Math.min(r, g, b);
  if (!d) return 0;
  const h = max === r ? (g - b) / d : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return Math.round((h * 60 + 360) % 360);
}
const picker = (value, attr, label) => inApp
  ? `<input type="range" class="hue" min="0" max="359" value="${hueOf(value)}" ${attr} aria-label="${label}">`
  : `<input type="color" value="${value}" ${attr} aria-label="${label}">`;
const picked = el => el.type === "range" ? hueHex(Number(el.value)) : el.value;

/* ---------------------------------------------------------------- QR code lido pela câmera (Android) */
const APK = "https://github.com/MorfyLabs/SyntraStudio/releases/latest/download/SyntraMobile.apk";
const appLink = (pin, fallback) => `intent://pair?h=${location.host}&p=${pin}#Intent;scheme=syntra;`
  + (fallback ? `package=com.morfylabs.syntramobile;S.browser_fallback_url=${encodeURIComponent(APK)};` : "") + "end";
let qrPin = "";

/* ---------------------------------------------------------------- rede */
async function call(path, body) {
  const headers = token ? { Authorization: "Bearer " + token } : {};
  if (body) headers["Content-Type"] = "application/json";
  const res = await fetch(path, { method: body ? "POST" : "GET", headers, body: body ? JSON.stringify(body) : undefined, cache: "no-store",
    signal: AbortSignal.timeout ? AbortSignal.timeout(12000) : undefined });  // o PC desiste em 8 s
  let json = {};
  try { json = await res.json(); } catch (e) { /* resposta vazia */ }
  if (res.status === 401) { unpair(); throw new Error(json.message || "Celular não pareado."); }
  if (!res.ok) throw new Error(json.message || "O PC não respondeu direito.");
  return json;
}

function unpair() {
  token = ""; store.set("token", ""); data = null; screen = "pin"; drawn = "";
  render();
}

async function pair(pin) {
  const ua = navigator.userAgent;
  const name = /iPhone|iPad/.test(ua) ? "iPhone" : /Android/.test(ua) ? "Android" : "Navegador";
  try {
    const out = await call("/api/pair", { pin, name });
    token = out.token; store.set("token", token); screen = "home"; drawn = "";
    await refresh();
  } catch (e) { toast(e.message); }
}

async function refresh() {
  if (!token) return;
  const mine = ++request;
  const view = screen === "devices" ? "devices:" + target : screen;
  try {
    if (!assets) { assets = await call("/api/assets"); setTheme(); }
    const out = await call("/api/state?view=" + encodeURIComponent(view));
    if (mine !== request) return;          // já pedimos outra tela
    data = out; offline = false;
    if (screen === "devices" && data.lighting) target = data.lighting.target;
    setTheme();
    render();
  } catch (e) {
    if (token && mine === request) { offline = true; $("#offline").hidden = false; }
  }
}

async function act(action, args = {}, quiet = false) {
  try {
    const out = await call("/api/action", { action, args });
    if (out.message && !quiet) toast(out.message);
  } catch (e) { toast(e.message); }
  drawn = "";
  await refresh();
}

/* ---------------------------------------------------------------- visual */
const THEMES = ["pc", "syntra", "black", "light"];
const TNAME = { pc: "Igual ao PC", syntra: "Syntra", black: "Dark", light: "Light" };
const TICON = { syntra: "syntra", black: "moon", light: "sun" };
const themeName = () => { const own = store.get("theme"); return own && own !== "pc" ? own : (data && data.theme) || "syntra"; };

function setTheme() {
  if (!assets) return;
  const name = themeName(), c = assets.themes[name] || assets.themes.syntra, flat = name !== "syntra";
  const r = document.documentElement.style;
  for (const k in c) r.setProperty("--" + k, c[k]);
  document.body.className = flat ? "flat" : "glassy";
  r.setProperty("--backdrop", `url(${assets.backdrop})`);
  r.setProperty("--panel", flat ? c.surface : "linear-gradient(180deg,rgba(40,44,108,.50),rgba(14,16,50,.56))");
  r.setProperty("--edge", flat ? c.line : "linear-gradient(135deg,rgba(140,155,255,.42),rgba(106,111,224,.16),rgba(176,112,255,.36))");
  r.setProperty("--head", flat ? c.bg : "rgba(13,15,44,.96)");
  r.setProperty("--side", flat ? c.bg : "#0f1033");
  r.setProperty("--solid", flat ? c.surface : "#171a40");
  r.setProperty("--navedge", flat ? c.accent : "#b06bff");
}

const ic = (name, style = "") => `<svg class="i" style="${style}" viewBox="0 0 24 24"><path d="${esc(assets ? assets.icons[name] || assets.icons.generic : "")}"/></svg>`;
const sec = (icon, title, extra = "", go = "") => `<div class="sec">${ic(icon)}<span>${esc(title)}</span>${extra ? `<small ${go ? `data-go="${go}"` : ""}>${esc(extra)}</small>` : ""}</div>`;
const toggle = (on, attrs, name) => `<button class="tg ${on ? "y" : ""}" ${attrs} role="switch" aria-checked="${!!on}" aria-label="${esc(name)}"></button>`;
const slider = (key, value, min, max, unit) => `<input type="range" min="${min}" max="${max}" value="${value}" data-slide="${key}" data-unit="${unit}"><span class="val">${value}${unit}</span>`;
const empty = text => `<div class="empty">${esc(text)}</div>`;

let toastTimer;
function toast(text) {
  const box = $("#toast");
  box.textContent = text; box.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => box.classList.remove("show"), 2600);
}

/* bateria: a mesma última leitura do selo do PC (apagada quando é antiga) */
const badge = b => b ? `<small class="bat ${b.level <= 20 && !b.charging ? "low" : ""} ${b.stale ? "old" : ""}">${b.charging ? "⚡" : ""}${Math.round(b.level)}%</small>` : "";
function devCard(d, attrs = "", extra = "") {
  return `<button class="g dev ${extra}" style="--light:${col(d.light)}" ${attrs}>${badge(d.battery)}
    <div class="ph"><img data-img="${esc(d.image)}" alt=""></div>
    <div class="nm">${ic(d.icon)}<span>${esc(d.name)}</span></div><div class="bar"></div></button>`;
}

function ring(color) {
  let dots = "";
  for (let i = 0; i < 24; i++) { const a = i / 24 * 6.283; dots += `<i style="left:${30.5 + 30 * Math.cos(a)}px;top:${30.5 + 30 * Math.sin(a)}px"></i>`; }
  return `<div class="ring" style="position:relative;--light:${col(color)}">${dots}</div>`;
}

const gauge = (value, label, color, unit = "°C", pct = value) =>
  `<div><div class="gauge" style="--v:${Math.max(0, Math.min(100, pct || 0))};--c:${color}"><b>${show(value, unit)}</b></div><div class="small">${esc(label)}</div></div>`;

const FAN_PRESETS = [["auto", "Automático"], ["silent", "Silencioso"], ["balanced", "Equilibrado"], ["turbo", "Turbo"]];

/* ---------------------------------------------------------------- blocos usados em mais de uma tela */
const padBox = p => `<div class="g box">${sec("pad", p.name)}${p.hasLight ? `<div class="chips">${[["sync", "Seguir efeitos"], ["color", "Cor fixa"], ["off", "Apagada"]].map(o => `<button class="${p.light === o[0] ? "on" : ""}" data-act="pad_light" data-id="${esc(p.id)}" data-light="${o[0]}">${o[1]}</button>`).join("")}${picker(col(p.color, "#5fe1ff"), `data-pad-color="${esc(p.id)}"`, "cor do controle")}</div>` : `<div class="small">Sem barra de luz.</div>`}</div>`;
const isengardBox = isen => `<div class="g box row">${ic("fan", "color:var(--accent);width:26px;height:26px")}<div class="grow"><b>Isengard</b><div class="small">${isen.enabled ? "Enviando " + show(isen.temp, "°C") + " ao display" : "Envio pausado"}</div></div>${toggle(isen.enabled, `data-act="isengard" data-on="${!isen.enabled}"`, "display do Isengard")}</div>`;
const lcdBox = lcd => `<div class="g box">${sec("monitor", "Tela do water cooler")}${lcd.themes.length ? `<div class="chips">${lcd.themes.map(t => `<button class="${t.active ? "on" : ""}" data-act="lcd_theme" data-id="${esc(t.id)}">${esc(t.name)}</button>`).join("")}</div>` : empty("Salve um perfil da tela no PC para trocar por aqui.")}</div>`;

/* ajustes do aparelho: o PC manda a lista de campos, aqui só se desenha e devolve o valor */
const opened = new Set();  // seções abertas pelo usuário (continuam abertas a cada atualização)
function field(f) {
  const id = esc(f.id), name = esc(f.label);
  if (f.type === "info") return `<p class="small">${name}</p>`;
  if (f.type === "toggle") return `<div class="row line"><span class="grow">${name}</span>${toggle(f.value, `data-set="${id}" data-bool="${!f.value}"`, f.label)}</div>`;
  if (f.type === "button") return `<button class="btn wide ${f.primary ? "p" : ""}" data-press="${id}">${name}</button>`;
  if (f.type === "slider") return `<div class="fl"><span class="small">${name}</span><div class="row"><input type="range" min="${f.min}" max="${f.max}" step="${f.step}" value="${f.value}" data-field="${id}" data-unit="${esc(f.unit)}"><span class="val">${f.value}${esc(f.unit)}</span></div></div>`;
  if (f.type === "color") return `<div class="fl"><span class="small">${name}</span>${picker(col(f.value, "#ffffff"), `data-field="${id}"`, f.label)}</div>`;
  if (f.type === "text") return `<label class="fl"><span class="small">${name}</span><input type="text" value="${esc(f.value)}" maxlength="${f.maxlen}" placeholder="${esc(f.placeholder)}" data-field="${id}" autocomplete="off"></label>`;
  if (f.options.length <= 6) return `<div class="fl"><span class="small">${name}</span><div class="chips">${f.options.map(o => `<button class="${o[0] === f.value ? "on" : ""}" data-set="${id}" data-value="${esc(o[0])}">${esc(o[1])}</button>`).join("")}</div></div>`;
  return `<label class="fl"><span class="small">${name}</span><select data-field="${id}">${f.options.map(o => `<option value="${esc(o[0])}" ${o[0] === f.value ? "selected" : ""}>${esc(o[1])}</option>`).join("")}</select></label>`;
}
const panels = list => (list || []).map((s, i) => {
  const key = data.lighting.target + "/" + s.title.replace(/ \(\d+ LEDs\)$/, "");
  const open = opened.has(key) || (data.lighting.other && i < 2 && !opened.has("x" + key));
  return `<details class="g box panel" data-panel="${esc(key)}" ${open ? "open" : ""}><summary>${ic(s.icon)}<span>${esc(s.title)}</span></summary>${s.fields.map(field).join("")}</details>`;
}).join("");
const setField = (id, extra) => act("set", { target: data.lighting.target, field: id, ...extra });
const findField = id => (data.lighting.panels || []).flatMap(s => s.fields).find(f => f.id === id);

/* ---------------------------------------------------------------- redesenho */
/* Troca na tela só o que mudou: fotos, rolagem e toques não são refeitos a cada atualização. */
function morph(old, next) {
  const a = [...old.childNodes], b = [...next.childNodes];
  b.forEach((n, i) => {
    const o = a[i];
    if (!o) return old.appendChild(n);
    if (o.nodeName !== n.nodeName || o.type !== n.type) return old.replaceChild(n, o);
    if (o.nodeType !== 1) { if (o.nodeValue !== n.nodeValue) o.nodeValue = n.nodeValue; return; }
    for (const { name } of [...o.attributes]) {
      if (!n.hasAttribute(name) && !(o.nodeName === "IMG" && (name === "src" || name === "data-shown"))) o.removeAttribute(name);
    }
    for (const { name, value } of [...n.attributes]) if (o.getAttribute(name) !== value) o.setAttribute(name, value);
    if (o.nodeName === "INPUT") {
      if (o.type !== "text" || o !== document.activeElement) o.value = n.getAttribute("value") || "";  // não apaga o que se digita
      o.checked = n.hasAttribute("checked");
      return;
    }
    morph(o, n);
    if (o.nodeName === "SELECT") {
      const chosenOption = o.querySelector("option[selected]");
      if (chosenOption) o.value = chosenOption.value;
    }
  });
  a.slice(b.length).forEach(o => o.remove());
}
function paint(el, html) {
  const t = document.createElement("template");
  t.innerHTML = html;
  morph(el, t.content);
}

/* ---------------------------------------------------------------- telas */
const SCREENS = {
  getapp: () => `<div class="g box" style="text-align:center;margin-top:36px;padding:26px 18px">
    <img src="/icon.png" width="72" alt=""><h1 style="margin-top:12px">Syntra Mobile</h1>
    <a class="btn p wide" style="margin-top:18px" href="${esc(appLink(qrPin, true))}">Abrir no app</a>
    <p class="small" style="margin-top:8px">Sem o app no celular, este botão baixa o APK do GitHub. Depois de instalar, leia o QR code de novo.</p></div>`,

  pin: () => `<div class="g box" style="text-align:center;margin-top:36px;padding:26px 18px">
    <img src="/icon.png" width="72" alt=""><h1 style="margin-top:12px">Conectar ao PC</h1>
    <p class="muted" style="margin-top:6px">Digite o PIN que aparece no Syntra do PC,<br>em Ajustes &gt; Integrações.</p>
    <form id="pair"><div class="pin"><input id="pin" inputmode="numeric" autocomplete="one-time-code" maxlength="7" aria-label="PIN de 6 dígitos"></div>
    <button class="btn p wide" type="submit">Conectar</button></form>
    ${appVersion ? `<a class="btn wide" style="margin-top:10px" href="syntra://scan">Ler o QR code do PC</a>` : ""}
    <p class="small" style="margin-top:12px">Celular e PC na mesma rede Wi-Fi.</p></div>`,

  home: () => {
    const d = data.devices || [], s = data.sensors, g = data.games;
    const ramPct = s.ram != null && s.ramTotal ? Math.round(s.ram / s.ramTotal * 100) : 0;
    const fans = (FAN_PRESETS.find(p => p[0] === data.fanPreset) || [0, "Personalizado"])[1];
    return `<h1>Início</h1>
    <div class="g box">${sec("image", "Seus Dispositivos", `${data.deviceCount} conectado${data.deviceCount === 1 ? "" : "s"} ›`, "devices")}
      ${d.length ? `<div class="grid2">${d.map(x => devCard(x, `data-target="${esc(x.id)}"`)).join("")}</div>` : empty(data.scanning ? "Procurando dispositivos…" : "Nenhum dispositivo encontrado.")}</div>
    <div class="g box">${sec("game", "RGB On Game", "Abrir ›", "games")}
      <div class="row"><div class="grow"><b>${esc(g.current || "Nenhum jogo aberto")}</b><div class="small">${g.rgbOnGame ? (g.current ? "A luz está seguindo o jogo." : "Ativado. Esperando um jogo abrir.") : "Desativado: os jogos não mudam a luz."}</div></div>
      ${toggle(g.rgbOnGame, `data-act="rgb_on_game" data-on="${!g.rgbOnGame}"`, "RGB ON GAME")}</div></div>
    <div class="g box">${sec("monitor", "Sistema")}<div class="gauges">${gauge(s.cpu, "CPU", "var(--accent)")}${gauge(s.gpu, "GPU", "var(--amber)")}</div>
      <div class="row line" style="margin-top:8px">${ic("ram")}<span class="grow">RAM</span><b>${show(s.ram)} de ${show(s.ramTotal)} GB (${ramPct}%)</b></div>
      <div class="row line" data-go="fans">${ic("fan")}<span class="grow">Fans</span><b>${esc(fans)}</b></div>
      ${s.error ? `<div class="note">${esc(s.error)}</div>` : ""}</div>`;
  },

  devices: () => {
    const l = data.lighting, devs = data.devices || [];
    const chosen = devs.find(x => x.id === l.target);
    const all = l.target === "all";
    const head = `<div class="title"><h1>Iluminação</h1><button class="btn" data-act="lights">${ic("power")}${data.lightsOn ? "Apagar luzes" : "Acender luzes"}</button></div>
    <div class="strip"><button class="g dev ${all ? "sel" : ""}" data-target="all">${ring(data.lightsOn ? (all && l.colors ? l.colors[0] : "#00ffd0") : "")}<div class="nm">${ic("grid")}<span>Todos</span></div><div class="small">Sincronizado</div></button>
      ${devs.map(x => devCard(x, `data-target="${esc(x.id)}"`, x.id === l.target ? "sel" : "")).join("")}</div>`;
    if (l.other) return head + (panels(l.panels) || `<div class="g box">${empty("Este aparelho não está mais disponível.")}</div>`);
    if (all && !devs.some(x => x.kind === "light")) {
      return head + `<div class="g box">${empty(data.scanning ? "Procurando dispositivos…" : "Nenhum aparelho com luz controlável neste PC.")}</div>`;
    }
    const list = tab === "dyn" ? l.dynamic : l.effects.concat(l.modes);
    const tiles = list.map(e => `<button class="g tile ${l.effect === e.key ? "sel" : ""}" data-effect="${esc(e.key)}" ${l.locked ? "disabled" : ""}>
        ${e.key.startsWith("hw:") || e.key === "off" ? `<span class="th" style="background:linear-gradient(#2a2c38,#0c0d16)"></span>` : `<img class="th" data-img="thumb:${esc(e.key)}" alt="">`}${esc(e.name)}</button>`).join("");
    const swatches = ["#00ffd0", "#35d6ff", "#4a7bff", "#9b4dff", "#ff3fae", "#ff4040", "#ffb020", "#ffffff"];
    const colors = l.colors.map((c, i) => `<div class="row" style="flex-wrap:wrap;margin-bottom:10px">
        ${l.colorCount > 1 ? `<span class="small" style="width:100%">${i ? "Segunda cor" : "Cor principal"}</span>` : ""}
        ${swatches.map(x => `<button class="sw ${x === c.toLowerCase() ? "cur" : ""}" style="background:${x}" data-color="${x}" data-index="${i}" aria-label="cor ${x}"></button>`).join("")}
        ${picker(col(c, "#ffffff"), `data-pick-color="${i}"`, "outra cor")}</div>`).join("");
    return head + `
    ${l.locked ? `<div class="g box note">${esc(l.locked)}</div>` : ""}
    ${chosen && !l.locked && !chosen.memory ? `<div class="g box row"><div class="grow"><b>${esc(chosen.name)}</b><div class="small">${chosen.off ? "Desligado" : "Ligado"}</div></div>${toggle(!chosen.off, `data-act="power" data-id="${esc(chosen.id)}"`, "ligar este aparelho")}</div>` : ""}
    <div class="g box">
      <div class="g tabs">${[["fx", "pulse", "Efeitos"], ["dyn", "sparkles", "Dinâmico"]].map(t => `<button class="${tab === t[0] ? "on" : ""}" data-tab="${t[0]}">${ic(t[1])}${t[2]}</button>`).join("")}</div>
      <b style="display:block;margin:12px 0 8px;font-size:15px">${tab === "dyn" ? "Efeitos que atravessam a mesa" : "Efeito de iluminação"}</b>
      <div class="grid3">${tiles}</div>
      ${l.hasBrightness && !l.locked ? `<div class="row" style="margin-top:16px">${ic("sun")}<span class="muted">Brilho</span>${slider("brightness", l.brightness, 0, 100, "%")}</div>` : ""}
      ${l.hasSpeed && !l.locked ? `<div class="row" style="margin-top:14px">${ic("gauge")}<span class="muted">Velocidade</span>${slider("speed", l.speed, 1, 100, "")}</div>` : ""}
    </div>
    ${l.colorCount && !l.locked ? `<div class="g box">${sec("palette", "Cores")}${colors}</div>` : ""}
    ${panels(l.panels)}`;
  },

  fans: () => {
    const s = data.sensors, temps = [["CPU", s.cpu], ["GPU", s.gpu]].concat(s.ssd != null ? [["SSD", s.ssd]] : []);
    return `<h1>Fans</h1>
    <div class="grid${temps.length}">${temps.map(t => `<div class="g box" style="text-align:center"><div class="small">${t[0]}</div><b style="font-size:21px">${show(t[1], "°C")}</b></div>`).join("")}</div>
    ${s.failsafe ? `<div class="g box err">Modo de segurança ativo: fans controladas em 100%.</div>` : ""}
    ${s.error ? `<div class="g box note">${esc(s.error)}</div>` : ""}
    ${data.fans.length ? `<div class="g box">${sec("bolt", "Perfil para todas as fans")}<div class="chips">${FAN_PRESETS.map(p => `<button class="${data.preset === p[0] ? "on" : ""}" data-act="fan_preset" data-preset="${p[0]}">${p[1]}</button>`).join("")}</div></div>` : `<div class="g box">${empty("Nenhuma fan controlável encontrada.")}<button class="btn p wide" data-act="fan_rescan">${ic("search")}Procurar de novo</button></div>`}
    ${data.fans.map(f => `<div class="g box"><div class="row">${ic(f.icon, "color:var(--accent);width:28px;height:28px")}<div class="grow"><b>${esc(f.name)}</b><div class="small">${show(f.rpm, " RPM")} · ${show(f.percent, "%")}</div></div>
      <div class="chips">${[["auto", "Auto"], ["fixed", "Fixo"], ["curve", "Curva"]].map(m => `<button class="${f.mode === m[0] ? "on" : ""}" data-act="fan_mode" data-id="${esc(f.id)}" data-mode="${m[0]}">${m[1]}</button>`).join("")}</div></div>
      ${f.mode === "fixed" ? `<div class="row" style="margin-top:12px">${slider("fan:" + esc(f.id), f.fixed, 0, 100, "%")}</div>` : ""}</div>`).join("")}`;
  },

  games: () => {
    const g = data.games;
    return `<h1>RGB ON GAME</h1>
    <div class="g box row">${ic("game", "color:var(--amber);width:26px;height:26px")}<div class="grow"><b>Luz seguindo os jogos</b><div class="small">${g.rgbOnGame ? (g.current ? esc(g.current) + " aberto." : "Ativado. Esperando um jogo abrir.") : "Desativado."}</div></div>${toggle(g.rgbOnGame, `data-act="rgb_on_game" data-on="${!g.rgbOnGame}"`, "RGB ON GAME")}</div>
    <div class="g box">${sec("swords", "Jogos")}${g.games.map(x => `<div class="row line"><div class="cover">${esc(x.name.split(/\s+/).map(w => w[0]).join("").slice(0, 3))}</div><div class="grow"><b>${esc(x.name)}</b><div class="small">${x.running ? "Aberto agora" : x.on ? "Ligado" : "Desligado"}</div></div>${toggle(x.on, `data-act="game" data-id="${esc(x.id)}"`, x.name)}</div>`).join("")}</div>`;
  },

  overlay: () => {
    const o = data.overlay;
    return `<h1>Overlay</h1>
    <div class="g box row">${ic("gauge", "color:var(--accent);width:26px;height:26px")}<div class="grow"><b>Overlay no jogo</b><div class="small">${o.enabled ? "Ligado." : "Desligado."} ${o.hotkey ? "Atalho: " + esc(o.hotkey) + "." : ""}</div></div>${toggle(o.enabled, `data-act="overlay" data-on="${!o.enabled}"`, "overlay")}</div>
    <div class="g box">${sec("image", "O que ele mostra agora")}<div style="background:#080a0e;border-radius:10px;padding:12px 14px;font:700 14px Consolas,monospace;color:#fff;max-width:260px">${o.rows.map(r => `<div><span style="color:${col(r.color, "#ffffff")}">${esc(r.label)} </span>${esc(r.text)}</div>`).join("") || "Nada marcado"}</div></div>
    <div class="g box">${sec("palette", "Tema do overlay")}<div class="chips">${o.presets.map(p => `<button class="${o.preset === p.id ? "on" : ""}" data-act="overlay_preset" data-preset="${esc(p.id)}">${esc(p.name)}</button>`).join("")}</div></div>`;
  },

  optimize: () => {
    const o = data.optimize, pct = o.total ? Math.round(o.used / o.total * 100) : 0;
    const busy = o.busy ? "disabled" : "";
    return `<h1>Otimização</h1>
    <div class="g box">${sec("ram", "Memória RAM")}<div class="gauges">${gauge(pct, `${show(o.used)} de ${show(o.total)} GB em uso`, "var(--accent)", "%")}</div>
      <button class="btn p wide" style="margin-top:14px" data-act="optimize" ${busy}>${ic("bolt")}${o.busy ? "Trabalhando…" : "Otimizar agora"}</button>
      ${o.last ? `<p class="small" style="margin-top:10px">${esc(o.last)}</p>` : ""}</div>
    <div class="g box">${sec("trash", "Limpeza de arquivos")}${o.categories.map(c => `<label class="check"><input type="checkbox" data-cat="${esc(c.id)}" ${checked(c) ? "checked" : ""}><span class="grow">${esc(c.title)}</span><b>${esc(c.size)}</b></label>`).join("")}
      ${o.status ? `<p class="small">${esc(o.status)}</p>` : ""}
      <div class="grid2" style="margin-top:12px"><button class="btn" data-act="scan" ${busy}>${ic("search")}Analisar</button><button class="btn" data-clean ${busy}>${ic("trash")}Limpar</button></div></div>
    <div class="g box row">${ic("game")}<div class="grow"><b>Modo jogo</b><div class="small">Otimiza quando um jogo abre.</div></div>${toggle(o.gameMode, `data-act="game_mode" data-on="${!o.gameMode}"`, "modo jogo")}</div>`;
  },

  profiles: () => `<div class="title"><h1>Perfis</h1><button class="btn p" data-save>${ic("plus")}Salvar atual</button></div>
    <div class="g box">${sec("profiles", "Seus perfis")}${data.profiles.map(p => `<div class="row line"><div class="bar" style="width:46px;margin:0;--light:${col(p.colors[0])};background:linear-gradient(90deg,${(p.colors.length > 1 ? p.colors : [p.colors[0], p.colors[0]]).map(c => col(c)).join(",")})"></div><div class="grow"><b>${esc(p.name)}</b><div class="small">${p.current ? (data.profileDirty ? "Em uso (modificado)" : "Em uso") : `${p.count} dispositivo${p.count === 1 ? "" : "s"}`}</div></div><button class="btn ${p.current ? "p" : ""}" data-act="profile_apply" data-id="${esc(p.id)}">${p.current && data.profileDirty ? "Restaurar" : "Aplicar"}</button></div>`).join("") || empty("Nenhum perfil ainda.")}</div>`,

  extras: () => {
    const x = data.extras, lcd = x.lcd, isen = x.isengard;
    return `<h1>Controles e telas</h1>
    ${x.pads.map(padBox).join("") || `<div class="g box">${sec("pad", "Controles")}${empty("Nenhum controle conectado.")}</div>`}
    ${isen.detected ? isengardBox(isen) : ""}
    ${lcd.detected ? lcdBox(lcd) : ""}
    <div class="g box">${sec("keyboard", "Teclado e mouse")}
      <div class="row line"><span class="grow">Auto clique (${esc(x.autoclick.combo)})${x.autoclick.error ? `<div class="note">${esc(x.autoclick.error)}</div>` : ""}</span>${toggle(x.autoclick.enabled, `data-act="autoclick" data-on="${!x.autoclick.enabled}"`, "auto clique")}</div>
      ${x.macros.map(m => `<div class="row line"><span class="grow">${esc(m.name)}</span><button class="btn" data-act="macro" data-id="${esc(m.id)}">${ic("play")}Rodar</button></div>`).join("") || `<div class="small">Nenhum macro ainda. Crie no PC.</div>`}</div>`;
  },

  settings: () => {
    const own = store.get("theme") || "pc";
    return `<h1>Ajustes</h1>
    <div class="g box">${sec("palette", "Tema neste celular")}<div class="grid2">${THEMES.map(t => { const c = assets.themes[t === "pc" ? data.theme : t] || assets.themes.syntra; return `<button class="g tile ${own === t ? "sel" : ""}" data-theme="${t}"><span class="th" style="display:block;background:linear-gradient(135deg,${c.bg} 40%,${c.fill},${c.fill2})"></span>${TNAME[t]}</button>`; }).join("")}</div></div>
    <div class="g box">${sec("link", "Conexão")}<div class="row line"><span class="dot"></span><span class="grow">${esc(data.pc)} · Syntra ${esc(data.version)}</span></div><div class="row line"><span class="grow">Desconectar este celular</span><button class="btn" data-leave>Sair</button></div>
      ${appVersion ? `<div class="row line"><span class="grow">App do celular ${esc(appVersion)}</span><a class="btn" href="syntra://update">Atualizar</a></div>` : ""}</div>`;
  }
};

const NAV = [["home", "home", "Início"], ["devices", "image", "Dispositivos"], ["games", "game", "Jogos"], ["fans", "fan", "Fans"], ["menu", "grid", "Menu"]];
const SIDE = [["games", "game", "RGB ON GAME"], ["home", "home", "Início"], ["devices", "image", "Dispositivos"], ["fans", "fan", "Fans"], ["overlay", "gauge", "Overlay"],
  ["optimize", "bolt", "Otimização"], ["profiles", "profiles", "Perfis"], ["extras", "pad", "Controles e telas"], ["settings", "settings", "Ajustes"]];
const NEEDS = { home: "sensors", devices: "lighting", fans: "fans", games: "games", overlay: "overlay", optimize: "optimize", profiles: "profiles", extras: "extras", settings: "pc" };

function render() {
  if (!token && screen !== "getapp") screen = "pin";
  const pin = screen === "pin" || screen === "getapp";  // telas sem cabeçalho nem menu
  $("#head").hidden = pin; $("#nav").hidden = pin; $("#offline").hidden = pin || !offline;
  const ready = pin || (assets && data && data[NEEDS[screen]] !== undefined);
  const key = JSON.stringify([screen, tab, store.get("theme"), ready && !pin ? data : null]);
  // não redesenha à toa, nem por cima de quem está arrastando uma barra ou escolhendo uma cor
  if (key === drawn || holding) return;
  drawn = key;
  if (!ready) { painted = ""; $("#main").innerHTML = empty("Carregando…"); return; }
  if (painted !== screen) { $("#main").innerHTML = SCREENS[screen](); painted = screen; }  // outra tela: começa do zero
  else paint($("#main"), SCREENS[screen]());
  if (!pin) {
    paint($("#head"), `<img src="/icon.png" alt=""><div class="brand">SYNTRA <b>STUDIO</b></div><div class="grow"></div>
      <button class="g pill" data-go="profiles">${ic("user", "width:15px;height:15px")}<span>${esc(data.profile || "Perfil: nenhum")}${data.profileDirty && data.profile ? " •" : ""}</span></button>
      <button class="ib" data-cycle aria-label="Trocar o tema">${ic(TICON[themeName()], themeName() === "syntra" ? "color:var(--accent)" : "")}</button>`);
    paint($("#nav"), NAV.map(n => `<button class="${screen === n[0] || (n[0] === "menu" && !NAV.some(x => x[0] === screen)) ? "on" : ""}" data-go="${n[0]}">${ic(n[1])}${n[2]}</button>`).join(""));
    paint($("#side"), SIDE.map((s, i) => `<button class="item ${i === 0 ? "game" : ""} ${screen === s[0] && i ? "on" : ""}" data-go="${s[0]}">${ic(s[1])}${s[2]}</button>`).join("")
      + `<div class="grow"></div><div class="g box row"><span class="dot"></span><div><b>Conectado</b><div class="small">${esc(data.pc)}</div></div></div>`);
  }
  hydrate();
}

/* imagens pedem a chave, então não dá para usar src direto */
function hydrate() {
  document.querySelectorAll("img[data-img]").forEach(async img => {
    const key = img.dataset.img;
    if (img.dataset.shown === key && img.src) return;
    img.removeAttribute("src"); delete img.dataset.shown;   // nunca a foto de outro item no lugar
    if (!images.has(key)) {
      if (images.size > 200) { images.forEach(p => p.then(u => u && URL.revokeObjectURL(u))); images.clear(); }
      images.set(key, fetch("/api/image?id=" + encodeURIComponent(key), { headers: { Authorization: "Bearer " + token } })
        .then(r => r.ok ? r.blob() : null).then(b => b ? URL.createObjectURL(b) : null).catch(() => { images.delete(key); return null; }));
    }
    const url = await images.get(key);
    if (url && img.dataset.img === key) { img.src = url; img.dataset.shown = key; }
  });
}

/* ---------------------------------------------------------------- janelas de pergunta */
function modal(html, onOk) {
  const box = $("#modal");
  box.innerHTML = `<div class="modal"><div>${html}<div class="grid2"><button class="btn" data-no>Cancelar</button><button class="btn p" data-yes>Confirmar</button></div></div></div>`;
  box.querySelector("[data-no]").onclick = () => { box.innerHTML = ""; };
  box.querySelector("[data-yes]").onclick = () => { onOk(box); box.innerHTML = ""; };
}

/* ---------------------------------------------------------------- eventos */
function go(to) {
  if (to === "menu") { $("#drawer").classList.toggle("open"); return; }
  $("#drawer").classList.remove("open");
  screen = to; drawn = ""; render(); scrollTo(0, 0); refresh();
}

document.addEventListener("click", e => {
  if (e.target.id === "drawer" || e.target.classList.contains("wrap")) return $("#drawer").classList.remove("open");
  const el = e.target.closest("[data-go],button");
  if (!el || el.closest("#modal") || el.closest("form")) return;  // formulários têm o próprio evento
  const d = el.dataset;
  if (d.go) return go(d.go);
  if (d.set) return setField(d.set, { value: d.bool !== undefined ? d.bool === "true" : d.value });
  if (d.press) {
    const f = findField(d.press);
    if (!f) return refresh();
    if (!f.confirm) return setField(d.press, {});
    return modal(`<b>${esc(f.label)}</b><p class="small" style="white-space:pre-line">${esc(f.confirm)}</p>`,
      () => setField(d.press, { confirm: true, seen: f.confirm }));
  }
  if (d.target) { target = d.target; return go("devices"); }
  if (d.tab) { tab = d.tab; drawn = ""; return render(); }
  if (d.theme) { store.set("theme", d.theme); drawn = ""; setTheme(); return render(); }
  if ("cycle" in d) {
    const next = ["syntra", "black", "light"][(["syntra", "black", "light"].indexOf(themeName()) + 1) % 3];
    store.set("theme", next); drawn = ""; setTheme(); toast("Tema " + TNAME[next]); return render();
  }
  if ("leave" in d) return modal("<b>Desconectar este celular?</b><p class='small'>Para voltar, digite o PIN do PC de novo.</p>", unpair);
  if (d.effect) return act("effect", { target, effect: d.effect });
  if (d.color) return act("color", { target, color: d.color, index: Number(d.index) });
  if ("save" in d) return modal("<b>Salvar perfil atual</b><input type='text' id='pname' maxlength='60' placeholder='Nome do perfil'>",
    box => act("profile_save", { name: box.querySelector("#pname").value }));
  if ("clean" in d) {
    const ids = [...document.querySelectorAll("[data-cat]")].filter(c => c.checked).map(c => c.dataset.cat);
    if (!ids.length) return toast("Marque pelo menos um item para limpar.");
    const names = data.optimize.categories.filter(c => ids.includes(c.id)).map(c => c.title.toLowerCase()).join(", ");
    return modal(`<b>Limpar arquivos do PC?</b><p class="small">Vai apagar: ${esc(names)}.</p><p class="small">Isso não pode ser desfeito. Arquivos em uso são ignorados.</p>`,
      () => act("clean", { ids, confirm: true }));
  }
  if (d.act) {
    const args = {};
    if (d.id !== undefined) args.id = d.id;
    if (d.on !== undefined) args.on = d.on === "true";
    if (d.preset) args.preset = d.preset;
    if (d.mode) args.mode = d.mode;
    if (d.light) args.light = d.light;
    if (d.act === "power") return act("power", { target: d.id });
    return act(d.act, args);
  }
});

let pending = 0;
function send(input) {
  const key = input.dataset.slide, value = Number(input.value);
  if (key.startsWith("fan:")) return call("/api/action", { action: "fan_fixed", args: { id: key.slice(4), value } }).catch(e => toast(e.message));
  return call("/api/action", { action: "level", args: { target, [key]: value } }).catch(e => toast(e.message));
}
document.addEventListener("input", e => {
  const el = e.target;
  if (el.className === "hue") holding = true;  // não redesenhar enquanto o dedo arrasta
  if (el.dataset.field !== undefined && el.type === "range") {
    holding = true;
    if (el.className !== "hue") el.nextElementSibling.textContent = el.value + el.dataset.unit;
  }
  if (!el.dataset.slide) return;
  holding = true;
  el.nextElementSibling.textContent = el.value + el.dataset.unit;
  if (!pending) pending = setTimeout(() => { pending = 0; send(el); }, 250);
});
document.addEventListener("change", e => {
  const el = e.target, d = el.dataset;
  if (d.slide) {
    clearTimeout(pending); pending = 0; holding = false;
    return send(el).then(() => { drawn = ""; refresh(); });
  }
  if (d.pickColor !== undefined) { holding = false; return act("color", { target, color: picked(el), index: Number(d.pickColor) }); }
  if (d.padColor) { holding = false; return act("pad_light", { id: d.padColor, light: "color", color: picked(el) }); }
  if (d.cat !== undefined) chosen.set(d.cat, el.checked);  // a escolha fica no celular até confirmar
  if (d.field !== undefined) {
    holding = false;
    const value = el.type === "range" && el.className !== "hue" ? Number(el.value) : picked(el);
    if (el.type === "text") el.blur();
    return setField(d.field, { value });
  }
});
/* uma barra solta sem mudar de valor não dispara "change" */
["pointerup", "pointercancel"].forEach(name => document.addEventListener(name, e => {
  if (e.target.type === "range") setTimeout(() => { holding = false; }, 0);
}));
/* enquanto o seletor de cor está aberto, a tela não é redesenhada por baixo dele */
const typing = el => el.type === "color" || (el.dataset && el.dataset.field !== undefined && el.type !== "range");
document.addEventListener("focusin", e => { if (typing(e.target)) holding = true; });
document.addEventListener("focusout", e => { if (typing(e.target)) holding = false; });
document.addEventListener("toggle", e => {
  const key = e.target.dataset && e.target.dataset.panel;
  if (!key) return;
  if (e.target.open) { opened.add(key); opened.delete("x" + key); } else { opened.delete(key); opened.add("x" + key); }
}, true);

document.addEventListener("submit", e => {
  e.preventDefault();
  if (e.target.id === "pair") pair($("#pin").value.replace(/\D/g, ""));
});

/* uma consulta de cada vez: com o PC ocupado elas não se acumulam */
setInterval(async () => {
  if (polling || document.hidden || screen === "pin" || screen === "getapp") return;
  polling = true;
  try { await refresh(); } finally { polling = false; }
}, 2000);
document.addEventListener("visibilitychange", () => { if (!document.hidden && screen !== "getapp") refresh(); });

const fromQr = /(?:^#|&)pin=(\d{6})/.exec(location.hash);
if (location.hash) history.replaceState(null, "", location.pathname);  // o PIN não fica no endereço
if (fromQr && !inApp && /Android/.test(navigator.userAgent)) {
  // veio da câmera: o PIN fica para o app; no navegador do Android só há a tela de abrir (ou baixar) o app
  qrPin = fromQr[1]; screen = "getapp";
  render();
  // tenta abrir sozinho depois de a página carregar; o navegador pode barrar sem um toque: aí vale o botão
  addEventListener("load", () => setTimeout(() => { if (qrPin) location.href = appLink(qrPin, false); }, 300));
} else {
  render();
  // com uma chave antiga que o PC não aceita mais, o PIN do QR code pareia de novo
  if (token) refresh().then(() => { if (!token && fromQr) pair(fromQr[1]); });
  else if (fromQr) pair(fromQr[1]);
}
