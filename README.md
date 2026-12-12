
# fxcss

<p align="center">
<img width="120" src="https://raw.githubusercontent.com/AdamXweb/fxcss/main/docs/icon.png" alt="fxcss">
<br>
<a href="https://pypi.org/project/fxcss/"><img src="https://img.shields.io/pypi/v/fxcss" alt="PyPI"></a>
<a href="https://github.com/AdamXweb/fxcss/actions/workflows/ci.yml"><img src="https://github.com/AdamXweb/fxcss/actions/workflows/ci.yml/badge.svg" alt="CI workflow status"></a>
<a href="https://fxcss.com/docs"><img src="https://img.shields.io/badge/Docs-Field%20Guide-blue" alt="Docs: FXCSS Field Guide"></a>
<br>
An all-in-one toolkit for <code>userChrome.css</code> Firefox themes.<br>
Try and install themes, build them with live editing, and keep them tested
with visual previews and Firefox compatibility checks.
</p>

## Getting started

You need **Python 3.9+** and an installed **Firefox** on macOS, Windows or
Linux. Install fxcss, then try a theme in a disposable profile:

```bash
pipx install fxcss
fxcss try AdamXweb/WhiteSurFirefoxThemeMacOS
```

Press `Ctrl-C` in the terminal when you are done; your everyday Firefox profile
is unchanged. See [installation options](#installation) if you do not have pipx.
If the preview does not open, see the
[troubleshooting guide](https://fxcss.com/docs/troubleshooting-and-configuration).

Choose what you want to do next:

| I want to… | Next step |
| --- | --- |
| Use a theme in my everyday browser | [Install it](#fxcss-install), then check updates, change options or roll back. |
| Set up Firefox on another machine | [Keep a theme configuration in your dotfiles](#configure-firefox-from-dotfiles) and review the changes before applying it. |
| Create or edit a theme | [Start a theme](#fxcss-new), see edits live and inspect Firefox's interface. |
| Maintain a theme on GitHub | [Generate workflows](#fxcss-init) for PR previews and scheduled Firefox checks. |

For local development and testing, run commands from the theme's root (the
folder containing `chrome/`), or pass `--theme /path/to/theme`. Use
`fxcss <command> --help` for its options.

https://github.com/user-attachments/assets/83dc3c67-6cad-432a-b841-d602a135a396


## Explore the toolkit

| Section | What you can do |
| --- | --- |
| [Using and managing themes](#using-and-managing-themes) | Preview, install, adopt, update, roll back and remove themes; see what is installed in each profile. |
| [Building and inspecting themes](#building-and-inspecting-themes) | Start a theme, reload CSS live and find the selectors and rules behind the UI. |
| [Testing appearance](#testing-appearance) | Run saved project checks, capture browser states and review visual differences. |
| [Tracking Firefox compatibility](#tracking-firefox-compatibility) | Save structural snapshots, compare Firefox builds and audit theme breakage. |
| [GitHub Actions workflows](#github-actions-workflows) | Automate PR previews, Firefox checks and screenshot publishing. |
| [Documenting and showcasing themes](#documenting-and-showcasing-themes) | Explain install options with images and generate a visual UI reference. |
| [Troubleshooting and configuration](#troubleshooting-and-configuration) | Diagnose setup problems, choose installation options and understand capture limits. |
| [Commands](#commands) | Jump directly to any command. |

Previewing, editing and browser testing use disposable profiles. The theme
management commands `install`, `adopt`, `upgrade`, `rollback` and `uninstall`
work on a selected real profile; `profiles` only reads it.

## Using and managing themes

Start with a preview, then install into the profile you choose. fxcss records
what it installs, checks for local edits before upgrades and keeps backups
when replacing an existing theme. Already have a manually installed theme?
Use `adopt` to bring it under management.

Looking for a theme? Browse the [Firefox CSS Store](https://firefoxcss-store.github.io/)
or [r/FirefoxCSS](https://www.reddit.com/r/FirefoxCSS/), then pass its GitHub
repository to `fxcss try`.

### fxcss try

```bash
fxcss try AdamXweb/WhiteSurFirefoxThemeMacOS
fxcss try github.com/owner/theme --with compact-tabs
fxcss try owner/theme --prefs user.js   # also set a preference file it ships
fxcss try owner/theme --info            # report what's there, launch nothing
fxcss try ~/src/my-theme                # a theme folder on this computer
```

**Test-drive a theme before committing to it.** Downloads it, installs it into a
throwaway profile, and opens Firefox so you can actually use it. Your own profile
is never touched — press `Ctrl-C` in the terminal when you are done and nothing
remains.

It reports what it found before doing anything:

```
  fxcss try  AdamXweb/WhiteSurFirefoxThemeMacOS

  AdamXweb/WhiteSurFirefoxThemeMacOS  ★619  MIT
    MacOS Big Sur like theme for Firefox on MacOS & Windows. Make your Firefox look like Safari.
    latest release   v2.1.0  (2026-10-28)
    latest commit    68f8699  (2026-11-10)  fix: align the toolbar and close the tab bar gap …

  fetching release v2.1.0 …

  layout      chrome/ at the repository root  72 stylesheets, 377 KB
  loads       35 stylesheets  29 browser-window, 2 web-content, 4 shared
  user hook   customChrome.css  not shipped, as intended
  installer   install.sh  fxcss copies the files itself and never runs it

  Optional stylesheets  30 · layer any on with --with name,name
    Tweaks
    compact-tabs    hideextension   increase-contrast   singletabhidden   tabs-swapclose
    enabletabview   highlight-tab   noidentity          standard-urlbar   windows-swapclose

    Colour schemes · pick one
    theme-ayu-mirage             theme-github-dark          theme-nord
    theme-catppuccin-frappe      theme-gruvbox-dark         theme-one-dark
    …

  Setup beyond the files  1 automatic · 3 to check
    ✓ automatic  3 prefs in configuration/user.js  in the throwaway profile
    ! check      Firefox's native vertical tabs
                 a setting in Firefox's own sidebar options
    …

  README install flags  as the README words them, for its own script; fxcss never runs it
    -c  Left hand side tab close button          -v         Re-enables the tabview button
    -p  Makes tabs height compact like…          -t <name>  Colour theme (see Colour themes below)
    …
```

Releases are preferred over branch tips, since that is what the author blessed;
`--commit` takes the latest commit instead, and `--ref` takes any tag, branch or
SHA. A browser URL for a branch or folder
(`https://github.com/owner/theme/tree/photon-style/themes/one`) is read as
meaning that branch and that folder, and the branch is then *tracked* rather
than pinned. `--with name,name` enables the theme's optional stylesheets so
you can see a variant without hunting through install flags. `--prefs user.js`
loads the file's `user_pref(...)` declarations into the throwaway profile.
You can name a shipped preference file by its repository-relative path, even
when the checklist did not discover its name. Quote paths that contain spaces,
for example `--prefs "Dark Mode/user.js"`. Some themes switch their rules on
from these files. When a theme ships a user.js that you have left unset, `try`
says so once Firefox is up. `--shot dir` captures the standard screenshots
with the selected preferences and stylesheets. After a successful run,
`--keep dir` saves the download in a new directory for editing with `watch`.

#### How the theme is found

Theme repositories are laid out in more ways than `chrome/userChrome.css`.
`try`, `install` and `upgrade` share one *plan* for reading a source tree, and
say which layout they found:

| Layout | Example | What happens |
| --- | --- | --- |
| `chrome/userChrome.css` at the root | WhiteSur Safari, ShyFox | Used where it is. |
| `userChrome.css` at the root, parts beside it | ArcWTF, Foxlim, the GNOME theme | The folder *is* `chrome/`; documentation, licences, screenshots and install scripts are left out unless a stylesheet refers to them. |
| Only `userContent.css` | GlassyFox | Installed as a content-only theme; the browser window is left alone. |
| One theme in a subfolder | `firefox/chrome/…`, `NewFox/profile/chrome/…` | Found, and the folder recorded so upgrades read the same place. |
| Several themes side by side | `1.Normal/`, `2.WithTST/`; Simplify's colour families | A real choice: a menu at a terminal, otherwise an error listing the `--subpath` values. Folders that look historical (`old/`, `Old Versions/`, screenshots) or belong to Thunderbird are listed but not chosen. |
| `src/userChrome-<edition>.css` files | WhiteSur | Named editions, chosen with `--subpath src/userChrome-WhiteSur.css`; a sibling `common/` folder is merged in the way the theme's installer does, by copying. |
| A committed `chrome.zip` | Win 7 Aero | Unpacked as data within size limits and read like any other tree. `.rar`/`.7z` are reported as unsupported with the reason. |
| No entry stylesheet at all | Brave-Fox, Firefox-Onebar | Unsupported, naming the sheets a README might tell you to `@import`; `--entry path.css` generates a `userChrome.css` that imports one. |

The planner never selects a directory outside the download, and nothing from
the download is executed: a theme whose entry sheet imports files the source
does not contain (Material Fox's uncompiled `user-chrome.css`) is reported as
needing a build rather than installed half-empty. `install` stops there unless
`--force`; `try` only warns.

`try --info` ends with a **setup checklist**: what the theme needs beyond its
files, read from the files it ships and its README — preference files outside
`configuration/user.js` (with their pref names), `.uc.js` scripts that need a
userChrome.js loader, extension settings to import, fonts, forks and platform
effects. Each item is *required*, *optional* or *unknown*, with the evidence.
Nothing on it is applied automatically: `try --prefs` sets a listed preference
file in the throwaway profile, and `install --prefs` (below) writes it to yours.

#### Private repositories, other hosts and local folders

A private repository looks exactly like a missing one to anyone who cannot read
it. fxcss sends `GITHUB_TOKEN` or `GH_TOKEN` when either is set; otherwise, if a
repository is not publicly visible or an anonymous request hits GitHub's rate
limit, it asks the GitHub CLI for its login (`gh auth token`) and tries again.
So after `gh auth login`, private themes your account can read work like public
ones and a signed-in person is never told to sign in. The token is only ever
sent to GitHub's own hosts — never to another host, and never across a redirect
that leaves GitHub — and never appears in a message.

Themes on **Codeberg**, **git.gay** (and other Forgejo instances listed in
`fetch.HOSTS`) and **GitLab** can be tried, installed and upgraded from their
URLs; their public APIs answer the same questions. `adopt` compares against
GitHub's tree API and says so when it meets another host. A repository that
has **moved** on GitHub resolves to its new owner/name, is downloaded from
there (the old name still answers on the API but not on the download host) and
is recorded under the new name.

A theme that is not on GitHub, or not pushed yet, can be tried from its folder:
`fxcss try ~/src/my-theme`. The folder is read where it is and never modified;
`--with`, `--shot` and `--info` work as usual, while `--ref` and `--commit` do
not apply.

When a repository cannot be read, fxcss says why and what to try next rather
than printing a traceback:

```
error: GitHub has no public repository owner/theme.
  Check the name at https://github.com/owner/theme
  If it is private, sign in with `gh auth login` or set GITHUB_TOKEN to a token that can read it.
  For a theme on this computer, pass its folder instead, such as ~/src/my-theme
```

#### It does not run the theme's install script

fxcss installs the theme's files and supported preferences itself. It reports
any installer it finds and reads the options documented in the theme's README.
A theme that requires additional setup outside those files and preferences may
still need manual steps.

What is left is the theme's own content: CSS, SVG, and occasionally a `.js` file.
Firefox does not execute a `.js` file sitting in a profile's chrome folder; that
requires an autoconfig hook in the *application* directory, which fxcss does not
create. Archives are size-capped and path-checked on extraction, and symlinks in
them are skipped.

If you decide you want the theme permanently, `fxcss install` is the same
resolution and the same file copying — pointed, deliberately, at your real
profile.

### fxcss install

```bash
fxcss install owner/theme                      # into your default profile
fxcss install owner/theme --with compact-tabs  # optional sheets, permanently
fxcss install ~/src/my-theme                   # a local checkout works too
fxcss install owner/theme --subpath 2.WithTST  # one of several editions
fxcss install owner/theme --prefs user.js      # also a shipped preference file
fxcss install --list-profiles                  # see what it found first
fxcss upgrade --with theme-nord,compact-tabs   # change the optional sheets later
```

**Put a theme into the Firefox profile you actually use** — the cross-platform
replacement for each theme's own `install.sh` (and the answer for themes whose
install script never covered Windows). Resolution is the same as `try`:
a GitHub `owner/name` or URL with `--ref`/`--commit`, or a local directory.
As with `try`, the theme's own install script is never executed.

It finds your real profiles by parsing `profiles.ini` in the platform's
Firefox directory (macOS `~/Library/Application Support/Firefox`, Windows
`%APPDATA%\Mozilla\Firefox`, Linux `~/.mozilla/firefox` plus the snap and
flatpak locations) and installs into the profile Firefox itself would open.
`--profile <name-or-path>` overrides; with several profiles and no clear
default, interactive runs get a picker and scripts get an error — CI is never
prompted. Profiles kept somewhere unusual can be added to the search with
`FXCSS_PROFILE_ROOTS=/path/to/dir`, mirroring `FXCSS_FIREFOX_ROOTS`.

Firefox's default profile decides only for `install`, which is choosing where
to *put* a theme. Every command that acts on one already installed —
`uninstall`, `upgrade`, `rollback` — looks for the profile that **has** it,
so a theme installed deliberately into your Developer Edition profile is
still found by a bare `fxcss uninstall`. `adopt` looks for the opposite: a
`chrome/` folder fxcss did not install. Firefox's default breaks the tie only
when more than one profile qualifies, and `--profile` always wins.

The picker and `--list-profiles` say which Firefox each profile belongs to,
because `default-release` and `dev-edition-default` are one word apart in a
list of hashed directory names — and installing into the wrong one looks
exactly like the theme not working:

```
  Which profile?  3 found in ~/Library/Application Support/Firefox/Profiles
›  1. default-release      Release            8f2b1a.default-release  (Enter)
   2. dev-edition-default  Developer Edition  c41d9e.dev-edition-default
   3. work                 unrecognised       7ab3.work

  Which one? ↑↓ or 1-3 [1]
```

The label comes from the directory suffix Firefox itself assigns, so a profile
you named yourself reads `unrecognised` rather than being guessed at.

Run it without `--with` and it offers the theme's optional stylesheets rather
than leaving you to find them in the repository:

```
  Optional stylesheets  30 · pick any
    Tweaks
     1✓ compact-tabs     5. increase-contrast    9. tabs-swapclose
     2. enabletabview    6. noidentity          10. windows-swapclose
     …

    Colour schemes · pick one
    11. theme-ayu-mirage             21. theme-material-ocean
    …
    15. theme-catppuccin-mocha     › 25✓ theme-nord
    …

  Include which? ↑↓←→ and space to tick, or e.g. 1,3 or all [1,25]
```

The choice is not final. [`fxcss upgrade --with`](#fxcss-upgrade) changes the
optional stylesheets of a theme that is already installed, so you can work
through a theme's colour schemes one at a time without uninstalling anything.
To look at one first, `fxcss try owner/theme --with theme-nord` opens it in a
throwaway Firefox.

When a theme ships both, colour schemes (named `theme-…`, or after a palette
such as `nord` or `catppuccin-mocha`) are listed apart from the tweaks; any
other theme gets one list. The grouping is only how the menu reads: the
sheets are numbered straight through, and what you pick is imported in the
theme's own order. "Pick one" appears when every pair of the theme's colour
schemes clashes in the way described below, so installing any two of them
would be refused. Pick two anyway and the menu asks which one to keep:

```
  Keep which colour scheme?  both set the same 110 colours; only one can take effect
   1. theme-catppuccin-mocha  ██ #11111b  ██ #cdd6f4  ██ #cba6f7  ██ #6c7086
›  2. theme-nord              ██ #242933  ██ #eceff4  ██ #88c0d0  ██ #5e81ac  (Enter)

  Which one? ↑↓ or 1-2 [2]
```

Each row shows the colours that sheet would set, most-used first, as a
swatch in that colour and its hex code (just the hex code where the terminal
cannot show the colour). Enter keeps the one that loads last, which is the one
that would have won anyway.

Every numbered question answers to the keyboard at a terminal. ↑ and ↓ move
the `›` (← and → cross columns), Space ticks a stylesheet, Enter takes the
answer and Esc stops. Typing the number works as it always has, and moves the
pointer as you type. Through a pipe, in CI, with `TERM=dumb` or in a terminal
narrower than 60 columns, the question is a plain typed prompt; set
`FXCSS_PLAIN_PROMPTS=1` to keep it that way everywhere, for example for a
screen reader that copes badly with lines redrawn in place. Each question
ends by naming the option that skips it next time (`--profile`, `--with`,
`--firefox`, `--subpath`, `--ref` or `--commit`).

#### Options that cancel each other out

Some of a theme's optional sheets are alternatives rather than additions.
Installing two colour themes is two `@import`s, and nothing about that warns
you — the later one silently wins outright, leaving a browser that looks like
neither the one you picked nor the one before it. `install` measures for this
and stops:

```console
$ fxcss install AdamXweb/WhiteSurFirefoxThemeMacOS --with theme-nord,theme-dracula

  theme-dracula and theme-nord are alternatives, not additions: both set the
  same 122 declaration(s), so whichever loads last replaces the other entirely
    :root { --gnome-browser-before-load-background: #282a36 }  vs  { …: #2e3440 }

  Refusing to install stylesheets that cancel each other out — only one
  of them would have any effect, and which one is decided by import
  order rather than by you. Pick one, or pass --force.
```

It is a measurement, not a guess about names. Two sheets are alternatives when
they set **the same properties on the same selectors** — provable from their
text, and true whatever they are called. Matching on a `theme-` prefix would
be a convention rather than a fact: it would tell a theme shipping `theme-blue`
and `theme-compact` that those clash when they compose perfectly well, and
miss a pair named `dark.css` and `nord.css`. Sheets that agree exactly are not
in conflict, because two options setting the same border radius the same way
compete for nothing.

`try` reports the same thing and continues — a throwaway profile is a fine
place to watch two colour themes cancel out — and `tweaks` says so before
screenshotting a `--combo` that cannot take effect.

> **What this does not see.** It compares declarations, so it catches sheets
> fighting over the same property. Two sheets that rearrange the same area
> through *different* selectors — WhiteSur's `tabs-swapclose` and
> `windows-swapclose` both move a close button and share no declarations at
> all — are invisible to it. `fxcss tweaks --combo a+b` proves those from
> the rendered pixels — and says so itself: a combo that renders identically
> to one of its parts alone is called out in TWEAKS.md as not a real
> combination on that Firefox. Silence from the static check is "nothing
> measurable", never "verified compatible"; the pixels are the judge.

When the theme's default branch has moved on since its newest release, that
choice is put to you as well — a tag can be a year behind a fix you are
looking for, and equally the branch can be mid-rewrite, so neither is right to
assume:

```
  Which version?  the default branch has moved on since the latest release
   1. release v2.0             2025-01-03  what the author last published  (Enter)
   2. latest commit on master  2026-08-14  newer than the release — fix tab colours

  Which one? 1-2 [1]
```

Scripts and CI never see any of these prompts: without a terminal the release
wins, as before, with a one-line note that `--commit` exists.

If a dotfiles manager links your profile's `chrome/` or `user.js` to a shared
location, `install` and `upgrade` stop before replacing either link. You can
still run `upgrade --check`. Recovery can leave a linked `user.js` in place
when it needs no edits and its target stays put.

The install is what a theme's install script does, done carefully:

- the complete replacement is prepared before your existing `chrome/` moves
  to a timestamped `chrome.backup-*` sibling; a failed swap restores it;
- any `--with` optional sheets go into a reachable native `@import` slot (when
  not already shipped, in 0.29.0 or later), or load after the base theme
  through an import-only wrapper; the local files each sheet refers to (nested
  `@import`s, images, fonts) come along to the same relative place, so it looks
  as it did in `fxcss try`. Files outside the theme, or where the theme already
  installed a different file, are not copied, and the install says so;
- `toolkit.legacyUserProfileCustomizations.stylesheets` is enabled in
  `user.js` — inside a clearly marked block, so it can be removed cleanly —
  together with any `configuration/user.js` the theme ships, whose pref names
  are listed before you confirm. Everything outside the block is kept byte
  for byte;
- shipped preference files elsewhere (a root `user.js`, `config/user.js`,
  `prefs/recommended.js`) appear on the setup checklist with their pref
  names and are **not** applied unless you say `--prefs user.js`; then they
  join the same removable block, as written, and upgrades carry the choice
  forward (stopping if the file disappears upstream). Nothing is ever applied
  from README prose or from `-moz-pref()` toggles in the CSS;
- a manifest (`chrome/fxcss-install.json`) records every file written, its
  sha256, where the theme came from — which host, repo and ref, whether that
  ref was a release or a branch, and the full commit a branch pointed at —
  plus the layout selected, the preference files applied and each optional
  sheet's path in the repository.

If Firefox skips a setting in a shipped preference file, [`fxcss lint`](#fxcss-lint)
can show you where a missing semicolon belongs.

When several options have the same name, select their repository paths, for
example `--with custom/tabs.css,optional/tabs.css`. Each retains its identity
through upgrades. Options loaded after the base get separate dependency trees
when combined. If two selected files claim the same native import slot, or if
the chosen destination (such as `chrome/custom/<name>`) already holds different
contents, installation refuses before changing the profile, including with
`--force`.

Tracked branches are downloaded at the resolved commit SHA, and adoption
compares that exact tree. If the full SHA cannot be read, fxcss stops instead
of recording a branch name as a known revision.

Installing over a profile fxcss already manages keeps the files you added
there active (see [upgrade](#fxcss-upgrade)); installing over a `chrome/`
folder fxcss did not write moves it aside whole, as the origin backup.

Restart Firefox after installation; it reads `userChrome.css` at startup.
See [uninstall](#fxcss-uninstall) to remove a theme later.

### fxcss adopt

```bash
fxcss adopt owner/theme              # identify what is already installed
fxcss adopt                          # …if chrome/ says where it came from
fxcss adopt owner/theme --ref v2.0.0 # check against one version only
```

Most themed profiles were not themed by fxcss — someone ran the theme's
`install.sh`, or copied a `chrome/` folder in by hand, long before any of this.
`fxcss profiles` can *describe* those, but nothing can act on them: there is no
record of what the theme is. `adopt` writes that record, and then `upgrade`,
`rollback` and `uninstall` all work.

**It identifies the theme by its contents.** Every file under `chrome/` is
hashed exactly the way git hashes a blob and compared against the repository's
own tree at each recent version. A version where every file matches is not a
guess — it is the same bytes:

```console
$ fxcss adopt AdamXweb/WhiteSurFirefoxThemeMacOS

  fxcss adopt  default-release

  profile     default-release
              ~/Library/Application Support/Firefox/Profiles/8f2h1kqp.default-release

  comparing 148 files against AdamXweb/WhiteSurFirefoxThemeMacOS …
    v2.0.0: 129/135 files match, 6 edited, 7 added
    v1.6.3: 114/132 files match, 18 edited, 10 added

  best match: v2.0.0: 129/135 files match, 6 edited, 7 added
  Recorded as that version plus local differences, so an upgrade knows
  not to overwrite them without being told.

  backup      the theme as it is now, kept as chrome.backup-20260817014143
  yours       7 files that version does not ship, kept as your own across upgrades

  ✓ Recorded 135 files as AdamXweb/WhiteSurFirefoxThemeMacOS@v2.0.0
  fxcss upgrade can now update it, and fxcss uninstall puts this back.
```

Files in `chrome/` that the matched version does not contain are recorded as
yours, not the theme's: upgrades carry them across and `uninstall` leaves them
where they are.

Comparison uses GitHub's git-tree API rather than downloading anything, so
checking ten versions (`--depth N`, default `10`) costs ten small requests
instead of ten archives — and archives are the first thing GitHub rate-limits.

Naming the repository is usually necessary. `adopt` checks `chrome/` for a git
remote (definitive — someone cloned it there) and for GitHub URLs in the
theme's own files (a hint worth confirming), but plenty of themes leave no
trace at all once installed: WhiteSur's `chrome/` contains no URL anywhere.
That is normal, not a failure, and the message says so. A repository that was
only *mentioned* — a credit, a palette, an upstream — is recorded only when at
least half of a version's files match; otherwise `adopt` refuses and asks you
to name the repository yourself, because recording the wrong project hands
every later upgrade to it.

A match against a branch records the commit the branch pointed at, not its
name, so `upgrade --check` straight after adopting an exact branch tip says
"up to date" instead of announcing the same commit as an update.

**Nothing is installed or replaced.** The `chrome/` already there is *copied*
to a `chrome.backup-*` and then described, so `uninstall` has somewhere to put
things back to — verified as a byte-identical round trip. `user.js` is left
exactly as it is: the pref that turns `userChrome.css` on is evidently already
set, since the theme is working, and writing an fxcss block to say so again
would edit a file for no gain. The next `upgrade` writes one properly, from the
theme it fetches.

Files that already differed from the release are recorded, and
[`upgrade`](#fxcss-upgrade) treats them exactly like edits made after an
install — it will not overwrite them without `--force`. That matters here more
than anywhere: a theme someone has been hand-editing for a year is the most
likely thing to be adopted.

> Two versions can also be identical in content while differing in line
> endings, which is what a Windows clone with `core.autocrlf` produces.
> That is reported as a match, noting the difference, rather than as
> "nothing matches".

### fxcss profiles

```bash
fxcss profiles                       # what is themed where
fxcss profiles --check               # …and whether anything newer exists
fxcss profiles --json                # machine-readable
```

Read-only. Firefox keeps its profiles in directories named after a hash, so
it can be hard to tell which profile has the theme by looking at folder
names:

```console
$ fxcss profiles --check

  fxcss profiles

  Firefox profiles
  2 in ~/Library/Application Support/Firefox/Profiles

  ● default-release      Release            8f2h1kqp.default-release
      theme      AdamXweb/WhiteSurFirefoxThemeMacOS @ v2.0.0
      installed  2026-08-14 09:12  tracking the release
      sheets     theme-nord
      files      145  ! 1 edited since install, 1 added by hand
      update     v2.1.0 available  2026-10-28

    dev-edition-default  Developer Edition  p93kd0zx.dev-edition-default
      theme      ! installed by hand  chrome/ holds 41 files
                 fxcss adopt takes it over; fxcss install would replace it, backing it up first

  ● opens by default: the profile Firefox opens on its own
```

Three states, kept distinct on purpose: a profile fxcss installed into and can
speak for, a profile with a `chrome/` folder someone put there by hand, and a
profile with no theme at all. Only the first can be described in detail; for
the second, all fxcss honestly knows is that files are there and that
installing would move them aside.

`--check` asks the host once per theme, not once per profile, and compares like
for like: an install tracking releases is measured against the newest tag, one
tracking a branch against the commit that branch points at now (a branch other
than the default is looked up by name). An install pinned with `--ref` reports
as pinned rather than as behind. A release-tracked install that is current
while the default branch has moved on says both — and stays on releases;
`upgrade --commit` is the way to follow the branch instead. Where the manifest
predates fxcss recording which of those applied, it says so instead of
guessing — "up to date" is never printed unless it was actually checked.

The same reservation covers local edits: installs from before 0.16 recorded no
file hashes, so `fxcss profiles` reports them as *not checked for edits*
rather than as unmodified. Reinstalling records them.

### fxcss upgrade

```bash
fxcss upgrade                        # take the newest version of what you have
fxcss upgrade --check                # report only; exit code says what it found
fxcss upgrade --audit                # check the new version against your Firefox first
fxcss upgrade --compare              # see it before deciding: installed vs new, rendered
fxcss upgrade --ref v2.1.0           # somewhere specific
fxcss upgrade --with theme-nord,compact-tabs   # change the optional sheets
fxcss rollback                       # …and back again
```

`upgrade` updates the installed theme, not Firefox itself. It re-installs the theme the profile already has, at whatever is newest
*of the kind it tracks*: an install that took a release moves to the newest
tag, one that followed a branch moves to that branch's current commit, and one
pinned with `--ref` does not move at all unless you say so.

When changing options on a pin, fxcss reuses the recorded commit if it has
one. Otherwise it checks the downloaded files against the original download.
For older pins it checks whether the download reproduces the installed files
and preferences with the original options. If verification fails, the command
exits with code 2. To accept a change, pass `--ref` with the revision you want.

#### Changing the optional stylesheets

`--with` changes which optional stylesheets an installed theme uses, such as
its colour scheme. There is nothing to uninstall first, and it works when the
theme itself is already up to date:

```bash
fxcss profiles                                # the sheets installed now
fxcss upgrade --with theme-nord,compact-tabs  # exactly these from now on
fxcss upgrade --with ''                       # none
```

`--with` replaces the whole selection, so name every sheet you want to keep:
with `theme-dracula` and `compact-tabs` installed, `--with theme-nord` alone
drops `compact-tabs` as well. Without `--with`, an upgrade keeps the sheets
already installed. `--prefs` works the same way for shipped preference files.
The version it replaces is kept like any other upgrade, so `fxcss rollback`
undoes the change. Restart Firefox to see it.

It stops rather than surprise you, in four places:

- **Files you edited yourself.** Every install records a sha256 per file, so
  an upgrade knows which ones you have since changed and refuses to write over
  them until `--force`.
- **Files you added.** A stylesheet you dropped into `chrome/` — imported
  from `customChrome.css`, say — is carried into the new tree so it stays
  *active*, not merely kept in the backup where it would stop applying.
  `customChrome.css` itself counts as yours once you have written in it, even
  though fxcss created the empty file. The
  manifest lists them under `user_files`. If the new version ships a file at
  the same path with different contents, that is a collision: the upgrade
  stops before anything moves and lists the paths; `--force` installs the
  theme's copies and leaves yours in the backup, recorded as `displaced`.
- **Options that vanished.** If you installed `--with theme-nord` and the new
  version renamed or dropped that sheet, the `@import` would simply stop
  resolving and the option would turn itself off. `upgrade` names the loss and
  makes you choose instead. Sheets are matched by their path in the repository
  first, so a sheet that only exists inside `chrome/extras/` survives an
  upgrade as reliably as one in `custom/`. The same goes for preference files
  chosen with `--prefs`.
- **Selectors the new version needs and your Firefox lacks** — with `--audit`,
  which runs the same check as [`fxcss audit`](#fxcss-audit) against the
  fetched copy *before* anything is installed.

`--compare` renders what is installed and what the upgrade would install —
the profile's own `chrome/`, local edits and carried-over sheets included, not
a re-fetch of what the manifest says — and diffs them before the confirmation
prompt, printing where the before/after images landed. It completes the three
questions an upgrade can answer about a theme with no API: do the selectors
still exist (`--audit`), has the user edited anything (always checked), and
what actually changes on screen (`--compare`). Needs a local Firefox, like
`shot`.

`--check` changes nothing and answers with its exit code, for cron, launchd or
CI: **0** up to date (including a pinned commit or tag), **1** an upgrade is
available, **2** it cannot be told (no install here, an unreachable repo, or a
manifest too old to say what it tracked). For a theme installed from a local
folder there is no upstream to ask, so the folder's files are compared with what
was installed and "up to date" includes the managed preference block. Explicit
`--prefs` and `--with` choices can also change an installation whose remote
revision is current or pinned; `--check` reports whether that proposed setup
differs without applying it. fxcss deliberately ships no scheduler of its own —
this is the piece you point yours at.

`--keep N` (default `3`; values below `1` keep `1`) prunes older `upgrade`
backups after installing; the original pre-fxcss `chrome/` backup is never
pruned, and neither is any `chrome.backup-*` folder that holds no fxcss install
record.

The layout selected at install time (`--subpath`, `--entry`) is recorded and
reused, so a theme taken from `2.WithTST/` is upgraded from `2.WithTST/` and
one taken from `src/userChrome-WhiteSur.css` from the same edition.

```console
$ fxcss upgrade

  fxcss upgrade  default-release

  profile     default-release
              ~/Library/Application Support/Firefox/Profiles/8f2h1kqp.default-release
  installed   AdamXweb/WhiteSurFirefoxThemeMacOS @ v1.6.3
  upstream    v2.0.0  2026-08-16

  fetching v2.0.0 …
  layout      chrome/ at the repository root  72 stylesheets, 377 KB
  loads       35 stylesheets  29 browser-window, 2 web-content, 4 shared
  sheets      keeping theme-nord

  Upgrade to v2.0.0? [Y/n]

  backup      the previous version, kept as chrome.backup-20260817014202

  ✓ Upgraded to v2.0.0
  Restart Firefox to see it; fxcss rollback puts the previous version back.
```

### fxcss rollback

Restore the newest backup, or choose one by name:

```bash
fxcss rollback
fxcss rollback --list
fxcss rollback --to chrome.backup-20260817014202
```

Installs and upgrades that replace an existing `chrome/` keep it as a
`chrome.backup-*`. When the clock goes backwards, fxcss reuses the latest
timestamp and increments the numeric suffix to preserve rollback order.
Hand-named copies sort after timestamped backups and are exempt from pruning.
Managed backups include the installation record, so the list can show what
each one holds:

```console
$ fxcss rollback --list

  fxcss rollback  default-release

  profile     default-release
              ~/Library/Application Support/Firefox/Profiles/8f2h1kqp.default-release
  installed   AdamXweb/WhiteSurFirefoxThemeMacOS @ v2.0.0

  Backups  newest first
    chrome.backup-20260817014202
      AdamXweb/WhiteSurFirefoxThemeMacOS@v1.6.3
    chrome.backup-20260817014143  the original
      your own chrome/, from before fxcss

  fxcss rollback --to <name> restores one of these.
```

`fxcss rollback` restores the most recent, or `--to <name>` any of them.
What was installed becomes a backup in its turn, so a rollback can itself be
rolled back, and `user.js` follows: each version records the prefs it asked
for, and rolling back to the original — the one backup with no manifest in it,
because it is *your* chrome folder from before any of this — takes the fxcss
pref block out with it.

That original is the reason upgrades chain rather than stack blindly. After
five upgrades the newest backup holds *the theme*, not your files, so the
manifest carries the original's name forward and `fxcss uninstall` still
restores what you had before you ever ran fxcss (see
[`upgrade --keep`](#fxcss-upgrade) for backup pruning).

### fxcss uninstall

```bash
fxcss uninstall
fxcss uninstall --profile default-release
```

Removes the managed theme and its `user.js` preference block. Recorded files
are removed only when their hashes still match; added, edited, unreadable or
unverifiable files are kept. If nothing needs to be retained, the original
`chrome/` backup is restored. Otherwise the backup stays alongside the retained
files so it cannot overwrite your work.

If the profile originally had no `chrome/`, uninstalling after an upgrade
returns it to that state when no files need to be kept. Restart Firefox to see
the result.

A `chrome/` with no manifest in it is yours — what a rollback to the original
put back, or a theme installed by hand — and `uninstall` leaves it exactly as
it is, however many backups sit beside it: it removes a leftover fxcss block
from `user.js` if there is one, lists the backups, and changes nothing else.
So install → rollback → uninstall ends with your original files in place, and
running it again does the same. If `chrome/` is absent after an interrupted
swap or a completed uninstall, `uninstall` leaves that absent state alone too.
Use `fxcss rollback --to <backup-name>` explicitly to restore a backup.

## Configure Firefox from dotfiles

Save a theme and its options in a small TOML file. On another machine,
launch Firefox once to create a profile, then check which profile to use.

```sh
fxcss profiles
fxcss plan theme.toml
fxcss apply theme.toml
```

To see the theme in a disposable browser window, use [`fxcss try`](#fxcss-try).
`plan` shows a text diff against the selected profile without launching Firefox
or changing the profile. [The working example](examples/dotfiles/) includes
personal CSS and setup instructions for macOS, Linux and Windows.

```toml
[theme]
repository = "AdamXweb/WhiteSurFirefoxThemeMacOS"
ref = "v2.2.0"
options = ["theme-nord", "compact-tabs"]
```

Supply the file by name or with `--config FILE`. Without either, fxcss reads
`$XDG_CONFIG_HOME/fxcss/theme.toml`, defaulting to `~/.config/fxcss/theme.toml`.
Keep [`.fxcss.json`](#fxcss-check) for the checks you run as a theme developer.

### fxcss export

```sh
fxcss export --out theme.toml
fxcss export --profile work       # print TOML to stdout
```

Export a theme fxcss installed or adopted. The file contains its source,
known revision, layout, options and selected preference file names. Profile
paths, preference values and browsing data stay on this machine. Keep personal
stylesheets alongside the file yourself. Export references them by relative
path and leaves unrelated changes in your profile alone. For a local theme,
export beside its directory so the relative path works on another machine.
Applying an exported file to a profile originally set up with `fxcss install`
updates its manifest to record the pinned commit and tracking state on the
first apply.

### fxcss lock

```sh
fxcss lock theme.toml
```

Commit the resulting `theme.toml.lock` with your dotfiles. A hosted theme
is fetched by exact commit until you run `lock` again. Without a lock,
`ref` selects a tag, branch or commit on each run. Omit it for the latest
release, falling back to the default branch. Local themes use a checksum of
the configured files and preference block. A stale lock stops the operation.

### fxcss plan

```sh
fxcss plan theme.toml --profile work
fxcss plan theme.toml --verbose
```

Review the target, theme revision, option changes, preference names and
files to add (`+`), change (`~`) or remove (`-`). Large changes are summarised.
`--verbose` lists every file. Hosted themes still need a network connection.
Use `--profile NAME-OR-PATH` to override the configured profile. An ambiguous
choice stops the command.

### fxcss apply

```sh
fxcss apply theme.toml --check
fxcss apply theme.toml --yes
```

`--check` leaves the profile untouched. It exits **0** for a match, **1**
for pending changes and **2** for errors or conflicts. A normal apply asks
for confirmation at a terminal. `--yes` skips that question. Scripts without a
terminal run without prompting. A matching profile gets no writes or backups.

Changed setups use the installer's backup and recovery path. Restart Firefox
to see the result. [Rollback](#fxcss-rollback) restores a previous install.
Use [uninstall](#fxcss-uninstall) to undo the first. Apply stops at unmanaged
theme files, symbolic links in the profile's `chrome/` or `user.js`, edited
managed files and collisions with personal files. Keep one tool in charge of
these files. For locks and personal stylesheets, update the configuration
and apply again so a plain upgrade cannot discard those choices.

## Building and inspecting themes

Work on Firefox's tabs, toolbars and other browser UI with a live preview.
Use the picker to find an element, then inspect the rules behind it. All of
these browser sessions use disposable profiles.

### fxcss new

```bash
fxcss new my-theme
cd my-theme
fxcss watch
```

Creates a small working theme you can edit immediately. Save changes to
`chrome/userChrome.css` while `watch` is running to see them in Firefox. Stop
with Ctrl-C when you want to run another command. The starter is also used by
fxcss's own browser tests; an existing non-empty directory is left alone.

### fxcss watch

```bash
fxcss watch
```

Opens Firefox with your theme applied and watches `chrome/` and `custom/`. Save
a CSS file in your editor and the running window reloads it automatically.

The window is yours to drive — open menus, resize it, type in the address bar,
right-click things. Nothing is scripted.

Reloads reach every chrome document, not just the browser window: new windows,
and separate documents like the window-modal dialog (the quit prompt), pick up
your edits too — the same reach an installed `userChrome.css` has.

![Three saved edits in fxcss watch, each recolouring the chrome](https://raw.githubusercontent.com/AdamXweb/fxcss/main/docs/watch-loop.gif)

| flag | effect |
| --- | --- |
| `--dark` | start in dark mode, for testing `prefers-color-scheme` rules |
| `--native-menus=false` | make right-click menus themeable (see [Context menus](#context-menus-are-native-on-macos)) |
| `--interval N` | poll interval in seconds (default `0.4`) |
| `--shot out.png` | write a screenshot after every reload |
| `--toolbar SPEC` | rearrange the toolbar before watching (see [`shot`](#browser-states-it-captures)) |
| `--no-devtools` | don't enable the Browser Toolbox |

### fxcss pick

```bash
fxcss pick
```

**The answer to "what is this thing called?"** Move the mouse over the browser
window and the element under the cursor is outlined, with its selector shown in
a label:

![The picker outlining the address bar, labelled #urlbar](https://raw.githubusercontent.com/AdamXweb/fxcss/main/docs/pick.png)

Click it and your terminal prints everything you need:

```
  toolbarbutton  →  #back-button
  classes   toolbarbutton-1 chromeclass-toolbar-additional
  box       32×36 at (88, 8)
  styles
    color: rgba(46, 52, 54, 0.35)
    border-radius: 8px
    list-style-image: url("chrome://browser/skin/back.svg")
  styled by 11 rules in this theme
    chrome/parts/buttons-fixes.css:5    :root:not([uidensity=compact]) #back-button {
    chrome/parts/custom-icons.css:6     #nav-bar #back-button .toolbarbutton-icon {
    chrome/parts/headerbar.css:76       #nav-bar #back-button:not(#hack) {
```

That last section is the useful part: not just what the element is, but which of
your files already style it, with line numbers. Keep clicking to pick more; Esc
in the browser or Ctrl-C in the terminal stops.

### fxcss lint

Run `fxcss lint` in a theme repository (or pass `--theme DIR`) to find missing
semicolons in its Firefox preference files. You can also name a file directly,
including one with a custom name or a path containing spaces.

```sh
fxcss lint
fxcss lint "Dark Mode/user.js"
```

Each finding includes a local file link and a source preview. The caret
marks where to insert the semicolon, even if a comment follows the setting.

```text
Dark Mode/user.js:7:30: missing semicolon after user_pref
  file:///themes/Dark%20Mode/user.js
  7 | user_pref("theme.nord", true) // use Nord colors
    |                              ^ add ; here
```

Firefox can skip both an unterminated setting and the setting that follows
it. The lint command reads the files offline and leaves edits to you. It
exits with `0` for a clean scan, `1` for findings and `2` for a read error.
The checklist and lint both skip settings inside actual `/* … */`, `//`
and `#` comments. A `/*` inside a `#` comment is text on that line.

### fxcss inspect

```bash
fxcss inspect '#urlbar'
fxcss inspect '.tab-close-button' --dark
```

The same report, for a selector you already have. Useful for checking whether a
selector still matches anything after a Firefox update — a common cause of
themes quietly breaking.

If it matches nothing, it says so:

```
$ fxcss inspect '#urlbar-background'
no elements match '#urlbar-background' in this Firefox
```

That is a real example, not a contrived one: this repo's own example theme
styled `#urlbar-background` by id, which many older themes still do. The id was
replaced by a class, so the rule silently did nothing and the address bar
rendered unstyled. One command found it; the fix was `.urlbar-background`.

### Inspecting the UI with devtools

Firefox's normal inspector only sees page content. The **Browser Toolbox** is
the version that can inspect the browser's own UI, and it's off by default.
fxcss configures six prefs in its throwaway profile (enabling the toolbox,
disabling the connection prompt and opening it in its own window), so in `watch`
and `pick` you can just press:

- **macOS** — `Cmd+Opt+Shift+I`
- **Windows / Linux** — `Ctrl+Alt+Shift+I`

You get a full inspector over the browser chrome: hover to highlight, read
computed styles, and live-edit rules to try things before committing them to
your CSS. `fxcss pick` is the fast path for "what is this called"; the Browser
Toolbox is the thorough one for "why is this rule not winning".

## Testing appearance

Use [`fxcss check`](#fxcss-check) for an audit, screenshots and a combined
report. Use `shot` and `compare` separately when you want to control each step.

Capture the same browser states before and after a theme change, then inspect
what moved or changed colour:

```bash
fxcss shot --out shots/before --variants all
# Edit your theme, then capture it again.
fxcss shot --out shots/after --variants all
fxcss compare --base shots/before --head shots/after --out diff/
```

Keep the Firefox build, operating system and capture settings the same when
reviewing a CSS change. For a Firefox update, keep the theme unchanged and
capture each browser build with `--firefox`.

### fxcss check

```bash
fxcss check
```

Runs a compatibility audit and captures the theme in a disposable Firefox
profile. It writes a Markdown report, a machine-readable `summary.json`, logs,
screenshots and a per-browser `fix.diff` patch (when confident audit fixes
exist) into a fresh run folder under `.fxcss/checks/`. Without a
configuration file, it uses installed Stable, captures all optional
stylesheets and fails on actionable selector findings. Visual comparison is
enabled when you supply a baseline.

The terminal shows the current phase and each accounted-for view, including
views Firefox explicitly does not support, while the full details stay in the
run logs. The report links directly to each captured screenshot and distinguishes
a check with no visual baseline from one with advisory image changes. When
comparing captures, it shows the baseline and current Firefox environments so
you can spot version, OS, display-scale or window-size differences. If you
interrupt a run, `check` still writes a report pointing to completed captures;
views left unfinished are marked separately from failures. Rerun the
command to finish. If interruption occurs during a baseline update, inspect
the baseline directory before running another update.

Save settings in `.fxcss.json` at the theme's root to use the same checks
locally and in CI:

```json
{
  "firefox": ["stable"],
  "variants": "all",
  "baseline": ".fxcss/baseline",
  "out": ".fxcss/checks",
  "strict": true,
  "strict_vars": false,
  "max_changed_percent": 0.1
}
```

Create a baseline explicitly, then compare later runs against it:

```bash
fxcss check --update-baseline
# Edit the theme, then review the combined report.
fxcss check
```

`--update-baseline` accepts new captures only when every configured browser's
audit and capture succeed under your settings. It skips comparison with the
old baseline during that run. Existing baselines are preserved on a failed
check; normal runs never replace them. Review the new captures when accepting
a baseline. Existing directories not created by `check` are not replaced.
Every standard view and selected option must be accounted for in
`capture-coverage.json`: captured, explicitly unsupported, or failed. A missing
view or failed browser state prevents baseline updates, even on the first run.
Baselines made before coverage reports were added must be captured again.

Add installed channels such as `"beta"` or `"nightly"` to the browser list;
each gets a separate baseline. Missing browsers are reported as errors while
the remaining browsers are still checked. Keep baselines for different
operating systems separate. `--firefox beta` overrides the list for one run.

| Setting or option | Behavior |
| --- | --- |
| `strict` / `--strict` | Fail on actionable selector findings; `--no-strict` makes them advisory. |
| `strict_vars` / `--strict-vars` | Also fail on dead custom property overrides and (0.29.0 or later, with `omni.ja`) undefined browser-chrome reads without a fallback; `--no-strict-vars` makes them advisory. |
| `max_changed_percent` / `--max-changed-percent` | Fail when any view exceeds this percentage, or a new view has no baseline. Set the saved value to `null` for advisory pixel differences. Missing baseline views always need attention. Standard views a newer fxcss captures that an older baseline lacks are listed as not compared, never failed; `--update-baseline` adds them. |
| `min_changed_percent` / `--min-changed-percent` | List a view whose change is smaller than this percentage in the report without picturing it or counting it as changed. Must not exceed `max_changed_percent`. |
| `views` / `--views` | Compare only views matching these patterns, such as `["light-*", "variant-*"]` or `--views 'light-*,variant-*'`. Every view is still captured and checked for coverage. A pattern that matches no view is a configuration error. |
| `variants` / `--variants` | Capture `all`, named stylesheets or combinations such as `compact+dark`. Set the saved value to `null` to capture the base theme only. |
| `toolbar` / `--toolbar` | Apply a toolbar arrangement to the toolbar capture. |
| `baseline`, `out` | Paths relative to the theme root; absolute paths also work. `baseline: null` runs audits and captures without visual comparison. |
| `--config FILE` | Read a different JSON settings file. Command-line options override saved values. |

Exit codes are **0** for completed checks within the configured policy,
**1** for findings, and **2** for interruption or configuration, browser,
capture or comparison errors. A configured baseline that is missing is an
error, not an unchanged result. Invalid settings fail before Firefox is started.

For a custom GitHub workflow with Firefox and a display already available,
run `fxcss check` and upload `.fxcss/checks/` even when the check fails. Keep the
baseline available in the checkout or download it before checking; update it
explicitly when accepting a theme change. Use `--firefox "$FIREFOX_BIN"` when a
runner installs Firefox outside the usual locations. Add generated check reports to your
theme repository's `.gitignore` if you do not intend to commit them.

### fxcss shot

```bash
fxcss shot --out shots/before
```

Captures the standard set of views as PNGs: browser window, focused address bar,
find bar and the window-modal dialog in light and dark, then playing and muted
audio tab indicators, container tabs, an overflowing tab strip, a private window,
compact density, the sidebar, right-to-left chrome, and customize mode. It also
captures the surfaces no window view shows, in light and dark: hovered toolbar
buttons, the search engine button and its menu, the app menu, extensions and
account panels, Settings, the Add-ons Manager, the window without focus, and
the address bar's results. Sidebars, Customize mode and vertical tabs are
captured in both light and dark.

Audio views set Firefox's playing and muted tab attributes directly. They test
the appearance of those indicators without requiring a sound device or playing
a tone. CI also verifies that CSS targeting each state changes its screenshot.

The dialog view is the quit-confirmation prompt (commonDialog), opened for
real. It is its own chrome document, painted from different rules than the
window around it, which is why themes break it without noticing — a dark theme
whose dialog body renders white shows up here and nowhere else.

The captures land **flat** in `--out`, one file per view (`shots/before/light-01-window.png`);
`--url` captures go to `<out>/live/`, named after the URL without its scheme,
`www.`, query or fragment; URLs that differ only in those parts are numbered in
the order given (`example-com`, `example-com-2`) rather than overwriting each
other. This is the directory to publish from if you want plain screenshots —
`fxcss compare` writes a different shape, below.

```bash
fxcss shot --out shots --variants all
fxcss shot --out shots --with theme-nord --views 'light-*,dark-*'
```

`--with` (0.29.0 or later) enables one or more optional stylesheets for the
entire capture session, honouring reachable native `@import` slots for both
`userChrome.css` and `userContent.css` in the same cascade order as
`fxcss install`.

`--views` (0.29.0 or later) captures only matching views, skipping unselected
dedicated sessions and replacing only matching PNGs in `--out`. A fresh
`--views` directory is a partial capture rather than a full `check` baseline;
refreshing selected views into an existing compatible capture preserves the
unselected coverage.

`--variants` also captures one view per optional stylesheet the theme
ships (`custom/`, `optional/`, `variants/`…), each loaded on its own and removed
again — so `tabs-swapclose` or `compact-tabs` are checked by CI without a
separate install. Name specific ones (`--variants a,b`) or take them all.
Names are the filename lower-cased with punctuation folded to `-`. Two sheets
with the same name in different folders are told apart by folder
(`custom-tabs`, `optional-tabs`); two in one folder that differ only in case
or punctuation are reported as an error, since nothing distinguishes them.

Adding `optional/tabs.css` alongside an existing `custom/tabs.css` renames
the existing `tabs` variant to `custom-tabs` and names the new one
`optional-tabs`. Update explicit `--variants` selections and `--views`
filters accordingly. Existing baselines retain `variant-tabs`, so checks
report that view as missing until you review the renamed captures and
refresh the baseline with `--update-baseline`.

#### Browser states it captures

`fxcss shot` renders a standard set of views, so a change is judged against the
states people actually use rather than one idle window: light and dark, the
focused address bar, find bar, modal dialog, audio and muted tabs, container
tabs, an overflowing tab strip, a private window, compact density,
right-to-left chrome, Customize mode, Settings and the Add-ons Manager — and
three that a theme is most likely to have never been tested in:

- **Sidebar — bookmarks and history.** Both panels, with their trees expanded,
  because a fresh profile shows them collapsed and a collapsed panel has almost
  nothing in it to style. History is grouped by site rather than by day: a day
  heading prints the date, so the view would differ from its baseline on every
  later day.
- **Vertical tabs.** Firefox 133+ does not restyle the tab strip here, it
  *moves* it: `#tabbrowser-tabs` leaves `#TabsToolbar` for `#vertical-tabs`, so
  every `#TabsToolbar > …` rule a theme owns silently stops matching while its
  unscoped `.tabbrowser-tab` rules keep applying horizontal geometry to a
  vertical column. Older builds without vertical tabs skip the view.
- **Customised toolbar.** The nav bar with widgets moved into it — by default
  including the new tab button, which is the rearrangement plenty of theme
  READMEs ask users to make by hand and which nothing could test until now.

Set your own arrangement with `--toolbar`, on `shot`, `watch` or `try`:

```bash
fxcss watch --toolbar "new-tab-button>nav-bar, -downloads-button"
fxcss shot  --toolbar "home-button>nav-bar@0" --out shots/
```

`widget>area` moves a widget (optionally `@position`), `-widget` removes one.
Areas are `nav-bar`, `TabsToolbar`, `PersonalToolbar`, `vertical-tabs`,
`unified-extensions-area` and `widget-overflow-fixed-list`. A widget id Firefox
does not recognise is reported
rather than ignored — Firefox itself accepts any string and then quietly
renders nothing.

Some states depend on the Firefox build; unavailable states are reported and
skipped rather than treated as captured.

#### Surfaces outside the window

Each of these views is cropped to its own surface, so a change elsewhere — a
restyled tab strip, say — leaves it alone:

| View | Category | What it shows |
| --- | --- | --- |
| `*-05-toolbar-hover` | Toolbars | The toolbars with each toolbar button held in its `:hover` state |
| `*-06-search-engine` | Address bar | The focused address bar with the pointer on the search engine button |
| `*-07-search-menu` | Address bar | The search engine button's menu, open |
| `*-08-app-menu` | Panels | The app menu |
| `*-09-extensions-panel` | Panels | The extensions panel |
| `*-10-account-panel` | Panels | The account panel |
| `*-11-settings` | Settings | `about:preferences`, styled by `userContent.css` |
| `*-14-addons` | Settings | `about:addons` (Add-ons Manager), styled by `userContent.css` |

Panels are separate OS windows that Marionette cannot see, so these four are
taken with a screen capture of the panel's area. That briefly brings the
capture Firefox to the front. The capture is first checked against Marionette's
own image of the window. A check that shows something else, such as a window
that came to the front at that moment, is made again with Firefox brought to
the front first, three times in all. When Pillow is not installed (for example,
under `--no-deps`), when the screen cannot be captured at all (no
screen-recording permission on macOS, a Wayland session), or when it still does
not show Firefox after the third check, the panel views are reported as
unsupported with that reason rather than captured wrong. The command still
succeeds, so
look for `unsupported` in its output. The line printed just before the panel
views says what the check found, and it is a `warning:` when the cause may only
have been a window that stayed in front. A Firefox without the search engine
button skips its two views the same way.

These views run in a browser session of their own, so the pointer and hover
locks they use never reach the window views. Its window is up to 1280×900 and
never larger than the screen, so an open panel lies wholly over Firefox: its
translucent edges and rounded corners show the browser, not your desktop.
Anything the system draws on top during the capture is photographed too, so a
notification that pops up over a panel appears in that view; rerun if one did.

Firefox closes a panel when another application comes to the front, and a
window that comes in front of Firefox hides one that stays open, so leave the
machine alone while these views are taken. Each panel capture checks that the
panel is still open and that the screen still shows Firefox's navigation bar.
When either is not so the panel is opened again, three times in all. If that
does not work the view is recorded as failed, the rest of the run carries on,
and the command ends with one line naming the view and a non-zero exit status,
so `fxcss check` cannot pass without it. Run the capture again. Something that
covers a panel and leaves the navigation bar clear is not noticed.

#### The unfocused window

`*-12-unfocused` is the browser window when another window has focus, in light
and dark. Firefox restyles that window: it fades the title bar, dims toolbar
buttons on macOS, and matches `:-moz-window-inactive`, which themes style too.
Every other view is of a focused window, so a theme whose tab strip turns pale
on losing focus used to compare as unchanged.

Firefox has no switch for this state, so the capture opens a small window of
the same Firefox and gives it focus, then photographs the browser window with
Marionette as usual. It runs in a browser session of its own, so focus that is
slow to come back cannot change another view. A capture is kept only if the
window is still unfocused once it has settled. If it has focus again, focus is
taken away and the view captured again, three times in all. After that the
view is recorded as failed, the rest of the run carries on, and the command
ends with a non-zero exit status, as it does for a panel that would not stay
open.

When another application is in front for the whole run the window is already
unfocused and is captured as it is.

#### The address bar's results

`*-13-urlbar-results` is the address bar with its results dropdown open, in
light and dark: a search row, the Firefox Suggest heading and three bookmark
rows with their links. `*-02-urlbar` has text in the address bar and nothing
under it, so a theme that repainted the dropdown used to compare as unchanged.

The capture types a word into the address bar and waits for Firefox to finish
looking it up. It runs in a browser session of its own, which adds three
bookmarks for that word to find and turns off suggestions from the search
engine, so the rows are the same on every run. Search suggestions are therefore
not in the view.

Firefox closes the dropdown when its window loses focus, and draws the address
bar and the toolbars differently in a window without focus. So a capture is
kept only if, once it has settled, the dropdown still lists those bookmarks,
the window has focus and no row is under the pointer. If not, the window is
given focus and the dropdown opened and captured again, three times in all.
After that the view is recorded as failed, the rest of the run carries on, and
the command ends with a non-zero exit status, as it does for a panel that would
not stay open.

### fxcss compare

```bash
fxcss compare --base shots/before --head shots/after --out diff/
```

Diffs two sets and writes one stacked **before / after / changed-pixels** image
per view that differs. Views that render identically are reported rather than
pictured, so you only look at what actually changed.

`--out` therefore holds comparison images for changed views only, plus a
`summary.json` and a `full/` directory carrying a normalised copy of *every*
head capture, changed or not. So `<out>/full/` is what a preview comment shows
when nothing differs — and `shot`'s own `--out` (flat, no `full/`) is what to
read when you just want the screenshots.

![Before, after and changed-pixels panels for a one-line accent colour change](https://raw.githubusercontent.com/AdamXweb/fxcss/main/docs/compare.png)

<p align="center"><sub>One changed value — the accent colour behind the active tab. The bottom panel
highlights the 0.09% of pixels that moved.</sub></p>

This is what makes it useful in CI: render your theme at the base commit and at
a pull request, and the diff shows a reviewer exactly what the change does. See
[Using it in CI](#using-it-in-ci).

Narrow a comparison to the views you care about, and leave out changes too
small to be worth a picture:

```bash
fxcss compare --base shots/before --head shots/after --out diff/ \
  --views 'light-*,extra-07-many-tabs' --min-changed-percent 0.5
```

`--views` takes comma-separated patterns, with `*` and `?` as wildcards, matched
against capture names. The standard names are `light-` or `dark-` followed by
`01-window`, `02-urlbar`, `03-findbar`, `04-dialog`, `05-toolbar-hover`,
`06-search-engine`, `07-search-menu`, `08-app-menu`, `09-extensions-panel`,
`10-account-panel`, `11-settings`, `12-unfocused`, `13-urlbar-results` or
`14-addons`; `extra-04-audio`,
`extra-05-muted`, `extra-06-containers`, `extra-07-many-tabs`,
`extra-08-private`, `extra-09-compact`, `extra-10-sidebar-bookmarks`,
`extra-11-sidebar-history`, `extra-12-rtl`, `extra-13-customize`,
`extra-14-vertical-tabs`, `extra-15-toolbar`,
`extra-16-sidebar-bookmarks-dark`, `extra-17-sidebar-history-dark`,
`extra-18-customize-dark` and `extra-19-vertical-tabs-dark`; and `variant-<name>` for each
optional stylesheet. A pattern that matches nothing is an error, so a typo
cannot quietly shrink the comparison. Unselected views are left out of
`summary.json` and `full/`.

`--min-changed-percent` treats a view whose changed pixels are below that share
as a small change: `summary.json` lists it under `below_threshold` with its
percentage, but no comparison image is drawn and it does not count towards
`changed_views` or `any_change`. A change of exactly the threshold is pictured.
Changed pixels are counted in the captures' own pixels, not in the scaled-down
pictures, so a one-pixel border still counts at a high device pixel ratio.
Small per-channel color differences and isolated antialiasing shifts between
unchanged surrounding colors are ignored as rendering noise. An area that
changed color evenly is not noise and still counts, so a toolbar made slightly
lighter is reported even though none of its pixels moved far. That needs an
area at least five pixels across whose pixels all moved by three or more
levels, by amounts no more than one level apart. A faint change to a thin
line, or one whose amount varies from pixel to pixel as it does over a
texture, is still treated as noise.

#### Distinct changes

One change usually shows in many views: a restyled tab strip is in nearly every
window capture, in every palette. So `compare` also groups what changed into
**distinct changes**. Within a view, changed regions in the same part of the
UI (the tab strip, the page, one panel) are one change. Across views, a region
is the same change when its changed pixels coincide with one already seen, or
when it is the same move: a toolbar 1px taller pushes the page down in every
view, which as pixels is different text edges in each, but is recognised as
"moved down 1px" and grouped whatever page the view shows. Each distinct change
is drawn once, as `change-NN.png`, cropped to the change from the
full-resolution captures, and `summary.json` lists it under `changes` with the
views it appears in.

Every change is placed in an area of the UI: Window, Tabs, Toolbars, Address
bar, Find bar, Sidebar, Content, Dialogs, Panels, Settings or Optional
stylesheets. For window views the place comes from where Firefox's own
landmarks were when the capture was taken (recorded in `layout.json` next to
the screenshots), so a tab strip change reads as Tabs whichever view it was
found in. Cropped surface views take their own category. Colour is ignored when
grouping, so the same rule rendering in each palette's colours is one change;
every view keeps its own comparison image, linked from the change.

A successful comparison reports differences; changed pixels alone do not make
`compare` fail. Review the images to decide whether a change is intended. If
your project needs a pass/fail threshold, use `fxcss check` or a custom check
using `summary.json`. Added and missing views are reported as changes. Missing,
empty or unreadable screenshot inputs return an error. Reusing an output
directory clears the previous report's generated images so stale comparisons
do not survive into a new result.

## Tracking Firefox compatibility

Firefox changes can leave a theme partly unstyled even when its CSS still
loads. These tools help you inspect the browser you have and prepare for the
builds your users will get next.

| Tool | What it tells you |
| --- | --- |
| `snapshot` | Which browser UI IDs and classes were observed in a Firefox build; saves a JSON baseline. |
| `changelog` | Which names changed between that baseline and another build, and which removals the theme uses. |
| `audit` | Which selectors and custom properties need attention in the selected Firefox, with suggested fixes. |
| `support` | Which Firefox releases a theme change still works on: whether merging it drops styling for older releases. |

A snapshot records structure; `shot` records appearance. Neither is a profile
backup. Use audits and visual comparisons together: a selector can still
exist while its layout looks wrong.

### Testing against Nightly, Developer Edition, ESR — or a fork

Every command that opens a browser takes a channel name as well as a path:

```bash
fxcss watch --firefox nightly
fxcss audit --firefox dev          # what will break before it ships
fxcss shot  --firefox esr --out shots/esr
```

Recognised names: `stable`, `beta`, `dev`, `nightly`, `esr`, and the Gecko
forks theme users actually run — `librewolf`, `floorp`, `waterfox`, `zen`.
They resolve against what is installed in the usual places; a build kept
somewhere unusual can be added with `FXCSS_FIREFOX_ROOTS=/path/to/dir`.

With **several builds installed and no `--firefox` given**, interactive
commands show a picker — press Enter for stable, or a number for another
build. CI and scripts are never prompted: non-interactive runs keep the old
behaviour exactly.

These names select browsers already installed on your machine. The local
commands do not install or update Firefox.

### fxcss snapshot

```bash
fxcss snapshot --firefox stable --out .fxcss/firefox-baseline.json
```

Saves the UI IDs and classes observed in the collected browser states, along
with the Firefox version, build ID and operating system. Keep this JSON file
with your theme to compare later, without keeping the old browser installed:

```bash
fxcss changelog --baseline .fxcss/firefox-baseline.json --firefox beta
```

The snapshot covers the states fxcss collected; it is not a full DOM archive
or a guarantee that every Firefox UI element was observed.

### fxcss changelog

```bash
fxcss changelog --against /path/to/old/firefox --firefox /path/to/new/firefox
```

**What actually changed between two Firefox releases.** Compares the chrome IDs
and classes collected from both builds and tells you which of the removals your
theme depends on:

```
  Firefox 140.13.0 → 153.0.3
    52 chrome names gone, 221 new

  2 of them are used by this theme:
    #urlbar-background          chrome/parts/headerbar-urlbar.css:52
    #urlbar-go-button           chrome/parts/buttons-fixes.css:202
```

Point it at an ESR build and current release to see what a year of Firefox did
to your theme, or at a Beta to find out what is about to break before your users
do. `--show-all` lists every name that changed, not just the ones you use.

`--against` supplies the older baseline; `--firefox` supplies the newer target.
Use `--baseline` with a [saved snapshot](#fxcss-snapshot) when the old build is
no longer installed. Run `fxcss audit --firefox beta` to investigate findings
against a selected channel.

### fxcss support

```bash
fxcss support --base ../theme-before --head . --firefox stable
```

Compares two revisions of a theme and says which Firefox releases the change
still works on. Following a Firefox rename fixes the newest release and
quietly drops that styling everywhere the old name still lives: a pull request
that swaps `#sidebar-box` for `.sidebar-box` because Firefox 158 moved it is
right for 158, and takes the styling away from everyone on 157 and earlier,
ESR included, the moment it merges. Screenshots rendered with the newest
Firefox cannot show that.

```text
> [!WARNING]
> **Merging this drops styling for Firefox 157 and earlier, ESR 153 included.**
> It removes rules for `#sidebar-box`, which still match there but no longer
> match in Firefox 158. Keeping the old name next to the new one
> (`#old, .new`) keeps both releases styled.
>
> New rules for `.sidebar-box` only match from Firefox 158; older releases do
> not get them.
```

It looks at what the change removes and adds: selectors, and custom
properties the theme sets. A removed rule that still matched on an older
release is styling those users lose. An added rule that only matches newer
releases is styling they never get. Rules that match on every release, or on
none, are left out, and keeping the old name beside the new one is not a drop.
Rules in optional stylesheets count too. A `<details>` list gives the file and
line of each rule.

`--oldest` sets how far back to look: `esr` (default) for the current ESR, or a
major version such as `140`. The release where a rule starts or stops matching
is found by bisection, and the previous release is always checked, because a
name Firefox has just retired may be younger than the oldest release checked.
When the newest build is a Beta or Nightly, the report also says that merging
before it ships drops the styling for every release user. `--channel` labels
that build, `--json` and `--markdown` write the report to files, and the exit
code is **0** when the check ran and **2** when it could not.

No older Firefox is run. Release builds are downloaded from
archive.mozilla.org as Linux tarballs and only their `omni.ja` archives are
read, for the ids, classes and custom properties the shipped chrome mentions.
Each build becomes a name index of about 120 KB, kept in
`~/.cache/fxcss/firefox-builds` (`--cache` to move it). A change that only edits
declarations downloads nothing beyond the oldest build. One that moves names
downloads a handful the first time, about 10 seconds each, at most
`--max-downloads` (default 8) per run. When that budget runs out the report
gives a range rather than a guess. The current ESR comes from
product-details.mozilla.org.

It compares Linux builds throughout, so a name that only exists in macOS or
Windows markup is never reported, and names inside `:not()`, `:is()` and
attribute selectors are not required: both only ever hide a finding. Names are
read from source, including the ones scripts set with `getElementById`,
`classList` or `setAttribute`. A name a script builds at run time, from a
variable, is the one blind spot, and it can cut either way: a removal can look
like a drop, or an addition look newer than it is. `fxcss audit` against the
live browser settles a doubtful case.

### fxcss audit

```bash
fxcss audit
fxcss audit --patch fix.diff     # write the confident fixes as a patch
fxcss audit --strict             # exit non-zero if a selector needs attention
fxcss audit --strict-vars        # …or if a custom property override is dead or read is undefined
```

**Upgrading a theme after Firefox moved on.** `inspect` answers the question one
selector at a time; `audit` does the whole theme at once. It walks every id and
class your CSS mentions, resolves each against a running Firefox, and shows what
to change — with the real line from your file and the replacement applied:

```
  ✗ 14 selectors need attention

  ✗ RENAMED       #urlbar-background → .urlbar-background
                  same name, now a class rather than an id
                  chrome/parts/headerbar-urlbar.css:52
                  - #urlbar-background {
                  + .urlbar-background {

  ! SIMILAR       #appMenu-fullscreen-button → #appMenu-fullscreen-button2  a guess, not applied
                  no exact match; closest live name is #appMenu-fullscreen-button2
                  #appMenu-fullscreen-button2 belongs to browser.xhtml
                  check what reads that name before using it: a close
                  spelling can belong to an unrelated element
                  chrome/parts/icons.css:198
                    #appMenu-fullscreen-button {
```

These examples come from findings in a long-running theme. The
`…-button2` pattern is how Firefox has been versioning app-menu controls, and it
breaks menu styling silently.

Findings are grouped as follows:

| | meaning |
| --- | --- |
| **RENAMED** | The same name exists, but as a class instead of an id, or the reverse. The suggestion is exact. |
| **SIMILAR** | No exact counterpart, but a close name exists. Usually a Firefox suffix change, or a typo in your CSS. |
| *other-document* | Reached only from `userContent.css` or scoped to web/extension documents; reported separately rather than as browser-window breakage. |
| *offscreen* | Not in any state the live audit produced, but present in the markup this Firefox ships — a dialog, another platform's chrome. Healthy, and the report says which file carries it. |
| *unresolved* | Nothing close. Listed separately with `--all` (as "not counted" / "never seen") and **not** counted as a problem — normally an element that only appears in a state fxcss cannot reach, not one that was removed. |

That last distinction is the point. Reporting every unmatched selector as broken
would be noise; a theme legitimately styles things that only exist in private
windows, on other platforms, or inside popups.

Suggestions are inferred from the live browser, not from a hardcoded list of
Firefox versions, so they keep working for releases that came out after this
tool did.

`--patch` writes a unified diff of the **RENAMED** findings only — the ones where
the replacement is certain. If a replacement would repeat another selector in
the same rule, that occurrence is left out of the patch and the report asks
you to remove the redundant selector manually. Other safe occurrences are
still patched. Review the diff, then `git apply`. SIMILAR findings are
deliberately excluded: they are usually right, but "usually" is not good enough
to rewrite your CSS unattended.

#### Custom properties die differently

A selector that stops matching is only half of how a theme goes stale. The
other half is a custom property Firefox stops *reading*: the override keeps
parsing, keeps resolving, and paints nothing — `--in-content-page-background`
did exactly that, and a theme's dialog body silently rendered white under its
dark palettes for months.

When fxcss can find this Firefox's `omni.ja` archives (it can, for every
packaged build), the audit reads the shipped chrome directly and separates
three cases a live probe cannot tell apart:

- **set and read by Firefox** — a working override, counted quietly;
- **NEVER READ** — this Firefox still declares the name but no rule or
  script consumes it any more, so the override changes nothing;
- **DEFINED ONLY** — the shipped chrome neither declares nor reads the name,
  with the closest consumed name suggested when there is one
  (`--panel-background` → `--panel-background-color`).

On both the `omni.ja` and live-probe paths, a `var()` read that neither the
theme nor Firefox provides is reported as **UNDEFINED** (without a usable
fallback, the declaration becomes invalid at computed-value time). Fallback-only
chains such as `var(--known-primary, var(--old-name))` are skipped when the
primary is defined by the theme or declared by Firefox.

DevTools is counted separately, because it trails the browser's renames.
Firefox 158's toolbar reads `--toolbarbutton-background-color-hover`, while
DevTools still reads the old `--toolbarbutton-hover-background`. DevTools'
stylesheets count as reading a name only when your theme sets it inside
`@-moz-document url-prefix("chrome://devtools/")`, the usual way to restyle
DevTools from `userChrome.css`. When nothing but DevTools still uses a name
your theme sets elsewhere, the audit lists it under **DEVTOOLS ONLY** with the
browser's new name. It does this even when the theme reads the name itself.

Reading the shipped sources also covers documents the live audit cannot open,
such as dialogs and in-content pages. It also replaces the second, unthemed
Firefox launch the probe needed. A custom property the theme reads but Firefox
no longer provides gets the provided name it was renamed to, when the words
match (`--toolbarbutton-inner-padding` → `--toolbarbutton-padding-inner`).

A name you keep deliberately — for an ESR that still reads it, say — gets an
inline pragma rather than a CI flag nobody finds later:

```css
--in-content-page-background: var(--gnome-menu-background) !important; /* fxcss-keep: ESR 140 reads it */
color: var(--optional-hook); /* fxcss-keep: set by an optional stylesheet */
```

`--strict-vars` turns dead, stale and DevTools-only overrides — and, with
`omni.ja`, **UNDEFINED** browser-chrome reads without a fallback (0.29.0 or
later) — into a non-zero exit for CI. Reads with a fallback such as
`var(--user-hook, 4px)`, web-domain / `userContent.css`-only reads, and
`/* fxcss-keep */` lines remain exempt.

#### Unused and unreachable code

`audit` also reports housekeeping, in its own section, separate from breakage.
It reads the theme through the same stylesheet inventory `install` and
`upgrade` use: quoted and unquoted `@import url(…)` forms, escaped paths,
imports behind `-moz-pref()` or media conditions, and the user hooks a theme
imports without shipping (`customChrome.css`, FlexFox's
`uc-user-settings.css`). Sheets reached only from `userContent.css` style web
and extension pages, and their selectors are reported as *other-document*
rather than as browser-window breakage. When an entry sheet is missing or a
required import resolves to nothing, the section opens with **INCOMPLETE** and
the reasons, instead of reading as a clean bill of health.

- **NOT IMPORTED** — files under `chrome/` unreachable by following `@import`
  from `userChrome.css` or `userContent.css`. Sheets in a `custom/`,
  `optional/`, `options/`, `extras/`, `tweaks/`, `variants/` or `presets/`
  folder are excluded — being opt-in is the point of those — and so are
  conditional imports that are merely switched off.
- **Unused overrides** — **NEVER READ**, **DEFINED ONLY** or **DEVTOOLS ONLY**
  (without `omni.ja`, only theme-defined names an unthemed Firefox does not
  resolve).

The audit reads Firefox's shipped sources where available. Otherwise it uses
a second, unthemed browser to distinguish theme-defined properties from those
Firefox provides.

Pass `--no-unused` to skip the section. Use `--strict` to fail on actionable
selector findings and `--strict-vars` for dead overrides and undefined chrome
reads; unreachable stylesheets remain advisory.

## GitHub Actions workflows

Give reviewers images of a proposed change, check upcoming Firefox builds and
keep published screenshots current. Generate the workflows from your theme's
root, then commit them to its GitHub repository.

### fxcss init

```bash
fxcss init                               # PR previews
fxcss init --watch                       # also check Firefox weekly
fxcss init --showcase --previews          # also publish screenshots
fxcss init --watch --showcase --previews  # generate all six workflow files
```

`init` writes to `.github/workflows/` **at the repository root** — found with
`git rev-parse --show-toplevel` from the theme folder — and points every
command in them at the theme's folder when that is not the root
(`fxcss shot --theme 'head/firefox'`). A repository that holds several themes
needs `--subpath` to say which. Flat and nested layouts both generate previews
for all repository changes, including dependencies outside the theme folder.
Named editions and themes that need `--entry` are refused, because the
generated workflows cannot select them yet; lay the theme out as
`chrome/userChrome.css` to use the workflows.
Existing files are preserved unless you pass `--force`; review regenerated
files before committing, especially if you have customised them. Generation
pins the installed fxcss version. These layout, trigger and patch-mapping
changes need fxcss **0.26.0 or later**.
To try an fxcss commit that is not released yet, use
`fxcss init --toolkit-ref <full-40-character-fxcss-commit-SHA>`: the generated
workflows then install that commit directly instead of a PyPI version. `init`
says so when the copy you are running did not come from PyPI, since a pin to
an unpublished version cannot install. The preview
publisher validates variant filenames and PNG headers, including options added
by later PRs. Updating fxcss locally does not update workflows already in a
repository.

Audit patches for flat and nested themes address their original files relative
to the Git root, so the watch workflow can apply them there. Packaged ZIPs and
assembled editions have no direct source mapping: patch generation refuses
those layouts; audit the unpacked source folder to prepare a patch instead.

| Feature | Enable with | When it runs | What readers see |
| --- | --- | --- | --- |
| PR previews | `init` | All pull request changes; macOS, Windows and Linux. | A comment that opens with the Firefox support result, then shows each distinct change once with before/after views and highlighted differences, including optional stylesheets. |
| Firefox watch | `init --watch` | Weekly on Mondays, or manually; Release, Beta and Nightly on macOS. | Fix PRs or issues for actionable selector findings, plus a separate issue if screenshot capture fails. |
| README previews | `init --previews` | All repository changes on `main`/`master`, or manually; macOS. | Refreshed standard and variant screenshots plus cropped option comparisons on the `previews` branch. |
| Release showcase | `init --showcase` | A release is published, or manually; macOS. | Light/dark screenshots against live websites on the `showcase` branch. |

The workflows download Firefox on their runners. Generated PR and README
previews run for all repository changes, without path filters: imported CSS,
images, fonts and other dependencies can live anywhere in a theme repository.
This deliberately includes documentation-only edits so dependency-only changes
outside standard folders cannot silently skip previews.
Re-run generation and review the changes to update the pinned fxcss version
or adopt improvements to the workflow templates; see
[Updating generated workflows](#updating-generated-workflows). New variants are
included automatically unless `FXCSS_VARIANTS` names specific stylesheets.

### Pull request previews

The default setup writes three cooperating workflows:

1. **Render:** capture the base and proposed theme revisions in the current
   Firefox release on each operating system, compare them and upload the
   images. Matching base captures are cached for later pushes to the same PR.
2. **Publish:** validate the artifacts, publish images to `ci-previews`, and
   create or update the preview comment. Unchanged views remain available as
   full screenshots.
3. **Clean up:** remove published images for closed PRs on pushes to `main` or
   `master` (add your default branch if it differs) and on a weekly schedule
   for PRs closed without merging.

Preview comments start once the workflows are on the default branch.
First-time contributor runs may need GitHub's approval step. Rendering PR
content uses read-only permissions; the separate publisher can post comments
but does not execute PR code.

The preview shows what changed, leaving the reviewer to decide whether it is
correct. It does not reject a PR simply because the screenshots differ.

#### What the comment shows

The comment opens with the Firefox support result, when
[that check is enabled](#choosing-what-the-preview-shows). It then groups the
[distinct changes](#distinct-changes) by area of the UI and pictures each once,
from the first platform that has it. The same change on another platform is
folded under it, with each platform's views listed and linked to their full
before-and-after; a change only one platform shows is labelled as such. A tab
strip restyle that touches every view therefore reads as one picture under Tabs
rather than one per view per platform.

Below the changes, each platform has a section for anything that needs a closer
look:

- Views that exist only in the pull request, such as a newly added optional
  stylesheet, are shown as new.
- Views missing from the pull request's captures are flagged, so a reviewer can
  check whether the view was removed or could not be captured.
- Views a runner could not capture are listed as not compared.
- Screenshots or change records that fail the publisher's validation are
  counted as unreviewed, with a prompt to check the workflow artifacts before
  approving.

A comment too long for GitHub lists its views without links; every comparison
is still in the workflow run's artifacts for 14 days.

The comment is published only when the render job succeeds on all three
platforms. If one fails, the pull request keeps any earlier comment. Re-running
the failed job or pushing a fix publishes as usual. To publish what the other
platforms produced for the pull request's latest commit, start the publish
workflow by hand with the ID from that render run's URL:

```bash
gh workflow run pr-preview-publish.yml -f run_id=<run-id>
```

That comment covers only the platforms that finished, and has no Firefox
support result if the Linux job was the one that failed.

#### Choosing what the preview shows

Four settings at the top of `pr-preview.yml` control what is captured and
what appears in the comment:

```yaml
env:
  FXCSS_VARIANTS: 'compact,tabs-swapclose'      # 'all' (default), '' for none
  FXCSS_VIEWS: 'light-*,extra-07-many-tabs'     # '' (default) shows every view
  FXCSS_MIN_CHANGED_PERCENT: '0.5'              # '0' (default) pictures every change
  FXCSS_OLDEST_FIREFOX: 'esr'                   # 'esr' (default), '140', or '' to skip
```

- `FXCSS_VARIANTS` chooses which optional stylesheets are captured, which also
  shortens the run. Join names with `+` (`compact+dark`) to capture them
  together. Named stylesheets must exist in both the base branch and the pull
  request; `all` adapts as sheets are added.
- `FXCSS_VIEWS` chooses which views are compared and shown, using the
  [`compare --views`](#fxcss-compare) patterns. Every standard view is still
  captured. The comment notes that a selection is in effect. A pattern that
  matches none of a runner's captures fails that platform's render job, so a
  pattern naming only panel views can fail where a runner cannot capture them.
- `FXCSS_MIN_CHANGED_PERCENT` leaves out the image for a view where less than
  that share of pixels changed. The comment still lists each such view with its
  percentage, so a small change is never reported as no change.
- `FXCSS_OLDEST_FIREFOX` is the oldest Firefox the theme supports. Unless it
  is empty, each comment opens with the [`fxcss support`](#fxcss-support)
  result for it: a warning when merging drops styling for an older release
  ("Firefox 157 and earlier, ESR 153 included"), a note when new rules only
  match newer releases, or one line saying support is unchanged. The Linux job
  runs the check, caches build indexes between runs, and never fails the
  preview over it; if it cannot run, the comment says so. `firefox-watch.yml`
  has its own copy of this setting, so change both if you edit them by hand.

Set them when generating the workflows, or edit the file directly:

```bash
fxcss init --variants compact --views 'light-*,variant-*' --min-changed-percent 0.5 \
  --oldest-firefox 140
```

Settings are validated against the theme before anything is written.

#### Updating generated workflows

Workflows keep the fxcss version and templates they were generated with. A
repository set up with fxcss 0.24 or earlier therefore has none of the settings
above, none of the [surfaces outside the window](#surfaces-outside-the-window)
and no grouping in its comment until it regenerates them. Upgrade fxcss first,
because generation pins the installed version, then run:

```bash
fxcss init --force --watch --showcase --previews --oldest-firefox 140
```

`--force` replaces only the workflows the command asks for, so name each one
you use. A workflow left out keeps its old fxcss pin and template, along with
its own copy of `FXCSS_OLDEST_FIREFOX`. Every setting you do not pass returns
to its default, including values you edited in the file by hand, so repeat them
on the command line.

The comment wording comes from `pr-preview-publish.yml`, and the publisher
always runs from the default branch, so merge the regenerated files there
before expecting the new comment. Repositories generated before fxcss 0.29.0
also carry a `pull_request_target` copy of `pr-preview-cleanup.yml`, which
GitHub blocks by default on public repositories; regenerating with `--force` in
0.29.0 or later (repeating any custom `--variants`, `--views`,
`--min-changed-percent` or `--oldest-firefox` flags) switches cleanup to `push`
on `main`/`master` + weekly `schedule`.

### Watching Firefox for breakage

The weekly watch checks two things independently:

- **Theme selectors:** run an audit against each channel. If exact ID/class
  replacements can be patched, open a PR with those fixes and the full report.
  Otherwise, actionable findings open or update an issue for that channel.
- **Screenshot capture:** run the standard capture to detect Firefox changes
  that stop previews from rendering at all. Failures get a separate issue.

Issues close when the associated check is healthy again. Proposed fixes still
need review and merging. Automatic fix pull requests require enabling
**Settings → Actions → General → Allow GitHub Actions to create and approve
pull requests**. Because GitHub does not trigger `pull_request` workflows from
a `GITHUB_TOKEN`-created PR, close and reopen the PR (or push a commit) to run
`pr-preview.yml` on it. The default audit uses `--strict --no-unused`, so
custom-property failure checks are not enabled in this workflow.

A fix pull request opens with the [`fxcss support`](#fxcss-support) result for
the fix, back to `FXCSS_OLDEST_FIREFOX` at the top of `firefox-watch.yml`. A
rename that Firefox 158 needs usually drops the styling on 157 and earlier, and
a fix opened from Beta or Nightly drops it for every release user until that
version ships. The pull request says which before anyone merges. Keep the old
name beside the new one to support both.

The generated watch does not save structural snapshots or compare screenshots
across Firefox releases. To add that history, compose `snapshot`, `changelog`,
`shot` and `compare` in a custom workflow.

### Keeping README and release images current

Embed the generated image links in your README once; subsequent workflow runs
refresh the images behind those links. The workflows do not edit the README's
text.

- **README previews** publish the current standard views, individual optional
  stylesheet captures and cropped option comparisons to `previews`, replacing
  the previous images.
- **Release showcase** publishes live-website captures under
  `showcase/screenshots/`, with URLs printed in the workflow summary.

### Using it in CI

For a custom workflow, the core capture-and-compare steps are:

```yaml
- run: pip install "fxcss[images]==0.28.0"
- run: fxcss shot --theme base --out shots/base
- run: fxcss shot --theme head --out shots/head
- run: fxcss compare --base shots/base --head shots/head --out out/ --platform ${{ runner.os }}
```

These steps assume the two theme revisions are checked out, Firefox is
installed and a display is available. Browser chrome requires a rendered
window: macOS and Windows runners have a display; Linux needs Xvfb. Firefox's
headless mode does not render the browser chrome.

Start with `fxcss init` for the complete setup. The
[workflow examples](examples/README.md) explain the generated files. If your
project needs a visual pass/fail policy, read `compare`'s `summary.json` and
apply its chosen threshold.

[![theme previews by fxcss](https://img.shields.io/badge/theme%20previews-fxcss-ff7139)](https://github.com/AdamXweb/fxcss)

## Documenting and showcasing themes

Help users see what they are choosing. Generate images of install options,
explore the UI parts a theme can style, or capture the theme against websites
for a README or release announcement.

### fxcss tweaks

```bash
fxcss tweaks
fxcss tweaks --combo compact-tabs+tabs-swapclose
fxcss tweaks --dark --out docs/tweaks-dark
```

**Document your install options with screenshots.** Themes describe their
optional stylesheets in prose — accordions of flags, `install.sh -c -n -s`
incantations — and a user assembles their preferred setup in their head. This
renders the answer instead: the base theme, every optional stylesheet, and any
combination you bless with `--combo`, each with a labelled **before/after crop
of the region it actually changes** and how much of the chrome it touches.

A `--combo` is also judged against its own parts: if `a+b` renders
pixel-identically to `b` alone, then `a` did nothing in that combination, and
TWEAKS.md says so rather than presenting the pair as a real option. That is
the check the static conflict analysis in `install` cannot make — two sheets
can fight over the same pixels through entirely different rules — and the
rendered images settle it as a fact rather than a judgement.

The crop is built from the changed pixels, so it needs no per-option
configuration and cannot drift when Firefox moves something. It centres on the
busiest *cluster* of changes rather than the bounding box of all of them,
which is what makes the common cases readable: swapping the tab close button
changes every tab, and a crop of all of them is the tab strip again, shrunk
until nothing is visible. One tab, magnified, shows the option. Panels scale up
as well as down for the same reason — a correctly cropped 16px button is still
a 16px button.

The output is a folder of PNGs plus `TWEAKS.md` (default `docs/tweaks`,
override with `--out`), written to be committed:
relative links, and a `<details>` accordion per option so a long list stays
scannable on GitHub. Pass `--dark` to render the tweaks in dark mode. If your
README documents installer flags, they are parsed and included as a table.

A tweak that changes nothing in the captured state is reported as exactly that — *"changes nothing on
current Firefox, possibly stale"*. Optional sheets rot at least as fast as
selectors do, and nobody notices because nobody has them enabled.

### fxcss catalogue

```bash
fxcss catalogue --open
```

Builds an HTML directory of the UI parts a theme can target. For each one: a
cropped screenshot of the real element in light and dark, its selector, the
styles in effect, and every rule in your theme that targets it. Plus an
annotated overview screenshot with each part numbered.

![The generated catalogue page, with a numbered overview and per-element cards](https://raw.githubusercontent.com/AdamXweb/fxcss/main/docs/catalogue.png)

Everything is measured from a running browser rather than hardcoded, so it stays
honest as Firefox changes — an element that no longer exists is reported as
missing rather than quietly documented.

Add `--self-contained` to also get a single `catalogue.html` with the images
inlined, for attaching to an issue.

### Against real websites

```bash
fxcss shot --out shots --url https://github.com/AdamXweb/WhiteSurFirefoxThemeMacOS
fxcss shot --out shots --only-live --url https://example.com --url https://news.ycombinator.com
```

Captures the theme against live sites, light and dark, for showing it off —
README screenshots, release notes, an issue thread.

These land in `<out>/live/` and are **never part of a comparison**. That is the
whole point of keeping them separate: someone else's page can change its
content, title or favicon between two runs, and a theme pull request should not
be blamed for it. `compare` only looks at PNGs at the top level, so they are
excluded by construction rather than by a rule someone has to remember.

Generate the [release showcase workflow](#keeping-readme-and-release-images-current)
with `fxcss init --showcase` to refresh these images when a release is published.

## Troubleshooting and configuration

Start with `doctor` when a browser or theme does not behave as expected. This
section also covers installation alternatives, shell completion and the limits
of browser chrome capture.

### fxcss doctor

```bash
fxcss doctor
```

Reports your Firefox version, whether `userChrome.css` is enabled, whether
context menus are themeable on your platform, how many stylesheets your theme
has — and **every Gecko build installed on the machine**, with versions. Start
here if something isn't behaving. Run outside a theme folder, it reports on
Firefox alone, so it also works as a first check straight after installing
fxcss.

### Requirements

- Python 3.9+
- Firefox (any recent release; the toolkit finds it automatically on macOS,
  Windows and Linux, or set `FIREFOX_BIN`)
- Pillow 10.1 or newer, installed automatically. `catalogue`, `compare`,
  `check`, `tweaks`, `upgrade --compare` and `shot`'s four panel screen
  captures use it.

### Installation

fxcss is [on PyPI](https://pypi.org/project/fxcss/). Install it with **pipx**,
which gives it its own environment and puts `fxcss` on your PATH:

```bash
pipx install fxcss
```

No pipx yet? `brew install pipx` (macOS), `sudo apt install pipx` (Debian and
Ubuntu), or `python3 -m pip install --user pipx` elsewhere.

> **Why not plain pip?** On current Homebrew, Debian and Ubuntu Pythons,
> `python3 -m pip install` refuses with `error: externally-managed-environment`
> — that's [PEP 668](https://peps.python.org/pep-0668/) protecting your system
> Python, not fxcss being broken. pipx is the intended answer for installing an
> application. pip still works fine *inside a virtual environment*:
>
> ```bash
> python3 -m venv ~/.venvs/fxcss && ~/.venvs/fxcss/bin/pip install fxcss
> ```

On Linux, Pillow comes prebuilt for x86_64 and aarch64, including musl
distributions such as Alpine. On other CPUs (32-bit x86, RISC-V, ppc64le,
s390x) or glibc older than 2.27, pip compiles it, so install a compiler and the
image headers first. On Debian and Ubuntu:

```bash
sudo apt install gcc libc6-dev python3-dev libjpeg-dev zlib1g-dev libfreetype-dev
```

If Pillow cannot be built, install fxcss without it in a virtual environment.
pipx cannot do this. The image commands will say Pillow is missing, and
everything else works:

```bash
python3 -m venv ~/.venvs/fxcss && ~/.venvs/fxcss/bin/pip install --no-deps fxcss
```

For CI, or anywhere a surprise upgrade would be unwelcome, pin the release —
the [releases page](https://github.com/AdamXweb/fxcss/releases) has the latest.
CI runners' Pythons are not externally managed, so plain pip is fine there:

```bash
pip install "fxcss[images]==0.28.0"
```

Pinned installs keep the `[images]` extra so the same line also brings in Pillow
on older releases. Upgrade an existing pipx installation with
`pipx upgrade fxcss`.

### Reviewing a baseline after upgrading to 0.29

**0.29.0 or later** adds six standard views (`light-14-addons`,
`dark-14-addons`, `extra-16-sidebar-bookmarks-dark`,
`extra-17-sidebar-history-dark`, `extra-18-customize-dark` and
`extra-19-vertical-tabs-dark`), `shot --with` / `--views`, strict undefined-read
checks, macOS app-data isolation, and the `push` + weekly cleanup workflow.
Against an older baseline, `fxcss check` lists the new views as not compared
without failing; review the captures and run `fxcss check --update-baseline` to
add them.

### Reviewing a baseline after upgrading to 0.27

Run `fxcss check` with your existing baseline, using the same operating system
and Firefox build you used to create it. The first comparison can show an
address bar without the automation stripes, a scrollbar that has finished
fading, a History sidebar grouped by site, or a disabled Back button in a
fresh private window. Selected stylesheets and preferences now also apply to
screenshots taken in a separate Firefox session.

Review the changed images and `capture-coverage.json` before running
`fxcss check --update-baseline`. In particular, check the light and dark panel
views. On some wide-gamut displays, a strongly coloured toolbar can make the
screen check report those views as `unsupported`, even when Firefox is in
front. Keep your existing baseline if it contains panel views you still need.

### Upgrading to 0.22

The new `check` command requires baselines with a complete capture coverage
report. To start using it with an older collection of screenshots, choose a
fresh baseline directory, then review the new images:

```bash
fxcss check --baseline .fxcss/baseline-0.22 --update-baseline
```

Save that path as `baseline` in `.fxcss.json` for subsequent checks. Existing
directories not managed by `check` are preserved. Missing views and failed
browser states prevent a baseline update. You can still use `compare` directly
with older screenshots.

Theme repositories keep their generated workflows and pinned fxcss version
until you update those files. To pick up the capture fixes and workflow
improvements, [regenerate the workflows](#github-actions-workflows) with
your existing options and review the changes before committing them. The
generator skips existing files unless you pass `--force`; preserve any custom
workflow edits when reviewing the regenerated files.

### fxcss completions

```bash
eval "$(fxcss completions bash)"     # add to ~/.bashrc
eval "$(fxcss completions zsh)"      # add to ~/.zshrc
fxcss completions fish | source      # add to config.fish
```

Tab-completes subcommands, the flags each one takes, `--firefox` channel names
— and, reading the theme in front of it, the names of its optional stylesheets:

```console
$ fxcss install ~/src/whitesur --with theme-mat<TAB>
theme-material-ocean  theme-material-palenight
```

Comma-separated lists complete element by element, and values already chosen
are not offered twice. The candidates are read off the real argument parser, so
a command or flag becomes completable the moment it exists rather than when
someone remembers to update a shell script. Completion never touches the
network: sheet names for a remote `owner/repo` are not known locally, and a Tab
that pauses to talk to GitHub would be worse than no completion at all — the
picker during `install` covers that case instead.

### Context menus are native on macOS

Firefox sets `widget.macos.native-context-menus` to `true` by default, which
means **macOS draws right-click menus itself and CSS cannot style them at all**.
`menupopup` and `menuitem` rules have no effect there. They do apply on Windows
and Linux.

`fxcss doctor` reports the setting for your platform, and
`fxcss watch --native-menus=false` switches Firefox to XUL menus so you can work
on that styling from a Mac.

### Panels need a screen capture

Panels and menus are separate OS-level windows, so they appear in neither a
Marionette chrome screenshot nor a `drawWindow` rasterisation of the browser
window. The panel views therefore capture the panel's own screen area, after
checking that the screen capture shows the same window Marionette does
([Surfaces outside the window](#surfaces-outside-the-window)). Where it cannot,
they are reported as unsupported rather than captured from whatever is on top.

Context menus are not captured: on macOS they are native menus with no CSS to
compare, and elsewhere they would need the same screen capture for little
benefit over inspecting them in `watch` with the Browser Toolbox.

### Why not Selenium?

Marionette is plain TCP with length-prefixed JSON, so the client here is about
160 lines of standard library. No geckodriver to keep in step with your
Firefox version — a common source of CI breakage — and only Pillow as a runtime
dependency for image commands and panel captures.

More importantly, screenshots are taken in Marionette's **chrome context**,
which captures the browser window's own document. An ordinary WebDriver
screenshot only captures page content, so toolbars and tabs would never appear
at all.

### Reproducibility

Screenshot comparison only works if an unchanged theme renders identically
twice. The throwaway profile pins what would otherwise drift: first-run tours,
telemetry prompts, update checks and animations are off; pages are local files
rather than live sites; and Nimbus/Normandy are disabled so Mozilla can't switch
a toolbar feature on remotely between two runs.

Two CSS rules (plus stripping the `remotecontrol` attribute) hide harness
artifacts — the automation robot icon and the rollout-gated IP Protection
button — and macOS sessions isolate app data under the temporary working
directory so they never touch `~/Library/Application Support/Firefox`.

Each session also picks its own Marionette port. Firefox's fixed default of 2828
means a browser leaked by an earlier run would silently accept the next
session's connection, which shows up as your theme mysteriously not applying.

## Commands

| Command | What it's for |
| --- | --- |
| [`new`](#fxcss-new) | Start a theme from a small, working scaffold |
| [`try`](#fxcss-try) | Download a theme from GitHub and test-drive it |
| [`install`](#fxcss-install) | Install a theme into your real Firefox profile |
| [`uninstall`](#fxcss-uninstall) | Remove managed files while preserving local changes |
| [`upgrade`](#fxcss-upgrade) | Fetch a newer version of the theme you installed |
| [`rollback`](#fxcss-rollback) | Put the previous version back |
| [`adopt`](#fxcss-adopt) | Take over a theme installed some other way |
| [`profiles`](#fxcss-profiles) | List every Firefox profile and what is themed in it |
| [`export`](#fxcss-export) | Save an installed theme's configuration as TOML |
| [`plan`](#fxcss-plan) | Review a configuration against a profile |
| [`apply`](#fxcss-apply) | Restore a configuration or check for changes |
| [`lock`](#fxcss-lock) | Pin a theme revision alongside its configuration |
| [`watch`](#fxcss-watch) | Edit CSS and see it live, no restart |
| [`pick`](#fxcss-pick) | Click any part of the UI to get its CSS selector |
| [`lint`](#fxcss-lint) | Locate missing semicolons in theme preference files |
| [`inspect`](#fxcss-inspect) | Look up a selector you already have |
| [`init`](#fxcss-init) | Add PR previews and CI checks to your theme repo |
| [`tweaks`](#fxcss-tweaks) | Screenshot every install option into a committable doc |
| [`audit`](#fxcss-audit) | Check selectors and custom properties for compatibility findings |
| [`support`](#fxcss-support) | See which Firefox releases a theme change still works on |
| [`changelog`](#fxcss-changelog) | Diff two Firefox builds to see what chrome changed |
| [`snapshot`](#fxcss-snapshot) | Record a Firefox's chrome names, to diff against later |
| [`catalogue`](#fxcss-catalogue) | Build a directory of themeable UI parts |
| [`shot`](#fxcss-shot) / [`compare`](#fxcss-compare) | Screenshot and diff two versions |
| [`check`](#fxcss-check) | Run saved audit, capture and comparison settings with one combined report |
| [`doctor`](#fxcss-doctor) | Report what your Firefox supports |
| [`completions`](#fxcss-completions) | Enable Bash, Zsh or Fish tab completion |

## Contributing

Issues and pull requests are welcome, particularly landmark definitions for UI
parts the catalogue doesn't cover yet.
[Report a bug](https://github.com/AdamXweb/fxcss/issues/new?template=bug_report.yml)
if a selector changed in a new Firefox release or you hit another problem.

The fxcss.com website lives on the repository's
[`website` branch](https://github.com/AdamXweb/fxcss/tree/website), with its
own README and `just` commands; send website changes there. Its documentation
pages are generated from this README.

To work on fxcss itself, clone and install it in an editable environment:

```bash
git clone https://github.com/AdamXweb/fxcss.git
cd fxcss && python3 -m pip install -e .
```

And if you would rather install nothing at all, the repo runs as-is:

```bash
python3 -m fxcss <command>
```

### Testing fxcss itself

The toolkit's own CI runs the unit tests on Python 3.9, 3.12 and 3.14 on
Linux, and the whole suite again on macOS and Windows, so profile
installation, upgrade, rollback, removal and failure recovery are checked on
all three, including edited files and paths with spaces and non-ASCII
characters. Real Firefox checks cover Stable on all three platforms
and ESR on Linux, repeated capture consistency, deliberate CSS changes,
nested imports, content stylesheets and stacked optional stylesheets.

A Linux/Python 3.12 job also runs the suite with the minimum supported Pillow,
10.1.0. Capture determinism compares all three pairs from one `check` and two
`shot` runs, prints raw changed-pixel counts, and retains original screenshots
when a job fails. The scheduled compatibility jobs run the same real-change
and state-specific capture assertions on Stable, ESR, Beta and Nightly.

A separate compatibility workflow checks Stable, ESR, Beta and Nightly on Linux
every Monday and Thursday, or on demand. Failed audits, incomplete captures and
rendering differences fail the run; reports and screenshots are retained as
workflow artifacts. These checks help detect browser changes between releases.
To test a development branch before merging, manually run **CI** on that branch
and enable **compatibility** to include all four channels. Normal PR CI runs
Stable and ESR (README-only changes skip the unit, smoke and package jobs); the
additional channels are optional for manual runs.

Package publishing is gated on CI and checks of the exact wheel and source
archive being published. Clean environments outside the checkout test an
install without dependencies, a normal install with Pillow, generated workflows
and profile compatibility with the latest released fxcss. Package checks run on
all three operating systems with Python 3.9 and 3.14; the release tag must also match the
built package version. These are fxcss's own checks; `init` generates the theme
repository workflows described above.

Run the checks locally with:

```bash
python3 -m pip install -e .         # includes Pillow, which the unit tests need
python3 -m unittest discover -s tests -v
python3 -m tests.smoke_themes       # requires Firefox and a display
python3 -m tests.smoke_startup      # requires Firefox and a display
python3 -m tests.smoke_audio        # requires Firefox and a display
python3 -m tests.smoke_variants     # requires Firefox and a display
python3 -m tests.smoke_capture_states capture --firefox stable  # requires Firefox and a display
python3 -m pip install build
python3 -m build
python3 scripts/package_smoke.py --dist dist  # downloads the released package and image dependencies
```

The unit tests cover `compare`, `catalogue` and the other image commands, so
they need Pillow: without the install above, the image tests error instead of
being skipped. If `pip install` refuses with `externally-managed-environment`,
create a virtual environment first (`python3 -m venv .venv && . .venv/bin/activate`). The publisher
workflow tests also use Node and bash when they are installed, and skip
otherwise. Offline release orchestration tests execute the workflow scripts
with stubbed pip, sleep and gh commands to check tag validation, the PyPI
installability retry gate and website dispatch without network access. They
also check that publication still requires CI and the built-distribution checks,
and run the release rules, tagging and the pin update against local Git
repositories.

### Releasing fxcss

A release is one pull request. Title it **Prepare vX.Y.Z** and change
`__version__` in `fxcss/__init__.py` to X.Y.Z. Merging it does the rest:

1. **Release** tags the merge commit `vX.Y.Z` and starts **Publish** on that tag.
2. **Publish** runs CI, checks the built packages, uploads them to PyPI and
   waits until pip can install the new version.
3. Publish then moves the README's `fxcss==` pins to the new version, refreshes
   fxcss.com and creates the GitHub release with generated notes. You can edit
   the notes afterwards.

Only a release pull request may change `__version__`. The **Release version**
check fails any other pull request that does, and Release won't tag a version
that didn't come from one. While features land, leave the version at the
latest release and write "X.Y.Z or later" in the README where a feature needs
the next one.

To release the version that is already on main, run Release by hand:

```bash
gh workflow run release.yml --ref main
```

If Publish fails, re-run it from the Actions tab. If the fix needs a code
change, merge the fix, delete the tag with `git push origin :refs/tags/vX.Y.Z`,
then run Release by hand.

## How this was built

fxcss was written with AI coding assistants (including Anthropic's Claude
models and other review/coding agents), working alongside
[@AdamXweb](https://github.com/AdamXweb). Every change was reviewed by a human
before it landed.

Which commits are which is recorded in the history rather than asserted here:

| Author | |
| --- | --- |
| **`adamXbot`** | AI-assisted (many commits also carry a `Co-Authored-By:` trailer). |
| **`Adam Kostarelas`** | [@AdamXweb](https://github.com/AdamXweb). |
| **`github-actions[bot]`** / **`dependabot[bot]`** | Automated release pin and dependency updates. |

That is checkable directly from the log:

```bash
git log --format='%an'                           # who authored each commit
git log --format='%b' | grep -i Co-Authored-By   # model co-author trailers
```

## Credits

Built while adding visual PR previews to
[WhiteSurFirefoxThemeMacOS](https://github.com/AdamXweb/WhiteSurFirefoxThemeMacOS),
and generalised so it works for any userChrome theme.

## License

[MIT](LICENSE)
