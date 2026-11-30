// Тесты разбора текста страниц лимитов (node test-quota-user.js).
// Образцы — обезличенные файлы владельца в fixtures/: первая строка — адрес, дальше текст как innerText.
"use strict";
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const gmBox = { fn: () => {} };   // подмена GM_xmlhttpRequest до загрузки модуля — тесты scan() ловят посылки
global.GM_xmlhttpRequest = (opts) => gmBox.fn(opts);
const { parseClaude, parseDevin, resetToISO, sourceOf, noDataPayload, dedupKey, numKey, sameResets, scan, _reset, tabBusy, quotaText, usagePath, canReload, shouldReload }
  = require("./pult-quota.user.js");

// сборка записей ручных форм — функции из index.html (проверяем сам код, а не зеркало)
const formsSrc = fs.readFileSync(path.join(__dirname, "index.html"), "utf8")
  .match(/\/\/ ==forms==[^\n]*\n([\s\S]*?)\/\/ ==\/forms==/);
assert(formsSrc, "блок ==формы== не найден в index.html");
const { geminiMerge, maxMerge, cleanPaste } = new Function("t", formsSrc[1] + "\nreturn { geminiMerge, maxMerge, cleanPaste };")((k) => ({ u_malformed: "Malformed entry" }[k] || k));

const NOW = new Date("2026-11-23T09:00:00Z");   // понедельник

const sample = (name) => fs.readFileSync(path.join(__dirname, "fixtures", name), "utf8").split("\n").slice(1).join("\n");

let n = 0;
const t = (name, fn) => { _reset(); fn(); n++; console.log("ok", n, "-", name); };

// ---- образец Claude: 5ч=34 (сброс Tue 1:50 AM), неделя=14 (сброс Thursday 12:00 PM), Fable нет ----
t("claude sample", () => {
  const r = parseClaude(sample("quota-page-claude.txt"), NOW);
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.data.daily, 34);
  assert.strictEqual(r.data.weekly, 14);
  assert.strictEqual(r.data.fable_weekly, undefined);
  const d = new Date(r.data.daily_resets);
  assert.strictEqual(d.getDay(), 2); assert.strictEqual(d.getHours(), 1); assert.strictEqual(d.getMinutes(), 50);
  assert(d > NOW);
  const w = new Date(r.data.weekly_resets);
  assert.strictEqual(w.getDay(), 4); assert.strictEqual(w.getHours(), 12); assert.strictEqual(w.getMinutes(), 0);
  assert(w > NOW);
});

// ---- образец Devin: день=26 (сброс через 12 ч), неделя=18 (через 5 дней) ----
t("devin sample", () => {
  const r = parseDevin(sample("quota-page-devin.txt"), NOW);
  assert.strictEqual(r.ok, true);
  assert.deepStrictEqual(r.data, {
    daily: 26, weekly: 18,
    daily_reset: new Date(NOW.getTime() + 13 * 3600e3).toISOString(),    // «in 12 hours» — верхняя граница (страница округляет вниз)
    weekly_reset: new Date(NOW.getTime() + 6 * 86400e3).toISOString(),   // «in 5 days» — то же, +1 единица
    daily_reset_approx: true, weekly_reset_approx: true,                 // «in N» — грубая оценка, «≈»
  });
});

t("devin duplicate labeled window fails", () => {
  const r = parseDevin("Daily quota\n26% used\nResets in 1 hr\nDaily quota\n18% used\nResets in 5 days", NOW);
  assert.strictEqual(r.ok, false);        // два окна на одно место — молча перезаписать нельзя
});

// ---- decimal percentages fail closed: the fractional digits are not a whole percent ----
t("decimal percent is not misread", () => {
  const claudeText = ["Current session", "12.5% used", "Resets at 7:30 PM", "Weekly", "40% used", "Resets Thursday 12:00 PM"].join(String.fromCharCode(10));
  const r = parseClaude(claudeText, NOW);
  assert.notStrictEqual(r.data && r.data.daily, 5);
  assert.strictEqual(r.data && r.data.daily, undefined);   // the decimal window is omitted, not misread
  const devinText = ["Daily quota", "0.5% used", "Resets in 1 hr", "Weekly quota", "18% used", "Resets in 5 days"].join(String.fromCharCode(10));
  const d = parseDevin(devinText, NOW);
  assert.strictEqual(d.ok, false);                         // Devin needs both windows: a decimal daily fails closed
  assert.strictEqual(d.data && d.data.daily, undefined);
});

// ---- «Resets in …» в точное время ----
t("reset in-duration", () => {
  // «in N» — верхняя граница: страница округляет вниз до единицы, +1 мельчайшая единица
  assert.strictEqual(resetToISO("in 3 hr 20 min", NOW), new Date(NOW.getTime() + 3 * 3600e3 + 21 * 60e3).toISOString());
  assert.strictEqual(resetToISO("in 12 hours", NOW), new Date(NOW.getTime() + 13 * 3600e3).toISOString());
  assert.strictEqual(resetToISO("in 5 days", NOW), new Date(NOW.getTime() + 6 * 86400e3).toISOString());
  assert.strictEqual(resetToISO("in 45 min", NOW), new Date(NOW.getTime() + 46 * 60e3).toISOString());
});

// ---- «Resets Thu 12:00 PM»: ближайший четверг; если время этого дня уже прошло — через неделю ----
t("reset weekday", () => {
  const thu = new Date(resetToISO("Thu 12:00 PM", NOW));
  assert.strictEqual(thu.getDay(), 4); assert.strictEqual(thu.getHours(), 12); assert(thu > NOW);
  const past = new Date("2026-11-26T13:00:00");        // четверг 13:00 локально — 12:00 уже прошло
  const next = new Date(resetToISO("Thu 12:00 PM", past));
  assert.strictEqual(next.getDay(), 4); assert(next.getTime() - past.getTime() > 6 * 86400e3);
  assert.strictEqual(resetToISO("Tuesday 8:30 AM", NOW) !== null, true);
});

// ---- невалидная и неизвестная строка сброса → null: из живых образцов форматы только «in N» и
// «день недели + AM/PM»; прочие не угадываем — поле сброса просто не шлём ----
t("reset invalid", () => {
  assert.strictEqual(resetToISO("Mar 9, 2027, 10:59 AM GMT+3", NOW), null);
  assert.strictEqual(resetToISO("Thu 14:30", NOW), null);       // 24-часовое время на странице не встречалось
  assert.strictEqual(resetToISO("1:50 AM", NOW), null);
  // 1.7: «at 7:30 PM» (окно 5 ч у Claude) — сегодня в это время по местным часам, прошедшее — завтра
  const at = new Date(resetToISO("at 7:30 PM", NOW));
  assert.strictEqual(at.getHours(), 19); assert.strictEqual(at.getMinutes(), 30);
  assert.ok(at > NOW && at - NOW <= 86400e3);
  const atPast = new Date(NOW); atPast.setHours(20, 0, 0, 0);
  const tomorrow = new Date(resetToISO("at 7:30 PM", atPast));
  assert.ok(tomorrow > atPast && tomorrow - atPast < 86400e3 && tomorrow.getHours() === 19);
  assert.strictEqual(resetToISO("at 13:30 PM", NOW), null);
  assert.strictEqual(resetToISO("at noon", NOW), null);
  assert.strictEqual(resetToISO("14:30", NOW), null);
  assert.strictEqual(resetToISO("Thu 25:99", NOW), null);
  assert.strictEqual(resetToISO("бред", NOW), null);
});

// ---- вариант: сбросы «in …»; блок «Fable reset/Expires» — предложение сброса, процент не отправляем ----
t("claude variant with fable", () => {
  const text = [
    "Settings", "Usage", "Current session",
    "Resets in 3 hr 20 min", "71% used",
    "Resets in 5 days", "40% used",
    "Fable reset", "Expires Mar 9, 2027, 9:00 AM", "63% used",
    "This week's usage by product", "Claude Code", "90%",
  ].join("\n");
  const r = parseClaude(text, NOW);
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.data.daily, 71);
  assert.strictEqual(r.data.weekly, 40);
  assert.strictEqual(r.data.fable_weekly, undefined);        // «Fable reset» — не расход: fable_weekly — только вручную
  assert.strictEqual(r.data.daily_resets, new Date(NOW.getTime() + 3 * 3600e3 + 21 * 60e3).toISOString());
  assert.strictEqual(r.data.weekly_resets, new Date(NOW.getTime() + 6 * 86400e3).toISOString());
  assert.strictEqual(r.data.daily_resets_approx, true);      // «in 3 hr 20 min» — грубая оценка
  assert.strictEqual(r.data.weekly_resets_approx, true);
});

// ---- вариант: третье окно со своей подписью («Sonnet only») — пропускаем, а не падаем разбором ----
t("claude extra labeled window", () => {
  const text = [
    "Your usage", "Current session",
    "Resets in 3 hr 20 min", "71% used",
    "Resets in 5 days", "40% used",
    "Sonnet only", "Resets Wed 12:00 PM", "18% used",
  ].join("\n");
  const r = parseClaude(text, NOW);
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.data.daily, 71);
  assert.strictEqual(r.data.weekly, 40);                    // подписанное окно отдельной модели — не «weekly» и не отказ
  // окно без подписи после пары сессия+неделя — двусмысленно, по-прежнему отказ
  const t2 = ["Your usage", "Current session", "Resets in 3 hr", "71% used",
              "Resets in 5 days", "40% used", "Resets in 2 days", "18% used"].join("\n");
  assert.strictEqual(parseClaude(t2, NOW).ok, false);
});

// ---- вариант: только неделя (без «Current session») — не присваивать её дню ----
t("claude weekly only", () => {
  const text = ["Usage", "This week (all models)", "Resets Thu 12:00 PM", "88% used"].join("\n");
  const r = parseClaude(text, NOW);
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.data.weekly, 88);
  assert.strictEqual(r.data.daily, undefined);
  assert.strictEqual(new Date(r.data.weekly_resets).getDay(), 4);
  assert.strictEqual(r.data.weekly_resets_approx, undefined);   // «Thu 12:00 PM» — точный формат, без «≈»
});

// ---- «Resets …» после разделителя в той же строке — тоже время сброса; проза — нет ----
t("reset after separator", () => {
  const text = ["Your usage", "Current session · Resets in 3 hr · 10% used",
    "It doesn't reset your whole week."].join("\n");
  const r = parseClaude(text, NOW);
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.data.daily, 10);
  assert.strictEqual(r.data.daily_resets, new Date(NOW.getTime() + 4 * 3600e3).toISOString());   // «in 3 hr» → +4 ч верхняя граница
  assert.strictEqual(r.data.weekly_resets, undefined);   // «doesn't reset your week» — не метка сброса
});

// ---- quotaText: на чужой странице под окном настроек берём только блок оверлея ----
t("chat overlay scoping", () => {
  global.location = { hostname: "claude.ai", pathname: "/new", hash: "#settings/usage" };
  global.document = {
    body: { innerText: "чат: коллега, 99% used\nYour usage\nCurrent session\nResets in 1 hr\n34% used",
            children: [
              { innerText: "чат: коллега, 99% used", children: [] },
              { innerText: "Your usage\nCurrent session\nResets in 1 hr\n34% used", children: [] },
            ] },
  };
  const txt = quotaText();
  assert(txt.indexOf("34% used") >= 0);
  assert(txt.indexOf("99% used") < 0);                       // переписка чата в разбор не попала
  global.document = { body: { innerText: "your usage: 99% used\nи ещё", children: [] } };
  assert.strictEqual(quotaText(), "");                       // метки в самой странице — окно не отрисовалось
  global.location = { hostname: "claude.ai", pathname: "/chat/abc", hash: "#settings/usage" };
  global.document = {
    body: { innerText: "скопированная страница лимитов\nYour usage\nResets in 1 hr\n34% used",
            children: [
              { innerText: "скопированная страница лимитов\nYour usage\nResets in 1 hr\n34% used", children: [] },
            ],
            querySelectorAll: () => [] },
  };
  assert.strictEqual(quotaText(), "");                       // чужой путь без диалога — переписку не разбираем
  global.location = { hostname: "claude.ai", pathname: "/new", hash: "#settings/usage" };
  global.document = {
    body: { innerText: "Your usage\nCurrent session\nResets in 1 hr\n34% used\nчат: your usage 99% used\nResets in 2 hr",
            children: [
              { innerText: "Your usage\nCurrent session\nResets in 1 hr\n34% used", children: [] },
              { innerText: "чат: your usage\n99% used\nResets in 2 hr", children: [] },   // чат ПОСЛЕ оверлея
            ] },
  };
  assert.strictEqual(quotaText(), "");                       // два кандидата — «нет данных», а не разбор чужого чата
  // глубокая вложенность (реальный React-DOM): спуск доходит до блока, предел глубины не мешает
  const overlay = "Your usage\nCurrent session\nResets in 1 hr\n34% used";
  let node = { innerText: overlay, children: [] };
  for (let i = 0; i < 15; i++) node = { innerText: overlay, children: [node] };
  global.document = { body: { innerText: "шапка\n" + overlay, children: [node] } };
  assert(quotaText().indexOf("34% used") >= 0);
  const dlgText = "Your usage\nCurrent session\nResets in 1 hr\n34% used";
  const inner = { innerText: dlgText, textContent: dlgText, children: [] };
  const outer = { innerText: dlgText, textContent: dlgText, children: [inner],
                  contains: (e) => e === inner };
  global.document = {
    body: { innerText: "чат\n" + dlgText, textContent: "чат\n" + dlgText, children: [],
            querySelectorAll: (sel) => sel.indexOf("dialog") >= 0 ? [outer, inner] : [] },
  };
  assert.strictEqual(quotaText(), dlgText);                  // вложенные dialog/aria-modal — одно окно, текст его
  delete global.document; delete global.location;
});

// ---- страница входа → «нет данных» с признаком входа ----
t("login page", () => {
  const r = parseClaude("Claude\nLog in to Claude\nContinue with Google\nDon't have an account? Sign up", NOW);
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.login, true);
  assert(/вход/i.test(r.reason));
  const rd = parseDevin("Sign in\nContinue with Google", NOW);
  assert.strictEqual(rd.ok, false);
  assert.strictEqual(rd.login, true);
});

// ---- мусор → «нет данных», но это не страница входа ----
t("garbage", () => {
  const r = parseClaude("просто текст без всего", NOW);
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.login, false);
  assert.strictEqual(parseClaude("", NOW).ok, false);
  assert.strictEqual(parseDevin("lorem ipsum 50% off", NOW).ok, false);
});

// ---- Devin: только одна цифра или лишние цифры → «нет данных» ----
t("devin partial/extra", () => {
  assert.strictEqual(parseDevin("Daily quota\n26% used\nResets in 12 hours", NOW).ok, false);
  const r3 = parseDevin("Daily quota\n26% used\nWeekly quota\n18% used\nExtra\n99% used", NOW);
  assert.strictEqual(r3.ok, false);
});

// ---- блок «usage by product» отсекается целиком: его «N% used» — доли продуктов, а не лимиты ----
t("product percents ignored", () => {
  const text = ["Usage", "Current session", "Resets in 1 hr", "10% used",
    "This week's usage by product", "Claude Code", "51% used", "Chats", "0%"].join("\n");
  const r = parseClaude(text, NOW);
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.data.daily, 10);
  assert.strictEqual(r.data.weekly, undefined);   // «51% used» из блока продуктов не должно стать неделей
});

// ---- sourceOf: настройки на claude.ai — #hash поверх любой страницы; devin — путь …/settings/usage ----
t("sourceOf routes", () => {
  const loc = (hostname, pathname, hash = "") => ({ hostname, pathname, hash });
  assert.strictEqual(sourceOf(loc("claude.ai", "/new", "#settings/usage")), "claude");
  assert.strictEqual(sourceOf(loc("claude.ai", "/new/", "#settings/usage")), "claude");
  assert.strictEqual(sourceOf(loc("claude.ai", "/settings/usage")), "claude");
  assert.strictEqual(sourceOf(loc("claude.ai", "/settings/usage", "#x")), "claude");
  // окно настроек открыто и над чатом, и над главной — разбираем раздел usage, чат не мешает
  assert.strictEqual(sourceOf(loc("claude.ai", "/chat/abc-123", "#settings/usage")), "claude");
  assert.strictEqual(sourceOf(loc("claude.ai", "/", "#settings/usage")), "claude");
  assert.strictEqual(sourceOf(loc("claude.ai", "/chat/abc-123")), null);
  assert.strictEqual(sourceOf(loc("claude.ai", "/new")), null);                 // /new без якоря — просто черновик
  assert.strictEqual(sourceOf(loc("claude.ai", "/recents")), null);
  assert.strictEqual(sourceOf(loc("app.devin.ai", "/org/x/settings/usage")), "devin");
  assert.strictEqual(sourceOf(loc("app.devin.ai", "/org/x/settings/usage/")), "devin");
  assert.strictEqual(sourceOf(loc("app.devin.ai", "/org/x/settings")), null);
  assert.strictEqual(sourceOf(loc("app.devin.ai", "/settings/usage")), null);      // без /org/<имя> — не наша страница
  assert.strictEqual(sourceOf(loc("app.devin.ai", "/org/x/settings/usageother")), null);
  // перезагрузка — самое деструктивное действие: только отдельные страницы лимитов, /new — никогда
  assert.strictEqual(canReload("claude", "/settings/usage"), true);
  assert.strictEqual(canReload("claude", "/settings/usage/"), true);
  assert.strictEqual(canReload("claude", "/settings/usage-other"), false);
  assert.strictEqual(canReload("claude", "/new"), false);                    // React-черновик и вложения проверкам не видны
  assert.strictEqual(canReload("claude", "/chat/abc-123"), false);
  assert.strictEqual(canReload("claude", "/"), false);                       // у любой страницы под оверлеем — composer
  assert.strictEqual(canReload("claude", "/project/xyz"), false);
  assert.strictEqual(canReload("claude", "/recents"), false);                // «безопасный» базовый путь не угадаешь
  assert.strictEqual(canReload("devin", "/org/x/settings/usage"), true);
  assert.strictEqual(canReload("devin", "/org/x/settings"), false);
  // допустимый путь — свой у источника: /org/<x>/settings/usage на claude.ai перезагружать нельзя,
  // под ним чужая страница с полями; и наоборот — devin-вкладку на голом /settings/usage не бывает
  assert.strictEqual(canReload("claude", "/org/x/settings/usage"), false);
  assert.strictEqual(canReload("devin", "/settings/usage"), false);
  // shouldReload — итоговое решение перезагрузки: наша вкладка + безопасный путь + фон + свободна
  const free = () => false, busy = () => true;
  assert.strictEqual(shouldReload("claude", "/settings/usage", true, free), true);
  assert.strictEqual(shouldReload("devin", "/org/x/settings/usage", true, free), true);
  assert.strictEqual(shouldReload("claude", "/new", true, free), false);
  assert.strictEqual(shouldReload("claude", "/settings/usage", false, free), false);   // видимую не трогаем
  assert.strictEqual(shouldReload("claude", "/settings/usage", true, busy), false);    // занятую не трогаем
  assert.strictEqual(shouldReload(null, "/settings/usage", true, free), false);        // не наша вкладка
  // окно лимитов поверх чата (/new#settings/usage) разбираем, но не перезагружаем никогда:
  // вложение drag-and-drop живёт только в памяти React и проверкам не видно
  assert.strictEqual(canReload("claude", "/new", "#settings/usage"), false);
  assert.strictEqual(canReload("claude", "/new", "#settings/billing"), false);
  assert.strictEqual(canReload("claude", "/chat/abc", "#settings/usage"), false);   // под окном — открытый чат
  assert.strictEqual(canReload("devin", "/new", "#settings/usage"), false);
  assert.strictEqual(shouldReload("claude", "/new", true, free, "#settings/usage"), false);
  assert.strictEqual(shouldReload("claude", "/new", true, busy, "#settings/usage"), false);
  assert.strictEqual(shouldReload("claude", "/new", false, free, "#settings/usage"), false);
  let touched = 0;   // поля обходим только когда остальные проверки прошли — на чужих страницах не ходим по ним
  assert.strictEqual(shouldReload(null, "/new", false, () => (touched++, false)), false);
  assert.strictEqual(touched, 0);
  assert.strictEqual(sourceOf(loc("example.com", "/settings/usage")), null);
});

// ---- «нет данных»: вход → login:false, иная неудача → parse:false ----
t("noDataPayload kinds", () => {
  assert.deepStrictEqual(noDataPayload({ ok: false, login: true, reason: "x" }), { login: false });   // reason сервер ставит сам
  assert.deepStrictEqual(noDataPayload({ ok: false, login: false, reason: "y" }), { parse: false });
});

// ---- эпоха цифр (numKey) — без *_resets; ключ посылки (dedupKey) — всё содержимое ----
t("numKey/dedupKey", () => {
  const a = { daily: 34, weekly: 14, daily_resets: "2026-11-24T01:50:00.000Z" };
  const b = { daily: 34, weekly: 14, daily_resets: "2026-11-24T02:00:00.000Z" };
  assert.strictEqual(numKey("claude", a), numKey("claude", b));         // дрейф сброса эпоху не двигает
  assert.strictEqual(numKey("devin", { daily: 26, daily_reset: "2026-11-23T21:00:00.000Z" }),
                     numKey("devin", { daily: 26, daily_reset: "2026-11-23T21:03:00.000Z" }));   // и _reset без s
  assert.notStrictEqual(numKey("claude", a), numKey("claude", { daily: 35 }));
  assert.strictEqual(numKey("devin", { daily: 26, daily_reset: "2026-11-23T21:00:00.000Z", daily_reset_approx: true }),
                     numKey("devin", { daily: 26, daily_reset: "2026-11-23T21:00:00.000Z" }));  // «≈» эпоху не двигает
  assert.notStrictEqual(dedupKey("claude", a), dedupKey("claude", b));  // посылка — со временем сброса
});

// ---- сдвиг времени сброса < 5 мин — то же значение; больше — новое (окно сменилось при тех же процентах) ----
t("sameResets tolerance", () => {
  const a = "2026-11-24T01:50:00.000Z", b = "2026-11-24T01:53:00.000Z", c = "2026-11-24T02:00:00.000Z";
  assert.strictEqual(sameResets(a, b), true);
  assert.strictEqual(sameResets(a, c), false);
  assert.strictEqual(sameResets(a, null), false);
  assert.strictEqual(sameResets(null, null), true);
});

// ---- название чата в боковой панели с «week» и процентом — не окно: разбор от якоря раздела ----
t("sidebar title not a window", () => {
  const text = ["Recent chats", "weekly report draft 50% used", "Your usage",
    "Current session", "Resets in 1 hr", "10% used"].join("\n");
  const r = parseClaude(text, NOW);
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.data.daily, 10);
  assert.strictEqual(r.data.weekly, undefined);      // «weekly report draft» выше якоря — в разбор не взялся
});

// ---- «Resets» привязан к цифре, только если они в одном блоке (≤3 непустых строк до цифры) ----
t("resets bound within block", () => {
  const near = ["Your usage", "Current session", "Resets in 2 hr", "10% used"].join("\n");
  const r = parseClaude(near, NOW);
  assert.strictEqual(r.data.daily_resets, new Date(NOW.getTime() + 3 * 3600e3).toISOString());   // «in 2 hr» → +3 ч
  const far = ["Your usage", "Resets in 9 days", "Current session", "notes", "more", "10% used"].join("\n");
  const rf = parseClaude(far, NOW);
  assert.strictEqual(rf.ok, true);
  assert.strictEqual(rf.data.daily, 10);
  assert.strictEqual(rf.data.daily_resets, undefined);    // далёкий сброс — не время этого окна; поле не шлём, чтобы не затереть чужое
});

// ---- автомат scan(): цифры → отметка → те же цифры — та же эпоха (метку не освежаем, чтобы не перебить max.json) ----
t("scan state machine", () => {
  const sent = [];
  _reset();
  gmBox.fn = (opts) => { sent.push(JSON.parse(opts.data)); if (opts.onload) opts.onload({ status: 200, responseText: "{}" }); };
  global.location = { hostname: "claude.ai", pathname: "/settings/usage", hash: "" };
  global.document = { body: { innerText: sample("quota-page-claude.txt") } };
  const S = () => scan({ missMs: 0 });
  S(); S();                                              // вторая подряд — дедуп
  assert.strictEqual(sent.length, 1);
  assert.strictEqual(sent[0].daily, 34);
  document.body.innerText = "ничего нет — просто текст";
  S(); S();                                              // 2 промаха < 3 — отметки ещё нет
  document.body.innerText = sample("quota-page-claude.txt");
  S();
  assert.strictEqual(sent.length, 1);                    // короткий сбой эпоху не ломает — повтора нет
  document.body.innerText = "ничего нет — просто текст";
  S(); S(); S();                                         // 3 промаха → отметка, эпоха припаркована
  assert.strictEqual(sent.length, 2);
  assert.strictEqual(sent[1].parse, false);
  S(); S(); S();                                         // сбой длится — припаркованная эпоха не забывается
  assert.strictEqual(sent.length, 2);                    // (та же отметка — дедуп)
  document.body.innerText = sample("quota-page-claude.txt");
  S();                                                   // те же цифры после долгого сбоя — та же эпоха:
  assert.strictEqual(sent.length, 3);                    // старая метка, не свежая (иначе перебили бы max.json;
  assert.strictEqual(sent[2].daily, 34);                 // отметку parse сервер снимает приёмом любого отчёта с цифрами)
  assert.strictEqual(sent[2].at, sent[0].at);
  delete global.document; delete global.location;
});

// ---- scan(): сбой сети — повтор не раньше минуты; 400 — этот отчёт больше не шлём ----
t("scan retry and deadKey", () => {
  const sent = [];
  _reset();
  global.location = { hostname: "claude.ai", pathname: "/settings/usage", hash: "" };
  global.document = { body: { innerText: sample("quota-page-claude.txt") } };
  gmBox.fn = (opts) => { sent.push(JSON.parse(opts.data)); if (opts.onerror) opts.onerror(); };
  scan(); scan();                                        // отправили, сбой; мгновенного повтора нет
  assert.strictEqual(sent.length, 1);
  gmBox.fn = (opts) => { sent.push(JSON.parse(opts.data)); if (opts.onload) opts.onload({ status: 400, responseText: "bad" }); };
  document.body.innerText = "Your usage\nCurrent session\nResets in 1 hr\n99% used";
  scan();                                                // новые цифры → новый отчёт → 400
  assert.strictEqual(sent.length, 2);
  scan({ advanceMs: 61e3 });                             // минута прошла — failAt уже не держит, deadKey держит:
  assert.strictEqual(sent.length, 2);                    // отвергнутый ключ не повторяем раньше RESEND_SAME_MS
  scan({ advanceMs: 12 * 60e3 });                        // 12 мин прошло — редкий повтор разрешён (конфиг могли починить)
  assert.strictEqual(sent.length, 3);
  scan({ advanceMs: 61e3 });                             // снова 400 → deadAt освежён — снова ждём ~12 мин
  assert.strictEqual(sent.length, 3);
  delete global.document; delete global.location;
});

// ---- scan() на /new#settings/usage: разбирает блок настроек, а не весь body с чатом ----
t("scan via overlay on /new", () => {
  const sent = [];
  _reset();
  gmBox.fn = (opts) => { sent.push(JSON.parse(opts.data)); if (opts.onload) opts.onload({ status: 200, responseText: "{}" }); };
  global.location = { hostname: "claude.ai", pathname: "/new", hash: "#settings/usage" };
  const overlay = "Your usage\nCurrent session\nResets in 1 hr\n34% used\nResets Thu 12:00 PM\n14% used";
  global.document = {
    body: {
      innerText: "чат про лимиты\n99% used\n" + overlay,
      textContent: "чат про лимиты\n99% used\n" + overlay,
      children: [
        { textContent: "чат про лимиты\n99% used", innerText: "чат про лимиты\n99% used", children: [] },
        { textContent: overlay, innerText: overlay, children: [] },
      ],
      querySelectorAll: () => [],
    },
  };
  scan({});
  assert.strictEqual(sent.length, 1);
  assert.strictEqual(sent[0].daily, 34);            // «99 %» из чата рядом с окном не попало в отчёт
  assert.strictEqual(sent[0].weekly, 14);
  delete global.document; delete global.location;
});

// ---- scan на чужой странице с окном настроек: без диалога разбирать нечего — вкладка молчит,
//      отметки «нет данных» за чужую страницу не шлём (иначе чат-вкладки флапали бы parse:false) ----
t("scan on chat path without dialog stays silent", () => {
  const sent = [];
  _reset();
  gmBox.fn = (opts) => { sent.push(JSON.parse(opts.data)); if (opts.onload) opts.onload({ status: 200, responseText: "{}" }); };
  global.location = { hostname: "claude.ai", pathname: "/chat/abc", hash: "#settings/usage" };
  global.document = { body: { innerText: "Resets скоро\nYour usage\n99% used", textContent: "Resets скоро\nYour usage\n99% used",
                              querySelectorAll: () => [] } };   // слова лимитов в переписке, диалога нет
  for (let i = 0; i < 4; i++) scan({ advanceMs: 20000 });
  assert.strictEqual(sent.length, 0);                // чужая страница молчит — отметки слать не её дело
  delete global.document; delete global.location;
});

t("scan on devin usage path sends flag on parse fail", () => {
  const sent = [];
  _reset();
  gmBox.fn = (opts) => { sent.push(JSON.parse(opts.data)); if (opts.onload) opts.onload({ status: 200, responseText: "{}" }); };
  global.location = { hostname: "app.devin.ai", pathname: "/org/acme/settings/usage", hash: "" };
  global.document = { body: { innerText: "Usage\nNothing to see", textContent: "Usage\nNothing to see",
                              querySelectorAll: () => [] } };   // страница прорисовалась без лимитов
  for (let i = 0; i < 4; i++) scan({ advanceMs: 20000 });
  assert.strictEqual(sent.length, 1);                // свой путь лимитов молчать не должен
  assert.strictEqual(sent[0].source, "devin");
  assert.strictEqual(sent[0].parse, false);
  delete global.document; delete global.location;
});

// ---- scan: смена формата текста сброса внутри эпохи обновляет время и снимает «≈» ----
t("scan drops approx when reset text turns exact", () => {
  const sent = [];
  _reset();
  gmBox.fn = (opts) => { sent.push(JSON.parse(opts.data)); if (opts.onload) opts.onload({ status: 200, responseText: "{}" }); };
  global.location = { hostname: "claude.ai", pathname: "/settings/usage", hash: "" };
  const page = (r1) => "Your usage\nCurrent session\n" + r1 + "\n34% used\nThis week (all models)\nResets Thu 12:00 PM\n14% used";
  const doc = (txt) => ({ body: { innerText: txt, textContent: txt, children: [], querySelectorAll: () => [] } });
  global.document = doc(page("Resets in 3 hr"));
  scan({});
  assert.strictEqual(sent.length, 1);
  assert.strictEqual(sent[0].daily_resets_approx, true);         // «in 3 hr» — грубая оценка
  global.document = doc(page("Resets Tue 1:50 AM"));
  scan({ advanceMs: 1000 });
  assert.strictEqual(sent.length, 2);                            // сброс сменился — новая посылка
  assert.strictEqual("daily_resets_approx" in sent[1], false);   // точный формат — «≈» снята
  assert.notStrictEqual(sent[1].daily_resets, sent[0].daily_resets);
  delete global.document; delete global.location;
});

// ---- кэш сбросов: один текст — одно время, даже прошедшее; новое время — только с новым текстом ----
t("reset cache freezes ISO per text", () => {
  _reset();
  const page = "Daily quota\n26% used\nResets in 2 hours\nWeekly quota\n18% used\nResets in 5 days";
  const r1 = parseDevin(page, NOW);
  assert.strictEqual(r1.ok, true);
  const later = new Date(NOW.getTime() + 3 * 3600e3);          // «in 2 hours» уже прошло бы
  const r2 = parseDevin(page, later);
  assert.strictEqual(r2.ok, true);
  assert.strictEqual(r2.data.daily_reset, r1.data.daily_reset); // из устаревшей страницы будущее время не делаем:
                                                               // «сброс прошёл — цифра устарела» на пульте честно видна
  // и недельный формат так же: «Resets Thu» после четверга НЕ пересчитывается на следующую —
  // тот же текст на устаревшей вкладке сфабриковал бы сброс через неделю (окну сессии — точно ложное)
  _reset();
  const cpage = "Your usage\nCurrent session\nResets in 1 hr\n34% used\nThis week (all models)\nResets Thu 12:00 PM\n14% used";
  const c1 = parseClaude(cpage, NOW);
  assert.strictEqual(c1.ok, true);
  const thu = Date.parse(c1.data.weekly_resets);
  const c2 = parseClaude(cpage, new Date(thu + 3600e3));          // час спустя после сброса — время прежнее
  assert.strictEqual(c2.data.weekly_resets, c1.data.weekly_resets);
});

// ---- индексы разбора: lowercasing не должен сдвигать позиции «% used»/«Resets» ----
t("unicode lowercase does not shift parser indexes", () => {
  const page = "İstanbul note\nYour usage\nCurrent session\nResets in 1 hr\n34% used\nThis week (all models)\nResets Thu 12:00 PM\n14% used";
  const r = parseClaude(page, NOW);
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.data.daily, 34);
  assert.strictEqual(r.data.weekly, 14);
  const dp = ["İstanbul note", "Daily quota", "26% used", "İ filler", "Resets in 2 hours", "Weekly quota", "18% used", "Resets in 5 days"].join(String.fromCharCode(10));
  const rd = parseDevin(dp, NOW);
  assert.strictEqual(rd.ok, true);
  assert.strictEqual(rd.data.daily, 26);
  assert.strictEqual(rd.data.weekly, 18);
  assert.strictEqual(!!rd.data.daily_reset, true);
});

// ---- tabBusy: текст в любом поле или выбранный файл — вкладка занята; пустое поле в фокусе — нет ----
t("tabBusy", () => {
  global.document = { activeElement: null, querySelectorAll: () => [] };
  assert.strictEqual(tabBusy(), false);
  global.document = {
    activeElement: null,
    querySelectorAll: (sel) => sel.indexOf("contenteditable") >= 0 ? [{ innerText: "черновик" }] : [],
  };
  assert.strictEqual(tabBusy(), true);                                // текст во втором поле тоже считается
  global.document = {
    activeElement: { isContentEditable: true, tagName: "DIV", innerText: "" },
    querySelectorAll: () => [],
  };
  assert.strictEqual(tabBusy(), false);                               // фокус в пустом поле — терять нечего
  global.document = {
    activeElement: { isContentEditable: true, tagName: "DIV", innerText: "набранное" },
    querySelectorAll: () => [],
  };
  assert.strictEqual(tabBusy(), true);                                // фокус в поле с текстом
  global.document = {
    activeElement: { tagName: "INPUT", type: "text", value: "25", defaultValue: "20" },
    querySelectorAll: () => [],
  };
  assert.strictEqual(tabBusy(), true);                                // фокус в input с правкой — занята
  global.document = {
    activeElement: { tagName: "INPUT", type: "text", value: "20", defaultValue: "20" },
    querySelectorAll: () => [],
  };
  assert.strictEqual(tabBusy(), false);                               // фокус в input без правки — свободна
  global.document = {
    activeElement: { tagName: "INPUT", type: "checkbox", checked: true, value: "on", defaultValue: "" },
    querySelectorAll: () => [],
  };
  assert.strictEqual(tabBusy(), false);                               // checkbox: value всегда «on» — не текст
  global.document = {
    activeElement: null,
    querySelectorAll: (sel) => sel === 'input[type="file"]' ? [{ files: [1] }] : [],
  };
  assert.strictEqual(tabBusy(), true);                                // выбранное вложение
  global.document = {
    activeElement: null,
    querySelectorAll: (sel) => sel.indexOf("contenteditable") >= 0
      ? [{ innerText: "служебное", offsetParent: null, getClientRects: () => ({ length: 0 }) }] : [],
  };
  assert.strictEqual(tabBusy(), false);                               // скрытое поле с текстом не держит вкладку
  global.document = {
    activeElement: null,
    querySelectorAll: (sel) => sel.indexOf("input") >= 0 && sel !== 'input[type="file"]'
      ? [{ value: "20", defaultValue: "20", offsetParent: {} }] : [],
  };
  assert.strictEqual(tabBusy(), false);                               // предзаполненное число не трогали — не черновик
  global.document = {
    activeElement: null,
    querySelectorAll: (sel) => sel.indexOf("input") >= 0 && sel !== 'input[type="file"]'
      ? [{ value: "25", defaultValue: "20", offsetParent: {} }] : [],
  };
  assert.strictEqual(tabBusy(), true);                                // недосохранённая правка — вкладка занята
  global.document = { activeElement: null, querySelectorAll: () => [] };
  assert.strictEqual(tabBusy({ touched: true }), true);               // любой input/change — вкладка тронута навсегда
  delete global.document;
});

// ---- формы квот (функции вырезаны из index.html — проверяем сам код страницы) ----
t("geminiMerge — пустое поле не стирает окно", () => {
  const now = "2026-11-24T06:00:00.000Z";
  const oq = { daily: 26, weekly: 18, daily_at: "2026-11-24T05:00:00Z", daily_src: "userscript",
               daily_reset: "2026-11-24T07:00:00Z", daily_reset_approx: true };
  const m = geminiMerge(null, 40, oq, now);                       // правим только неделю
  assert.strictEqual("daily" in m, false);                      // daily не тронуто — ни значением, ни null
  assert.strictEqual("daily_at" in m, false);                   // и меткой — иначе блокировал бы страницу
  assert.strictEqual("daily_reset" in m, false);                // и его сброс
  assert.strictEqual(m.weekly, 40);
  assert.strictEqual(m.weekly_src, "manual");
  assert.deepStrictEqual(m.weekly_reset, { __delete__: true });
  assert.deepStrictEqual(m.weekly_reset_approx, { __delete__: true });
  assert.strictEqual(m.src, "manual");
  assert.deepStrictEqual(m.parse, { __delete__: true });
  assert.strictEqual(geminiMerge(null, null, oq, now), null);   // ничего не введено — записи нет
  assert.strictEqual(geminiMerge(26, 18, oq, now), null);       // без изменений — тоже
  // окно без своей метки — pin закрепляет старые общие метку и источник
  const o2 = { daily: 26, weekly: 18, at: "2026-11-24T04:00:00Z", src: "userscript" };
  const m2 = geminiMerge(null, 40, o2, now);
  assert.strictEqual(m2.daily_at, "2026-11-24T04:00:00Z");
  assert.strictEqual(m2.daily_src, "userscript");
});

t("maxMerge — изменённое окно без чужого сброса; у fable сброса нет", () => {
  const now = "2026-11-24T06:00:00.000Z";
  const om = { daily: 34, weekly: 14, daily_resets: "2026-11-24T08:00:00Z", daily_resets_approx: true };
  const m = maxMerge({ daily: 50, weekly: 14, fable_weekly: null }, om, now);
  assert.strictEqual(m.daily, 50);
  assert.strictEqual(m.daily_src, "manual");
  assert.deepStrictEqual(m.daily_resets, { __delete__: true });
  assert.deepStrictEqual(m.daily_resets_approx, { __delete__: true });
  assert.strictEqual("weekly" in m, false);                     // неизменённое окно не трогаем
  assert.strictEqual("fable_weekly_resets" in m, false);        // у fable сброса нет и не стирается
  const fm = maxMerge({ daily: 34, weekly: 14, fable_weekly: 90 }, om, now);
  assert.strictEqual(fm.fable_weekly, 90);                      // fable — только вручную, пишется
  assert.strictEqual("fable_weekly_resets" in fm, false);
  assert.strictEqual(maxMerge({ daily: 34, weekly: 14 }, om, now), null);
});

t("cleanPaste keeps malformed entries index-for-index without throwing", () => {
  const real = { agent: "ag1", label: "T" };
  assert.strictEqual(cleanPaste(real), real);
  const bad = cleanPaste("junk");
  assert.strictEqual(bad.malformed, true);
  assert.strictEqual(bad.text, "junk");
  assert.strictEqual(cleanPaste(null).text, "");
});


// ---- regression: the quota caption chain (qline -> agoNode -> agoFill -> agoText -> ago) renders ----
// Round-5 defect: a local variable shadowed the translator t() inside ago()/agoFill() and the render died
// with "t is not a function" — visible only in the browser. Same extraction shape as the ==forms== block.
const qlineSrc = fs.readFileSync(path.join(__dirname, "index.html"), "utf8")
  .match(/const resetTxt = \(v, at[\s\S]*?return h\("p", \{ class: "qsrc" \}, \.\.\.kids\);\r?\n  \};/);
assert(qlineSrc, "qline block not found in index.html");
const hMock = (tag, attrs, ...kids) => ({
  tag, attrs: attrs || {}, kids, textContent: "",
  getAttribute(n) { return this.attrs[n] != null ? String(this.attrs[n]) : ""; },
  setAttribute(n, v) { this.attrs[n] = v; },
  classList: { toggle() {}, add() {}, remove() {} },
});
const tMock = (k) => "<" + k + ">";
const fmtMock = (iso) => "F(" + iso + ")";
const qlineFns = new Function("t", "h", "fmt", "plural", qlineSrc[0] + "\nreturn { ago, agoText, agoFill, agoNode, qline, qsrc, resetTxt, resetNode, bar };");
const ql = qlineFns(tMock, hMock, fmtMock, (key, n) => String(n));

t("ago/agoText/qline render without throwing", () => {
  const iso = new Date(Date.now() - 5 * 60000).toISOString();
  assert.strictEqual(typeof ql.ago(iso), "string");
  assert.strictEqual(typeof ql.agoText(iso), "string");
  assert.strictEqual(typeof ql.ago("not a date"), "string");
  const el = { getAttribute: () => iso + "|6", textContent: "", classList: { toggle: () => {} } };
  ql.agoFill(el);
  assert(el.textContent.length > 0);
  const node = ql.qline({ daily: 34, at: iso, src: "userscript" }, ["daily"], 24, {});
  assert(node && node.tag === "p");
  // resetTxt — the same shadowing defect was here: a past reset against an older window mark answers "stale"
  const past = new Date(Date.now() - 3600e3).toISOString();
  assert.strictEqual(ql.resetTxt(past, "", false, false), "<s196>");
  assert.strictEqual(ql.resetTxt(past, new Date(Date.now() + 3600e3).toISOString(), false, false), "");
  const future = new Date(Date.now() + 3600e3).toISOString();
  assert.strictEqual(ql.resetTxt(future, "", false, false), "F(" + future + ")");
  assert.strictEqual(ql.resetTxt(future, "", false, true), "≈ F(" + future + ")");
  assert.strictEqual(ql.resetTxt("not a date", "", false, false), "");
});

console.log("\n" + n + " tests passed");
