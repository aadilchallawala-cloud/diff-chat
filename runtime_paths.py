"""Locate a private chat library and signed-in command-line clients for both launchers."""
import os
import platform
from pathlib import Path
import sys
import tempfile


MODULE_ROOT = Path(__file__).resolve().parent
# The wheel installs the read-only interface in its own resource directory.
WHEEL_ASSETS = MODULE_ROOT / "diff_chat_assets"
RESOURCE_ROOT = WHEEL_ASSETS if (WHEEL_ASSETS / "settings.json").is_file() else MODULE_ROOT


def user_directory(variable, default):
    configured = Path(os.environ.get(variable, ""))
    return configured if configured.is_absolute() else default


def support_directory():
    if sys.platform == 'win32':
        return user_directory('LOCALAPPDATA', Path.home() / 'AppData' / 'Local') / 'diff'
    if sys.platform != 'darwin':
        return user_directory('XDG_DATA_HOME', Path.home() / '.local' / 'share') / 'diff'
    base = Path.home() / 'Library' / 'Application Support'
    current = base / 'diff'
    previous = base / 'Transcript'
    # The prior Mac release may own a library here or a selector for a source checkout.
    for directory in (current, previous):
        if (directory / 'data-root.txt').is_file() or populated(directory):
            return directory
    return current


def populated(root):
    chats = root / 'chats'
    return (chats.is_dir() and any(chats.iterdir())) or (root / 'settings.local.json').is_file() or (root / '.runtime').is_dir()


def data_root(resources=RESOURCE_ROOT):
    """A bundle is read-only. Existing source installs keep their private files in place."""
    explicit = os.environ.get('TRANSCRIPT_DATA_ROOT')
    if explicit:
        return Path(explicit).expanduser().resolve()
    frozen = bool(getattr(sys, 'frozen', False))
    if not frozen and resources.name != 'diff_chat_assets' and populated(resources):
        return resources
    support = support_directory()
    location = support / 'data-root.txt'
    try:
        configured = Path(location.read_text(encoding='utf-8').rstrip('\n'))
    except FileNotFoundError:
        return support
    if not configured.is_absolute() or not configured.is_dir():
        raise ValueError(f'The saved diff library is unavailable. Check the path in {location}.')
    return configured


def use_source_library(root):
    """Explicitly connect a Mac installation to an existing library without moving any data."""
    root = root.resolve()
    if not (root / 'chats').is_dir():
        raise ValueError('No chats directory in the source folder.')
    if '\n' in str(root):
        raise ValueError('The source folder path must be on one line.')
    support = support_directory()
    support.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = support / 'data-root.txt'
    if not path.exists() and populated(support):
        raise ValueError('The Mac app already has its own library. Its current selection has been kept.')
    # Linking a finished private file is atomic and does not replace an existing choice.
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=support, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(str(root) + '\n')
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.link(temporary, path)
    except FileExistsError:
        if Path(path.read_text(encoding='utf-8').rstrip('\n')).resolve() != root:
            raise ValueError(f'diff already uses a different library. Check {path}.')
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _npm_prefix_bin(home):
    """Finder doesn't inherit a terminal's npm prefix. Read only the prefix setting."""
    prefix = os.environ.get('npm_config_prefix') or os.environ.get('NPM_CONFIG_PREFIX')
    if not prefix:
        config = user_directory('npm_config_userconfig', user_directory('NPM_CONFIG_USERCONFIG', home / '.npmrc'))
        try:
            if config.is_file():
                with config.open(encoding='utf-8', errors='replace') as lines:
                    for line in lines:
                        key, sep, value = line.partition('=')
                        if sep and key.strip().lower() == 'prefix':
                            prefix = value.strip().strip('"').strip("'")
        except OSError:
            pass
    if prefix:
        expanded = os.path.expandvars(prefix)
        folder = home / expanded[2:] if expanded.startswith('~/') else Path(expanded)
        if folder.is_absolute():
            return folder if os.name == 'nt' else folder / 'bin'
    return None


def cli_path():
    """Finder does not load shell startup scripts. Keep Node on PATH for npm shims."""
    inherited = os.environ.get('PATH', os.defpath)
    folders = [Path(p.strip('"')) for p in inherited.split(os.pathsep) if os.path.isabs(p.strip('"'))]
    home = Path.home()
    folders.append(home / '.local' / 'bin')
    if npm_bin := _npm_prefix_bin(home):
        folders.append(npm_bin)
    if os.name == 'nt':
        if os.environ.get('APPDATA') and Path(os.environ['APPDATA']).is_absolute():
            folders.append(Path(os.environ['APPDATA']) / 'npm')
    else:
        folders.extend([home / '.volta/bin', home / '.npm-global/bin', home / '.local/share/pnpm'])
        nvm = home / '.nvm/versions/node'
        versions = sorted((p for p in nvm.glob('v*') if all(v.isdigit() for v in p.name[1:].split('.'))),
                          key=lambda p: tuple(int(v) for v in p.name[1:].split('.')), reverse=True)
        folders.extend(p / 'bin' for p in versions)
    if sys.platform == 'darwin':
        folders.extend(['/opt/homebrew/bin', '/usr/local/bin', home / 'Library/pnpm',
                        '/Applications/Codex.app/Contents/Resources',
                        '/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS'])
    return os.pathsep.join(dict.fromkeys(map(str, folders)))


def windows_program(candidate, name):
    """Resolve an npm launcher to its installed executable, keeping CLI arguments out of cmd.exe."""
    path = Path(candidate)
    if path.suffix.lower() == '.exe':
        return str(path) if path.is_file() else None
    if path.suffix.lower() != '.cmd' or path.stem.lower() != name or not path.is_file():
        return None
    if name not in {'codex', 'claude'}:
        return None
    modules = path.parent.parent if path.parent.name == '.bin' else path.parent / 'node_modules'
    machine = platform.machine().lower()
    archs = ['arm64', 'x64'] if machine in {'arm64', 'aarch64'} else ['x64']
    if name == 'codex':
        package = modules / '@openai' / 'codex'
    else:
        package = modules / '@anthropic-ai' / 'claude-code'
    candidates = []
    if name == 'claude':
        candidates.append(package / 'bin' / 'claude.exe')
    for arch in archs:
        if name == 'codex':
            triple = ('aarch64' if arch == 'arm64' else 'x86_64') + '-pc-windows-msvc'
            binary = Path('vendor') / triple / 'bin' / 'codex.exe'
            platform_package = Path('@openai') / ('codex-win32-' + arch)
            candidates.extend([modules / platform_package / binary, package / 'node_modules' / platform_package / binary, package / binary])
        else:
            binary = Path('@anthropic-ai') / ('claude-code-win32-' + arch) / 'claude.exe'
            candidates.extend([modules / binary, package / 'node_modules' / binary])
    for exe in candidates:
        try:
            # A failed npm postinstall can leave a JavaScript placeholder named .exe.
            with exe.open('rb') as binary_file:
                if binary_file.read(2) == b'MZ':
                    return str(exe)
        except OSError:
            continue
    return None


def cli_override(name, candidate):
    path = Path(candidate)
    if not path.is_absolute():
        return None
    if os.name == 'nt':
        return windows_program(path, name)
    return str(path) if path.is_file() and os.access(path, os.X_OK) else None


def cli_candidates(name):
    """Yield executable paths in launcher order. A saved CLI path is an explicit choice."""
    import app_preferences
    from adapters import REGISTRY
    provider = next((p.id for p in REGISTRY.values() if p.cli_name == name), None)
    override = app_preferences.get().get(provider, {}).get("cli_path") if provider else None
    if override:
        if selected := cli_override(name, override):
            yield selected
        return
    yield from _installed_clis(name)


def _installed_clis(name):
    seen = set()
    if name in {'claude', 'agy'}:
        local = data_root() / '.runtime' / (name + '.exe' if os.name == 'nt' else name)
        if local.is_file() and os.access(local, os.X_OK):
            seen.add(os.path.realpath(local))
            yield str(local)
    # Only search absolute directories, including on Windows where shutil.which
    # may insert the current working directory.
    suffixes = ('.exe', '.cmd') if os.name == 'nt' else ('',)
    for directory in cli_path().split(os.pathsep):
        folder = Path(directory)
        candidates = [folder / (name + suffix) for suffix in suffixes]
        if name == 'claude' and os.name != 'nt' and folder.name == 'bin':
            # npm can install the native CLI without linking the global command.
            candidates.append(folder.parent / 'lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe')
        for candidate in candidates:
            found = cli_override(name, candidate)
            if found:
                target = os.path.realpath(found)
                if target not in seen:
                    seen.add(target)
                    yield found


def find_cli(name):
    return next(cli_candidates(name), None)


if __name__ == '__main__':
    if sys.argv[1:] != ['--use-this-library'] or sys.platform != 'darwin':
        raise SystemExit('Usage on macOS: python3 runtime_paths.py --use-this-library')
    try:
        selection = use_source_library(RESOURCE_ROOT)
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
    print(f'diff will use this library. The location is recorded in {selection}.')
