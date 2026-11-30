#!/usr/bin/env node
// Claude Code status line + writes the Max limits to a file for the coordinator.
// Claude Code passes JSON on stdin; it has rate_limits.five_hour / seven_day
// (used_percentage 0–100, resets_at — Unix seconds). The script:
//   1) prints a short status line;
//   2) when the percentages change, writes agents/quota/max.json (atomically, temp + rename).
// No model is called — no tokens spent. Without rate_limits (the session's first
// answer hasn't arrived yet) the file is left alone.
"use strict";
const fs = require("fs");
const path = require("path");

const OUT = process.env.PRORAB_QUOTA_FILE || path.join(__dirname, "..", "agents", "quota", "max.json");

function readStdin() {
  try { return fs.readFileSync(0, "utf8"); } catch (e) { return ""; }
}

function win(w) {
  if (!w || typeof w.used_percentage !== "number") return null;
  const pct = Math.round(w.used_percentage);
  const d = typeof w.resets_at === "number" ? new Date(w.resets_at * 1000) : null;
  const reset = d && !isNaN(d.getTime()) ? d.toISOString() : null;
  return { pct, resets_at: reset };
}

function main() {
  let j = {};
  try { j = JSON.parse(readStdin() || "{}"); } catch (e) { j = {}; }
  if (!j || typeof j !== "object") j = {};
  const rl = j.rate_limits || {};
  const five = win(rl.five_hour);
  const week = win(rl.seven_day);
  const model = (j.model && (j.model.display_name || j.model.id)) || "";
  const dir = (j.workspace && j.workspace.current_dir) || j.cwd || "";
  const base = String(dir).split(/[\\/]/).filter(Boolean).pop() || "";

  if (five || week) {
    let prev = null;
    try { prev = JSON.parse(fs.readFileSync(OUT, "utf8")); } catch (e) { prev = null; }
    // a window missing from this answer is taken from the previous record
    const f5 = five || (prev && prev.five_hour) || null;
    const f7 = week || (prev && prev.seven_day) || null;
    const same = prev
      && JSON.stringify(prev.five_hour || null) === JSON.stringify(f5)
      && JSON.stringify(prev.seven_day || null) === JSON.stringify(f7);
    if (!same) {
      const rec = { five_hour: f5, seven_day: f7, at: new Date().toISOString(), from: base || null };
      try {
        fs.mkdirSync(path.dirname(OUT), { recursive: true });
        const tmp = OUT + "." + process.pid + ".tmp";
        fs.writeFileSync(tmp, JSON.stringify(rec, null, 1));
        fs.renameSync(tmp, OUT);
      } catch (e) { /* writing the limits must not break the status line */ }
    }
  }

  const parts = [];
  if (model) parts.push(model);
  if (five) parts.push("5h " + five.pct + "%");
  if (week) parts.push("wk " + week.pct + "%");
  if (base) parts.push(base);
  process.stdout.write(parts.join(" · "));
}

// whatever the input, the status line must not die: print nothing rather than a stack trace
try { main(); } catch (e) { /* ignore */ }
