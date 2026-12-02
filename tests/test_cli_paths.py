import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import runtime_paths
import app_preferences


class CLIPathTests(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'npm uses a different global package layout on Windows')
    def test_claude_package_without_global_command_is_found_once(self):
        with TemporaryDirectory() as temp:
            prefix = Path(temp) / 'node version'
            bin_dir = prefix / 'bin'
            binary = prefix / 'lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe'
            binary.parent.mkdir(parents=True)
            binary.touch(mode=0o700)
            with (patch.object(runtime_paths, 'cli_path', return_value=str(bin_dir)),
                  patch.object(runtime_paths, 'data_root', return_value=Path(temp)),
                  patch.object(app_preferences, 'get', return_value={})):
                self.assertEqual(list(runtime_paths.cli_candidates('claude')), [str(binary)])
                bin_dir.mkdir()
                launcher = bin_dir / 'claude'
                launcher.symlink_to(binary)
                self.assertEqual(list(runtime_paths.cli_candidates('claude')), [str(launcher)])

    def test_finder_discovers_new_npm_prefix_and_respects_explicit_override(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            native, npm = home / 'native', home / 'node tools'
            suffix = '.exe' if os.name == 'nt' else ''
            first = native / ('claude' + suffix)
            second = (npm if os.name == 'nt' else npm / 'bin') / ('claude' + suffix)
            native.mkdir()
            first.touch(mode=0o700)
            settings = {'claude': {'cli_path': ''}}
            with (patch.dict(os.environ, {'PATH': str(native), 'TRANSCRIPT_DATA_ROOT': temp}, clear=True),
                  patch.object(Path, 'home', return_value=home),
                  patch.object(app_preferences, 'get', return_value=settings)):
                self.assertEqual(next(runtime_paths.cli_candidates('claude')), str(first))
                second.parent.mkdir(parents=True)
                second.touch(mode=0o700)
                (home / '.npmrc').write_text('prefix="~/node tools"\n', encoding='utf-8')
                self.assertEqual(list(runtime_paths.cli_candidates('claude'))[:2], [str(first), str(second)])
                settings['claude']['cli_path'] = str(first)
                self.assertEqual(list(runtime_paths.cli_candidates('claude')), [str(first)])
                first.unlink()
                self.assertEqual(list(runtime_paths.cli_candidates('claude')), [])

    def test_relative_platform_directory_cannot_put_private_data_in_the_checkout(self):
        with TemporaryDirectory() as temp, patch.dict(os.environ, XDG_DATA_HOME="relative"):
            fallback = Path(temp) / "data"
            self.assertEqual(runtime_paths.user_directory("XDG_DATA_HOME", fallback), fallback)

    def test_windows_npm_shims_resolve_to_installed_native_programs(self):
        with TemporaryDirectory() as temp, patch.object(runtime_paths.platform, 'machine', return_value='AMD64'):
            prefix = Path(temp) / 'npm prefix'
            modules = prefix / 'node_modules'
            modules.mkdir(parents=True)
            for name, relative in [
                ('claude', '@anthropic-ai/claude-code/bin/claude.exe'),
                ('codex', '@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe'),
            ]:
                with self.subTest(name=name):
                    shim = prefix / (name + '.cmd')
                    shim.write_text('@rem test wrapper', encoding='ascii')
                    self.assertIsNone(runtime_paths.windows_program(shim, name))
                    exe = modules / relative
                    exe.parent.mkdir(parents=True)
                    exe.write_bytes(b'MZ')
                    self.assertEqual(runtime_paths.windows_program(shim, name), str(exe))
                    self.assertEqual(runtime_paths.windows_program(exe, name), str(exe))
                    exe.write_bytes(b'#!/usr/bin/env node')
                    self.assertIsNone(runtime_paths.windows_program(shim, name))

    def test_relative_search_paths_are_never_used_for_cli_detection(self):
        with TemporaryDirectory() as temp:
            inherited = os.pathsep.join([temp, '.', 'relative-folder', ''])
            with patch.dict(os.environ, PATH=inherited):
                result = runtime_paths.cli_path().split(os.pathsep)
            self.assertEqual(result[0], temp)
            self.assertTrue(all(Path(path).is_absolute() for path in result))
