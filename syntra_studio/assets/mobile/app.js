/* Syntra Mobile: a tela do celular. Lê /api/state e manda /api/action; nada é guardado aqui além da chave. */
"use strict";

const $ = s => document.querySelector(s);
const store = {
  get(k) { try { return localStorage.getItem("syntra." + k) || ""; } catch (e) { return ""; } },
  set(k, v) { try { v ? localStorage.setItem("syntra." + k, v) : localStorage.removeItem("syntra." + k); } catch (e) { /* aba privada */ } }
};

let token = store.get("token");
let assets = null, data = null, screen = "home", target = "all", tab = "fx", offline = false;
let drawn = "", holding = false, request = 0, padding = false;
const images = new Map();
const chosen = new Map();  // caixas da limpeza marcadas/desmarcadas neste celular
const checked = c => chosen.has(c.id) ? chosen.get(c.id) : c.checked;

/* ---------------------------------------------------------------- texto seguro */
const esc = v => String(v == null ? "" : v).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const col = (c, other = "#3a3d55") => /^#[0-9a-f]{6}$/i.test(c || "") ? c : other;
const show = (v, unit = "") => v == null ? "—" : `${String(v).replace(".", ",")}${unit}`;

/* No app Android o seletor de cor do navegador pode não abrir (WebView): vira uma barra de matiz. */
const inApp = /SyntraMobileApp/.test(navigator.userAgent);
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

/* ---------------------------------------------------------------- rede */
async function call(path, body) {
  const headers = token ? { Authorization: "Bearer " + token } : {};
  if (body) headers["Content-Type"] = "application/json";
  const res = await fetch(path, { method: body ? "POST" : "GET", headers, body: body ? JSON.stringify(body) : undefined, cache: "no-store" });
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
  if (!token || (screen === "pc" && data && data.remote !== undefined && padding)) return;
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
  r.setProperty("--head", flat ? c.bg : "rgba(13,15,44,.82)");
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

function devCard(d, attrs = "", extra = "") {
  return `<button class="g dev ${extra}" style="--light:${col(d.light)}" ${attrs}>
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

/* ---------------------------------------------------------------- telas */
const SCREENS = {
  pin: () => `<div class="g box" style="text-align:center;margin-top:36px;padding:26px 18px">
    <img src="/icon.png" width="72" alt=""><h1 style="margin-top:12px">Conectar ao PC</h1>
    <p class="muted" style="margin-top:6px">Digite o PIN que aparece no Syntra do PC,<br>em Ajustes &gt; Integrações.</p>
    <form id="pair"><div class="pin"><input id="pin" inputmode="numeric" autocomplete="one-time-code" maxlength="7" aria-label="PIN de 6 dígitos"></div>
    <button class="btn p wide" type="submit">Conectar</button></form>
    <p class="small" style="margin-top:12px">Celular e PC na mesma rede Wi-Fi.</p></div>`,

  pc: () => data.remote ? `<div id="bar">
      <button class="ib" data-go="home" aria-label="voltar">‹</button>
      <button class="chip" data-pad="drag">Arrastar</button>
      <button class="chip" data-pad="out" aria-label="diminuir">−</button><button class="chip" data-pad="fit">Ajustar</button><button class="chip" data-pad="in" aria-label="ampliar">+</button>
      <button class="chip" data-pad="keys">${ic("keyboard")}</button></div>
    <div id="pad"><img id="frame" alt="Janela do Syntra no PC" draggable="false"><div id="wait" class="muted">Abrindo a tela do PC…</div></div>
    <div id="keys" hidden><form id="type"><input type="text" id="typed" maxlength="500" placeholder="Escreva e envie para o PC" autocomplete="off" autocapitalize="off"><button class="btn p" type="submit">Enviar</button></form>
      <div class="chips">${["ctrl", "shift", "alt", "win"].map(m => `<button data-mod="${m}">${m[0].toUpperCase() + m.slice(1)}</button>`).join("")}</div>
      <div class="chips">${[["esc", "Esc"], ["tab", "Tab"], ["backspace", "⌫"], ["delete", "Del"], ["enter", "Enter"], ["left", "←"], ["up", "↑"], ["down", "↓"], ["right", "→"]].map(k => `<button data-key="${k[0]}">${k[1]}</button>`).join("")}</div></div>
    <p class="small" id="hint">Toque = clique · deslize = rolar · segure e solte = botão direito · segure e mova = arrastar · dois dedos = zoom. Vire o celular para ver maior.</p>`
    : `<h1>Tela do PC</h1><div class="g box"><p>O <b>Controle total</b> está desligado no PC.</p><p class="muted" style="margin-top:8px">Ligue em Ajustes &gt; Integrações &gt; Syntra Mobile.</p></div>`,

  home: () => {
    const d = data.devices || [], s = data.sensors, g = data.games;
    const ramPct = s.ram != null && s.ramTotal ? Math.round(s.ram / s.ramTotal * 100) : 0;
    const fans = (FAN_PRESETS.find(p => p[0] === data.fanPreset) || [0, "Personalizado"])[1];
    return `<h1>Início</h1>
    <button class="g box row full" data-go="pc">${ic("monitor", "color:var(--accent);width:28px;height:28px")}<div class="grow"><b>Tela do PC</b><div class="small">Controle total: tudo o que o Syntra faz no computador.</div></div><span>›</span></button>
    <div class="g box">${sec("image", "Seus Dispositivos", `${data.deviceCount} conectado${data.deviceCount === 1 ? "" : "s"} ›`, "devices")}
      ${d.length ? `<div class="grid2">${d.map(x => devCard(x, `data-target="${esc(x.id)}"`)).join("")}</div>` : empty("Nenhum aparelho com luz encontrado.")}</div>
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
    const list = tab === "dyn" ? l.dynamic : l.effects.concat(l.modes);
    const tiles = list.map(e => `<button class="g tile ${l.effect === e.key ? "sel" : ""}" data-effect="${esc(e.key)}" ${l.locked ? "disabled" : ""}>
        ${e.key.startsWith("hw:") || e.key === "off" ? `<span class="th" style="background:linear-gradient(#2a2c38,#0c0d16)"></span>` : `<img class="th" data-img="thumb:${esc(e.key)}" alt="">`}${esc(e.name)}</button>`).join("");
    const swatches = ["#00ffd0", "#35d6ff", "#4a7bff", "#9b4dff", "#ff3fae", "#ff4040", "#ffb020", "#ffffff"];
    const colors = l.colors.map((c, i) => `<div class="row" style="flex-wrap:wrap;margin-bottom:10px">
        ${l.colorCount > 1 ? `<span class="small" style="width:100%">${i ? "Segunda cor" : "Cor principal"}</span>` : ""}
        ${swatches.map(x => `<button class="sw ${x === c.toLowerCase() ? "cur" : ""}" style="background:${x}" data-color="${x}" data-index="${i}" aria-label="cor ${x}"></button>`).join("")}
        ${picker(col(c, "#ffffff"), `data-pick-color="${i}"`, "outra cor")}</div>`).join("");
    return `<div class="title"><h1>Iluminação</h1><button class="btn" data-act="lights">${ic("power")}${data.lightsOn ? "Apagar luzes" : "Acender luzes"}</button></div>
    <div class="strip"><button class="g dev ${all ? "sel" : ""}" data-target="all">${ring(data.lightsOn ? (all ? l.colors[0] : "#00ffd0") : "")}<div class="nm">${ic("grid")}<span>Todos</span></div><div class="small">Sincronizado</div></button>
      ${devs.map(x => devCard(x, `data-target="${esc(x.id)}"`, x.id === l.target ? "sel" : "")).join("")}</div>
    ${l.locked ? `<div class="g box note">${esc(l.locked)}</div>` : ""}
    ${chosen && !l.locked ? `<div class="g box row"><div class="grow"><b>${esc(chosen.name)}</b><div class="small">${chosen.off ? "Desligado" : "Ligado"}</div></div>${toggle(!chosen.off, `data-act="power" data-id="${esc(chosen.id)}"`, "ligar este aparelho")}</div>` : ""}
    <div class="g box">
      <div class="g tabs">${[["fx", "pulse", "Efeitos"], ["custom", "settings", "Personalizado"], ["dyn", "sparkles", "Dinâmico"]].map(t => `<button class="${tab === t[0] ? "on" : ""}" data-tab="${t[0]}">${ic(t[1])}${t[2]}</button>`).join("")}</div>
      <b style="display:block;margin:12px 0 8px;font-size:15px">${tab === "dyn" ? "Efeitos que atravessam a mesa" : tab === "fx" ? "Efeito de iluminação" : "Monte o seu"}</b>
      ${tab === "custom" ? `<p class="muted">Canvas, vídeo ou GIF, pintura tecla por tecla, calibração de cor e os ajustes de teclado e mouse são feitos na tela do PC, daqui mesmo.</p><button class="btn p wide" data-open="canvas">${ic("monitor")}Abrir o Canvas na tela do PC</button>` : `<div class="grid3">${tiles}</div>`}
      ${l.hasBrightness && !l.locked ? `<div class="row" style="margin-top:16px">${ic("sun")}<span class="muted">Brilho</span>${slider("brightness", l.brightness, 0, 100, "%")}</div>` : ""}
      ${l.hasSpeed && !l.locked ? `<div class="row" style="margin-top:14px">${ic("gauge")}<span class="muted">Velocidade</span>${slider("speed", l.speed, 1, 100, "")}</div>` : ""}
    </div>
    ${l.colorCount && !l.locked ? `<div class="g box">${sec("palette", "Cores")}${colors}</div>` : ""}`;
  },

  fans: () => {
    const s = data.sensors, temps = [["CPU", s.cpu], ["GPU", s.gpu]].concat(s.ssd != null ? [["SSD", s.ssd]] : []);
    return `<h1>Fans</h1>
    <div class="grid${temps.length}">${temps.map(t => `<div class="g box" style="text-align:center"><div class="small">${t[0]}</div><b style="font-size:21px">${show(t[1], "°C")}</b></div>`).join("")}</div>
    ${s.failsafe ? `<div class="g box err">Modo de segurança ativo: fans controladas em 100%.</div>` : ""}
    ${s.error ? `<div class="g box note">${esc(s.error)}</div>` : ""}
    ${data.fans.length ? `<div class="g box">${sec("bolt", "Perfil para todas as fans")}<div class="chips">${FAN_PRESETS.map(p => `<button class="${data.preset === p[0] ? "on" : ""}" data-act="fan_preset" data-preset="${p[0]}">${p[1]}</button>`).join("")}</div></div>` : empty("Nenhuma fan controlável encontrada.")}
    <button class="btn wide" data-open="fans">${ic("monitor")}Curvas, nomes e painel: abrir na tela do PC</button>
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
    ${x.pads.map(p => `<div class="g box">${sec("pad", p.name)}${p.hasLight ? `<div class="chips">${[["sync", "Seguir efeitos"], ["color", "Cor fixa"], ["off", "Apagada"]].map(o => `<button class="${p.light === o[0] ? "on" : ""}" data-act="pad_light" data-id="${esc(p.id)}" data-light="${o[0]}">${o[1]}</button>`).join("")}${picker(col(p.color, "#5fe1ff"), `data-pad-color="${esc(p.id)}"`, "cor do controle")}</div>` : `<div class="small">Sem barra de luz.</div>`}</div>`).join("") || `<div class="g box">${sec("pad", "Controles")}${empty("Nenhum controle conectado.")}</div>`}
    ${isen.detected ? `<div class="g box row">${ic("fan", "color:var(--accent);width:26px;height:26px")}<div class="grow"><b>Isengard</b><div class="small">${isen.enabled ? "Enviando " + show(isen.temp, "°C") + " ao display" : "Envio pausado"}</div></div>${toggle(isen.enabled, `data-act="isengard" data-on="${!isen.enabled}"`, "display do Isengard")}</div>` : ""}
    ${lcd.detected ? `<div class="g box">${sec("monitor", "Tela do water cooler")}${lcd.themes.length ? `<div class="chips">${lcd.themes.map(t => `<button class="${t.active ? "on" : ""}" data-act="lcd_theme" data-id="${esc(t.id)}">${esc(t.name)}</button>`).join("")}</div>` : empty("Salve um perfil da tela no PC para trocar por aqui.")}</div>` : ""}
    <div class="g box">${sec("keyboard", "Teclado e mouse")}
      <div class="row line"><span class="grow">Auto clique (${esc(x.autoclick.combo)})${x.autoclick.error ? `<div class="note">${esc(x.autoclick.error)}</div>` : ""}</span>${toggle(x.autoclick.enabled, `data-act="autoclick" data-on="${!x.autoclick.enabled}"`, "auto clique")}</div>
      ${x.macros.map(m => `<div class="row line"><span class="grow">${esc(m.name)}</span><button class="btn" data-act="macro" data-id="${esc(m.id)}">${ic("play")}Rodar</button></div>`).join("") || `<div class="small">Nenhum macro ainda. Crie na tela do PC.</div>`}</div>
    <button class="btn wide" data-open="home">${ic("monitor")}Mouse, teclado, tela do cooler: abrir na tela do PC</button>`;
  },

  settings: () => {
    const own = store.get("theme") || "pc";
    return `<h1>Ajustes</h1>
    <div class="g box">${sec("palette", "Tema neste celular")}<div class="grid2">${THEMES.map(t => { const c = assets.themes[t === "pc" ? data.theme : t] || assets.themes.syntra; return `<button class="g tile ${own === t ? "sel" : ""}" data-theme="${t}"><span class="th" style="display:block;background:linear-gradient(135deg,${c.bg} 40%,${c.fill},${c.fill2})"></span>${TNAME[t]}</button>`; }).join("")}</div></div>
    <div class="g box">${sec("link", "Conexão")}<div class="row line"><span class="dot"></span><span class="grow">${esc(data.pc)} · Syntra ${esc(data.version)}</span></div><div class="row line"><span class="grow">Desconectar este celular</span><button class="btn" data-leave>Sair</button></div></div>`;
  }
};

const NAV = [["home", "home", "Início"], ["devices", "image", "Dispositivos"], ["pc", "monitor", "Tela do PC"], ["fans", "fan", "Fans"], ["menu", "grid", "Menu"]];
const SIDE = [["games", "game", "RGB ON GAME"], ["pc", "monitor", "Tela do PC (tudo)"], ["home", "home", "Início"], ["devices", "image", "Dispositivos"], ["fans", "fan", "Fans"], ["overlay", "gauge", "Overlay"],
  ["optimize", "bolt", "Otimização"], ["profiles", "profiles", "Perfis"], ["extras", "pad", "Controles e telas"], ["settings", "settings", "Ajustes"]];
const NEEDS = { home: "sensors", devices: "lighting", fans: "fans", games: "games", overlay: "overlay", optimize: "optimize", profiles: "profiles", extras: "extras", settings: "pc", pc: "pc" };

function render() {
  if (!token) screen = "pin";
  const pin = screen === "pin";
  const remote = screen === "pc";
  $("#app").classList.toggle("remote", remote);
  $("#head").hidden = pin || remote; $("#nav").hidden = pin || remote; $("#offline").hidden = pin || !offline;
  const ready = pin || (assets && data && data[NEEDS[screen]] !== undefined);
  const key = JSON.stringify([screen, tab, store.get("theme"), ready && !pin ? (remote ? data.remote : data) : null]);
  // não redesenha à toa, nem por cima de quem está arrastando uma barra ou escolhendo uma cor
  if (key === drawn || holding) return;
  drawn = key;
  if (!ready) { $("#main").innerHTML = empty("Carregando…"); return; }
  const strip = $(".strip"), left = strip ? strip.scrollLeft : 0;
  $("#main").innerHTML = SCREENS[screen]();
  if ($(".strip")) $(".strip").scrollLeft = left;
  if (!pin) {
    $("#head").innerHTML = `<img src="/icon.png" alt=""><div class="brand">SYNTRA <b>STUDIO</b></div><div class="grow"></div>
      <button class="g pill" data-go="profiles">${ic("user", "width:15px;height:15px")}<span>${esc(data.profile || "Perfil: nenhum")}${data.profileDirty && data.profile ? " •" : ""}</span></button>
      <button class="ib" data-cycle aria-label="Trocar o tema">${ic(TICON[themeName()], themeName() === "syntra" ? "color:var(--accent)" : "")}</button>`;
    $("#nav").innerHTML = NAV.map(n => `<button class="${screen === n[0] || (n[0] === "menu" && !NAV.some(x => x[0] === screen)) ? "on" : ""}" data-go="${n[0]}">${ic(n[1])}${n[2]}</button>`).join("");
    $("#side").innerHTML = SIDE.map((s, i) => `<button class="item ${i === 0 ? "game" : ""} ${screen === s[0] && i ? "on" : ""}" data-go="${s[0]}">${ic(s[1])}${s[2]}</button>`).join("")
      + `<div class="grow"></div><div class="g box row"><span class="dot"></span><div><b>Conectado</b><div class="small">${esc(data.pc)}</div></div></div>`;
  }
  hydrate();
  if (remote && data.remote) startPad();
}

/* imagens pedem a chave, então não dá para usar src direto */
function hydrate() {
  document.querySelectorAll("img[data-img]").forEach(async img => {
    const key = img.dataset.img;
    if (!images.has(key)) {
      if (images.size > 200) { images.forEach(p => p.then(u => u && URL.revokeObjectURL(u))); images.clear(); }
      images.set(key, fetch("/api/image?id=" + encodeURIComponent(key), { headers: { Authorization: "Bearer " + token } })
        .then(r => r.ok ? r.blob() : null).then(b => b ? URL.createObjectURL(b) : null).catch(() => { images.delete(key); return null; }));
    }
    const url = await images.get(key);
    if (url) img.src = url;
  });
}

/* ---------------------------------------------------------------- janelas de pergunta */
function modal(html, onOk) {
  const box = $("#modal");
  box.innerHTML = `<div class="modal"><div>${html}<div class="grid2"><button class="btn" data-no>Cancelar</button><button class="btn p" data-yes>Confirmar</button></div></div></div>`;
  box.querySelector("[data-no]").onclick = () => { box.innerHTML = ""; };
  box.querySelector("[data-yes]").onclick = () => { onOk(box); box.innerHTML = ""; };
}

/* ---------------------------------------------------------------- tela do PC (controle total) */
const view = { zoom: 1, x: 0, y: 0, drag: false, mods: new Set() };
let frameId = 0, frameUrl = "", looping = false, sending = Promise.resolve(), lastMove = 0;

function remoteInput(args) {
  sending = sending.then(() => call("/api/action", { action: "input", args })).catch(e => toast(e.message));
  return sending;
}

async function frameLoop() {
  if (looping) return;
  looping = true;
  while (screen === "pc" && token && $("#frame")) {
    let wait = 90;
    if (document.hidden) wait = 500;
    else try {
      const res = await fetch("/api/screen?since=" + frameId, { headers: { Authorization: "Bearer " + token }, cache: "no-store" });
      if (res.status === 401) { unpair(); break; }
      if (res.status === 200) {
        const next = Number(res.headers.get("X-Frame")), url = URL.createObjectURL(await res.blob());
        const img = $("#frame");
        if (!img) break;
        const old = frameUrl;
        img.onload = () => { if (old) URL.revokeObjectURL(old); if ($("#wait")) $("#wait").hidden = true; apply(); };
        img.src = url; frameUrl = url; frameId = next; offline = false;
      } else if (res.status === 204) wait = 250;
      else { const j = await res.json().catch(() => ({})); toast(j.message || "O PC não mandou a tela."); wait = 2000; }
    } catch (e) { wait = 1500; offline = true; }
    $("#offline").hidden = !offline;
    await new Promise(r => setTimeout(r, wait));
  }
  looping = false;
}

function apply() {
  const img = $("#frame"), pad = $("#pad");
  if (!img) return;
  const w = img.offsetWidth * view.zoom, h = img.offsetHeight * view.zoom;
  view.x = Math.min(0, Math.max(view.x, Math.min(0, pad.clientWidth - w)));
  // menor que o espaço: fica no meio; maior: arrasta até a borda
  view.y = h <= pad.clientHeight ? (pad.clientHeight - h) / 2 : Math.min(0, Math.max(view.y, pad.clientHeight - h));
  img.style.transform = `translate(${view.x}px,${view.y}px) scale(${view.zoom})`;
}

function zoomTo(z, cx, cy) {
  const pad = $("#pad");
  if (cx === undefined) { cx = pad.clientWidth / 2; cy = pad.clientHeight / 2; }
  z = Math.max(1, Math.min(5, z));
  view.x = cx - (cx - view.x) * z / view.zoom; view.y = cy - (cy - view.y) * z / view.zoom; view.zoom = z;
  apply();
}

/* ponto da tela do celular -> posição de 0 a 1 dentro da janela do PC */
function at(e) {
  const r = $("#frame").getBoundingClientRect();
  if (!r.width || e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) return null;
  return { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height };
}

function startPad() {
  const pad = $("#pad");
  padding = true;
  frameId = 0;
  if (frameUrl) $("#frame").src = frameUrl;
  const fingers = new Map();
  let mode = "", start = null, hold = 0, pinch = null, scrolled = 0;
  const spread = () => { const [a, b] = [...fingers.values()]; const r = pad.getBoundingClientRect(); return { d: Math.hypot(a.x - b.x, a.y - b.y), cx: (a.x + b.x) / 2 - r.left, cy: (a.y + b.y) / 2 - r.top }; };

  pad.onpointerdown = e => {
    e.preventDefault();
    pad.setPointerCapture(e.pointerId);
    fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    clearTimeout(hold);
    if (fingers.size === 2) {
      if (mode === "drag") remoteInput({ type: "up", ...start.pc });
      mode = "pinch"; pinch = spread();
      return;
    }
    if (fingers.size > 2) return;
    const pc = at(e);
    if (!pc) { mode = ""; return; }
    start = { x: e.clientX, y: e.clientY, pc, last: { x: e.clientX, y: e.clientY }, now: pc };
    mode = "wait";
    if (view.drag) { mode = "drag"; remoteInput({ type: "down", ...pc }); return; }
    hold = setTimeout(() => { mode = "held"; if (navigator.vibrate) navigator.vibrate(30); }, 400);
  };

  pad.onpointermove = e => {
    if (!fingers.has(e.pointerId)) return;
    fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (mode === "pinch" && fingers.size === 2) {
      const now = spread();
      view.x += now.cx - pinch.cx; view.y += now.cy - pinch.cy;
      zoomTo(view.zoom * now.d / (pinch.d || now.d), now.cx, now.cy);
      pinch = now;
      return;
    }
    if (!start || fingers.size !== 1) return;
    const far = Math.hypot(e.clientX - start.x, e.clientY - start.y) > 9;
    const pc = at(e) || start.now;
    start.now = pc;
    if (mode === "wait" && far) { clearTimeout(hold); mode = "scroll"; scrolled = 0; }
    if (mode === "held" && far) { mode = "drag"; remoteInput({ type: "down", ...start.pc }); }
    if (mode === "scroll") {
      const r = $("#frame").getBoundingClientRect();
      scrolled += (e.clientY - start.last.y) * ($("#frame").naturalHeight / r.height || 1) * 2;
      start.last = { x: e.clientX, y: e.clientY };
      if (Math.abs(scrolled) >= 40 && Date.now() - lastMove > 70) { lastMove = Date.now(); remoteInput({ type: "wheel", ...start.pc, dy: Math.round(scrolled) }); scrolled = 0; }
    }
    if (mode === "drag" && Date.now() - lastMove > 60) { lastMove = Date.now(); remoteInput({ type: "move", ...pc }); }
  };

  const end = (e, cancelled) => {
    if (!fingers.delete(e.pointerId)) return;
    clearTimeout(hold);
    if (mode === "pinch") { if (!fingers.size) mode = ""; return; }
    if (mode === "drag") remoteInput({ type: "up", ...start.now });
    else if (!cancelled && mode === "wait") remoteInput({ type: "tap", ...start.pc });
    else if (!cancelled && mode === "held") remoteInput({ type: "menu", ...start.pc });
    else if (mode === "scroll" && Math.round(scrolled)) remoteInput({ type: "wheel", ...start.pc, dy: Math.round(scrolled) });
    mode = "";
  };
  pad.onpointerup = e => end(e, false);
  pad.onpointercancel = e => end(e, true);
  pad.oncontextmenu = e => e.preventDefault();
  $("#frame").style.transform = "";
  document.querySelector('[data-pad="drag"]').classList.toggle("on", view.drag);
  view.zoom = 1; view.x = view.y = 0; view.mods.clear();
  frameLoop();
}

function padButton(what, button) {
  if (what === "in") zoomTo(view.zoom * 1.5);
  if (what === "out") zoomTo(view.zoom / 1.5);
  if (what === "fit") { view.zoom = 1; view.x = view.y = 0; apply(); }
  if (what !== "keys" && what !== "drag") return;
  if (what === "drag") { view.drag = !view.drag; button.classList.toggle("on", view.drag); toast(view.drag ? "Deslizar agora arrasta (bom para barras)" : "Deslizar rola a página"); }
  if (what === "keys") { $("#keys").hidden = !$("#keys").hidden; button.classList.toggle("on", !$("#keys").hidden); apply(); }
}

function pressKey(key) {
  remoteInput({ type: "key", key, mods: [...view.mods] });
  view.mods.clear();
  document.querySelectorAll("[data-mod]").forEach(b => b.classList.remove("on"));
}
addEventListener("resize", apply);

/* ---------------------------------------------------------------- eventos */
function go(to) {
  if (to === "menu") { $("#drawer").classList.toggle("open"); return; }
  $("#drawer").classList.remove("open");
  screen = to; drawn = ""; padding = false; render(); scrollTo(0, 0); refresh();
}

document.addEventListener("click", e => {
  if (e.target.id === "drawer" || e.target.classList.contains("wrap")) return $("#drawer").classList.remove("open");
  const el = e.target.closest("[data-go],button");
  if (!el || el.closest("#modal") || el.closest("form")) return;  // formulários têm o próprio evento
  const d = el.dataset;
  if (d.go) return go(d.go);
  if (d.open) return act("open", { page: d.open }, true).then(() => go("pc"));
  if (d.target) { target = d.target; return go("devices"); }
  if (d.tab) { tab = d.tab; drawn = ""; return render(); }
  if (d.theme) { store.set("theme", d.theme); drawn = ""; setTheme(); return render(); }
  if ("cycle" in d) {
    const next = ["syntra", "black", "light"][(["syntra", "black", "light"].indexOf(themeName()) + 1) % 3];
    store.set("theme", next); drawn = ""; setTheme(); toast("Tema " + TNAME[next]); return render();
  }
  if ("leave" in d) return modal("<b>Desconectar este celular?</b><p class='small'>Para voltar, digite o PIN do PC de novo.</p>", unpair);
  if (d.pad) return padButton(d.pad, el);
  if (d.mod) { view.mods.has(d.mod) ? view.mods.delete(d.mod) : view.mods.add(d.mod); return el.classList.toggle("on", view.mods.has(d.mod)); }
  if (d.key) return pressKey(d.key);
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
});
/* uma barra solta sem mudar de valor não dispara "change" */
["pointerup", "pointercancel"].forEach(name => document.addEventListener(name, e => {
  if (e.target.type === "range") setTimeout(() => { holding = false; }, 0);
}));
/* enquanto o seletor de cor está aberto, a tela não é redesenhada por baixo dele */
document.addEventListener("focusin", e => { if (e.target.type === "color") holding = true; });
document.addEventListener("focusout", e => { if (e.target.type === "color") holding = false; });

document.addEventListener("submit", e => {
  e.preventDefault();
  if (e.target.id === "pair") pair($("#pin").value.replace(/\D/g, ""));
  if (e.target.id === "type") {
    const box = $("#typed"), text = box.value;
    if (!text) return pressKey("enter");
    // com Ctrl/Alt/Win marcado, uma letra vira atalho (ex.: Ctrl + C)
    if (view.mods.size && /^[a-z0-9]$/i.test(text)) pressKey(text.toLowerCase());
    else remoteInput({ type: "text", text });
    box.value = "";
  }
});

setInterval(() => { if (!document.hidden && screen !== "pin" && !(screen === "pc" && data && data.remote)) refresh(); }, 2000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

const fromQr = /(?:^#|&)pin=(\d{6})/.exec(location.hash);
if (location.hash) history.replaceState(null, "", location.pathname);  // o PIN não fica no endereço
render();
if (token) refresh();
else if (fromQr) pair(fromQr[1]);
