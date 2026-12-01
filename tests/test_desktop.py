"""The installed Mac server and source browser share private data and CLI discovery."""
import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
import app
import runtime_paths
import setup_status
import storage


class BrandUpgradeTests(unittest.TestCase):
    def test_existing_library_survives_the_rename(self):
        with TemporaryDirectory() as folder, patch.object(Path, 'home', return_value=Path(folder)), patch.object(runtime_paths.sys, 'platform', 'darwin'):
            base = Path(folder) / 'Library' / 'Application Support'
            self.assertEqual(runtime_paths.support_directory(), base / 'diff')
            legacy = base / 'Transcript'
            legacy.mkdir(parents=True)
            (legacy / 'data-root.txt').write_text(folder + '\n')
            self.assertEqual(runtime_paths.support_directory(), legacy)
            current = base / 'diff'
            current.mkdir()
            self.assertEqual(runtime_paths.support_directory(), legacy)
            (current / 'settings.local.json').write_text('{}')
            self.assertEqual(runtime_paths.support_directory(), current)


class DesktopPathsTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.source = self.base / 'Source'
        self.support = self.base / 'Application Support' / 'Transcript'
        self.source.mkdir()
        self.enterContext(patch.object(runtime_paths.sys, 'platform', 'darwin'))
        self.enterContext(patch.object(runtime_paths, 'support_directory', return_value=self.support))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop('TRANSCRIPT_DATA_ROOT', None)

    def test_source_library_is_adopted_in_place_and_choice_is_preserved(self):
        chats = self.source / 'chats'
        chats.mkdir()
        fixture = chats / 'existing.json'
        fixture.write_text('previous session')
        self.assertEqual(runtime_paths.data_root(self.source), self.source)
        selector = runtime_paths.use_source_library(self.source)
        if os.name != 'nt':
            self.assertEqual(selector.stat().st_mode & 0o777, 0o600)
        self.assertEqual(runtime_paths.use_source_library(self.source), selector)
        with patch.object(runtime_paths.sys, 'frozen', True, create=True):
            self.assertEqual(runtime_paths.data_root(self.base / 'bundle'), self.source)
        fresh_checkout = self.base / 'other source'
        (fresh_checkout / 'chats').mkdir(parents=True)
        self.assertEqual(runtime_paths.data_root(fresh_checkout), self.source)
        with self.assertRaises(ValueError):
            runtime_paths.use_source_library(fresh_checkout)
        self.assertEqual(fixture.read_text(), 'previous session')

    def test_fresh_packaged_default_and_private_settings(self):
        resources = self.base / 'resources'
        resources.mkdir()
        (resources / 'settings.json').write_text('{"timeout_seconds":10,"summary_threshold":100}')
        with patch.object(runtime_paths.sys, 'frozen', True, create=True), patch.object(storage, 'ROOT', resources):
            self.assertEqual(runtime_paths.data_root(resources), self.support)
            self.assertEqual(storage.load_settings()['display_name'], 'you')
            self.support.mkdir(parents=True)
            (self.support / 'settings.local.json').write_text('{"display_name":"Taylor"}')
            self.assertEqual(storage.load_settings()['display_name'], 'Taylor')
            override = self.base / 'test library'
            with patch.dict(os.environ, TRANSCRIPT_DATA_ROOT=str(override)):
                self.assertEqual(runtime_paths.data_root(resources), override)
                self.assertEqual(storage.load_settings()['display_name'], 'you')
            self.assertEqual(list(resources.iterdir()), [resources / 'settings.json'])

    @unittest.skipIf(os.name == 'nt', 'Finder and POSIX executable shims are specific to Mac')
    def test_finder_path_finds_npm_clients_and_prefers_private_claude(self):
        (self.base / '.nvm/versions/node/v21.1.0/bin').mkdir(parents=True)
        nodebin = self.base / '.nvm/versions/node/v24.1.2/bin'
        nodebin.mkdir(parents=True)
        client = nodebin / 'transcript-fixture-client'
        client.touch(mode=0o700)
        claude = self.source / '.runtime' / 'claude'
        claude.parent.mkdir()
        claude.touch(mode=0o700)
        with (patch.object(Path, 'home', return_value=self.base),
              patch.dict(os.environ, PATH='/usr/bin:/bin', TRANSCRIPT_DATA_ROOT=str(self.source))):
            self.assertIn(str(nodebin), runtime_paths.cli_path().split(':'))
            self.assertEqual(runtime_paths.find_cli('claude'), str(claude))
            self.assertEqual(runtime_paths.find_cli(client.name), str(client))


class DesktopQuitTests(unittest.IsolatedAsyncioTestCase):
    async def test_quit_waits_for_existing_reply_and_refuses_new_runs(self):
        server = SimpleNamespace(should_exit=False)
        active = {'chat': 'run'}
        async def finish():
            await asyncio.sleep(0)
            active.clear()
        task = asyncio.create_task(finish())
        self.enterContext(patch.object(app, 'runs', {'run': SimpleNamespace(task=task)}))
        self.enterContext(patch.object(app, 'active', active))
        self.enterContext(patch.object(app.app.state, 'draining', False))
        self.enterContext(patch.object(app, 'catalog', AsyncMock(return_value={})))
        app.finish_then_exit(server)
        self.assertTrue(setup_status.ping(SimpleNamespace(app=app.app))['closing'])
        self.assertFalse(server.should_exit)
        with self.assertRaises(HTTPException) as error:
            await app.start('another-chat', app.Turn(models=['claude'],kind='send', text='New thought'))
        self.assertEqual(error.exception.status_code, 503)
        await task
        await asyncio.sleep(0)
        self.assertTrue(server.should_exit)


class PortableLibraryTests(unittest.TestCase):
    def test_clean_install_uses_the_platform_data_directory(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            package = base / 'diff_chat_assets'
            package.mkdir()
            for platform, variables in [('win32', {'LOCALAPPDATA':str(base/'windows')}),
                                        ('linux', {'XDG_DATA_HOME':str(base/'linux')})]:
                with self.subTest(platform=platform), patch.dict(os.environ, variables), patch.object(runtime_paths.sys, 'platform', platform):
                    os.environ.pop('TRANSCRIPT_DATA_ROOT', None)
                    self.assertEqual(runtime_paths.data_root(package), Path(next(iter(variables.values()))) / 'diff')
