// ==UserScript==
// @name         Лимиты → пульт
// @version      1.8
// @description  Читает открытую страницу лимитов и шлёт цифры на локальный пульт. Не читает cookies, localStorage и токены; никуда, кроме 127.0.0.1, не ходит.
// @match        https://claude.ai/*
// @match        https://app.devin.ai/*
// @grant        GM_xmlhttpRequest
// @grant        GM.xmlHttpRequest
// @connect      127.0.0.1
// @run-at       document-idle
// @noframes
// ==/UserScript==

"use strict";

// ---- настройки ----
const PULT = "http://127.0.0.1:8787";        // адрес пульта (без косой черты); меняя хост — правь и @connect в шапке
const RELOAD_MIN = 1;                   // раз в столько минут перезагружать свою вкладку (страница лимитов сама цифры не обновляет); 0 — не перезагружать
const SCAN_GAP_MS = 5000;               // разбор страницы не чаще, чем раз в 5 с
const RESEND_MS = 60000;                // повторная проверка и повтор после ошибки отправки — раз в минуту
const RESEND_SAME_MS = 12 * 60000;      // тот же отчёт повторяем раз в ~12 мин: отметке «нет данных» это
                                       // возвращает видимость, а редкий повтор цифр снимает зависшую у
                                       // сервера отметку другой вкладки (приём отчёта с цифрами её снимает)
const RES_TOL_MS = 5 * 60000;           // сдвиг времени сброса меньше 5 мин — то же значение (отсчёт плывёт каждую минуту)

// ---- разбор текста страницы (чистые функции, без DOM) ----
// Вид страниц может меняться: при неуверенном разборе отдаём «нет данных», а не выдуманные цифры.

const USED_RE = /(?<![\d.])(\d{1,3})(?!\.\d)\s*%\s*used/gi;        // «34% used»; (?<!\d) — «1000%» не даст «0»
const RES_RE = /(?:^|\n|[·•|>—–]|-[ \t])[ \t]*resets?[ \t]+([^\n%]{1,60})/gi;   // «Resets Tue 1:50 AM» — с начала строки или после разделителя («Session · Resets in 3 hr», « - »); проза вроде «doesn't reset your week» или «auto-resets» не считается
const LOGIN_RE = /\b(log ?in|sign ?in|sign ?up|continue with google|create account)\b|войти|зарегистрир/i;

const WD3 = { sun: 0, mon: 1, tue: 2, wed: 3, thu: 4, fri: 5, sat: 6 };

// якорь — заголовок раздела лимитов, не метка окна: «current session» бывает и названием чата в сайдбаре
const ANCHOR_RE = /your (?:included )?usage|usage & limits|daily quota|weekly quota/i;
function anchorText(text) {
  // разбираем с начала раздела лимитов: выше — меню настроек и боковая панель с названиями чатов;
  // а всё после «usage by product» — доли по продуктам, их не трогаем. Якорь — первое совпадение,
  // за которым близко идёт «Resets»: чат в сайдбаре с названием «your usage notes» якорем не станет
  const p = /usage by product/i.exec(text);
  const scoped = p ? text.slice(0, p.index) : text;
  for (const m of scoped.matchAll(new RegExp(ANCHOR_RE.source, ANCHOR_RE.flags + "g")))
    if (/\bresets?\b/i.test(scoped.slice(m.index + m[0].length, m.index + m[0].length + 1000)))
      return scoped.slice(m.index);
  return scoped;
}

function ctxLines(s) {
  // до трёх ближайших непустых строк: подпись окна стоит рядом с цифрой, сайдбар — дальше
  const lines = s.split("\n").map(x => x.trim()).filter(Boolean);
  return lines.slice(-3).join("\n");
}

function ctxStart(pre, base) {
  // индекс (в тексте) начала блока ≤3 ближайших непустых строк — «Resets» привязываем к цифре
  // только из того же блока: строка сброса дальше — не её время (например «Resets» после цифры чужого окна)
  const idx = [];
  for (const m of pre.matchAll(/\S[^\n]*/g)) idx.push(base + m.index);
  return idx.length > 3 ? idx[idx.length - 3] : base;
}

// подпись окна — по строкам контекста без строк «Resets …» (в них бывает «next week» — не подпись окна)
// и без строк «N% used» — это цифра предыдущего окна, а не подпись
const labelOf = (ctx) => ctx.split("\n").filter(l => !/^resets?\b/i.test(l) && !/^\s*\d+\s*%\s*used\s*$/i.test(l)).join("\n");

function scanMarks(text) {
  // «N% used» и «Resets …» в порядке следования по тексту
  const marks = [];
  for (const m of text.matchAll(USED_RE)) {
    const v = +m[1];
    if (v <= 100) marks.push({ t: "u", i: m.index, v });
  }
  for (const m of text.matchAll(RES_RE)) {
    const off = /resets?/i.exec(m[0]).index;      // совпадение начинается с разделителя — метка на самом слове
    marks.push({ t: "r", i: m.index + off, s: m[1] });
  }
  marks.sort((a, b) => a.i - b.i);
  return marks;
}

function resetToISO(s, now, spanOut, approxOut) {
  // «in 3 hr 20 min» | «in 12 hours» | «Thu 12:00 PM» | «Tue 1:50 AM» → ISO или null.
  // Абсолютные даты («Mar 9, 2027…») бывают только у строк «Expires …», а они в разбор не берутся — здесь их нет.
  s = String(s || "").trim().replace(/[.,;:]+$/, "");
  if (!s) return null;
  let m = /^in\s+(.+)$/i.exec(s);
  if (m) {
    let ms = 0, ok = false, mm, fine = Infinity;
    const re = /(\d+)\s*(weeks?|w|days?|d|hours?|hrs?|hr|h|minutes?|mins?|min|m)\b/gi;
    while ((mm = re.exec(m[1]))) {
      const n = +mm[1], u = mm[2].toLowerCase();
      const f = u[0] === "w" ? 7 * 86400e3 : u[0] === "d" ? 86400e3 : u[0] === "h" ? 3600e3 : 60e3;
      ms += n * f;
      if (f < fine) fine = f;
      ok = true;
    }
    // страница округляет «in 12 hours» вниз до целой единицы — берём верхнюю границу (+1 мельчайшая),
    // иначе вычисленный сброс раньше настоящего пометил бы живую цифру «устаревшей» (пометка покажется
    // позже настоящего сброса — у «in 5 days» это грубая оценка, см. README)
    if (spanOut) spanOut[0] = ms;
    if (ok && approxOut) approxOut[0] = true;        // «in N» — грубая величина, помечаем «≈»
    return ok ? new Date(now.getTime() + ms + fine).toISOString() : null;
  }
  m = /^(sun|mon|tue|wed|thu|fri|sat)[a-z]*[.\s,]+(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?\b/i.exec(s);
  if (m) {
    const wd = WD3[m[1].toLowerCase().slice(0, 3)];
    if (wd === undefined || +m[2] < 1 || +m[2] > 12 || +(m[3] || 0) > 59) return null;
    const d = new Date(now);
    d.setHours((+m[2]) % 12 + (m[4].toLowerCase() === "p" ? 12 : 0), +(m[3] || 0), 0, 0);
    let add = (wd - d.getDay() + 7) % 7;
    if (add === 0 && d <= now) add = 7;               // «в этот день, но время уже прошло» — через неделю
    d.setDate(d.getDate() + add);
    if (spanOut) spanOut[0] = 7 * 86400e3;
    return d.toISOString();
  }
  // 1.7: окно 5 ч у Claude пишет «Resets at 7:30 PM» — сегодня в это время, а если оно уже прошло — завтра
  m = /^at\s+(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?$/i.exec(s);
  if (m) {
    if (+m[1] < 1 || +m[1] > 12 || +(m[2] || 0) > 59) return null;
    const d = new Date(now);
    d.setHours((+m[1]) % 12 + (m[3].toLowerCase() === "p" ? 12 : 0), +(m[2] || 0), 0, 0);
    if (d <= now) d.setDate(d.getDate() + 1);
    if (spanOut) spanOut[0] = 86400e3;
    return d.toISOString();
  }
  // прочих форматов в живых образцах не встречалось: «in N», «Thu 12:00 PM», «at 7:30 PM» — всё, что страницы
  // реально показывают; незнакомый текст → null (поле сброса не шлём), а не гадание
  return null;
}

// «Resets in 12 hours» — грубая величина: now+12h на каждом разборе ползёт вперёд, а время сброса на деле стоит.
// Считаем ISO один раз на текст: сменится «12 hours» → «11 hours» — пересчитаем; дрейфа метки нет.
const resetCache = new Map();
// один текст сброса — одно время, даже когда оно прошло: «Resets Thu» на устаревшей вкладке
// пересчитывать нельзя — из старой страницы получится будущее время и пометка «устарела» пропадёт.
// Смена эпохи цифр (scan → numKey) чистит кэш: то же «Resets Thu» уже следующего окна — считаем заново.
function resetCached(s, now, approxOut) {
  const k = String(s || "").trim();
  if (resetCache.has(k)) {                            // LRU: повторный текст — в конец, живым записям не грозит предел
    const v = resetCache.get(k);
    resetCache.delete(k); resetCache.set(k, v);
    // срок записи — естественный цикл текста: «in 12 hours» держим ~сутки, «Resets Thu» — неделю.
    // Внутри цикла — то же ISO, даже прошедшее (устаревшую страницу не «омолаживаем»); за циклом тот же
    // текст — уже следующее окно, пересчитываем (иначе 0 % неделю носил бы прошедший сброс)
    if (Date.parse(v.iso) + v.span > now.getTime()) {
      if (approxOut) approxOut[0] = v.approx;
      return v.iso;
    }
    resetCache.delete(k);
  }
  if (resetCache.size > 200) {                        // «in 3 hr 20 min» даёт новый текст в минуту — держим предел.
    let n = 100;                                      // вытесняем старейшие, не весь кэш: полная очистка пересчитала бы
    for (const old of resetCache.keys()) {            // «Resets Thu» устаревшей вкладки в будущее — то, от чего кэш
      resetCache.delete(old); if (!--n) break;        // и защищает
    }
  }
  const spanOut = [], ap = [];
  const iso = resetToISO(s, now, spanOut, ap);
  if (iso) resetCache.set(k, { iso, span: spanOut[0] || 86400e3, approx: !!ap[0] });  // неразобранное не кэшируем
  if (approxOut) approxOut[0] = !!ap[0];
  return iso;
}

function noData(text, def) {
  // ни одного процента: отдельно помечаем страницу входа (login) и прочую неудачу разбора (parse).
  // Признаки входа ищем, только когда якоря раздела лимитов в тексте нет: на самой странице лимитов
  // название чата вроде «sign up flow» в сайдбаре не должно давать ложную отметку «нет входа»
  const login = !ANCHOR_RE.test(text) && LOGIN_RE.test(text.slice(0, 4000));
  return { ok: false, login, reason: login ? "страница входа — нет входа в аккаунт" : def };
}

function parseClaude(text, now) {
  // Окна по «N% used»: первая пара «Resets … / N%» после «Current session» — сессия (5 ч),
  // следующая — неделя (все модели). «Fable reset / Expires …» — предложение сброса, а не расход:
  // процента Fable на странице нет, такой процент пропускаем (fable_weekly — только вручную).
  now = now || new Date();
  const body = anchorText(text);
  const low = body.toLowerCase(), marks = scanMarks(low), out = {};
  let res = null, prev = 0, labeled = false;
  const rows = [];
  for (const mk of marks) {
    if (mk.t === "r") { res = mk; continue; }
    const segStart = prev || Math.max(0, mk.i - 2000);
    const pre = low.slice(segStart, mk.i);
    const ctx = labelOf(ctxLines(pre));                 // подпись — без строк «Resets …»
    const bound = ctxStart(pre, segStart);
    prev = mk.i;
    if (/fable|week|session/.test(ctx)) labeled = true;
    rows.push({ mk, ctx, rm: res && res.i >= bound ? res : null });
    res = null;
  }
  if (!rows.length) return noData(text, "нет цифр на странице");
  if (!labeled) return { ok: false, login: false, reason: "цифры без подписей — разбор сомнителен" };
  for (const { mk, ctx, rm } of rows) {
    let key;
    if (ctx.indexOf("fable") >= 0) key = null;                        // «Fable reset» — не расход: процент не отправляем
    else if (/(week|all models)/.test(ctx) && ctx.indexOf("session") < 0) key = "weekly";
    else if (ctx.indexOf("session") >= 0) key = "daily";
    // позиция — только хвост после сессии и только без своей подписи: недельное окно всех моделей
    // заголовка не имеет. Окно с чужой подписью («Sonnet only») пропускаем, а не хватаем за «weekly» —
    // иначе двойка «weekly» давала бы вечную отметку «разбор не удался»
    else key = !ctx.trim() && out.daily != null ? "weekly" : null;
    if (!key) continue;
    if (out[key] != null)                                    // два окна на одно место — молча перезаписать нельзя
      return { ok: false, login: false, reason: "два окна с одной подписью — разбор сомнителен" };
    out[key] = mk.v;
    const rkey = key === "daily" ? "daily_resets" : key === "weekly" ? "weekly_resets" : null;
    const ap = [];
    const riso = rkey && rm && resetCached(rm.s, now, ap);
    if (riso) { out[rkey] = riso; if (ap[0]) out[rkey + "_approx"] = true; }        // не разобранный/отсутствующий сброс не шлём — null затирал бы верное время другого источника
  }
  if (out.daily == null && out.weekly == null && out.fable_weekly == null)
    return noData(text, "нет цифр на странице");
  return { ok: true, data: out };
}

function parseDevin(text, now) {
  // «Daily quota → 26% used → Resets in 12 hours», «Weekly quota → 18% used → Resets in 5 days»:
  // «Resets …» идёт СЛЕДОМ за своей цифрой (у Claude — перед). Нужны обе цифры, иначе «нет данных».
  // Доллары (on-demand) не разбираем — там нет «% used».
  now = now || new Date();
  const body = anchorText(text);
  const low = body.toLowerCase(), marks = scanMarks(low), rows = [];
  for (const mk of marks) {
    if (mk.t === "u") rows.push({ mk, rm: null });
    else if (rows.length) {
      // «Resets …» следом за процентом — того же окна; сброс дальше (после раздела on-demand) — не его
      const prev = rows[rows.length - 1];
      if (low.slice(prev.mk.i, mk.i).split("\n").filter(s => s.trim()).length <= 4) prev.rm = mk;
    }
  }
  if (!rows.length) return noData(text, "нет цифр на странице");
  if (rows.length > 2) return { ok: false, login: false, reason: "лишние цифры на странице — разбор сомнителен" };
  const out = {};
  let prev = 0, labeled = false;
  for (const row of rows) {
    const ctx = labelOf(ctxLines(low.slice(prev || Math.max(0, row.mk.i - 2000), row.mk.i)));
    prev = row.mk.i;
    if (/daily|week/.test(ctx)) labeled = true;
    row.ctx = ctx;
  }
  if (!labeled) return { ok: false, login: false, reason: "цифры без подписей — разбор сомнителен" };
  for (const { mk, ctx, rm } of rows) {
    const key = ctx.indexOf("daily") >= 0 ? "daily" : ctx.indexOf("week") >= 0 ? "weekly"
      : out.daily == null ? "daily" : "weekly";        // порядок — только при подписи у соседей
    if (out[key] != null)                                    // два окна на одно место — молча перезаписать нельзя
      return { ok: false, login: false, reason: "два окна с одной подписью — разбор сомнителен" };
    out[key] = mk.v;
    const ap = [];
    const riso = rm && resetCached(rm.s, now, ap);
    if (riso) {                                            // «Resets in N» — в точное время; без сброса поле не шлём (null затирал бы ручную подпись)
      out[key + "_reset"] = riso;
      if (ap[0]) out[key + "_reset_approx"] = true;        // «in N» — грубая оценка, на карточке «≈»
    }
  }
  if (out.daily == null || out.weekly == null) return { ok: false, login: false, reason: "вижу не обе цифры" };
  return { ok: true, data: out };
}

// ---- страница и отправка ----

const DEVIN_USAGE_RE = /^\/org\/[^/]+\/settings\/usage\/?$/;
function sourceOf(loc) {
  loc = loc || (typeof location !== "undefined" ? location : {});
  const h = loc.hostname || "", p = loc.pathname || "", hash = loc.hash || "";
  // настройки на claude.ai открываются #hash'ем поверх любой страницы: пока хеш указывает на usage —
  // окно лимитов открыто и разбираем его (текст на чужой странице берём только из блока оверлея — quotaText)
  if (h === "claude.ai") return /^\/settings\/usage\/?$/.test(p) || /^#?settings\/usage(?:[/?#]|$)/.test(hash) ? "claude" : null;
  // путь с именем организации — /org/<имя>/settings/usage (@match широкий, фильтруем сами)
  if (h === "app.devin.ai") return DEVIN_USAGE_RE.test(p) ? "devin" : null;
  return null;
}

// «Нет данных»: страница входа → login:false, иная неудача разбора → parse:false.
// Текст причины сервер ставит сам по типу отметки — поле reason в схеме отчёта нет.
const noDataPayload = (r) => r.login ? { login: false } : { parse: false };

// вкладка сама — вид лимитов (/new с окном настроек или /settings/usage), а не чужая страница под оверлеем
const usagePath = (p) => p === "/new" || p === "/new/" || /^\/settings\/usage\/?$/.test(p);
// перезагружать можно только отдельную страницу лимитов: на /new и под оверлеем настроек — поле
// ввода с черновиком и вложениями, которых проверки не видят (правка управляемого React-поля не
// трогает defaultValue, файл с перетаскивания не в input[type=file]); угадать «безопасный» базовый
// путь под оверлеем нельзя — composer и вложения есть и на /, и на /project/<id> — поэтому
// перезагружаем только путь лимитов, а не любую страницу с хешем
// допустимый путь перезагрузки — свой у каждого источника: /org/<x>/settings/usage на claude.ai
// (src=claude по hash-оверлею) перезагружать нельзя — под ним чужая страница с полями
const RELOAD_RE = { claude: /^\/settings\/usage\/?$/, devin: DEVIN_USAGE_RE };
// 1.6: claude.ai открывает /settings/usage окном поверх чата — адрес /new#settings/usage. Такую вкладку
// разбираем, но не перезагружаем никогда: вложение, перетащенное в composer, живёт только в памяти React и
// проверкам не видно — даже пустые поля не доказывают, что терять нечего.
const canReload = (src, p, hash) => !!(RELOAD_RE[src] && RELOAD_RE[src].test(p));
// решение о перезагрузке — чистая функция (проверяется тестами): наша вкладка + безопасный путь +
// фон + свободна; одно «нет» — и перезагрузки не будет
// busy — функция: tabBusy обходит поля страницы, зовём её последней и только при прочих совпадениях
const shouldReload = (src, p, hidden, busyFn, hash) => !!(src && canReload(src, p, hash) && hidden && !(busyFn && busyFn()));

let domGen = 0, qtBody = null, qtGen = -1, qtVal = "", touched = false, touchedAt = 0, busyWhy = "";
function quotaText() {
  // innerText форсирует раскладку: на стримящемся чате каждые 5 с это тормозит — кэш до следующей мутации
  const body = document.body;
  if (body === qtBody && qtGen === domGen) return qtVal;
  // Текст блока лимитов на чужой странице под окном настроек: берём самый тесный элемент,
  // где есть заголовок раздела и «N% used» — переписка чата с теми же словами в разбор не попадает.
  // Подходящий кандидат на уровне должен быть один: при двусмысленности — «нет данных».
  // Проверяем по innerText (отрендеренный текст): textContent тянет содержимое вложенных script/template;
  // цена — раскладка у каждого кандидата, поэтому выше кэш по domGen (на стримящемся чате он почти
  // бесполезен — мутации идут постоянно; это осознанная плата за защиту от разбора чужого текста).
  const SKIP_TAGS = /^(script|style|noscript|template)$/i;
  const txt = (e) => typeof e.innerText === "string" ? e.innerText : (e && e.textContent) || "";
  const has = (e) => { if (!e || SKIP_TAGS.test(e.tagName || "")) return false;
    const t = txt(e); return ANCHOR_RE.test(t) && /% used/i.test(t); };
  // подходящий кандидат на уровне должен быть один: «возьмём последний» мог взять чужой чат с теми же
  // словами после оверлея — при двусмысленности безопаснее «нет данных», чем разбор чужого текста
  const pick = (list, pred) => {
    let m = null, n = 0;
    for (const e of list || []) if (pred(e)) { m = e; n += 1; }
    return n === 1 ? m : n > 1 ? false : null;
  };
  // сначала — диалог по роли/атрибуту: окно настроек — это он, переписка роли dialog не имеет.
  // Вложенные совпадения (aria-modal внутри role=dialog) — одно окно, а не двусмысленность: сворачиваем к внешнему
  const pickDlg = (list) => {
    let top = null;
    for (const e of list || []) if (has(e)) {
      if (!top) top = e;
      else if (top.contains && top.contains(e)) { /* внутренний — то же окно */ }
      else if (e.contains && e.contains(top)) top = e;   // внешний — то же окно
      else return false;
    }
    return top;
  };
  let c = body && body.querySelectorAll ? pickDlg(body.querySelectorAll('[role="dialog"], [aria-modal="true"]')) : null;
  let out = "";
  if (c === false) out = "";                        // два окна с текстом лимитов — разбор не рискуем
  else if (c) out = txt(c);
  else if ((typeof location === "undefined" || usagePath(location.pathname || "")) && has(body)) {
    // спуск по body — только на своей странице лимитов (/new или /settings/usage). На чужой (чат
    // под оверлеем) вставленная копия страницы лимитов дала бы чужие цифры со свежей меткой:
    // там разбираем только диалог, а не текст переписки. И кандидат должен содержать «Resets» —
    // у панели лимитов они всегда есть, у стороннего совпадения слов — как правило, нет.
    const hasDeep = (e) => has(e) && /\bresets?\b/i.test(txt(e));
    let el = body, depth = 0;
    for (;;) {
      const next = pick(el.children || [], hasDeep);
      if (next === false) { el = null; break; }     // ветка с двумя кандидатами — разбор не рискуем
      if (!next) break;
      if (++depth > 60) { el = null; break; }       // страховка от беглого спуска — с запасом над реальной
      el = next;                                    // вложенностью React-страниц (легко за десяток)
    }
    // совпадение только в самой странице (окно ещё не отрисовалось) — body чужой страницы не разбираем
    out = !el || el === body ? "" : txt(el);
  }
  // пустой результат не кэшируем: innerText зависит от видимости (hidden/class), а наблюдатель
  // ловит и смену атрибутов — перепроверить при следующем запуске дешевле, чем сидеть на промахе
  qtBody = body; qtGen = out ? domGen : -1; qtVal = out;
  return out;
}

// ключ посылки — всё содержимое отчёта, включая время сброса
const dedupKey = (src, payload) => src + "|" + JSON.stringify(payload);
// эпоха цифр — без *_resets/_reset и с сортировкой ключей: дрейфом сброса и перестановкой блоков метку данных не двигаем
const isResetsKey = (k) => /_resets?$/.test(k);          // у Claude — daily_resets, у Devin — daily_reset
const numKey = (src, d) => src + "|" + JSON.stringify(d, Object.keys(d)
  .filter(k => !isResetsKey(k) && !/_approx$/.test(k)).sort());   // *_approx — метка сброса, эпоху не двигает

// то же время сброса с точностью до RES_TOL_MS: «Resets in 3 hr 20 min» при каждом разборе даёт новое ISO
function sameResets(a, b) {
  if (a == null || b == null) return a == b;
  return Math.abs(Date.parse(a) - Date.parse(b)) < RES_TOL_MS;
}

let lastKey = "", lastSentAt = 0, inflightAt = 0, failAt = 0, deadKey = "", deadAt = 0, misses = 0, firstMissAt = 0;
let dataAt = 0, lastDataKey = "", dataCache = null, prevKey = "", prevAt = 0, timeShift = 0;
const nowMs = () => Date.now() + timeShift;      // время автомата; тесты двигают его scan({advanceMs})
const MISS_N = 3, MISS_MS = 15000;        // «нет данных» — после трёх промахов и не раньше 15 с
const INFLIGHT_MS = 20000;                // сторож зависшего запроса (менеджер не вызвал ни одного колбэка)

function _reset() {             // только для тестов: чистое состояние автомата scan()
  lastKey = ""; lastSentAt = 0; inflightAt = 0; failAt = 0; deadKey = ""; deadAt = 0;
  misses = 0; firstMissAt = 0; dataAt = 0; lastDataKey = ""; dataCache = null; prevKey = ""; prevAt = 0;
  timeShift = 0; resetCache.clear(); qtBody = null; qtGen = -1; qtVal = ""; touched = false; touchedAt = 0; busyWhy = "";
}

// Tampermonkey/Violentmonkey дают GM_xmlhttpRequest, Userscripts для Safari — GM.xmlHttpRequest.
const gmPost = (typeof GM_xmlhttpRequest === "function" && GM_xmlhttpRequest)
  || (typeof GM !== "undefined" && typeof GM.xmlHttpRequest === "function" && GM.xmlHttpRequest.bind(GM));

let reqSeq = 0;                                     // номер запроса: поздний колбэк зависшего не трогает новый
function post(src, payload, at) {
  const key = dedupKey(src, payload);             // ключ именно этого запроса — поздний 400 не убьёт новый отчёт
  // at — время, когда цифры изменились на странице (для отметок «нет данных» — время наблюдения).
  // Старые цифры не должны затирать свежие записи другого источника только потому, что их послали позже.
  const body = JSON.stringify(Object.assign({ source: src, at: at || new Date(nowMs()).toISOString() }, payload));
  const seq = ++reqSeq;
  inflightAt = nowMs();
  const alive = () => seq === reqSeq;             // сторож мог уже открыть следующий запрос — чужой колбэк не слушаем
  try {
    gmPost({
      method: "POST",
      url: PULT + "/api/quota",
      data: body,
      timeout: 15000,
      headers: { "Content-Type": "application/json", "X-Pult": "1" },
      onload: (r) => {
        if (!alive()) return;
        inflightAt = 0;
        // status === 0 у части менеджеров означает обрыв соединения в onload — доставкой считаем только 2xx
        const ok = r.status >= 200 && r.status < 300;
        failAt = ok ? 0 : nowMs();
        if (ok) { lastSentAt = nowMs(); if (key === deadKey) deadKey = ""; }
        if (!ok) {
          console.warn("[пульт] /api/quota ответил", r.status);   // тело не пишем — консоль чужой страницы
          // 4xx — ошибка постоянная (400 — схема, 403 — нет X-Pult/чужой Host, 404 — старый сервер без /api/quota):
          // часто повторять смысла нет — ключ и время отказа метим, редкий повтор (RESEND_SAME_MS от deadAt)
          // разрешён: конфиг/сервер исправят — тот же отчёт дойдёт сам, без смены цифр
          if (r.status === 400 || r.status === 403 || r.status === 404) { deadKey = key; deadAt = nowMs(); }
        } else try {
          const j = JSON.parse(r.responseText || "{}");
          if (j.result && j.result.skipped) console.warn("[пульт] /api/quota пропустил запись:", j.result.skipped);
        } catch (e) { /* не JSON — считаем доставкой */ }
      },
      onerror: () => { if (alive()) { inflightAt = 0; failAt = nowMs(); } },   // через RESEND_MS попробуем ещё раз
      ontimeout: () => { if (alive()) { inflightAt = 0; failAt = nowMs(); } },
      onabort: () => { if (alive()) { inflightAt = 0; failAt = nowMs(); } },
    });
  } catch (e) {
    inflightAt = 0; failAt = nowMs();
    console.warn("[пульт] /api/quota: отправка не удалась", e);
  }
}

function scan(o) {
  if (o && o.advanceMs) timeShift += o.advanceMs;   // только для тестов: «прошло N мс» у автомата
  const missN = (o && o.missN) || MISS_N, missMs = o && o.missMs != null ? o.missMs : MISS_MS;
  const src = sourceOf();
  if (!src) {                                    // ушли со страницы лимитов — промахи не в счёт: иначе при
    misses = 0; firstMissAt = 0;                 // возврате первый же промах довёл бы счёт до ложной отметки
    return;
  }
  if (inflightAt) {                                   // сторож: если менеджер не вызвал ни одного колбэка — не молчим вечно
    if (nowMs() - inflightAt < INFLIGHT_MS) return;
    inflightAt = 0; failAt = nowMs();
  }
  // у claude.ai раздел лимитов живёт в окне настроек поверх страницы — разбираем только его блок
  // (названия чатов в сайдбаре с теми же словами не в счёт); весь body — только полная страница /settings/usage
  const text = src === "claude" && (typeof location === "undefined" || (location.pathname || "").indexOf("/settings/usage") !== 0)
    ? quotaText()
    : (document.body && document.body.innerText) || "";
  const r = src === "claude" ? parseClaude(text, new Date(nowMs())) : parseDevin(text, new Date(nowMs()));
  let payload, at;
  if (r.ok) {
    misses = 0; firstMissAt = 0;
    const nk = numKey(src, r.data);
    if (nk !== lastDataKey || !dataCache) {
      // новая эпоха цифр — повторяющийся текст сброса («Resets Thu» каждую неделю) уже другого окна:
      // чистим кэш и пересчитываем. Внутри эпохи тот же текст = то же время, даже прошедшее.
      resetCache.clear();
      const rr = src === "claude" ? parseClaude(text, new Date(nowMs())) : parseDevin(text, new Date(nowMs()));
      // цифры те же, что до сбоя разбора, — эпоха жива, метку не освежаем: иначе короткий промах
      // (спиннер) присвоил бы старым цифрам новую метку и они перебили бы более свежую запись max.json
      dataAt = prevAt && nk === prevKey ? prevAt : nowMs();
      prevKey = ""; prevAt = 0;
      lastDataKey = nk; dataCache = rr.ok ? rr.data : r.data;
    }
    else {
      // цифры те же — эпоха и её метка прежние; время сброса меняем, только когда изменился сам текст
      // (тот же текст — то же кэшированное время, даже прошедшее: устаревшую страницу не «омолаживаем»)
      for (const k of Object.keys(r.data))
        if (isResetsKey(k)) {
          if (!sameResets(r.data[k], dataCache[k])) dataCache[k] = r.data[k];
          // «≈» — флаг формата текста, а не времени: смена «in 3 hr» → «Tue 1:50 AM» в пределах допуска
          // время не двигала, а подпись на карточке поменяться должна
          if (r.data[k + "_approx"]) dataCache[k + "_approx"] = true;
          else delete dataCache[k + "_approx"];
        }
      for (const k of Object.keys(dataCache))
        if (isResetsKey(k) && !(k in r.data)) { delete dataCache[k]; delete dataCache[k + "_approx"]; }
    }
    payload = dataCache;
    at = new Date(dataAt).toISOString();
  } else {
    // страница могла ещё не прорисоваться после загрузки/перезагрузки (SPA): «нет данных» —
    // только когда цифр нет несколько разборов подряд и прошло достаточно времени
    misses += 1;
    if (!firstMissAt) firstMissAt = nowMs();
    if (misses < missN || nowMs() - firstMissAt < missMs) return;
    // отметка — только со своей страницы лимитов: чужая страница без распознанного диалога
    // молчит, иначе вкладка-чат мигала бы «разбор не удался» против живой вкладки лимитов.
    // У Devin сам маршрут — страница лимитов (src вернулся только с /org/*/settings/usage)
    if (typeof location !== "undefined" && src === "claude" && !usagePath(location.pathname || "")) return;
    payload = noDataPayload(r);                       // у отметки at = время наблюдения — свежее
    // эпоха кончилась. При сбое разбора её ключ запоминаем: вернувшиеся те же цифры — та же эпоха
    // (см. выше). При «нет входа» не запоминаем: цифры после входа — честно новое наблюдение.
    if (lastDataKey && payload.parse === false) { prevKey = lastDataKey; prevAt = dataAt; }
    else if (payload.login === false) { prevKey = ""; prevAt = 0; }   // цифры после входа — честно новое наблюдение
    // продолжающийся сбой разбора припаркованную эпоху не трогает: вернувшиеся те же цифры — та же эпоха,
    // как бы долго ни длился сбой (спиннер, медленная SPA-прорисовка)
    lastDataKey = ""; dataAt = 0; dataCache = null;
  }
  const key = dedupKey(src, payload);
  // отвергнутый сервером отчёт шлём лишь изредка — RESEND_SAME_MS от момента отказа (deadAt):
  // конфиг могли починить, а частый повтор бесполезен — цифры не менялись
  if (key === deadKey && nowMs() - deadAt < RESEND_SAME_MS) return;
  // доставленное не повторяем сразу; после ошибки — раз в RESEND_MS; тот же отчёт — раз в RESEND_SAME_MS:
  // редкий повтор тех же цифр не пустой трафик — приём отчёта с цифрами снимает у сервера отметку
  // «разбор не удался», поставленную другой вкладкой, которая сама цифр слать не может
  if (key === lastKey && (failAt !== 0 ? nowMs() - failAt < RESEND_MS
                                      : nowMs() - lastSentAt < RESEND_SAME_MS)) return;
  lastKey = key;
  post(src, payload, at);
}

function tabBusy(o) {
  // не перезагружать вкладку с недописанным текстом или выбранным файлом. Смотрим только видимые поля:
  // у служебного (скрытого) поля бывает заготовленный текст — иначе вкладка занята навсегда.
  // Фокус в пустом поле перезагрузке не мешает: терять нечего, а автофокус на /new запретил бы её навсегда.
  // Любое событие input/change после загрузки — вкладку уже трогали (правка управляемого React-поля
  // не трогает defaultValue — эвристика value!==defaultValue её не видит; правку порога у Devin так не потеряем).
  // считается только настоящий ввод (isTrusted); после него вкладку не перезагружаем —
  // правка управляемого React-поля иначе неотличима от черновика, а потерять её нельзя.
  // Решение о перезагрузке спрашивает tabBusy только на отдельной странице лимитов (canReload), где нет поля чата.
  const busy = (why) => { busyWhy = why; return true; };
  busyWhy = "";
  if (o && o.touched) return busy("ввод на странице");
  if (touched) return busy("ввод на странице");   // правка управляемого React-поля невидима ниже — лучше вообще не перезагрузить
  // 1.4: отдельная страница лимитов Claude (/settings/usage) черновиков не держит — поля чата там нет,
  // а служебные поля страницы держали вкладку без перезагрузки; кроме свежего ввода смотрим только выбранный файл.
  // У Devin на странице лимитов есть поле порога — для него обход полей остаётся.
  if (sourceOf() === "claude" && RELOAD_RE.claude.test(location.pathname || "")) {   // только отдельная страница, не окно поверх чата
    for (const f of document.querySelectorAll('input[type="file"]')) if (f.files && f.files.length) return busy("выбран файл");
    return false;
  }
  const el = document.activeElement;
  // у checkbox/radio value всегда «on» — не текст, их фокус занятостью не считаем; у input/textarea —
  // то же правило, что в цикле ниже: занятость — только правка (value !== defaultValue), не заполненность
  if (el && (el.isContentEditable ? String(el.innerText || "").trim()
      : (el.tagName === "TEXTAREA" || el.tagName === "INPUT"
          && !/^(checkbox|radio|button|submit|file|range|color|image|reset|password)$/i.test(el.type || ""))
        && String(el.value || "") !== String(el.defaultValue || ""))) return busy("фокус в поле с правкой (" + (el.tagName || "?").toLowerCase() + ")");
  const vis = (e) => e.offsetParent !== null || !!(e.getClientRects && e.getClientRects().length);
  // input с заранее заполненным значением (у Devin «Message usage limit» уже стоит число) занятостью не считаем:
  // value === defaultValue = значение не трогали; отличается — недосохранённая правка, вкладку не перезагружаем
  const SEL = '[contenteditable]:not([contenteditable="false"]), textarea, input:not([type]), input[type="text"], input[type="search"], input[type="number"], input[type="email"], input[type="url"], input[type="tel"]';
  for (const t of document.querySelectorAll(SEL))
    if (vis(t)) {
      if (t.value === undefined && t.defaultValue === undefined) {        // contenteditable
        if (String(t.innerText || "").trim()) return busy("текст в редактируемом поле");
      } else if (String(t.value || "") !== String(t.defaultValue || "")) return busy("поле с правкой (" + (t.name || t.id || t.type || t.tagName || "?") + ")");
    }
  for (const f of document.querySelectorAll('input[type="file"]'))
    if (f.files && f.files.length) return busy("выбран файл");
  return false;
}

if (typeof document !== "undefined" && gmPost) {
  let lastRun = 0, timer = null, observing = false;
  const mo = new MutationObserver(() => { domGen += 1; run(); });   // мутация — и кэш quotaText недействителен
  function run() {
    if (!sourceOf()) {                                // не страница лимитов — наблюдатель отключён, работы нет
      if (observing) { mo.disconnect(); observing = false; }
      return;
    }
    // attributes тоже: innerText зависит от видимости — окно могло появиться сменой class/hidden/style без мутации дерева
    if (!observing) { mo.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true }); observing = true; domGen += 1; }
    const wait = SCAN_GAP_MS - (Date.now() - lastRun);
    if (wait <= 0) { lastRun = Date.now(); scan(); }
    else if (!timer) timer = setTimeout(() => { timer = null; lastRun = Date.now(); scan(); }, wait);
  }
  run();
  // захват: любое input/change на странице — вкладку трогали, автоперезагрузку отменяем навсегда
  // (управляемое React-поле: defaultValue всегда «», эвристика value!==defaultValue правку не видит).
  // Ставим безусловно: в SPA вкладка может прийти на страницу лимитов позже, а черновик,
  // набранный до перехода, лежит в памяти приложения — перезагрузка его уничтожит
  const onUserInput = (e) => { if (e.isTrusted) { touched = true; touchedAt = nowMs(); } };   // программные события страницы не в счёт
  document.addEventListener("input", onUserInput, true);
  document.addEventListener("change", onUserInput, true);
  window.addEventListener("hashchange", () => { domGen += 1; run(); });   // настройки открываются/закрываются сменой #hash
  setInterval(run, RESEND_MS);                      // находит и переход SPA на страницу лимитов, и повтор после ошибки
  if (RELOAD_MIN > 0) (function tick() {            // только вкладка-страница лимитов и только когда она свободна:
    setTimeout(() => {                              // чат с открытым окном настроек не перезагружаем никогда,
      // и видимую вкладку тоже — владелец на неё смотрит (в управляемых полях React defaultValue === value)
      // 1.5: каждый цикл пишет в консоль вкладки (F12 → Console, фильтр «Лимиты»): нет строк «цикл» — вкладку
      // заморозил браузер; «перезагружаю…» без перезагрузки — страница не дала уйти (обработчик beforeunload)
      const mine = sourceOf() && canReload(sourceOf(), location.pathname || "", location.hash || "");
      if (shouldReload(sourceOf(), location.pathname || "", document.hidden, tabBusy, location.hash || "")) {
        console.info("[Лимиты → пульт] цикл " + new Date().toLocaleTimeString() + ": перезагружаю…");
        location.reload();
        setTimeout(() => { console.warn("[Лимиты → пульт] перезагрузка не прошла за 20 с — страница не дала уйти"); tick(); }, 20000);
      } else {                                      // иначе ждём ещё цикл
        if (mine) console.info("[Лимиты → пульт] цикл " + new Date().toLocaleTimeString() + ": перезагрузка отложена — " + (!document.hidden ? "вкладка на экране" : busyWhy || "?"));
        tick();
      }
    }, RELOAD_MIN * 60000);
  })();
}

if (typeof module !== "undefined" && module.exports)
  module.exports = { parseClaude, parseDevin, resetToISO, scanMarks, sourceOf, noDataPayload, dedupKey, numKey,
                     sameResets, scan, _reset, tabBusy, quotaText, usagePath, canReload, shouldReload };
