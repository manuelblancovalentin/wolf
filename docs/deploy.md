# Deploying WOLF on a managed multi-user server

This guide is for administrators who need more than one global installation
([install.md](install.md#2-global-one-version-for-the-whole-machine), profile 2):

- several versions installed side by side;
- WOLF and every dependency fixed by hash, from a lock published with the release;
- installations that nothing upgrades behind the administrator's back;
- a default version that changes only when the administrator switches it, atomically;
- a rollback that is just another switch.

It uses pipx 1.20 or newer, `ln` and `mv`, and nothing else. There is no installation script to
maintain. Everything a user creates (environments, installed packages, registries, run history)
stays in that user's own directories (`~/.wolf` and their workspaces).

## The layout

```text
/opt/pipx/venvs/wolf-eda-0-2-0a1/     one environment per version, made by pipx, owned by root
/usr/local/bin/wolf-0.2.0a1           pipx's command for that version, always this one
/usr/local/bin/wolf                   -> /opt/pipx/venvs/wolf-eda-0-2-0a1/bin/wolf    the default
/usr/local/share/man/man1/wolf.1      -> /opt/pipx/venvs/wolf-eda-0-2-0a1/share/man/man1/wolf.1
```

pipx names the environment after the package and suffix, with dashes for dots (`wolf-eda-0-2-0a1`),
and the command after the suffix as given (`wolf-0.2.0a1`). The two links without a version are the
administrator's: pipx does not manage them. Do not mix this layout with profile 2
(`pipx install --global wolf-eda` without a suffix) on one machine: both would claim
`/usr/local/bin/wolf`.

## The lock files

Each release page carries one lock per supported Python, for example
`pylock.wolf-eda-0-2-0a1-py312-x86_64.toml`, and a `PYLOCK-SHA256SUMS`. A lock
([PEP 751](https://peps.python.org/pep-0751/)) names WOLF and each dependency with one wheel, its
PyPI URL and its SHA-256 hash. A lock is for one Python, which installers enforce, and for one CPU
architecture: WOLF itself is a pure-Python wheel, but its dependency PyYAML has only compiled wheels.
The release provides `x86_64` locks. On an `aarch64` machine, make a lock of your own with
`python tools/release_check.py lock` from a checkout of the release tag, or install without a lock
(profile 2). Keep the file name: pip and pipx recognize a lock by the name `pylock.<name>.toml`.

**Check that a lock is genuine** before installing from it:

1. It was made by the release workflow (needs a recent GitHub CLI):

   ```bash
   gh attestation verify pylock.wolf-eda-0-2-0a1-py312-x86_64.toml --repo manuelblancovalentin/wolf
   ```

2. It is the file the release lists: compare `sha256sum <lock>` with `PYLOCK-SHA256SUMS`.
3. It installs the released WOLF: its `wolf-eda` entry's hash equals the wheel's line in the
   release's `SHA256SUMS`, which PyPI serves too.
4. Every wheel and hash in it is what PyPI serves for that version: the lock is short, and reading
   it also works.

A lock fixes what is installed; it does not make the packages trustworthy in themselves. It makes
sure the server gets exactly the files that were checked when the release was made.

## Installing a version

Run as root. `PY` is an explicit interpreter, Python 3.10 or newer, and the lock must be the one for
its version.

```bash
V=0.2.0a1
PY=/usr/bin/python3.12
LOCK=pylock.wolf-eda-${V//./-}-py312-x86_64.toml      # downloaded and checked as above
umask 022
pipx install --global --python "$PY" --suffix="-$V" --lock "$LOCK" "wolf-eda==$V"
pipx pin --global "wolf-eda-$V"
```

A wrong hash stops the install and leaves nothing behind. The pin keeps `pipx upgrade-all` and
`pipx reinstall-all` away from this version; it does not protect it from `pipx uninstall`. Then
check it before anyone uses it:

```bash
E=/opt/pipx/venvs/wolf-eda-${V//./-}
wolf-$V --version                              # wolf 0.2.0a1
wolf-$V paths                                  # runtime, flow, registry, man page and skills inside $E
find "$E" -perm /022 -not -type l              # prints nothing
```

Then, as an ordinary user: `wolf-$V doctor`. Users can now try `wolf-0.2.0a1` while `wolf` is still
the previous default.

## Switching the default atomically

Make the new link under a temporary name, then rename it over the old one. A rename is atomic, so
every user sees either the old version or the new one, never a missing `wolf`:

```bash
ln -sfn "$E/bin/wolf" /usr/local/bin/.wolf.new
mv -T /usr/local/bin/.wolf.new /usr/local/bin/wolf
ln -sfn "$E/share/man/man1/wolf.1" /usr/local/share/man/man1/.wolf.1.new
mv -T /usr/local/share/man/man1/.wolf.1.new /usr/local/share/man/man1/wolf.1
```

The link points at the environment's own `bin/wolf`, so `wolf` behaves exactly like `wolf-$V`. To
roll back, run the same commands with the previous version's environment.

## The shell integration

Put one line in `/etc/profile.d/wolf.sh` for Bash and zsh users:

```bash
eval "$(command wolf shell-init "${BASH_VERSION:+bash}${ZSH_VERSION:+zsh}")"
```

`wolf shell-init` prints code that calls the command that printed it by its full path, so a shell
follows whichever version it was started with. Shells that are already open keep the code they
loaded until they are restarted.

## Upgrading while work exists

An upgrade does not stop anything. After the switch, the new version starts users' new commands, and
the old version keeps running what it already started: a `wolf run` in progress, a `wolf monitor`
that is open. Both read and write each user's `~/.wolf` and their run directories.
[compatibility.md](compatibility.md) is the contract for versions sharing that state. For an
administrator: a release that changes an on-disk format will say so in its changelog; announce it,
and let users finish running work first.

## Removing an old version

Remove a version only when no process uses it, for every user:

```bash
OLD=0.2.0a1
pgrep -af "/opt/pipx/venvs/wolf-eda-${OLD//./-}/"     # must print nothing
pipx uninstall --global "wolf-eda-$OLD"
```

Keep a version that is still the default, or that scripts call as `wolf-$OLD`. pipx never touches
`/usr/local/bin/wolf`: uninstalling the version it points to would leave it dangling.

## Without pipx 1.20

The same layout can be made with the standard library and pip 26.1 or newer, which installs from a lock:

```bash
python3.12 -m venv "/opt/wolf-eda/$V"
"/opt/wolf-eda/$V/bin/pip" install "pip>=26.1"
"/opt/wolf-eda/$V/bin/pip" install --no-deps -r "$LOCK"
chmod -R go-w "/opt/wolf-eda/$V"
```

Then link `/opt/wolf-eda/$V/bin/wolf` as above. Unlike pipx, this leaves the environment's own pip
in it; never put its `bin/` on anyone's `PATH`.

## Checklist

- [ ] The lock passed `gh attestation verify` and matches the release's `PYLOCK-SHA256SUMS`.
- [ ] `find /opt/pipx/venvs/wolf-eda-<version> -perm /022 -not -type l` prints nothing, and the files are root's.
- [ ] `type -a wolf`, as an ordinary user: `/usr/local/bin/wolf` comes first, or the user knows why a personal install does.
- [ ] `wolf doctor`, as an ordinary user: Python, Bash, the state directory and the container runtime are as expected.
- [ ] Old versions are removed only when `pgrep -af /opt/pipx/venvs/wolf-eda-<version>/` is empty.
