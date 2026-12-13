# changelog-feed

Public changelog feeds in JSON Feed 1.1, plus the generator that makes them.
Everything here is generated from source changelog files by `gen/changelog-gen.py`
and holds only entries marked public.

## What never goes in this repo

This repo is public. Never commit: internal entries, text copied from a private
vault, any Connie or ThreadConnect entry text or project (there is no `connie/`
directory, ever), keys, tokens, passwords. Test fixtures are invented.

## Layout

```
index.json          project index, newest entry first (not a JSON Feed)
all.json            JSON Feed 1.1, every public item, newest first, capped at 200
<pillar>/<project>.json   JSON Feed 1.1, one per project
allowlist.json      the keys and link hosts the public feed may carry
gen/changelog-gen.py      the generator (Python 3, standard library only)
tests/              invented fixtures and tests
docs/vault-workflow.example.yml   template workflow for a source vault
```

The extension key on feeds and items is `_changelog`.

## Entry grammar (what the parser reads)

```
## YYYY-MM-DD · <tag> Title
**Visibility:** public
**What changed:** text          (or Problem / Shipped for the pair form)
**Problem:** text
**Shipped:** text
🔗 [label](https://headvroom.com/page)
```

Only these labelled lines are read; any other text is ignored. An entry is
public only with the exact line `**Visibility:** public`. No line, any other
spelling, or two Visibility lines means internal. A link is kept only if it is
`https` on a host in `allowlist.json` `link_hosts`.

A line that starts `## ` and a date but does not parse as an entry (no tag, or a date
that is not real) is left out and reported on stderr as `warning: <slug>: line <N> ...`.
The exit code does not change and the heading text is never printed.

## The two command lines

Public mode (one source, run inside a checkout of this repo):

```
python3 gen/changelog-gen.py --source <changelog.md> --project <slug> --pillar <slug> \
    --title "<Project title>" --sha <source commit sha> --out <checkout of this repo>
```

Writes `<pillar>/<project>.json`, then rebuilds `all.json` and `index.json` from every
project file present, so two sources in either order give the same result. The output is
checked by `validate_public()` first. Any key outside the allowlist, any denylisted text,
or a project or pillar naming `connie` or `threadconnect` fails the run with exit code 2
and writes nothing. Errors never repeat source text.

Internal mode (several sources, every entry included, never published):

```
python3 gen/changelog-gen.py --internal \
    --source <pillar>/<project>=<changelog.md> [--source ...] \
    [--title <project>=<Title> ...] --out <dir>
```

Writes `all.json`, `index.json` and `<pillar>/<project>.json` for exactly the sources
given (older generated project files in `<dir>` that are not among them are removed).
Each file carries a generation time: `generated_at` at the top of `index.json`,
`_changelog.generated_at` in each feed. Internal `feed_url` values are relative paths.

Internal mode refuses (exit 2, nothing written) when `--out` is, or is inside, a checkout of
this repo: a directory counts if it or any ancestor holds `allowlist.json` together with
`gen/changelog-gen.py`, or a `.git` whose config names `changelog-feed`. Internal text must
never land in the public repo.

Refusals (exit 2, nothing written, last good feed kept):
- project or pillar naming `connie` or `threadconnect`, or not a lowercase slug
- a source that is a symlink, missing, not UTF-8, over 2 MB, or has NUL bytes
- an output directory, pillar directory or target file that is or passes through a symlink,
  or any write path that resolves outside the output directory
- public mode: a source with no entries at all (an empty or entry-less file would otherwise
  empty the feed). A source with entries but none public still writes an empty project feed;
  that is how an entry is retracted
- public mode: caps from `allowlist.json` `caps`: title 200, tag 40, any text field
  (`content_text`, problem, shipped) 4000 characters
- public mode: any key outside the allowlist, denylisted text, or `<script`, `javascript:`,
  `data:text/html` (any case) in public text

- the HTML refusal also matches `vbscript:`, and it ignores case, Unicode compatibility forms
  (NFKC), whitespace, control characters and zero-width characters, so `java<TAB>script:` and
  `data: text/html` are refused. The published text itself is not changed.

Trust boundary: the generator trusts its command-line arguments (the workflow sets them). The
symlink checks cover the source file itself and everything at or below the output directory.
A symlink above the output directory, or in the directories leading to the source, is the
operator's choice of location and is not refused.

Feed text is plain text, not HTML. Anything that shows it must render it as text, never as markup.

Source rules (both modes): a regular UTF-8 file of at most 2 MB, no NUL bytes, not inside
the output directory, no path part containing `connie` or `threadconnect`.

## Tests

```
python3 -B -m unittest discover -s tests -v
```

## How a source vault calls it

A workflow in the source vault runs on push to `main` when its changelog file changes. It
checks this repo out with an SSH deploy key (secret `CHANGELOG_FEED_DEPLOY_KEY`), runs the
public command above, commits only if something changed, and pushes with a 3-try retry.
See `docs/vault-workflow.example.yml`. It is a template; nothing in this repo creates a key
or a workflow in any vault.
