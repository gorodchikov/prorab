# Contributing to Prorab

**English** · [Русский](ru/CONTRIBUTING.md)

Prorab grows from feedback: most of its rules started as somebody's case. Yours is welcome, in any language.

## Where to write
- **Something failed, is missing, is superfluous, is unclear — or works well and shouldn't be broken:** an issue with the "Feedback for Prorab" template. Three lines are enough.
- **A question, an idea, your setup, a combination of tools that worked:** GitHub Discussions.
- **A vulnerability:** privately, as [SECURITY.md](SECURITY.md) describes — not in a public issue.

Everything outside the security channel is public: don't paste secrets, keys, real addresses, internal names of your projects or machines, or private paths — the essence is enough.

## How feedback is handled
- **Every Friday** the maintainer reads what came in during the week. Each item gets an answer in its thread: accepted (and where it goes), waiting for a second case, declined with the reason, or a question back.
- **Waiting for a second case:** a rule appears when the same case comes from another user — not from a second project of the same user. Feedback without a case and what it cost is a wish; its place is Discussions.
- **What is accepted becomes a rule** with its occasion — your case, generalized — and a "Was" line with the text it replaced. Between releases it lives in the maintainer's live rules.
- **A release every two weeks** carries the accepted rules into the package; the changelog says what came from feedback.
- **Before anything is written into the package** it is generalized: no names of projects, machines or people from your report. Say so in the thread if you'd rather it weren't quoted at all.

## Pull requests
Welcome for typos, broken links and small fixes. A change of a rule starts with an issue or a discussion: a rule needs a case behind it.
- Documents come in English and Russian; both change together and mean the same.
- The method speaks in roles (coordinator, executor, strong model, reviewer); product names belong to the dated pages [docs/12-environments.md](docs/12-environments.md), [docs/10-reference-setup.md](docs/10-reference-setup.md) and [docs/13-spec-kit.md](docs/13-spec-kit.md).
- The package's tests pass: `python tools/test-ai-review.py`, `python tools/test-check-internal-words.py`, `python tools/test-pult.py`, `python tools/smoke-new-project.py`.
- Like any diff in Prorab, a pull request goes through review before the maintainer merges it.

## License
By contributing you agree that your contribution is released under the MIT license of this repository ([LICENSE](LICENSE)).
