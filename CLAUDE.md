## Code style

- Python with full type hints, formatted and linted with ruff (line length 100). Type checked with pyright.
- Google-style docstrings on every public module, class and function. A private function gets one too when its purpose is not obvious from its name.
- Exception: the pydantic models that define a model's answer (`SplitOut`, `ExtractOut`, `TypeAttrOut`, `RelationOut`, `TopicName` and their parts) have no class docstring. Pydantic puts a class docstring into the JSON schema, which is part of the cache key. Adding one would make every cached model call paid again.
- No inline comments and no comment lines. If code needs explaining, rename or restructure it, or explain it in the docstring.
- The one exception is a type-checker pragma for a known false positive, such as `# pyright: ignore[rule]`. It names one rule on one line.
- No emojis, no ASCII art, no banner or section comments, no commented-out code, no print debugging, no TODO notes.
- No filler words in names, docstrings, UI text or error messages. Examples are "robust", "seamless", "comprehensive", "leverage", "powerful" and "simply".
- Handle an error only where the code can do something useful about it. No broad `try/except` blocks. Let unexpected errors surface. Do not fall back quietly when an expected file or value is missing.
- Exported functions and components get a one-sentence JSDoc comment. No other comments.
- One stylesheet with its tokens on `:root`. No CSS framework or component library unless agreed.
- Use meaning full names for folders, function, files, variables, etc.

## Secrets

- Keys live only in `.env`, which is gitignored. Never print, log, commit or send them to the browser.

## Commits and merge requests

- Write simple, human commit messages, like "Move the server to port 8765". No fluff.
- No Co-Authored-By lines and no mention of Claude or AI in commits or MR texts.
- Write MR descriptions in the same plain style. No filler.
- Commit only when asked.

## Writing

- Write plainly: short sentences, no semicolons, no em dashes, no filler.
- Do not state anything as fact that has not been tested or checked.

## Working on the machine

- Never kill processes by name with pkill or killall. Kill only processes you started, by their PID.
- Never read or print the values in `.env` or other secret files. Variable names are fine.
- Ask before deleting files and before long or heavy compute runs. A pipeline run makes paid model calls.
