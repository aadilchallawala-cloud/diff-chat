"""Gemini meters represent only quota windows returned by the official CLI."""
import json
from contextlib import asynccontextmanager
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

import usage_gemini
from adapters.gemini import ADAPTER, POLICY, policy_args


def report(groups):
    return {"status": "SUCCESS", "num_turns": 0, "command": {"name": "usage", "data": {"groups": groups}}}


class QuotaReportTests(TestCase):
    def test_gemini_windows_and_model_specific_allotment(self):
        weekly = {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.125, "reset_time": "2030-03-01T00:00:00Z"}
        short = {"id": "gemini-5h", "window": "five_hour", "remaining_fraction": 0, "reset_time": "invalid"}
        scoped = {"id": "special-weekly", "window": "weekly", "remaining_fraction": 1}
        other = {**weekly, "id": "3p-weekly"}
        data = report([{"name": "Gemini Models", "buckets": [weekly, short, weekly]},
                       {"name": "Gemini Pro", "buckets": [scoped]}, {"name": "Other models", "buckets": [other]}])
        self.assertEqual(usage_gemini.windows_from_report(data), [
            {"label": "Weekly limit", "remaining_percent": 12.5, "reset_at": "2030-03-01T00:00:00+00:00"},
            {"label": "5-hour limit", "remaining_percent": 0, "reset_at": None},
            {"label": "Weekly limit · Gemini Pro", "remaining_percent": 100, "reset_at": None}])

    def test_unreported_disabled_and_unusable_values_never_generate_a_percentage(self):
        base = {"id":"gemini-weekly", "window":"weekly"}
        cases = [False, None, float("inf"), float("nan"), "0.7", -1, 1.1]
        rows = [{**base, "remaining_fraction": value} for value in cases]
        rows += [{**base, "remaining_amount": 12}, {**base, "remaining_fraction": 0.8, "disabled": True}, None]
        self.assertEqual(usage_gemini.windows_from_report(report([{"name":"Gemini Models","buckets":rows}])), [])

    def test_unstructured_or_generated_responses_are_never_treated_as_quota(self):
        base = report([{"name":"Gemini Models","buckets":[{"id":"gemini-weekly","window":"weekly","remaining_fraction":1}]}])
        for invalid in (None, {}, [], {**base, "num_turns":1}, {**base, "status":"ERROR"},
                        {"response":"Weekly quota 100%"}, {"command":{"data":{"groups":"invalid"}}}):
            with self.subTest(report=invalid):
                self.assertEqual(usage_gemini.windows_from_report(invalid), [])


class QuotaTransportTests(IsolatedAsyncioTestCase):
    async def test_only_the_fixed_quota_command_enables_slash_expansion(self):
        read = AsyncMock(return_value=(0, json.dumps(report([{"name":"Gemini Models", "buckets":[
            {"id":"gemini-weekly", "window":"weekly","remaining_fraction":0.7}]}])).encode()))

        @asynccontextmanager
        async def fixture(_binary):
            class Call:
                execute = read
            yield Call()

        with patch.object(usage_gemini, "find_cli", return_value="agy"), patch.object(usage_gemini, "isolated", fixture):
            result = await ADAPTER.usage()
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["windows"][0]["remaining_percent"], 70)
        args = read.await_args.args[0]
        self.assertEqual(args[-2:], ["-p", "/usage"])
        self.assertEqual(args[args.index("--output-format") + 1], "json")
        policy = json.loads(args[args.index("--settings") + 1])
        self.assertEqual(policy, {**POLICY, "disableSlashCommands":False})
        self.assertTrue(json.loads(policy_args()[-1])["disableSlashCommands"])

    async def test_missing_cli_returns_explanation_without_a_meter(self):
        with patch.object(usage_gemini, "find_cli", return_value=None), patch.object(usage_gemini, "isolated") as invocation:
            result = await ADAPTER.usage()
        invocation.assert_not_called()
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["windows"], [])
        self.assertIn("Install", result["detail"])
