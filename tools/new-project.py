#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""new-project — bootstrap Prorab for a new project.

    python tools/new-project.py            — interactive first run: language, machine, platforms, free project letter, profile questions
    python tools/new-project.py --name "Demo" --workspace D:/Work/Demo-work [--repo D:/Work/Demo] [--letter d] [--lang en|ru] [--public-repo] [--force]
    python tools/new-project.py --check-draft <folder> [<folder> ...]

What it does:
  1) workspace: structure (agents/next, outbox, handoff, review, inbox, sent, locks, quota; reports;
     coord; docs), templates from templates/workspace, text samples into templates/texts/, the dashboard and tools
     (check-internal-words.py among them: it checks pushes to an open repository and never goes into a repository);
  2) repository (if --repo): AGENTS.md, CLAUDE.md, .gitignore, PR template and backlog check,
     docs/backlog.md, docs/bugs/_TEMPLATE.md, docs/PRODUCT_SPEC.md, docs/REVIEWER_PROMPT.md,
     tools/ai-review.py, tools/REVIEWER_PROMPT.md (the fallback prompt next to the script — the first review of the
     templates runs before docs/REVIEWER_PROMPT.md is committed anywhere), tools/install-hooks.py;
  3) the first dashboard record: the project letter and name on the page.
--lang picks the template language: en (default, templates/) or a language folder such as ru (ru/templates/); the offered list is read from the package folders. The interactive first run asks the language first, then the machine, product platforms and a free project letter, records the ten profile answers and the agents' environments, and installs nothing for them.
A --repo that already has commits is not bootstrapped in the usual mode, except that --force refreshes a repository already bootstrapped by Prorab (its AGENTS.md carries the template marker); a foreign repository with history uses --public-repo (or the interactive no-trace answer), and the run compares git status before and after. The refresh never overwrites the project's docs/backlog.md, docs/PRODUCT_SPEC.md or .gitignore, refuses before writing anything when another repository file it would overwrite is uncommitted, and names the repository files it overwrote.
AGENTS.md, CLAUDE.md and the PR template have exactly one divider line (<!-- PROCESS-RULES-BELOW …). A template with no such line
or with two is an error before anything is written, in both modes.
  - Above the line: the engineering rules of the repository. Below it: the rules of the process — tasks and numbers, review, hand-in,
    the test lock, AUTO mode, the release list, internal words, the public text rules.
  - The usual mode drops the line, and the file goes into the repository whole, its signal section and the rules below the line included.
--public-repo (alias --no-tools) is no-trace mode: the interactive no-trace answer sets the same flag. It is for a public repository
under another author, and NOTHING of the package goes into the repository.
  - ai-review.py, install-hooks.py and REVIEWER_PROMPT.md go to <workspace>/tools/ (run them from there while standing in the repository).
  - The draft, <workspace>/templates/repo-draft/ (_github instead of .github), gets only the part above the divider. The executor
    rewrites it in the project's own words and moves it into the repository in a branch.
  - Two things are taken out of that part. take_signal_section removes AGENTS.md's signal section: it is process rules wherever the
    template places it (placed below the divider, it is outside the draft already). The sentence naming the method and the agents'
    names are removed from the introductory line of AGENTS.md.
  - Nothing else above the divider may name the process: the method, the agents, the roles, no-trace mode, the workspace and its
    layout. The draft gets no workspace placeholder mapping, so a placeholder left there stays visible. smoke-new-project.py checks
    the templates and the real draft with no substitution.
  - The rules file, <workspace>/agents/<project-slug>-rules.md, never enters the repository. It gets the part below the divider of
    AGENTS.md and CLAUDE.md and the removed signal section. The PR template's lower part is a form field and is left out.
  - docs/REVIEWER_PROMPT.md is not put into the draft: the project's reviewer prompt is <workspace>/tools/REVIEWER_PROMPT.md, the only
    prompt ai-review.py reads when it lies outside the repository.
--check-draft <folder> ... — before the first commit: a text file (.md) that is still the package's template (>= 90 % of its lines
match, placeholders count as wildcards) is an error (exit 1); 3 or more long identical lines are a warning. The folder is the root of the
draft or of the repository: a file is compared with the template at the same path (AGENTS.md, docs/backlog.md; _github is .github).
Code and config (.gitignore, the CI workflow) and forms (docs/bugs/_TEMPLATE.md, the PR template) are not compared: they are meant to
stay close to the template. Run it on the draft and, later, on the repository; only the paths of the package's templates are looked at, nothing else is walked.
Existing files are not overwritten (only with --force; in a repository docs/backlog.md, docs/PRODUCT_SPEC.md and .gitignore never are) — skipped ones are listed. With --force a text file of the workspace
that differs from what the templates give (the project filled it in: the rules file, the list of internal words,
model-budget.md, coord/shared.md, a text sample, the draft …) is first copied next to itself (<name>.before-force-<time>.<ext>; the draft's
files into templates/repo-draft.before-force-<time>/, outside the draft that goes into the repository), and the memo names every copy; the dashboard's own files are not copied, nor anything in the repository (git keeps its history), and the repository files that were overwritten are listed.
Standard library only, Python 3.8+.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import List, Optional

HERE = Path(__file__).resolve().parent          # prorab/tools
METHOD = HERE.parent                            # prorab
DIRS = ["agents/next", "agents/outbox", "agents/handoff", "agents/review", "agents/inbox",
        "agents/sent", "agents/locks", "agents/quota", "reports", "docs/research", "tools"]
TEXT_EXT = {".md", ".yml", ".yaml", ".txt", ".json", ".gitignore"}

MSG = {
    "en": {
        "ws": "Workspace:", "repo": "Repository:", "written": "Files written: {w}; skipped (already there): {s}",
        "skipped": "  skipped: {p}", "overwritten": "Repository files overwritten: {w}",
        "overwritten_file": "  overwritten: {p}", "next": "\nNext (docs/09-bootstrap.md):",
        "s1": "  1. Dashboard: {p} (or python server.py) → http://localhost:8787/",
        "s2": "  2. Fill in the <…> placeholders in AGENTS.md, docs/REVIEWER_PROMPT.md, tools/REVIEWER_PROMPT.md, agents/model-budget.md, coord/shared.md, coord/rules.md",
        "s3": "  3. Coordinator instructions — templates/texts/coordinator-instructions.md (where to put them — the table at the top of that file; fill in its <…> placeholders); attach the workspace to the coordinator chat",
        "s4": "  4. In the repository: python tools/install-hooks.py (gitleaks), the first commit of the templates — in a branch and through ai-review",
        "nogit": "! {p} is not a git repository; putting the templates anyway (run git init yourself)",
        "log": "Project «{n}» bootstrapped with Prorab",
        "s4p": "  4. From the repository folder: python \"{p}/install-hooks.py\" (gitleaks), the first commit — the rewritten draft, in a branch and through ai-review (\"{p}/ai-review.py\")",
        "pub": "Public-repository mode: nothing of the package is in the repository. ai-review.py, install-hooks.py and REVIEWER_PROMPT.md are in {p}; in the draft and in the rules file the paths tools/ai-review.py, tools/install-hooks.py and tools/REVIEWER_PROMPT.md mean {p}/….",
        "pub_draft": "The repository's templates are in the draft {d} (_github instead of .github), not in the repository. Rewrite them in the project's own words, then the executor moves them into the repository in a branch (the first commit). The repository needs: AGENTS.md, CLAUDE.md, docs/PRODUCT_SPEC.md, docs/backlog.md, docs/bugs/_TEMPLATE.md, the PR template, a CI check of the backlog, .gitignore with secrets and review.log.",
        "pub_check": "Before the first commit: python \"{s}\" --check-draft \"{d}\" (later — the repository's folder): a text file (.md) that is still the package's template is an error, long identical lines are a warning; .gitignore and the CI file are not compared (keep their secret patterns and the backlog check).",
        "s2p": "  2. Fill in the <…> placeholders: AGENTS.md is in the draft {d}; the rules file {r}, agents/model-budget.md, coord/shared.md, coord/rules.md and tools/REVIEWER_PROMPT.md are in the workspace",
        "rules_head": "# {n} — process rules (internal: this file never goes into the repository)\n\nRead by every session of the project: every task names this file under \"What to read\". The repository's `AGENTS.md` holds only the engineering rules: where a task or a text of the method refers to a rule of the process \"in `AGENTS.md`\", this file is meant, and the paths `tools/ai-review.py`, `tools/install-hooks.py` and `tools/REVIEWER_PROMPT.md` below mean the files in the workspace's `tools/` folder. A task that contradicts the rules below — stop, NEEDS DECISION.\n\n",
        "no_div": "ERROR   divider lines (<!-- PROCESS-RULES-BELOW …) in {t}: {f} — every file needs exactly one. With none or with two the rules would land in the wrong place: in the usual mode a second line stays in the repository's file; with --public-repo the rules of the process go into the draft (and from there into the open repository), or a part of the draft into the rules file. Nothing was written — restore the template.",
        "kept_copy": "! {f} differed from what the templates give, and --force rewrote it: the old one is kept as {c} — carry what the project added back into it.",
        "rules_kept": "! The rules file {r} was already there and is left as it is (no --force): compare it by hand with what the templates AGENTS.md and CLAUDE.md now hold below the divider line.",
        "pub_rules": "The rules of the process — tasks and numbers, review, hand-in, the test lock, AUTO mode, the release list, internal words, the public text rules — are in {r}, not in the draft: the repository's AGENTS.md holds only the engineering rules. Name this file in every task, under \"What to read\", and in the texts for sessions. The project's reviewer prompt is {p}/REVIEWER_PROMPT.md: an open repository carries no docs/REVIEWER_PROMPT.md, and ai-review.py run from {p} — outside the repository — would not read one.",
        "root": "The repository has no commits yet. Before the first branch: an empty root commit in main and a push to the local central copy (`hub`, a bare repository in a folder on a disk or a share) — git commit --allow-empty -m \"root\", git branch -M main (after git init the branch may be called master) and git push <central copy> main. Without it the first branch has nothing to start from and ai-review nothing to compare with (--base <remote>/main).",
        "pub_list": "The list of internal words is {w}: fill it in, it stays in the workspace — in an open repository the list itself would be a leak. Then, from the repository folder, in every clone that pushes: python \"{p}/install-hooks.py\" --internal-words \"{w}\" — a pre-push hook that checks everything the push publishes against the list; where there is no hook, check by hand (docs/06-safety.md).",
        "pub_words": "! Public mode: the draft files are the method's templates and still read as the method, not as the project: AGENTS.md, CLAUDE.md, .gitignore, _github/. Rewrite the text files in the project's own words before the first commit (docs/06-safety.md) — the names of models and tools (review, Claude, ai-review) are not a secret, the template wording is; in .gitignore and _github/ change the comments and names, but keep the secret patterns, the backlog check and the tools/gitleaks/ line (a binary there is ignored if one is ever copied by hand; the installer itself keeps gitleaks outside the repository). The sentence naming the method and the agents' names are already removed from AGENTS.md.",
        "cd_err": "ERROR   {p} — {n} of {t} lines are the package's template: not rewritten",
        "cd_warn": "warning {p} — {n} {w} (first: line {l})",
        "cd_w": ("long line is the package's", "long lines are the package's", "long lines are the package's"),
        "cd_sum": "Checked files: {f}; errors: {e}; warnings: {w}",
        "cd_none": "Nothing to check in {p}: no file of the package's templates is there (is this the root of the draft or of the repository?)",
        "cd_skip": "ERROR   {p} — cannot be compared (not UTF-8 text, or over 1 MiB): save it as UTF-8 and run the check again",
        "cd_nodir": "{p} is not a folder",
        "pub_old": "! {p} is already in the repository (an earlier run without --public-repo): take it out — a public repository must not carry the scripts.",
        "pub_tpl": "! {p} in the repository is still the package's template ({n} of {t} lines; an earlier run without --public-repo?): rewrite it in the project's own words.",
        "hist_stop": "ERROR   the repository already has commits. If it was already bootstrapped by Prorab, rerun with --force to refresh its templates. A foreign repository uses only --public-repo for no-trace mode (or the interactive no-trace answer); nothing was written.",
        "force_dirty": "ERROR   --force would overwrite repository files that are not committed: {f}. Commit or restore them first; nothing was written. docs/backlog.md, docs/PRODUCT_SPEC.md and .gitignore are never overwritten.",
        "git_unknown": "ERROR   git cannot answer whether the repository already has commits (broken .git, permissions or another git refusal). The usual mode is fail-closed; nothing was written. Fix the repository first, or use --public-repo only after checking it yourself.",
        "letter_taken": "ERROR   project letter '{l}' is already taken {where}. Choose another letter; nothing was written.",
        "pult_old": "ERROR   old dashboard format (meta/board.project without meta/board.projects): add meta/board.projects with the project's letter and name (see the dashboard README), then run again; nothing was written.",
        "pult_unclear": "ERROR   the dashboard data of this workspace cannot be read for certain, so it is unclear which project letters are taken:\n{why}\n        Start this workspace's dashboard so that it applies its inbox, or fix or remove what is named above, then run again; nothing was written.",
        "why_read": "cannot be read ({e})", "why_top": "the top level is not an object",
        "why_bak": "is missing while state.json.bak is there (the dashboard would start from the copy)",
        "why_not_obj": "{what} is not an object", "why_deleted": "{what} is being deleted",
        "why_twice": "{what} is set in a second place (the first is {src}): the dashboard would replace the whole object",
        "why_version": "meta/board carries no usable version (_v)",
        "why_big": "bigger than the dashboard accepts",
        "why_op_mixed": "operation {n} changes meta/board next to other operations: whether the dashboard takes the whole file is not read here",
        "why_op_version": "operation {n}: ifVersion {want}, while meta/board is at version {have} (the dashboard rejects the file)",
        "why_op_update": "operation {n}: an update of meta/board, which is not there yet (the dashboard rejects the file)",
        "why_op_state": "operation {n} changes meta/board, and the dashboard already has a state: the dashboard has to apply the file first",
        "why_not_dir": "is not a folder",
        "why_txt": "a text command file the dashboard has not applied yet",
        "why_no_ops": "neither an object with an \"ops\" list nor a list of operations",
        "why_empty": "no operations (the dashboard rejects such a file)",
        "why_op_obj": "operation {n} is not an object", "why_op_kind": "operation {n}: unknown operation {k}",
        "why_op_path": "operation {n}: bad path {p}",
        "why_op_board": "operation {n}: {k} of meta/board (only merge and update are read)",
        "why_line": "line {n} is not an archive record",
        "repo_in_ws": "ERROR   in no-trace mode the repository must not lie inside the workspace: workspace files would land in the repository. Choose separate folders; nothing was written.",
        "pult_offline": "ERROR   the dashboard is not running (or cannot be confirmed as this workspace's own), and this workspace already has dashboard state or an unapplied project seed. Start its own dashboard first (or use another workspace); registering another project offline could lose a letter, so nothing was written.",
        "status_unknown": "ERROR   self-check cannot run: git status of the repository is unavailable. No-trace mode refuses to write without its before/after check.",
        "nogit_public": "! {p} is not a git repository; nothing of the package is written to it anyway — the draft stays in the workspace",
        "letter_ws": "in the workspace dashboard data (state, inbox or archive)",
        "letter_pult": "on the running dashboard",
        "pult_bad": "ERROR   the project letter could not be written to the running dashboard: {e}",
        "status_bad": "ERROR   self-check failed: git status of the repository changed although no-trace mode writes nothing to it. Stop and inspect the repository before using the workspace.",
    },
    "ru": {
        "ws": "Рабочая папка:", "repo": "Репозиторий:  ", "written": "Записано файлов: {w}; пропущено (уже были): {s}",
        "skipped": "  пропущен: {p}", "overwritten": "Перезаписано файлов репозитория: {w}",
        "overwritten_file": "  перезаписан: {p}", "next": "\nДальше (ru/docs/09-bootstrap.md):",
        "s1": "  1. Пульт: {p} (или python server.py) → http://localhost:8787/",
        "s2": "  2. Заполнить плейсхолдеры <…> в AGENTS.md, docs/REVIEWER_PROMPT.md, tools/REVIEWER_PROMPT.md, agents/model-budget.md, coord/shared.md, coord/rules.md",
        "s3": "  3. Инструкции координатора — templates/texts/coordinator-instructions.md (куда их положить — таблица в начале этого файла; заполнить его плейсхолдеры <…>); подключить рабочую папку к чату координатора",
        "s4": "  4. В репозитории: python tools/install-hooks.py (gitleaks), первый коммит шаблонов — веткой и через ai-review",
        "nogit": "! {p} — не git-репозиторий; шаблоны всё равно кладу (git init — сам)",
        "log": "Проект «{n}» развёрнут по методу Prorab",
        "s4p": "  4. Из папки репозитория: python \"{p}/install-hooks.py\" (gitleaks), первый коммит — переписанный черновик, веткой и через ai-review (\"{p}/ai-review.py\")",
        "pub": "Режим публичного репозитория: из пакета в репозитории нет ничего. ai-review.py, install-hooks.py и REVIEWER_PROMPT.md лежат в {p}; в черновике и в файле правил пути tools/ai-review.py, tools/install-hooks.py и tools/REVIEWER_PROMPT.md означают {p}/….",
        "pub_draft": "Шаблоны репозитория лежат в черновике {d} (_github вместо .github), а не в репозитории. Перепишите их своими словами проекта, затем исполнитель переносит их в репозиторий веткой (первый коммит). Репозиторию нужны: AGENTS.md, CLAUDE.md, docs/PRODUCT_SPEC.md, docs/backlog.md, docs/bugs/_TEMPLATE.md, шаблон PR, проверка backlog в CI, .gitignore с секретами и review.log.",
        "pub_check": "Перед первым коммитом: python \"{s}\" --check-draft \"{d}\" (позже — папка репозитория): текстовый файл (.md), который всё ещё шаблон пакета, — ошибка, длинные одинаковые строки — предупреждение; .gitignore и файл CI не сравниваются (их шаблоны секретов и проверку backlog оставьте).",
        "s2p": "  2. Заполнить плейсхолдеры <…>: AGENTS.md — в черновике {d}; файл правил {r}, agents/model-budget.md, coord/shared.md, coord/rules.md и tools/REVIEWER_PROMPT.md — в рабочей папке",
        "rules_head": "# {n} — правила процесса (внутренние: в репозиторий этот файл не попадает)\n\nЧитает каждая сессия проекта: каждое задание называет этот файл в разделе «Что читать». В `AGENTS.md` репозитория — только инженерные правила: где задание или текст метода ссылается на правило процесса «в `AGENTS.md`», имеется в виду этот файл, а пути `tools/ai-review.py`, `tools/install-hooks.py` и `tools/REVIEWER_PROMPT.md` ниже означают файлы в папке `tools/` рабочей папки. Задание противоречит правилам ниже — стоп, NEEDS DECISION.\n\n",
        "no_div": "ОШИБКА  строки-разделители (<!-- PROCESS-RULES-BELOW …) в {t}: {f} — в каждом файле нужна ровно одна. Без неё или со второй правила легли бы не туда: в обычном режиме вторая строка осталась бы в файле репозитория; с --public-repo правила процесса ушли бы в черновик (а из него — в открытый репозиторий) или часть черновика — в файл правил. Ничего не записано — восстановите шаблон.",
        "kept_copy": "! {f} отличался от того, что дают шаблоны, и --force его переписал: прежний сохранён как {c} — перенесите в него то, что добавил проект.",
        "rules_kept": "! Файл правил {r} уже был и оставлен как есть (нет --force): сверьте его руками с тем, что шаблоны AGENTS.md и CLAUDE.md теперь держат под строкой-разделителем.",
        "pub_rules": "Правила процесса — задания и номера, ревью, сдача, замок тестов, режим АВТО, список перед релизом, внутренние слова, правила публичных текстов — лежат в {r}, а не в черновике: в AGENTS.md репозитория только инженерные правила. Называйте этот файл в каждом задании, в разделе «Что читать», и в текстах для сессий. Промпт ревьюера проекта — {p}/REVIEWER_PROMPT.md: в открытом репозитории docs/REVIEWER_PROMPT.md нет, а ai-review.py, запущенный из {p} — вне репозитория, — его и не прочитал бы.",
        "root": "В репозитории ещё нет коммитов. Перед первой веткой: пустой корневой коммит в main и push в локальную центральную копию (`hub`, голый репозиторий в папке на диске или в общей папке) — git commit --allow-empty -m \"root\", git branch -M main (после git init ветка может называться master) и git push <центральная копия> main. Без него первой ветке не от чего отходить, а ai-review не с чем сравнивать (--base <remote>/main).",
        "pub_list": "Список внутренних слов — {w}: заполните его, он остаётся в рабочей папке — в открытом репозитории сам список был бы утечкой. Затем из папки репозитория, в каждом клоне, откуда идёт push: python \"{p}/install-hooks.py\" --internal-words \"{w}\" — хук pre-push, который сверяет со списком всё, что push опубликует; где хука нет — сверка руками (docs/06-safety.md).",
        "pub_words": "! Режим публичного репозитория: файлы черновика — шаблоны метода и ещё читаются как метод, а не как проект: AGENTS.md, CLAUDE.md, .gitignore, _github/. Текстовые файлы перепишите своими словами проекта до первого коммита (docs/06-safety.md) — названия моделей и инструментов (review, Claude, ai-review) не секрет, секрет — формулировки шаблона; в .gitignore и _github/ поменяйте комментарии и названия, но оставьте шаблоны секретов, проверку backlog и строку tools/gitleaks/ (скопированный руками бинарник там игнорируется; сам установщик держит gitleaks вне репозитория). Предложение с названием метода и имена агентов из AGENTS.md уже убраны.",
        "cd_err": "ОШИБКА  {p} — {n} из {t} строк совпадают с шаблоном пакета: не переписан",
        "cd_warn": "внимание {p} — {n} {w} с пакетом (первая: строка {l})",
        "cd_w": ("длинная строка совпадает", "длинные строки совпадают", "длинных строк совпадают"),
        "cd_sum": "Проверено файлов: {f}; ошибок: {e}; предупреждений: {w}",
        "cd_none": "В {p} нечего проверять: нет ни одного файла из шаблонов пакета (это корень черновика или репозитория?)",
        "cd_skip": "ОШИБКА  {p} — не удалось сравнить (не текст в UTF-8 или больше 1 МиБ): сохраните в UTF-8 и запустите проверку снова",
        "cd_nodir": "{p} — не папка",
        "pub_old": "! {p} уже есть в репозитории (прежний запуск без --public-repo): уберите его — публичный репозиторий не должен нести скрипты.",
        "pub_tpl": "! {p} в репозитории всё ещё шаблон пакета ({n} из {t} строк; прежний запуск без --public-repo?): перепишите своими словами проекта.",
        "hist_stop": "ОШИБКА  в репозитории уже есть коммиты. Если репозиторий уже развёрнут Prorab, перезапустите с --force для обновления его шаблонов. Чужой репозиторий использует только --public-repo для режима без следа (или ответ интерактивного первого запуска); ничего не записано.",
        "force_dirty": "ОШИБКА  --force перезаписал бы файлы репозитория, которые не закоммичены: {f}. Сначала закоммитьте или восстановите их; ничего не записано. docs/backlog.md, docs/PRODUCT_SPEC.md и .gitignore не перезаписываются никогда.",
        "git_unknown": "ОШИБКА  git не может ответить, есть ли в репозитории коммиты (битый .git, права или другой отказ git). Обычный режим fail-closed; ничего не записано. Сначала исправьте репозиторий или используйте --public-repo, только проверив его сами.",
        "letter_taken": "ОШИБКА  буква проекта '{l}' уже занята {where}. Выберите другую букву; ничего не записано.",
        "pult_old": "ОШИБКА  старый формат пульта (meta/board.project без meta/board.projects): добавьте meta/board.projects с буквой и именем проекта (README пульта), затем запустите снова; ничего не записано.",
        "pult_unclear": "ОШИБКА  данные пульта этой рабочей папки не читаются однозначно — неясно, какие буквы проектов заняты:\n{why}\n        Запустите пульт этой рабочей папки, чтобы он применил входящие, либо исправьте или уберите названное выше и запустите снова; ничего не записано.",
        "why_read": "не читается ({e})", "why_top": "верхний уровень — не объект",
        "why_bak": "файла нет, а state.json.bak есть (пульт запустился бы с копии)",
        "why_not_obj": "{what} — не объект", "why_deleted": "{what} удаляется",
        "why_twice": "{what} задан во втором месте (первое — {src}): пульт заменил бы объект целиком",
        "why_version": "у meta/board нет пригодной версии (_v)",
        "why_big": "больше, чем принимает пульт",
        "why_op_mixed": "операция {n} меняет meta/board рядом с другими операциями: примет ли пульт файл целиком, здесь не читается",
        "why_op_version": "операция {n}: ifVersion {want}, а meta/board имеет версию {have} (пульт отвергнет файл)",
        "why_op_update": "операция {n}: update для meta/board, которого ещё нет (пульт отвергнет файл)",
        "why_op_state": "операция {n} меняет meta/board, а у пульта уже есть состояние: сначала пульт должен применить этот файл",
        "why_not_dir": "не папка",
        "why_txt": "файл текстовых команд, который пульт ещё не применил",
        "why_no_ops": "ни объект со списком \"ops\", ни список операций",
        "why_empty": "операций нет (такой файл пульт отвергает)",
        "why_op_obj": "операция {n} — не объект", "why_op_kind": "операция {n}: неизвестная операция {k}",
        "why_op_path": "операция {n}: неверный путь {p}",
        "why_op_board": "операция {n}: {k} для meta/board (читаются только merge и update)",
        "why_line": "строка {n} — не запись архива",
        "repo_in_ws": "ОШИБКА  в режиме без следа репозиторий не должен лежать внутри рабочей папки: файлы рабочей папки попали бы в репозиторий. Выберите раздельные папки; ничего не записано.",
        "pult_offline": "ОШИБКА  пульт не запущен (или не удаётся подтвердить, что он принадлежит этой рабочей папке), а в рабочей папке уже есть состояние пульта или неприменённый seed проекта. Сначала запустите пульт этой рабочей папки (или выберите другую): офлайн-регистрация ещё одного проекта может потерять букву, поэтому ничего не записано.",
        "status_unknown": "ОШИБКА  самопроверка невозможна: git status репозитория недоступен. Режим без следа не пишет без проверки до/после.",
        "nogit_public": "! {p} — не git-репозиторий; пакет в него всё равно не пишется — черновик остаётся в рабочей папке",
        "letter_ws": "в данных пульта рабочей папки (состояние, входящие или архив)",
        "letter_pult": "на работающем пульте",
        "pult_bad": "ОШИБКА  букву проекта не удалось записать на работающий пульт: {e}",
        "status_bad": "ОШИБКА  самопроверка не прошла: git status репозитория изменился, хотя режим без следа ничего в него не пишет. Остановитесь и проверьте репозиторий до использования рабочей папки.",
    },
}


def _under(p: Path, root: Optional[Path]) -> bool:
    """p lies under root — normcased: on Windows commonpath's answer keeps the first path's letter case even though it
    compares without it, and folders that do not exist yet keep the case they were typed with."""
    try:
        return (root is not None
                and os.path.commonpath([os.path.normcase(str(p)), os.path.normcase(str(root))]) == os.path.normcase(str(root)))
    except ValueError:          # another drive
        return False


def path_present(p: Path) -> bool:
    """A file or a dangling symlink is there: exists() alone misses the latter."""
    return p.exists() or p.is_symlink()


class Copier:
    def __init__(self, force: bool, repl: dict, keep_in: Optional[Path] = None, keep_out: tuple = (), unlink_first: tuple = ()):
        self.force, self.repl = force, repl
        self.keep_in, self.keep_out = keep_in, keep_out     # where --force keeps copies (the workspace), and where not (its dashboard, a repository)
        self.unlink_first = unlink_first                    # a repository: replace a link itself, never the file it shares content with
        self.written: List[str] = []
        self.skipped: List[str] = []
        self.overwritten: List[str] = []
        self.saved: List[tuple] = []        # (file, the copy of what --force replaced)
        self.stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.aside: dict = {}               # folder -> where the copies of its files go instead of next to them (the draft)

    def unlink_linked(self, dst: Path) -> None:
        """Under unlink_first, remove a symlink or a hard-linked file before writing: opening it would overwrite the other file."""
        if not any(_under(dst, x) for x in self.unlink_first):
            return
        try:
            linked = dst.is_symlink() or (dst.is_file() and os.stat(dst).st_nlink > 1)
        except OSError:
            linked = False
        if linked:
            dst.unlink()

    def text(self, dst: Path, text: str, repl: Optional[dict] = None) -> None:
        """Write a text with the placeholders replaced — by `repl`, or by the copier's own map (an existing file is skipped
        unless --force). A file of the workspace that --force replaces is first copied when it differs from the new text —
        the project filled it in, and the workspace keeps no history of it (the dashboard's files excepted): next to itself,
        or, for a folder in `aside` (the draft), under the same path in the folder given there."""
        keep = _under(dst, self.keep_in) and not any(_under(dst, x) for x in self.keep_out)
        existed = path_present(dst)
        if existed and not self.force:
            self.skipped.append(str(dst))
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        for a, b in (self.repl if repl is None else repl).items():
            text = text.replace(a, b)
        if keep and dst.is_file():
            try:
                same = dst.read_bytes() == text.encode("utf-8")
            except OSError:
                same = False
            if not same:
                side = next((s / dst.relative_to(r) for r, s in self.aside.items() if _under(dst, r)), None)
                if side is not None:        # the draft goes into a repository: its copies wait outside it, under the same path
                    first = side
                else:
                    first = dst.with_name("%s.before-force-%s%s" % (dst.stem, self.stamp, dst.suffix))
                copy, n = first, 1
                while copy.exists():
                    n += 1
                    copy = first.with_name("%s-%d%s" % (first.stem, n, first.suffix))
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(dst), str(copy))
                self.saved.append((str(dst), str(copy)))
        if existed and self.force:
            self.unlink_linked(dst)
        with open(dst, "w", encoding="utf-8", newline="") as fh:    # Path.write_text(newline=) is 3.10+
            fh.write(text)
        self.written.append(str(dst))
        if existed:
            self.overwritten.append(str(dst))

    def file(self, src: Path, dst: Path) -> None:
        existed = path_present(dst)
        if existed and not self.force:
            self.skipped.append(str(dst))
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix in TEXT_EXT or src.name.startswith(".") or src.suffix == "":
            try:
                self.text(dst, src.read_text(encoding="utf-8"))
                return
            except UnicodeDecodeError:
                pass
        if existed and self.force:
            self.unlink_linked(dst)
        shutil.copy2(src, dst)
        self.written.append(str(dst))
        if existed:
            self.overwritten.append(str(dst))

    def tree(self, src: Path, dst: Path, skip=(), dot_github: bool = True) -> None:
        for p in sorted(src.rglob("*")):
            rel = p.relative_to(src)
            if p.is_dir() or any(part in skip or part == "__pycache__" for part in rel.parts):
                continue
            # _github/ in the template → .github/ in the repository (a dot folder can't be stored everywhere)
            parts = [".github" if (part == "_github" and dot_github) else part for part in rel.parts]
            self.file(p, dst.joinpath(*parts))


SPLIT_MARK = "<!-- PROCESS-RULES-BELOW"          # templates/repo: above this line — the repository's own rules, below — the process
SIGNAL_HEADS = ("## a signal", "## signal", "## сигнал")   # AGENTS.md's signal section: its heading, lower-cased, starts so (smoke-new-project.py takes this tuple)
PRORAB_REPO_MARKERS = (" Method — Prorab.", " Методология — Prorab.", SPLIT_MARK)   # AGENTS.md of a usual-mode Prorab repository
SPLIT_RULES = ("AGENTS.md", "CLAUDE.md")         # an open repository: their lower parts make the project's rules file in the workspace
SPLIT_DROP = ("_github/pull_request_template.md",)   # a form: in an open repository its lower part (the review table) is left out
PUBLIC_SKIP = ("docs/REVIEWER_PROMPT.md",)       # an open repository has none: the project's prompt is <workspace>/tools/REVIEWER_PROMPT.md
PROJECT_OWN_FILES = ("docs/backlog.md", "docs/PRODUCT_SPEC.md", ".gitignore")   # the project's own content: --force never rewrites it
REPO_TOOL_FILES = ("tools/ai-review.py", "tools/install-hooks.py", "tools/REVIEWER_PROMPT.md")


def dividers(text: str) -> int:
    """The number of divider lines in a template: exactly one is right (main() checks every split template first)."""
    return sum(1 for ln in text.split("\n") if ln.startswith(SPLIT_MARK))


def split_rules(text: str):
    """(the part above the divider line, the part below it) of a repository template with exactly one such line."""
    lines = text.split("\n")
    i = next(i for i, ln in enumerate(lines) if ln.startswith(SPLIT_MARK))
    return "\n".join(lines[:i]).rstrip("\n") + "\n", "\n".join(lines[i + 1:]).lstrip("\n")


def take_signal_section(text: str):
    """(text without the signal section, the section itself) of AGENTS.md. The caller passes only the part above the divider, so the next heading is enough as the end
    and the divider itself is never inside `text`. The section is process rules wherever A1 places it
    relative to the divider; an open repository must not carry it in the draft."""
    lines = text.split("\n")
    start = next((i for i, ln in enumerate(lines) if ln.lower().startswith(SIGNAL_HEADS)), None)
    if start is None:
        return text, ""
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    section = "\n".join(lines[start:end]).strip("\n") + "\n"
    rest = lines[:start] + lines[end:]
    while len(rest) > 1 and rest[0] == "" and rest[1] == "":
        rest.pop(0)
    return "\n".join(rest).rstrip("\n") + "\n", section


def repo_template_targets(src: Path, dst: Path, public: bool) -> List[tuple]:
    """(template file, output path) pairs of repo_templates; _github becomes .github only in the repository itself."""
    out = []
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src)
        if p.is_dir() or "__pycache__" in rel.parts:
            continue
        key = rel.as_posix()
        if public and key in PUBLIC_SKIP:
            continue
        # _github/ in the template → .github/ in the repository (a dot folder can't be stored everywhere); the draft keeps _github
        target = dst.joinpath(*[".github" if (part == "_github" and not public) else part for part in rel.parts])
        out.append((p, target))
    return out


def repo_templates(c: "Copier", src: Path, dst: Path, public: bool) -> List[str]:
    """templates/repo → the repository: whole files, the divider line dropped (every rule is in the repository, once). For an
    open repository → the draft: only the parts above the divider, _github instead of .github, no docs/REVIEWER_PROMPT.md.
    Returns the lower parts of AGENTS.md and CLAUDE.md — the caller writes them to the rules file in the workspace."""
    process: List[str] = []
    for p, out in repo_template_targets(src, dst, public):
        rel = p.relative_to(src)
        key = rel.as_posix()
        if not public and key in PROJECT_OWN_FILES and path_present(out):
            c.skipped.append(str(out))
            continue
        if key in SPLIT_RULES or key in SPLIT_DROP:
            top, low = split_rules(p.read_text(encoding="utf-8"))
            if not public:
                c.text(out, top + ("\n" + low if low else ""))
            else:
                signal = ""
                if key == "AGENTS.md":
                    top, signal = take_signal_section(top)
                c.text(out, top)
                if signal.strip():
                    process.append(signal)
                if key in SPLIT_RULES and low.strip():
                    process.append(low)
        else:
            c.file(p, out)
    return process


def rel_or_abs(target: Path, start: Path) -> str:
    try:
        return os.path.relpath(target, start)
    except ValueError:          # different Windows drives
        return str(target)


PH_RE = re.compile(r"<[^<>\n]{1,40}>")
LONG_LINE = 40          # a line this long, identical to the package's, is a warning sign
COPIED_SHARE = 0.9      # this share of lines matching the package's file means "not rewritten"
PROSE_EXT = {".md"}     # only prose is compared: .gitignore and the CI workflow are code and stay like the template
FORMS = {"docs/bugs/_TEMPLATE.md", ".github/pull_request_template.md"}      # forms keep their structure: not compared
WILD_MAX_LINE = 2000    # a longer line is compared by exact text only


def _key(rel: Path) -> str:
    """The path of a file inside the repository (or the draft), as the template pool knows it: _github is .github."""
    r = rel.as_posix()
    return ".github/" + r[len("_github/"):] if r.startswith("_github/") else r


def _wild(parts: List[str], ln: str) -> bool:
    """Does ln equal the pieces in order with anything (also nothing) between them? (what a placeholder replaced by a word looks like)"""
    if len(ln) < sum(len(x) for x in parts) or not ln.startswith(parts[0]) or not ln.endswith(parts[-1]):
        return False
    pos, end = len(parts[0]), len(ln) - len(parts[-1])
    for mid in parts[1:-1]:
        i = ln.find(mid, pos, end)
        if i < 0:
            return False
        pos = i + len(mid)
    return pos <= end


def _template_pool() -> dict:
    """path inside the repository -> (set of exact lines, list of wildcard pieces) over the en and ru repository templates."""
    pool: dict = {}
    for root in (METHOD / "templates" / "repo", METHOD / "ru" / "templates" / "repo"):
        for p in root.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in PROSE_EXT:
                continue
            key = _key(p.relative_to(root))
            if key in FORMS:
                continue
            try:
                lines = [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
            except (OSError, UnicodeDecodeError):
                continue
            exact, pats = pool.setdefault(key, (set(), []))
            for ln in lines:
                exact.add(ln)
                parts = PH_RE.split(ln)
                if len(parts) > 1 and sum(len(x) for x in parts) >= 8:     # a placeholder was replaced by the project's word
                    pats.append(parts)
    return pool


PROTOCOL = ("AGENTS.md", "docs/REVIEWER_PROMPT.md")      # the signal block and the verdict form: the first ``` block of each


def _protocol_lines() -> dict:
    """key -> (exact lines, wildcard pieces) of the protocol block of that template only: the signal block in AGENTS.md and the
    verdict form in docs/REVIEWER_PROMPT.md (the first ``` block of each, en and ru). The dashboard and ai-review.py read them, so a
    project keeps them word for word; in the same file they are not counted as long lines to rewrite. Other fenced blocks and other
    files get no exemption."""
    out = {}
    for root in (METHOD / "templates" / "repo", METHOD / "ru" / "templates" / "repo"):
        for key in PROTOCOL:
            try:
                raw = (root / key).read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError):
                continue
            exact, pats = out.setdefault(key, (set(), []))
            inside = False
            for ln in raw:
                s = ln.strip()
                if s.startswith("```"):
                    if inside:
                        break                     # only the first block
                    inside = True
                    continue
                if inside and s:
                    exact.add(s)
                    parts = PH_RE.split(s)
                    if len(parts) > 1 and sum(len(x) for x in parts) >= 8:
                        pats.append(parts)
    return out


def _plural(n: int, forms: tuple, ru: bool) -> str:
    """forms = (one, few, many). Russian: 1, 21 … / 2–4, 22–24 … / 5–20, 25–30 …; English: one for 1, many for the rest."""
    if not ru:
        return forms[0] if n == 1 else forms[2]
    if n % 10 == 1 and n % 100 != 11:
        return forms[0]
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return forms[1]
    return forms[2]


def _find(root: Path, rel: str):
    """root/rel with every part matched ignoring case (on a file system that tells the cases apart agents.md and docs/Backlog.md are
    still the templates' files); only the folders along the path are listed. None when there is no such file."""
    cur = root
    for part in rel.split("/"):
        try:
            names = os.listdir(str(cur))
        except OSError:
            return None
        hit = part if part in names else next((n for n in sorted(names) if n.lower() == part.lower()), None)
        if hit is None:
            return None
        cur = cur / hit
    return cur if cur.is_file() else None


def _prose_files(root: Path, pool: dict):
    """(path, key) of the files under root that are a template's file (the same path inside root; _github/ in a draft is .github/).
    The paths come from the pool, so no folder of root is walked: node_modules, .git and the like are never entered."""
    for key in sorted(pool):
        cands = [key]
        if key.startswith(".github/"):
            cands.append("_github/" + key[len(".github/"):])
        for rel in cands:
            p = _find(root, rel)
            if p is not None:
                yield p, key


def _compare(p: Path, key: str, pool: dict):
    """(hit lines, all lines) of a file against the package's file at the same path; None for a file without text,
    False when it cannot be read or compared (not UTF-8, over 1 MiB)."""
    try:
        if p.stat().st_size > (1 << 20):
            return False
        raw = p.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return False
    exact, pats = pool[key]
    lines = [(i, ln.strip()) for i, ln in enumerate(raw, 1) if ln.strip()]
    if not lines:
        return None
    hit = [(i, ln) for i, ln in lines if ln in exact or (len(ln) <= WILD_MAX_LINE and any(_wild(x, ln) for x in pats))]
    return hit, lines


def copied_files(root: Path, pool: dict) -> list:
    """[(relative path, matching lines, all lines)] of the files that are still the package's templates."""
    out = []
    for p, key in _prose_files(root, pool):
        got = _compare(p, key, pool)
        if got and len(got[0]) >= COPIED_SHARE * len(got[1]):
            out.append((p.relative_to(root).as_posix(), len(got[0]), len(got[1])))
    return out


def check_draft(folders: List[str], m: dict) -> int:
    """Prose files that are still the package's templates are an error; long identical lines are a warning."""
    pool = _template_pool()
    proto = _protocol_lines()
    errors = warns = files = seen = empty = 0
    for f in folders:
        root = Path(f).expanduser().resolve()
        if not root.is_dir():
            print(m["cd_nodir"].format(p=root))
            return 2
        pre = (f.rstrip("/\\") + "/") if len(folders) > 1 else ""     # with several folders every message says which one
        before = seen
        for p, key in _prose_files(root, pool):
            seen += 1
            rel = pre + p.relative_to(root).as_posix()
            got = _compare(p, key, pool)
            if got is False:
                errors += 1
                print(m["cd_skip"].format(p=rel))
                continue
            if got is None:
                continue
            hit, lines = got
            files += 1
            if len(hit) >= COPIED_SHARE * len(lines):
                errors += 1
                print(m["cd_err"].format(p=rel, n=len(hit), t=len(lines)))
                continue
            pe, pp = proto.get(key, (set(), []))
            long_hit = [(i, ln) for i, ln in hit if len(ln) >= LONG_LINE and ln not in pe
                        and not (len(ln) <= WILD_MAX_LINE and any(_wild(x, ln) for x in pp))]
            if len(long_hit) >= 3:
                warns += 1
                print(m["cd_warn"].format(p=rel, n=len(long_hit), w=_plural(len(long_hit), m["cd_w"], m is MSG["ru"]), l=long_hit[0][0]))
        if seen == before:
            empty += 1
            print(m["cd_none"].format(p=root))
    print(m["cd_sum"].format(f=files, e=errors, w=warns))
    return 1 if errors or empty else 0         # a folder with nothing to check (the wrong folder) is not a pass, even next to a good one



IMSG = {
    "en": {
        "title": "Prorab first-run setup. Answer the questions. Then the script sets up the workspace; in usual mode, if the repository check finds no git history (no commits, not a git repository yet, or a folder that does not exist yet), the missing method files are added there; a repository with history is connected only in no-trace mode; if the running dashboard is confirmed as this workspace's own, it gets the project letter and name.",
        "lang": "Language", "name": "Project name", "workspace": "Workspace folder",
        "repo": "Repository folder (empty for none)", "machine": "Work machine",
        "platforms": "Product platforms (comma-separated)", "letter": "Project letter (one lowercase Latin letter)",
        "hist": "The repository already has commits. Continue in no-trace mode (nothing of the package in the repository)?",
        "hist_no": "Stopped before anything was written. Rerun with --public-repo for no-trace mode, or choose yes at the question.",
        "git_unknown": "ERROR   git cannot answer whether the repository already has commits (broken .git, permissions or another git refusal). The usual mode is fail-closed; nothing was written. Fix the repository first, or use --public-repo only after checking it yourself.",
        "coord_env": "Which environment is the coordinator? (recorded only; nothing is installed)",
        "exec_env": "Which environment is the executor? (recorded only; nothing is installed)",
        "feedback": "Share feedback", "yes": "yes", "no": "no", "unknown": "unknown",
        "profile_head": "Project profile — questions only; no rule modules are installed (modules come in a later version).",
        "eof": "interactive input ended before the setup was complete",
    },
    "ru": {
        "title": "Первый запуск Prorab. Ответьте на вопросы. Затем скрипт настроит рабочую папку; в обычном режиме, если проверка репозитория не находит git-истории (нет коммитов, это ещё не git-репозиторий или папка ещё не создана), недостающие файлы метода добавляются туда; репозиторий с историей подключается только в режиме без следа; если работающий пульт подтверждён как пульт этой рабочей папки, он получит букву и имя проекта.",
        "lang": "Язык", "name": "Название проекта", "workspace": "Рабочая папка",
        "repo": "Папка репозитория (пусто — без репозитория)", "machine": "Рабочая машина",
        "platforms": "Платформы продукта (через запятую)", "letter": "Буква проекта (одна строчная латинская)",
        "hist": "В репозитории уже есть коммиты. Продолжить в режиме без следа (ничего из пакета в репозитории)?",
        "hist_no": "Остановлено до первой записи. Перезапустите с --public-repo для режима без следа или ответьте «да» на вопрос.",
        "git_unknown": "ОШИБКА  git не может ответить, есть ли в репозитории коммиты (битый .git, права или другой отказ git). Обычный режим fail-closed; ничего не записано. Сначала исправьте репозиторий или используйте --public-repo, только проверив его сами.",
        "coord_env": "Какая среда у координатора? (только записать; ничего не ставится)",
        "exec_env": "Какая среда у исполнителя? (только записать; ничего не ставится)",
        "feedback": "Делиться отзывами", "yes": "да", "no": "нет", "unknown": "не знаю",
        "profile_head": "Профиль проекта — только вопросы; модули правил не ставятся (модули — в следующих версиях).",
        "eof": "ввод первого запуска кончился до конца настройки",
    },
}

PROFILE_QS = {
    "en": [
        "Is there code that goes through automatic review?",
        "Is the repository public, or will it become public?",
        "Is there code with administrator rights, rollback, data deletion or an emergency mode?",
        "Is there a stand or a lab with real systems?",
        "Do agents touch live systems (servers, databases, app stores, mailouts)?",
        "Is there an interface the owner accepts by eye?",
        "Is there more than one project and coordinator?",
        "Does the coordinator have a command line, or does it write files through a bridge?",
        "Do executors work in several clones or worktrees, on another machine?",
        "Who watches the quota: the owner, or the coordinator with thresholds?",
    ],
    "ru": [
        "Есть ли код, который проходит автоматическое ревью?",
        "Репозиторий публичный или станет публичным?",
        "Есть ли код с правами администратора, откат, удаление данных, аварийный режим?",
        "Есть ли стенд или лаба с настоящими системами?",
        "Трогают ли агенты живые системы (серверы, базы, магазины приложений, рассылки)?",
        "Есть ли интерфейс, который принимает владелец на глаз?",
        "Проектов и координаторов больше одного?",
        "У координатора есть командная строка, или он пишет файлы через мост?",
        "Исполнители работают в нескольких клонах или worktree, на другой машине?",
        "Кто следит за квотой: владелец или координатор с порогами?",
    ],
}

PULT_URL_DEFAULT = "http://127.0.0.1:8787"
PROJECT_COLORS = ("#2a62c9", "#0f8b6c", "#9a5b00", "#a23b72", "#657f00", "#7a5af8",
                  "#c74440", "#0072b2", "#8a6d3b", "#4c78a8", "#9467bd", "#2c7fb8")


def project_slug(name: str) -> str:
    """The slug used for the project's files and coordinator mail folder."""
    return "".join(ch.lower() if ch.isalnum() else "-" for ch in name).strip("-") or "project"


def project_color(letter: str) -> str:
    """A stable dashboard accent for a project letter; the owner can replace it in meta/board.projects."""
    return PROJECT_COLORS[(ord(letter.lower()) - ord("a")) % len(PROJECT_COLORS)]


def project_record(letter: str, name: str) -> dict:
    """The dashboard's full project record: name, coordinator mail folder and accent colour."""
    return {"name": name, "coord": project_slug(name), "color": project_color(letter)}


def project_record_name(value) -> str:
    """Project name in either form of a meta/board.projects record: the short string or the full object."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and isinstance(value.get("name"), str):
        return value["name"]
    return ""


def write_project_seed(inbox: Path, stem: str, letter: str, name: str, profile: Optional[dict], log_text: str) -> Path:
    """One inbox seed carrying the dashboard's full project record (and the first-run profile, when collected)."""
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    board_seed = {}
    if letter:
        board_seed["projects"] = {letter: project_record(letter, name)}
        if profile:
            board_seed["project_profiles"] = {letter: profile}
    merge = {"op": "merge", "path": "meta/board", "data": board_seed, "ifVersion": 0}
    path = inbox / ("%s-%s-seed.json" % (ts, stem))
    path.write_text(json.dumps({"ops": [
        merge,
        {"op": "add", "collection": "log", "data": {
            "ts": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            "text": log_text, "tone": "ok"}}]},
        ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def available_languages() -> List[str]:
    """Template languages the package folders actually carry: English in templates/, then every <lang>/templates/."""
    out = ["en"]
    try:
        for child in sorted(METHOD.iterdir()):
            if child.is_dir() and (child / "templates" / "workspace").is_dir() and child.name not in out:
                out.append(child.name)
    except OSError:
        pass
    return out


def template_languages() -> List[str]:
    """Template languages this script can actually drive: the folders must also have messages and a reviewer prompt."""
    return [x for x in available_languages() if x in MSG and (HERE / "REVIEWER_PROMPT.md" if x == "en" else METHOD / x / "tools" / "REVIEWER_PROMPT.md").exists()]


def _ask(prompt: str, default: str = "", required: bool = False) -> str:
    while True:
        suffix = " [%s]" % default if default else ""
        got = input(prompt + suffix + ": ").strip()
        if got:
            return got
        if default or not required:
            return default


def _choice(prompt: str, choices: List[str], default: str) -> str:
    low = {x.lower(): x for x in choices}
    while True:
        got = _ask("%s (%s)" % (prompt, "/".join(choices)), default).strip().lower()
        if got in low:
            return low[got]
        if got.isdigit() and 1 <= int(got) <= len(choices):
            return choices[int(got) - 1]
        print("  " + "/".join(choices))


def _yes_no_unknown(prompt: str, im: dict) -> str:
    words = {"y": "yes", "yes": "yes", "n": "no", "no": "no", "u": "unknown", "unknown": "unknown",
             "д": "yes", "да": "yes", "н": "no", "нет": "no", "не знаю": "unknown"}
    labels = "%s/%s/%s" % (im["yes"], im["no"], im["unknown"])
    while True:
        got = _ask("%s (%s)" % (prompt, labels), im["unknown"]).strip().lower()
        if got in words:
            return words[got]


def _yes_no(prompt: str, im: dict, default: bool = True) -> bool:
    words = {"y": True, "yes": True, "n": False, "no": False, "д": True, "да": True, "н": False, "нет": False}
    labels = "%s/%s" % (im["yes"], im["no"])
    while True:
        got = _ask("%s (%s)" % (prompt, labels), im["yes"] if default else im["no"]).strip().lower()
        if got in words:
            return words[got]


def _machine_default() -> str:
    if sys.platform == "win32":
        return "Windows"
    if sys.platform == "darwin":
        return "macOS"
    return "Linux"


def interactive_args(base):
    """The first-run questionnaire. Language is the first question; answers are recorded, nothing is installed."""
    print(IMSG["en"]["title"])
    im = IMSG["en"]
    try:
        langs = template_languages()
        lang = _choice("Language / Язык", langs, "en")
        im = IMSG.get(lang, IMSG["en"])
        a = argparse.Namespace(**vars(base))
        a.lang = lang
        a.name = _ask(im["name"], required=True)
        a.workspace = _ask(im["workspace"], required=True)
        a.repo = _ask(im["repo"])
        a.machine = _choice(im["machine"], ["Windows", "macOS", "Linux"], _machine_default())
        a.platforms = _ask(im["platforms"], required=True)
        while True:
            a.letter = _ask(im["letter"], required=True).lower()
            if re.fullmatch(r"[a-z]", a.letter):
                break
            print("  a-z")
        a.public_repo = bool(a.public_repo)
        history_state = repo_history_state(Path(a.repo).expanduser()) if a.repo else "empty"
        if history_state == "unknown" and not a.public_repo:
            raise RuntimeError(im["git_unknown"])
        if history_state == "history" and not a.public_repo:
            if _yes_no(im["hist"], im, True):
                a.public_repo = True
            else:
                raise RuntimeError(im["hist_no"])
        print(im["profile_head"])
        answers = []
        for qi, q in enumerate(PROFILE_QS.get(lang, PROFILE_QS["en"]), 1):
            answer = _choice(q, ["owner", "coordinator"], "owner") if qi == 10 else _yes_no_unknown(q, im)
            answers.append({"question": q, "answer": answer})
        a.profile = {
            "machine": a.machine, "platforms": a.platforms, "answers": answers,
            "coordinator_env": _ask(im["coord_env"], required=True),
            "executor_env": _ask(im["exec_env"], required=True),
            "feedback": _choice(im["feedback"], ["no", "ask"], "no"),
        }
    except EOFError:
        raise RuntimeError(im["eof"])
    return a


def git_env() -> dict:
    """Git without the caller's GIT_* redirections (GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE …): -C must mean this path."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}


def _git_marker_near(path: Path) -> bool:
    """A .git entry or bare-repository layout in path or one of its parents. If it cannot even be looked at, fail closed."""
    p = path
    while True:
        try:
            if (p / ".git").exists() or ((p / "HEAD").is_file() and (p / "objects").is_dir() and (p / "refs").is_dir()):
                return True
        except OSError:
            return True
        if p.parent == p:
            return False
        p = p.parent


def repo_history_state(repo: Path) -> str:
    """'history', 'empty' or 'unknown' for the repository (or a parent one, including bare/orphan-HEAD). Git errors are unknown."""
    try:
        probe = repo.expanduser().resolve()
    except OSError:
        return "unknown"
    while not probe.exists():
        if probe.parent == probe:
            return "empty"
        probe = probe.parent
    if not _git_marker_near(probe):
        return "empty"
    env = git_env()
    try:
        r = subprocess.run(["git", "-C", str(probe), "rev-parse", "--git-dir"], capture_output=True, env=env)
    except OSError:
        return "unknown"
    if r.returncode != 0:
        return "unknown"       # a marker is here, but git cannot answer: maybe history, never proof of its absence
    try:
        commits = subprocess.run(["git", "-C", str(probe), "rev-list", "--all", "-n", "1"], capture_output=True, env=env)
    except OSError:
        return "unknown"
    if commits.returncode != 0:
        return "unknown"
    return "history" if commits.stdout.strip() else "empty"


def repo_has_history(repo: Path) -> bool:
    """Whether the repository already has commits. Git errors fail closed and count as not-safe, not as proven history."""
    return repo_history_state(repo) in ("history", "unknown")


def repo_has_prorab_marker(repo: Path) -> bool:
    """Whether AGENTS.md carries the template marker of a repository already bootstrapped by Prorab in usual mode."""
    try:
        text = (repo / "AGENTS.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return any(marker in text for marker in PRORAB_REPO_MARKERS)


def git_status(repo: Path) -> Optional[str]:
    """Porcelain status of the repository, None when git cannot answer or it is not a repository."""
    try:
        r = subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=", "-C", str(repo), "status", "--porcelain=v1", "--untracked-files=all"], capture_output=True, env=git_env())
    except OSError:
        return None
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def force_uncommitted_overwrites(repo: Path, rel_paths: List[str]) -> Optional[List[str]]:
    """Sorted existing repository-relative paths that --force must not overwrite because git does not hold their current content.

    A path is unsafe when it is untracked or when porcelain status marks it dirty. None means git itself cannot answer;
    a folder that is not a git repository gets an empty list (the long-standing non-git bootstrap keeps its own warning).
    """
    def git_out(args: List[str]) -> Optional[bytes]:
        try:
            r = subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=", "-C", str(repo)] + args, capture_output=True, env=git_env())
        except OSError:
            return None
        return r.stdout if r.returncode == 0 else None

    if not rel_paths:
        return []
    if git_out(["rev-parse", "--git-dir"]) is None:
        return []
    prefix_raw = git_out(["rev-parse", "--show-prefix"])
    tracked_raw = git_out(["ls-files", "-z", "--full-name"])
    status_raw = git_out(["status", "--porcelain=v1", "-z", "--untracked-files=all"])
    if prefix_raw is None or tracked_raw is None or status_raw is None:
        return None
    prefix = prefix_raw.rstrip(b"\r\n")
    tracked = {x for x in tracked_raw.split(b"\0") if x}
    dirty = set()
    entries = status_raw.split(b"\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        if len(entry) > 3:
            dirty.add(entry[3:])
            if entry[:1] in (b"R", b"C") or entry[1:2] in (b"R", b"C"):
                i += 1      # a rename/copy record is followed by its source path
        i += 1
    return sorted(rel for rel in rel_paths if prefix + rel.encode("utf-8", "surrogateescape") not in tracked
                  or prefix + rel.encode("utf-8", "surrogateescape") in dirty)


def print_repo_overwritten(c: Copier, repo: Optional[Path], m: dict) -> None:
    """The repository files --force replaced; printed even when a later dashboard write fails."""
    overwritten = [x for x in c.overwritten if repo and _under(Path(x), repo)]
    if overwritten:
        print(m["overwritten"].format(w=len(overwritten)))
        for p in overwritten:
            print(m["overwritten_file"].format(p=Path(p).as_posix()))


# ---------- who owns a project letter on the dashboard ----------
# One reader stands behind every decision about a project letter: is it free, is it this project's own, may the run go on
# without the running dashboard, may --force write. It reads the dashboard's data the way the dashboard server does
# (tools/pult/server.py: _read_state_file, _inbox_one, apply_ops, _proj_of). Whatever it cannot read exactly as the server
# would is a doubt, and a single doubt is a refusal before anything is written. meta/board is read from one place: the state,
# or — only while there is no state yet — the inbox files the server is sure to apply (the first-run seed). A file that changes
# the board next to an existing state is a doubt until the dashboard has applied it, and so is a second meta/board.projects:
# the server's merge replaces the whole object.

PULT_RECORD_COLLECTIONS = ("asks", "agents", "streams", "briefs")      # the collections whose ids carry a project letter
PULT_PROJECT_ID_RE = re.compile(r"^([a-z])[gasb]\d")                    # the server's _PROJ_RE: "xa110" is project x
PULT_OPS = ("set", "merge", "update", "delete", "add")                  # the server's OPS
PULT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")         # the server's NAME_RE: one part of an operation path
PULT_MAX_BODY = 1_000_000                                               # the server's MAX_BODY: a bigger inbox file is rejected
PULT_STATE = "pult/data/state.json"
PULT_ARCHIVE = "pult/data/archive.jsonl"
PULT_RUNNING = "/api/state"


def _json_no_const(name):
    raise ValueError("%s is not allowed in JSON" % name)


def _json_finite_float(text):
    v = float(text)
    if not math.isfinite(v):
        raise ValueError("number out of range: %s" % text)
    return v


def pult_json_loads(text: str):
    """JSON as the dashboard server takes it from its files: NaN, Infinity and 1e999 are rejected."""
    return json.loads(text, parse_constant=_json_no_const, parse_float=_json_finite_float)


def read_pult_state(ws: Path):
    """The workspace's state.json as the dashboard server reads it (_read_state_file: UTF-8 with or without a BOM, an
    object at the top). Returns (state, doubt): (None, None) — no state yet; (dict, None) — read; (None, (key, params)) —
    there is a file, but not one the server would start from as it is."""
    path = ws / "pult" / "data" / "state.json"
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except FileNotFoundError:
        if os.path.lexists(str(path) + ".bak"):      # the server would start from the copy: what the copy holds is not read here
            return None, ("why_bak", {})
        return None, None
    except (OSError, ValueError) as e:
        return None, ("why_read", {"e": str(e)})
    try:
        state = pult_json_loads(text)
    except (ValueError, RecursionError) as e:
        return None, ("why_read", {"e": str(e)})
    if not isinstance(state, dict):
        return None, ("why_top", {})
    return state, None


class PultEvidence:
    """What the dashboard's data says about project letters: which are taken, under which names, and what is unclear."""

    def __init__(self, source: str = "workspace"):
        self.source = source        # "workspace" (the files) or "running" (the answer of the running dashboard)
        self.letters = set()        # taken: meta/board.projects, project_profiles, record ids in docs, in inbox operations, in the archive
        self.names = {}             # letter -> project name, from meta/board.projects only
        self.unclear = []           # doubts as (where, message key, params); one doubt refuses every decision
        self.pending = False        # the inbox holds top-level files the dashboard has still to apply
        self._old_key = False       # a meta/board.project string was seen
        self._projects = False      # a letter record in meta/board.projects was seen
        self._set_in = {}           # "projects" / "project_profiles" -> where the object was read
        self._state_there = False   # the workspace has a state.json: the board is what the state says
        self._board_v = 0           # with no state yet: the version meta/board has after the inbox operations sure to apply
        self._board_there = False

    @property
    def old_format(self) -> bool:
        """The dashboard before projects: meta/board.project names its one project and meta/board.projects records no letter."""
        return self._old_key and not self._projects

    def owns(self, letter: str, name: str) -> bool:
        """The letter is recorded in meta/board.projects under exactly this project name."""
        return letter in self.letters and self.names.get(letter) == name

    def doubt(self, where: str, key: str, **params) -> None:
        self.unclear.append((where, key, params))

    def add_id(self, coll, doc_id) -> None:
        """A record id takes its project letter, by the server's rule."""
        m = PULT_PROJECT_ID_RE.match(doc_id) if coll in PULT_RECORD_COLLECTIONS and isinstance(doc_id, str) else None
        if m:
            self.letters.add(m.group(1))

    def add_board(self, board, where: str) -> None:
        """meta/board as a state holds it, or the data an inbox operation merges into it."""
        if not isinstance(board, dict):
            self.doubt(where, "why_not_obj", what="meta/board")
            return
        if isinstance(board.get("project"), str):
            self._old_key = True
        for key in ("projects", "project_profiles"):
            if key not in board:
                continue
            val = board[key]
            if not isinstance(val, dict):
                self.doubt(where, "why_not_obj", what="meta/board." + key)
                continue
            if val.get("__delete__") is True:       # the server's merge drops the key: which letters stay is not read here
                self.doubt(where, "why_deleted", what="meta/board." + key)
                continue
            for letter in val:
                if isinstance(letter, str) and re.fullmatch(r"[a-z]", letter):
                    self.letters.add(letter)        # the server finds a record by the letter of an id: other keys are no records
            if key in self._set_in:                 # the server's merge replaces the whole object: no source wins here,
                self.doubt(where, "why_twice", what="meta/board." + key, src=self._set_in[key])     # same names or not
                continue
            self._set_in[key] = where
            if key == "projects":
                for letter, rec in val.items():
                    if isinstance(letter, str) and re.fullmatch(r"[a-z]", letter):
                        self._projects = True
                        self.names[letter] = project_record_name(rec)

    def add_docs(self, docs, where: str) -> None:
        """The docs of a state: the ids of the records and the board."""
        if not isinstance(docs, dict):
            self.doubt(where, "why_not_obj", what="docs")
            return
        for coll in PULT_RECORD_COLLECTIONS:
            if coll not in docs:
                continue
            if not isinstance(docs[coll], dict):
                self.doubt(where, "why_not_obj", what="docs." + coll)
                continue
            for doc_id in docs[coll]:
                self.add_id(coll, doc_id)
        if "meta" in docs:
            meta = docs["meta"]
            if not isinstance(meta, dict):
                self.doubt(where, "why_not_obj", what="docs.meta")
            elif "board" in meta:
                board = meta["board"]
                self.add_board(board, where)
                version = board.get("_v", 0) if isinstance(board, dict) else 0
                if not isinstance(version, int) or isinstance(version, bool):       # the server compares and increments it
                    self.doubt(where, "why_version")

    def add_ops(self, ops, where: str) -> None:
        """The operations of one inbox file as the server's apply_ops takes them: a non-empty list of objects, applied all
        together or not at all. Record ids take their letters in any case. What the file does to meta/board counts only when
        there is no state yet and the server is sure to apply the file: nothing in it but merges of the board at the board's
        version and log lines (the first-run seed is such a file) — otherwise it is a doubt."""
        if not isinstance(ops, list):
            self.doubt(where, "why_no_ops")
            return
        if not ops:
            self.doubt(where, "why_empty")
            return
        doubts = len(self.unclear)
        board_ops, plain = [], True
        for n, op in enumerate(ops, 1):
            if not isinstance(op, dict):
                self.doubt(where, "why_op_obj", n=n)
                continue
            kind = op.get("op")
            if not isinstance(kind, str) or kind not in PULT_OPS:
                self.doubt(where, "why_op_kind", n=n, k=repr(kind)[:40])
                continue
            if kind == "add":                       # the server gives the new document an id of its own: no project letter in it
                if not (op.get("collection") == "log" and isinstance(op.get("data") or {}, dict) and op.get("ifVersion") is None):
                    plain = False
                continue
            parts = str(op.get("path") or "").strip("/").split("/")
            if len(parts) != 2 or not all(PULT_NAME_RE.match(x) for x in parts):
                self.doubt(where, "why_op_path", n=n, p=repr(op.get("path"))[:60])
                continue
            self.add_id(parts[0], parts[1])
            if parts != ["meta", "board"]:
                plain = False
            elif kind in ("merge", "update"):       # both add keys to the board; set and delete replace it or remove it
                board_ops.append((n, kind, op))
            else:
                self.doubt(where, "why_op_board", n=n, k=kind)
        if not board_ops or len(self.unclear) > doubts:
            return
        if self._state_there:
            self.doubt(where, "why_op_state", n=board_ops[0][0])
            return
        if not plain:
            self.doubt(where, "why_op_mixed", n=board_ops[0][0])
            return
        version, there = self._board_v, self._board_there
        for n, kind, op in board_ops:
            wanted = op.get("ifVersion")
            if kind == "update" and not there:
                self.doubt(where, "why_op_update", n=n)
            elif wanted is not None and wanted != version:
                self.doubt(where, "why_op_version", n=n, want=repr(wanted)[:20], have=version)
            else:
                version, there = version + 1, True
                continue
            return
        for n, kind, op in board_ops:
            self.add_board(op.get("data") or {}, where)
        self._board_v, self._board_there = version, there

    def add_inbox(self, ws: Path) -> None:
        """The top-level inbox files, which the dashboard has still to apply (inbox/done holds the applied ones)."""
        inbox = ws / "pult" / "inbox"
        try:                                        # pathlib's glob takes a folder it cannot list for an empty one:
            os.listdir(str(inbox))                  # the listing is tried first, the choice of files stays the server's own glob
        except FileNotFoundError:
            return
        except OSError as e:
            self.pending = True
            self.doubt("pult/inbox", "why_read", e=str(e))
            return
        for p in sorted(list(inbox.glob("*.json")) + list(inbox.glob("*.txt"))):
            self.pending = True
            where = "pult/inbox/" + p.name
            try:
                if p.stat().st_size > PULT_MAX_BODY:
                    self.doubt(where, "why_big")
                    continue
                with open(p, encoding="utf-8-sig") as f:
                    text = f.read()
            except (OSError, ValueError) as e:
                self.doubt(where, "why_read", e=str(e))
                continue
            if p.suffix.lower() == ".txt":          # the dashboard's compact command language is not parsed here
                if text.strip():
                    self.doubt(where, "why_txt")
                continue
            try:
                payload = pult_json_loads(text)
            except (ValueError, RecursionError) as e:
                self.doubt(where, "why_read", e=str(e))
                continue
            self.add_ops(payload.get("ops") if isinstance(payload, dict) else payload, where)

    def add_archive(self, ws: Path) -> None:
        """archive.jsonl: the ids of the records the dashboard moved out of its state still take their letters."""
        try:
            with open(ws / "pult" / "data" / "archive.jsonl", encoding="utf-8") as fh:
                for n, line in enumerate(fh, 1):
                    if not line.strip():
                        continue
                    try:
                        rec = json.loads(line)
                    except (ValueError, RecursionError):
                        rec = None
                    if not isinstance(rec, dict) or not isinstance(rec.get("kind"), str) or not isinstance(rec.get("id"), str):
                        self.doubt(PULT_ARCHIVE, "why_line", n=n)
                        return
                    self.add_id(rec["kind"], rec["id"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            self.doubt(PULT_ARCHIVE, "why_read", e=str(e))


def workspace_pult_evidence(ws: Path) -> PultEvidence:
    """The evidence in the workspace's dashboard files: state.json, the inbox files not applied yet, and the archive."""
    ev = PultEvidence("workspace")
    for rel in (".", "pult", "pult/data", "pult/inbox"):
        if os.path.lexists(str(ws / rel)) and not (ws / rel).is_dir():      # nothing below it can be read, and nothing written
            ev.doubt(rel, "why_not_dir")
    state, doubt = read_pult_state(ws)
    if doubt:
        ev.doubt(PULT_STATE, doubt[0], **doubt[1])
    elif state is not None:
        ev._state_there = True
        if "docs" in state:
            ev.add_docs(state["docs"], PULT_STATE)
    ev.add_inbox(ws)
    ev.add_archive(ws)
    return ev


def running_pult_evidence(docs, ws: Path) -> PultEvidence:
    """The same evidence in the docs the workspace's running dashboard answered with; its archive is the workspace's file."""
    ev = PultEvidence("running")
    ev.add_docs(docs, PULT_RUNNING)
    ev.add_archive(ws)
    return ev


def letter_refusal(evidences, letter: str, name: str):
    """The one decision about a project letter. None — the letter may go to project ``name``: nothing is unclear, the
    dashboard is not in the old format, and the letter is free or recorded under this very name. Otherwise (kind, detail):
    ("unclear", the doubts), ("old_format", None) or ("taken", the sources that hold the letter)."""
    doubts = []
    for ev in evidences:
        doubts.extend(d for d in ev.unclear if d not in doubts)
    if doubts:
        return "unclear", doubts
    if any(ev.old_format for ev in evidences):
        return "old_format", None
    holders = [ev.source for ev in evidences if letter in ev.letters and not ev.owns(letter, name)]
    if holders:
        return "taken", holders
    return None


def doubt_lines(doubts, m: dict) -> List[str]:
    return ["%s: %s" % (where, m[key].format(**params)) for where, key, params in doubts]


def refusal_message(refusal, letter: str, m: dict, lang: str) -> str:
    """A letter_refusal as the message of a run that has written nothing."""
    kind, detail = refusal
    if kind == "unclear":
        return m["pult_unclear"].format(why="\n".join("          - " + x for x in doubt_lines(detail, m)))
    if kind == "old_format":
        return m["pult_old"]
    where = [m["letter_pult" if src == "running" else "letter_ws"] for src in detail]
    return m["letter_taken"].format(l=letter, where=(" and " if lang == "en" else " и ").join(where))


class LetterRefusal(RuntimeError):
    """write_project_to_pult stopped by letter_refusal; the text is the short English reason."""

    def __init__(self, refusal, letter: str):
        kind, detail = refusal
        en = MSG["en"]
        if kind == "unclear":
            text = "the dashboard data cannot be read for certain (%s)" % "; ".join(doubt_lines(detail, en))
        elif kind == "old_format":
            text = "old dashboard format (meta/board.project without meta/board.projects)"
        else:
            text = "project letter '%s' is already taken %s" % (
                letter, " and ".join(en["letter_pult" if src == "running" else "letter_ws"] for src in detail))
        super().__init__(text)


def read_running_pult(url: str) -> Optional[dict]:
    """State of the dashboard already running at url, or None. Proxies are bypassed: this is a localhost tool."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url.rstrip("/") + "/api/state", timeout=1.5) as r:
            body = json.loads(r.read().decode("utf-8"))
        return body if isinstance(body, dict) and body.get("ok") else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def pult_docs_after_load(docs, updated):
    """docs as the dashboard's load_state materializes them in memory: missing created_at of cards is filled
    from the state's updated stamp. Mirroring that one deterministic step keeps the ownership comparison exact."""
    if not isinstance(docs, dict) or not updated:
        return docs
    out = json.loads(json.dumps(docs))
    asks = out.get("asks")
    for card in (asks.values() if isinstance(asks, dict) else ()):
        if isinstance(card, dict) and not card.get("created_at"):
            card["created_at"] = updated
    return out


def read_own_running_pult(url: str, ws: Path) -> Optional[dict]:
    """The running dashboard only when it is demonstrably this workspace's one.

    Every workspace's dashboard listens on the same default port, so a live answer by itself proves nothing. The server
    exposes the version, the last-save timestamp and the docs of its own state file; only an exact match with
    ``ws/pult/data/state.json`` confirms ownership. Anything missing or different means "not running" to the caller:
    fail closed, leave registration to this workspace's own seed/inbox path, and never write across workspaces.
    """
    st = read_running_pult(url)
    if st is None:
        return None
    local, doubt = read_pult_state(ws)
    if doubt or local is None or "version" not in local or "updated" not in local or "docs" not in local:
        return None
    paths = st.get("paths") if isinstance(st.get("paths"), dict) else {}
    root = paths.get("root")
    if not isinstance(root, str) or not root.strip():
        return None
    try:
        same_root = os.path.normcase(os.path.realpath(root)) == os.path.normcase(os.path.realpath(str(ws)))
    except (OSError, ValueError):
        same_root = False
    if not same_root:
        return None
    if any(st.get(key) != local.get(key) for key in ("version", "updated")):
        return None
    if st.get("docs") != local.get("docs") and st.get("docs") != pult_docs_after_load(local.get("docs"), local.get("updated")):
        return None
    return st


def write_project_to_pult(url: str, letter: str, name: str, profile: Optional[dict] = None, *, ws: Path) -> None:
    """Write the project letter and name (and the first-run profile answers) to this workspace's running dashboard."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    last = "the dashboard did not answer"
    for _ in range(3):
        ws_ev = workspace_pult_evidence(ws)
        if ws_ev.unclear:
            raise LetterRefusal(letter_refusal([ws_ev], letter, name), letter)
        st = read_own_running_pult(url, ws)
        if st is None:
            raise RuntimeError("the running dashboard cannot be confirmed as this workspace's own")
        if ws_ev.pending:
            raise RuntimeError("the workspace inbox has unapplied dashboard files")
        refusal = letter_refusal([ws_ev, running_pult_evidence(st.get("docs"), ws)], letter, name)
        if refusal:
            raise LetterRefusal(refusal, letter)
        board = (st["docs"].get("meta") or {}).get("board") or {}      # no doubts above: docs, meta and the board are objects,
        version = board.get("_v", 0)                                    # and the board's version is a number
        projects = dict(board.get("projects") or {})
        projects[letter] = project_record(letter, name)
        data = {"projects": projects}
        if profile is not None:
            profiles = dict(board.get("project_profiles") or {})
            profiles[letter] = profile
            data["project_profiles"] = profiles
        payload = json.dumps({"ops": [{"op": "merge", "path": "meta/board", "ifVersion": version, "data": data}]},
                             ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url.rstrip("/") + "/api/ops", data=payload, method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8", "X-Pult": "1"})
        try:
            with opener.open(req, timeout=2) as r:
                body = json.loads(r.read().decode("utf-8"))
            if isinstance(body, dict) and body.get("ok"):
                return
            last = str((body or {}).get("error") if isinstance(body, dict) else body)
        except urllib.error.HTTPError as e:
            try:
                last = e.read().decode("utf-8", "replace")[:200]
            except OSError:
                last = str(e)
        except (OSError, ValueError, urllib.error.URLError) as e:
            last = str(e)
    raise RuntimeError("cannot write the project letter to the running dashboard: %s" % last)


def profile_markdown(name: str, slug: str, lang: str, letter: str, repo: Optional[Path], public: bool, profile: dict) -> str:
    """The recorded first-run answers. Deliberately no rule modules: 0.3.0 only collects the profile."""
    lines = ["# %s — project profile" % name, "",
             "First-run answers recorded by new-project.py. Questions only: no rule modules are installed yet (modules come in a later version).", "",
             "- Language: %s" % lang,
             "- Project letter: %s" % (letter or "—"),
             "- Working machine: %s" % profile.get("machine", ""),
             "- Product platforms: %s" % profile.get("platforms", ""),
             "- Repository: %s" % (str(repo).replace("\\", "/") if repo else "—"),
             "- Repository mode: %s" % ("no trace (public repository)" if public else "usual"), "",
             "## Profile answers", ""]
    for i, item in enumerate(profile.get("answers") or [], 1):
        lines.append("%d. %s — %s" % (i, item.get("question", ""), item.get("answer", "unknown")))
    lines += ["", "## Agent environments", "",
              "- Coordinator: %s" % profile.get("coordinator_env", ""),
              "- Executor: %s" % profile.get("executor_env", ""),
              "- Recorded only: nothing was installed or configured from these answers.", "",
              "## Feedback", "",
              "- Share feedback: %s" % profile.get("feedback", "no"), ""]
    return "\n".join(lines)


def _needs_root(repo: Path) -> bool:
    """Only a repository of its own (repo/.git is there) with no commit yet needs the empty root commit. A folder without .git — not a
    repository, or a subfolder of another one — gets the nogit warning instead: a commit there would land on the parent's branch."""
    if not (repo / ".git").exists():
        return False
    try:
        r = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", "HEAD"], capture_output=True, text=True, env=git_env())
    except OSError:
        return False         # no git here: say nothing rather than advise a commit
    return r.returncode == 1     # 1 — a real repository with no commits yet; any other code (a broken .git, git's refusal) — no advice


def main() -> int:
    for _s in (sys.stdout, sys.stderr):      # arrows and dashes in messages: no UnicodeEncodeError on a legacy code page
        if getattr(_s, "reconfigure", None):
            _s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Bootstrap Prorab for a new project")
    ap.add_argument("--name", help="project name (shown on the dashboard and in templates)")
    ap.add_argument("--workspace", help="the coordinator's and agents' workspace folder")
    ap.add_argument("--repo", help="code repository (optional)")
    ap.add_argument("--letter", default="", help="project letter for ids on a shared dashboard (e.g. d)")
    ap.add_argument("--lang", choices=template_languages(), default="en", help="template language (default: en; the list comes from the package folders)")
    ap.add_argument("--public-repo", "--no-tools", dest="public_repo", action="store_true",
                    help="connect an existing project without a trace (a public repository under another author): nothing "
                         "of the package goes into it — the scripts go to <workspace>/tools/, the engineering rules to "
                         "a draft, the rules of the process to <workspace>/agents/<project-slug>-rules.md")
    ap.add_argument("--force", action="store_true", help="overwrite existing files (never the project's backlog, spec or .gitignore)")
    ap.add_argument("--interactive", action="store_true", help="ask the first-run questions (also the default when no arguments are given)")
    ap.add_argument("--pult-url", default=os.environ.get("PRORAB_PULT_URL", PULT_URL_DEFAULT), help=argparse.SUPPRESS)
    ap.add_argument("--check-draft", nargs="+", metavar="FOLDER",
                    help="check the draft (and later the repository) for files that are still the package's templates; "
                         "needs nothing else")
    a = ap.parse_args()
    if a.check_draft:
        return check_draft(a.check_draft, MSG[a.lang])
    if a.interactive or len(sys.argv[1:]) == 0:
        try:
            a = interactive_args(a)
        except RuntimeError as e:
            print("new-project: %s" % e)
            return 1
    if not a.name or not a.workspace:
        ap.error("--name and --workspace are required (or --check-draft FOLDER, or no arguments for the interactive first run)")
    if a.public_repo and not a.repo:
        ap.error("--public-repo needs --repo")
    if a.letter and not re.fullmatch(r"[a-z]", a.letter):
        ap.error("--letter: one lowercase Latin letter (a-z) is expected, for example --letter d")
    m = MSG[a.lang]
    templ = METHOD / "templates" if a.lang == "en" else METHOD / a.lang / "templates"

    ws = Path(a.workspace).expanduser().resolve()
    repo = Path(a.repo).expanduser().resolve() if a.repo else None
    if repo and _under(ws, repo):       # the workspace holds the mail and the words no repository may carry
        ap.error("--workspace lies inside --repo (after the links are resolved): the workspace must not be in the repository")
    if repo and a.public_repo and _under(repo, ws):
        print(m["repo_in_ws"])
        return 1
    slug = project_slug(a.name)
    ws_abs = str(ws).replace("\\", "/")
    ws_from_repo = (rel_or_abs(ws, repo) if repo else str(ws)).replace("\\", "/")
    # Files in the workspace talk about the workspace from the outside (an absolute path, the repository's path);
    # files in the repository point at the workspace relative to the repository.
    names = {"<Project>": a.name, "<project>": slug, "<Проект>": a.name, "<проект>": slug, "<project-slug>": slug}
    repl_ws = dict(names, **{"<workspace>": ws_abs, "<рабочая папка>": ws_abs})
    if repo:
        repo_abs = str(repo).replace("\\", "/")
        repl_ws.update({"<path to the repository>": repo_abs, "<путь к репозиторию>": repo_abs})
    repl_repo = dict(names)
    if not a.public_repo:   # the repository's own AGENTS.md (its signal section and the rules below the divider) points at the workspace relative to the repository
        repl_repo.update({"<workspace>": ws_from_repo, "<рабочая папка>": ws_from_repo})
    # With --public-repo nothing above the divider names the workspace (the signal section goes to the rules file), so the
    # draft gets no workspace mapping: a placeholder left there stays visible, and smoke-new-project.py fails on it.
    if a.public_repo:       # a public repository under another author doesn't name the method
        repl_repo.update({" Method — Prorab.": "", " Методология — Prorab.": "",
                          " (Devin, Claude Code, reviewers)": "", " (Devin, Claude Code, ревьюеры)": ""})     # nor its agents by name
    draft = ws / "templates" / "repo-draft"
    rules = ws / "agents" / f"{slug}-rules.md"     # an open repository: the rules of the process, outside the repository
    history_state = repo_history_state(repo) if repo else "empty"
    if repo and history_state == "unknown" and not a.public_repo:
        print(m["git_unknown"])
        return 1
    if repo and history_state == "history" and not a.public_repo and not (a.force and repo_has_prorab_marker(repo)):
        print(m["hist_stop"])
        return 1
    inbox = ws / "pult" / "inbox"
    seeded = ((ws / "pult" / "data" / "state.json").exists() or any(inbox.rglob("*.json")) or any(inbox.rglob("*.txt")))
    pult_state = None
    if a.letter:        # every decision about the letter comes from the one evidence reader, before anything is written
        ws_ev = workspace_pult_evidence(ws)
        evidences = [ws_ev]
        if not ws_ev.unclear and not ws_ev.pending:     # files still waiting in the inbox: the running state is not the last word
            pult_state = read_own_running_pult(a.pult_url, ws)
            if pult_state is not None:
                evidences.append(running_pult_evidence(pult_state.get("docs"), ws))
        refusal = letter_refusal(evidences, a.letter, a.name)
        if refusal:
            print(refusal_message(refusal, a.letter, m, a.lang))
            return 1
        if pult_state is None and seeded and not ws_ev.owns(a.letter, a.name):
            print(m["pult_offline"])
            return 1
    status_before = git_status(repo) if repo and a.public_repo else None
    if repo and a.public_repo and status_before is None and (repo / ".git").exists():
        print(m["status_unknown"])
        return 1
    # before anything is written, in both modes: exactly one divider line in every split template (none or two would put the
    # process into the draft, cut the draft, or leave a second line in the repository's file)
    bad = ["%s: %d" % (k, n) for k in SPLIT_RULES + SPLIT_DROP for n in [dividers((templ / "repo" / k).read_text(encoding="utf-8"))] if n != 1]
    if bad:
        print(m["no_div"].format(f=", ".join(bad), t=(templ / "repo").as_posix()))
        return 1
    if repo and a.force and not a.public_repo:
        overwrite_targets = []
        for _, target in repo_template_targets(templ / "repo", repo, False):
            key = target.relative_to(repo).as_posix()
            if key not in PROJECT_OWN_FILES and path_present(target):
                overwrite_targets.append(key)
        for rel in REPO_TOOL_FILES:
            if path_present(repo / rel):
                overwrite_targets.append(rel)
        dirty_overwrites = force_uncommitted_overwrites(repo, sorted(set(overwrite_targets)))
        if dirty_overwrites is None:
            print(m["git_unknown"])
            return 1
        if dirty_overwrites:
            print(m["force_dirty"].format(f=", ".join(dirty_overwrites)))
            return 1
    c = Copier(a.force, repl_ws, keep_in=ws, keep_out=(ws / "pult",) + ((repo,) if repo else ()),
               unlink_first=((repo,) if repo else ()))     # a repository inside the workspace too
    c.aside[draft] = draft.with_name("%s.before-force-%s" % (draft.name, c.stamp))     # not into the draft: it goes into the repository

    # 1) workspace
    for d in DIRS + ["coord/status", f"coord/to-{slug}"]:
        (ws / d).mkdir(parents=True, exist_ok=True)
    c.tree(templ / "workspace", ws)
    c.tree(templ / "texts", ws / "templates" / "texts")
    c.tree(HERE / "pult", ws / "pult", skip=("data", "inbox", "server.log"))
    prompt_dir = HERE if a.lang == "en" else METHOD / "ru" / "tools"
    for name in ("tests-lock.ps1", "statusline-quota.js", "wait-inbox.ps1", "check-lock-share.py", "check-internal-words.py"):
        c.file((prompt_dir if name == "tests-lock.ps1" else HERE) / name, ws / "tools" / name)
    if a.public_repo:       # the review and hook scripts live next to the workspace, not in the repository
        c.file(HERE / "ai-review.py", ws / "tools" / "ai-review.py")
        c.file(HERE / "install-hooks.py", ws / "tools" / "install-hooks.py")
        c.file(prompt_dir / "REVIEWER_PROMPT.md", ws / "tools" / "REVIEWER_PROMPT.md")
    st = ws / "coord" / "status" / f"{slug}.md"
    if not st.exists():
        c.file(templ / "workspace" / "coord" / "status" / "_TEMPLATE.md", st)
    if getattr(a, "profile", None):
        c.text(ws / "agents" / f"{slug}-profile.md", profile_markdown(a.name, slug, a.lang, a.letter, repo, a.public_repo, a.profile), repl={})

    # 2) repository
    if repo:
        if not (repo / ".git").exists():
            print(m["nogit_public" if a.public_repo else "nogit"].format(p=repo))
        c.repl = repl_repo
        if a.public_repo:   # nothing goes into the repository: the templates wait in a draft to be rewritten
            process = repo_templates(c, templ / "repo", draft, True)
            # the rules file lives in the workspace: it names the workspace by its real path
            c.text(rules, m["rules_head"].format(n=a.name) + "\n".join(x.rstrip("\n") + "\n" for x in process), repl=repl_ws)
        else:
            repo_templates(c, templ / "repo", repo, False)
            c.file(HERE / "ai-review.py", repo / "tools" / "ai-review.py")
            c.file(HERE / "install-hooks.py", repo / "tools" / "install-hooks.py")
            c.file(prompt_dir / "REVIEWER_PROMPT.md", repo / "tools" / "REVIEWER_PROMPT.md")

    if status_before is not None and git_status(repo) != status_before:
        print(m["status_bad"])
        return 1

    # 3) the first dashboard record
    inbox.mkdir(parents=True, exist_ok=True)
    if not seeded:
        write_project_seed(inbox, a.letter or slug, a.letter, a.name, getattr(a, "profile", None), m["log"].format(n=a.name))
    if a.letter and pult_state is not None:
        try:
            write_project_to_pult(a.pult_url, a.letter, a.name, getattr(a, "profile", None), ws=ws)
        except RuntimeError as e:
            print_repo_overwritten(c, repo, m)
            print(m["pult_bad"].format(e=e))
            return 1

    print(m["ws"], ws)
    if repo:
        print(m["repo"], repo)
    print(m["written"].format(w=len(c.written), s=len(c.skipped)))
    print_repo_overwritten(c, repo, m)
    for s in c.skipped:
        print(m["skipped"].format(p=s))
    for f, copy in c.saved:
        print(m["kept_copy"].format(f=Path(f).as_posix(), c=Path(copy).as_posix()))
    print(m["next"])
    print(m["s1"].format(p=ws / "pult" / "start-pult.cmd"))
    if a.public_repo and repo:
        print(m["s2p"].format(d=draft.as_posix(), r=rules.as_posix()))
    else:
        print(m["s2"])
    print(m["s3"])
    if repo:
        if a.public_repo:
            if _needs_root(repo):
                print(m["root"])
            print(m["s4p"].format(p=(ws / "tools").as_posix()))
            print(m["pub"].format(p=(ws / "tools").as_posix()))
            print(m["pub_draft"].format(d=draft.as_posix()))
            print(m["pub_rules"].format(r=rules.as_posix(), p=(ws / "tools").as_posix()))
            if str(rules) in c.skipped:
                print(m["rules_kept"].format(r=rules.as_posix()))
            print(m["pub_check"].format(s=Path(__file__).resolve().as_posix(), d=draft.as_posix()))
            print(m["pub_words"])
            print(m["pub_list"].format(w=(ws / "agents" / "internal-words.txt").as_posix(), p=(ws / "tools").as_posix()))
            for old in ("ai-review.py", "install-hooks.py", "REVIEWER_PROMPT.md"):
                if (repo / "tools" / old).exists():
                    print(m["pub_old"].format(p=(repo / "tools" / old).as_posix()))
            if repo.is_dir():
                for rel, n, t in copied_files(repo, _template_pool()):
                    print(m["pub_tpl"].format(p=(repo / rel).as_posix(), n=n, t=t))
        else:
            if _needs_root(repo):
                print(m["root"])
            print(m["s4"])
    if status_before is not None and git_status(repo) != status_before:
        print(m["status_bad"])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
