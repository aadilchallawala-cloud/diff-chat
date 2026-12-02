"""Preference persistence, provider eligibility, and first-run connection reporting."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError
import private_store
import setup_status
import shared_memory
import storage
import utility_models
from model_options import CLAUDE_OPTIONS


class PreferenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(storage, 'CHAT_DIR', Path(self.enterContext(TemporaryDirectory()))))
        self.first, self.second = storage.new_chat(), storage.new_chat()
        for chat in (self.first, self.second):
            storage.save(chat)
        self.options = {'claude': CLAUDE_OPTIONS, 'gpt': {'models': [
            {'id': 'gpt-6.2-astra', 'efforts': ['low', 'high']},
            {'id': 'gpt-6.2-sol', 'efforts': ['low', 'high']},
        ]}}

    def edit(self, chat, scope, text):
        revision = shared_memory.get_memory(chat['id'])[scope]['revision']
        return shared_memory.save_memory(chat['id'], shared_memory.MemoryEdit(scope=scope, text=text, revision=revision))

    def test_memory_scopes_reload_and_clear(self):
        self.edit(self.first, 'chat', 'Meeting at ten.')
        self.edit(self.first, 'all', 'Use SI units.')
        for chat in (self.first, self.second):
            self.assertIn('Use SI units.', shared_memory.context(storage.read(chat['id'])))
        self.assertIn('Meeting at ten.', shared_memory.context(self.first))
        self.assertNotIn('Meeting at ten.', shared_memory.context(self.second))
        self.edit(self.second, 'all', '')
        self.assertNotIn('Use SI units.', shared_memory.context(self.first))
        self.edit(self.first, 'chat', '')
        self.assertEqual(shared_memory.context(self.first), '')

    def test_concurrent_edits_do_not_clobber_and_invalid_chat_is_rejected(self):
        stale = shared_memory.get_memory(self.first['id'])['all']['revision']
        self.edit(self.second, 'all', 'Current')
        with self.assertRaises(HTTPException) as conflict:
            shared_memory.save_memory(self.first['id'], shared_memory.MemoryEdit(scope='all', text='Old', revision=stale))
        self.assertEqual(conflict.exception.status_code, 409)
        with self.assertRaises(ValidationError):
            shared_memory.MemoryEdit(scope='all', text='x' * 4001, revision=stale)
        with self.assertRaises(HTTPException) as missing:
            shared_memory.get_memory('../example')
        self.assertEqual(missing.exception.status_code, 404)

    async def test_utility_choice_persists_and_falls_back_only_to_enabled_participants(self):
        select = lambda models: utility_models.select_utility(self.options, models, {})
        self.assertEqual(select(['gpt','claude'])[1]['model'], 'claude-haiku-4-5-20251001')
        self.assertEqual(select(['gpt']), ('gpt', {'model':'gpt-6.2-sol', 'effort':'low'}))
        revision = utility_models.current()['revision']
        self.enterContext(patch.object(utility_models, 'get_model_options', AsyncMock(return_value=self.options)))
        self.assertEqual(await utility_models.preview(claude=False, gpt=True, chat_id=self.first['id']),
                         {'provider':'gpt', 'model':'gpt-6.2-sol', 'effort':'low'})
        self.assertEqual(await utility_models.preview(claude=False, gpt=False), {})
        await utility_models.save(utility_models.UtilityEdit(provider='gpt', model='gpt-6.2-sol', effort='high', revision=revision))
        self.assertEqual(select(['gpt','claude']), ('gpt', {'model':'gpt-6.2-sol','effort':'high'}))
        self.assertEqual(select(['claude'])[0], 'claude')
        current = utility_models.current()
        with self.assertRaises(HTTPException):
            await utility_models.save(utility_models.UtilityEdit(provider='gpt', model='gpt-6.2-sol', effort='unlimited', revision=current['revision']))
        self.assertEqual(private_store.read('summary-model', utility_models.AUTO), current['value'])

    def test_invalid_local_preferences_cannot_block_a_conversation(self):
        directory = storage.CHAT_DIR / '.preferences'
        directory.mkdir()
        (directory / 'memory.json').write_text('broken json')
        self.assertEqual(shared_memory.context(self.first), '')
        for invalid in ('[]', '{}', 'null', '{"provider": "retired"}'):
            (directory / 'summary-model.json').write_text(invalid)
            selected = utility_models.select_utility(self.options, ['claude'], {})
            self.assertIn('haiku', selected[1]['model'])

    async def test_connection_status_does_not_start_a_model(self):
        self.enterContext(patch.object(setup_status, 'subscription_paths', return_value=[]))
        missing = await setup_status.check('gpt')
        self.assertEqual(missing['status'], 'missing')
        self.assertIn('npm', missing['command'])
        with patch.object(setup_status, 'subscription_paths', return_value=['/isolated/claude']), patch.object(
                setup_status._Invocation, 'execute', AsyncMock(return_value=(0, setup_status.VERSIONS['claude'].encode()))), patch.object(
                setup_status, '_check_login', new_callable=AsyncMock) as status:
            self.assertEqual((await setup_status.check('claude'))['status'], 'ready')
            status.side_effect = setup_status.ModelError('Sign in')
            self.assertEqual((await setup_status.check('claude'))['status'], 'login')
