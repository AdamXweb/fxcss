# Restore your Firefox appearance

Copy this folder into your dotfiles. Start Firefox once on the new machine,
then close it. From this folder, run these commands in a shell or PowerShell.

```sh
fxcss profiles
fxcss plan theme.toml
fxcss apply theme.toml
```

Run `fxcss lock theme.toml` once when creating or intentionally updating your
dotfiles, and commit the generated `theme.toml.lock` alongside `theme.toml`.

The example selects WhiteSur, its Nord colours and compact tabs. It loads
[`personal.css`](personal.css) last to set the address bar font size.
Edit that file and run `plan` again. Only the personal stylesheet should
change. Run `apply` and restart Firefox to see the result.

## Choose the files to manage

| TOML setting | What it selects |
| --- | --- |
| `theme.repository` | A GitHub `owner/name` or a supported repository URL |
| `theme.path` | A local folder such as `"themes/mine"` alongside the config. Use in place of `repository` and `ref`. |
| `theme.ref` | Optional tag, branch or commit |
| `theme.subpath`, `theme.entry` | An edition or entry stylesheet, as in `fxcss install` |
| `theme.options` | An ordered list of optional sheet names or repository-relative paths |
| `theme.prefs` | Extra shipped preference files, for example `["prefs/recommended.js"]`. Review them before applying. The theme's `configuration/user.js` is included automatically. |
| `firefox.profile` | An optional profile name from `fxcss profiles` |
| `custom.stylesheets` | Personal CSS files, loaded in order after the theme and its options in `userChrome.css` |

Keep local themes, personal stylesheets and their relative assets under the
configuration folder. A missing local import or asset in your personal CSS
stops the install. Give each local theme its own folder so unrelated dotfiles
stay out of Firefox. For a flat theme beside the TOML file, use `path = "."`.
fxcss excludes the configuration and its lock from the installed files.
Use forward slashes on every platform. A symlink to
`theme.toml` resolves to its source, so relative files stay together.
Omitting an optional list selects none. Edit your dotfiles instead of editing
copies fxcss manages inside the profile.

## Add it to machine setup

Commit the configuration, your CSS and the generated lockfile. Run `lock`
when intentionally refreshing the pin. Running it on every machine setup
would resolve a moving branch again. For a local theme, refresh its checksum
after changing any of the selected files, including personal CSS. If you share
a locked local theme across Windows and macOS or Linux via Git, add
`*.css text eol=lf` and `*.js text eol=lf` to `.gitattributes` so line-ending
conversion does not change the file checksums.

For Bash or Zsh on Linux and macOS, add this to your setup script after fxcss
and Firefox are installed. Adjust the location and profile name to match yours.

```sh
fxcss apply "$HOME/dotfiles/firefox/theme.toml" --profile work --yes
```

For Windows PowerShell, propagate failures to the calling script.

```powershell
fxcss apply "$HOME\dotfiles\firefox\theme.toml" --profile work --yes
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

With chezmoi or Stow, deploy the configuration and personal CSS together.
With Home Manager, choose whether Nix or fxcss owns the profile's `chrome/`
and `user.js`. Installing the fxcss package alone leaves those files alone.

Use `fxcss apply theme.toml --check` for a read-only status in scripts.
See [the command guide](../../README.md#configure-firefox-from-dotfiles)
for exit codes, backups and migration. [Bash, Zsh and Fish completions](../../README.md#fxcss-completions)
include the new commands, flags, profile names and file paths.
