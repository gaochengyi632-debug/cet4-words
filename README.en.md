# CET-4 Words · Daily Review by Email

> A tiny spaced-repetition system for CET-4 vocabulary that mails you the words you should
> review every morning. Reply to the mail to log what you forgot; photograph a word list to
> add new words. Pure Python standard library — no dependencies, no third-party services,
> your vocabulary lives in one SQLite file on your own machine.

*Read this in [中文](README.md).*

## What it does

- **Ebbinghaus schedule**: a new word comes back after 1 → 2 → 4 → 7 → 15 → 30 → 60 days.
  Remembered → move up; forgotten → drop back two stages and return tomorrow.
- **Active recall email**: section ① is English only (try to recall), section ② has the meaning,
  an example sentence and a mnemonic (word-root / association).
- **Phone-friendly loop**: reply `forgot: abandon, benefit` (or `all remembered`), send a
  `new words:` mail, or attach a photo of a word list — nothing else to do on the computer.
- **Optional AI**: plug any OpenAI-compatible endpoint to auto-fill phonetics, meanings,
  examples and mnemonics, and to OCR word-list photos. **Everything else works without a key**
  — you just type the meaning yourself and add words by mail instead of by photo.
- **Your data stays yours**: SQLite + local config, mail goes through your own mailbox.

Preview: open [`docs/sample-review.html`](docs/sample-review.html).

![python](https://img.shields.io/badge/python-3.10%2B-2f5bd7)
![deps](https://img.shields.io/badge/dependencies-none-2ea44f)
![license](https://img.shields.io/badge/license-MIT-2ea44f)

## Quick start

```bash
git clone https://github.com/<your-name>/cet4-words.git
cd cet4-words
cp config.example.json config.json
```

Edit `config.json`:

```json
"sender": "you@example.com",
"auth_code": "PASTE_YOUR_AUTH_CODE",   // NOT your login password
"recipients": ["you@example.com"],
"send_time": "07:30"
```

- Gmail: `smtp.gmail.com:465`, `imap_host: imap.gmail.com`, use an app password.
- QQ Mail: enable "IMAP/SMTP service" in settings to get a 16-char auth code.
- 163: `smtp.163.com` / `imap.163.com`.

Then:

```bash
python vocab.py add "abandon v. to give up" "benefit | /ˈbenɪfɪt/ | n. advantage"
python vocab.py today --preview    # out/review_YYYY-MM-DD.html
python vocab.py today --send       # send a real mail to yourself
```

Schedule it (Windows: `scripts\windows\install-task.ps1`; Linux: see
`scripts/linux/`; macOS: a single `crontab -e` line — details in the Chinese README).

## Phone usage

The program logs into your mailbox over IMAP and applies:

| You send | It does |
| --- | --- |
| reply `forgot: abandon, benefit` | those words drop back two stages, the rest move up |
| reply `all remembered` | the whole batch moves up |
| a new mail starting with `new words:` | adds those words, first review tomorrow |
| a mail with a word-list photo attached | OCRs word / phonetic / meaning and adds them |

Quoted text is ignored, so the examples in the template are never mistaken for your reply.
Replies are matched to the review day via the quoted subject, so a late reply still lands on
the right batch. Photos are only read from mails you sent yourself.

## Commands

```bash
python vocab.py add|inbox|today|daily|mail|photo
python vocab.py feedback --ask | --forgot "a,b" | --all-remembered
python vocab.py status | list --due | list --upcoming | export
python vocab.py enrich | recount | mark | pause | resume
python vocab.py mail --dry-run     # show what would be applied
python vocab.py photo page.jpg --dry-run
```

## Tests

No dependencies needed:

```bash
python -m unittest discover -s tests -v
```

## Privacy

`data/`, `out/`, `logs/`, `inbox/` and `config.json` are git-ignored. Your auth code and API
key never leave your machine except to the endpoints you configure.

## License

[MIT](LICENSE)
