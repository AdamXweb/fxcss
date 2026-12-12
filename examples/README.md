# Examples

## Restore Firefox from dotfiles

Use the [dotfiles example](dotfiles/) to review and restore a theme, including
a personal stylesheet, on another machine.

## Adding CI to your theme

Don't copy workflow files from here — run this from your theme's root instead:

```bash
fxcss init                                  # before/after PR previews
fxcss init --watch --showcase --previews    # plus weekly Firefox audit, release
                                            # screenshots, and README previews
```

That generates the workflows with the fxcss version pinned and the publish
allowlist already filled in: the standard view names, plus a strict pattern for
optional stylesheet names, so a sheet added by a later pull request needs no
hand-editing. The generated files carry
comments explaining the shape — most importantly why the preview is split into
two workflows: pull requests from forks get a read-only token, so the half that
runs their code cannot be the half that posts the comment.

The templates live in [`fxcss/templates/`](../fxcss/templates/) if you want to
read them before generating anything.

## The starter theme

`fxcss new my-theme` scaffolds a small, complete `userChrome.css` starting
point. It ships inside the package (`fxcss/templates/starter/`), and this
repo's CI renders that exact tree on macOS, Windows, Linux and Linux ESR —
an unchanged theme must render identically in three consecutive runs, and an
obvious CSS change must be detected. Its `custom/accent-red.css` exists so
variant capture is exercised too.

## Writing your own checks

Whatever you build, assert the comparison in **both** directions: an unchanged
theme must report zero changed views, and a deliberate CSS edit must report a
change. `fxcss compare` exits `0` once it writes `summary.json`, so check
`summary.json`'s `any_change` field (or use `fxcss check --max-changed-percent 0`
when you already have a configured baseline):

```bash
fxcss shot --theme . --out shots/a
fxcss shot --theme . --out shots/b
fxcss compare --base shots/a --head shots/b --out out
python3 -c 'import json; assert not json.load(open("out/summary.json"))["any_change"]'
```

Repeat with a deliberate CSS change and assert `any_change` is `true` (see
`tests/smoke_capture_states.py` for the full two-direction check). An unchanged
theme rendering identically twice is what makes a reported change trustworthy.
