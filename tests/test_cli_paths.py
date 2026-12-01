import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import runtime_paths


class CLIPathTests(unittest.TestCase):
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
