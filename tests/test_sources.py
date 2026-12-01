import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sources import (SourceNotAuthorized, authorization_record, check_source, load_sources, source_key,
                     validate_entry)
from clip import require_authorized_source, source_identity
from zernio_publish import authorized_accounts
from find_streams import mark_authorized

YT = "UC" + "a" * 22
TODAY = dt.date(2026, 11, 21)


def entry(**over):
    base = {
        "channel_id": YT, "name": "Creator", "credit": "@creator",
        "permission": {"type": "campaign", "reference": "campaign link", "granted_on": "2026-11-20",
                       "expires": "2026-12-31"},
        "platforms": ["youtube"],
    }
    base.update(over)
    return base


class SourceListTests(unittest.TestCase):
    def write(self, data):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file)
        self.addCleanup(os.remove, path)
        return path

    def test_missing_file_authorizes_nothing(self):
        self.assertEqual(load_sources("/nonexistent/authorized_sources.json"), {})
        with self.assertRaises(SourceNotAuthorized):
            check_source(YT, {}, today=TODAY)

    def test_example_file_is_valid(self):
        sources = load_sources(str(ROOT / "authorized_sources.example.json"))
        self.assertEqual(len(sources), 2)

    def test_entry_needs_a_permission_reference(self):
        bad = entry(permission={"type": "campaign", "reference": " ", "granted_on": "2026-11-20"})
        with self.assertRaises(ValueError):
            validate_entry(bad)

    def test_entry_rejects_unknown_permission_type_and_bad_ids(self):
        with self.assertRaises(ValueError):
            validate_entry(entry(permission={"type": "credit-is-enough", "reference": "x", "granted_on": "2026-11-20"}))
        with self.assertRaises(ValueError):
            validate_entry(entry(channel_id="@creator"))

    def test_duplicate_entries_are_rejected(self):
        path = self.write({"sources": [entry(), entry()]})
        with self.assertRaises(ValueError):
            load_sources(path)

    def test_listed_source_inside_its_dates_is_allowed(self):
        sources = {YT: validate_entry(entry())}
        self.assertEqual(check_source(YT, sources, platform="youtube", today=TODAY)["credit"], "@creator")

    def test_expired_and_not_yet_started_permissions_are_refused(self):
        sources = {YT: validate_entry(entry())}
        with self.assertRaisesRegex(SourceNotAuthorized, "expired"):
            check_source(YT, sources, today=dt.date(2027, 1, 1))
        with self.assertRaisesRegex(SourceNotAuthorized, "starts"):
            check_source(YT, sources, today=dt.date(2026, 11, 1))

    def test_platform_outside_the_permission_is_refused(self):
        sources = {YT: validate_entry(entry())}
        with self.assertRaisesRegex(SourceNotAuthorized, "instagram"):
            check_source(YT, sources, platform="instagram", today=TODAY)

    def test_twitch_sources_use_the_login(self):
        self.assertEqual(source_key({"extractor_key": "TwitchStream", "uploader_id": "SomeOne"}), "twitch:someone")
        self.assertEqual(source_key({"extractor_key": "Youtube", "channel_id": YT}), YT)


class CaptureGateTests(unittest.TestCase):
    def test_unlisted_live_source_stops_capture(self):
        who = source_identity({"uploader": "Creator", "channel_id": YT}, test=False)
        with self.assertRaises(SystemExit):
            require_authorized_source(who, sources={})

    def test_listed_source_gets_list_credit_and_permission_record(self):
        who = source_identity({"uploader": "Creator Name", "channel_id": YT}, test=False)
        out = require_authorized_source(who, sources={YT: validate_entry(entry())}, today=TODAY)
        self.assertEqual(out["credit"], "@creator")
        self.assertEqual(out["authorization"], authorization_record(entry()))


class VodModeTests(unittest.TestCase):
    def run_main(self, argv, info):
        import clip
        from unittest.mock import patch
        with patch.object(sys, "argv", ["clip.py", *argv]), patch.object(clip, "stream_info", return_value=info), \
             patch.object(clip, "load_sources", return_value={}):
            with self.assertRaises(SystemExit) as ctx:
                clip.main()
        return str(ctx.exception.code)

    def test_uploaded_video_without_vod_flag_points_to_vod(self):
        msg = self.run_main(["https://youtu.be/x", "--gameplay-confirmed"], {"is_live": False, "channel_id": YT})
        self.assertIn("--vod", msg)

    def test_live_source_with_vod_flag_is_refused(self):
        msg = self.run_main(["https://youtu.be/x", "--gameplay-confirmed", "--vod"], {"is_live": True, "channel_id": YT})
        self.assertIn("without --vod", msg)

    def test_vod_still_requires_an_authorized_source(self):
        msg = self.run_main(["https://youtu.be/x", "--gameplay-confirmed", "--vod"], {"is_live": False, "channel_id": YT})
        self.assertIn("not in the authorized-sources list", msg)

    def test_vod_still_requires_gameplay_confirmation(self):
        msg = self.run_main(["https://youtu.be/x", "--vod"], {"is_live": False, "channel_id": YT})
        self.assertIn("--gameplay-confirmed", msg)


class PublishGateTests(unittest.TestCase):
    def test_clip_without_source_id_cannot_be_posted(self):
        with self.assertRaises(SourceNotAuthorized):
            authorized_accounts({}, [("youtube", "a")], {YT: entry()}, today=TODAY)

    def test_platforms_outside_permission_are_dropped(self):
        accounts, skipped = authorized_accounts(
            {"source_channel_id": YT}, [("youtube", "a"), ("instagram", "b")], {YT: validate_entry(entry())},
            today=TODAY)
        self.assertEqual(accounts, [("youtube", "a")])
        self.assertEqual(len(skipped), 1)

    def test_permission_that_lapsed_after_clipping_blocks_the_post(self):
        with self.assertRaises(SourceNotAuthorized):
            authorized_accounts({"source_channel_id": YT}, [("youtube", "a")], {YT: validate_entry(entry())},
                                today=dt.date(2027, 2, 1))


class SearchMarkingTests(unittest.TestCase):
    def test_search_results_are_marked(self):
        streams = mark_authorized([{"channel_id": YT}, {"channel_id": "UC" + "b" * 22}], {YT: validate_entry(entry())})
        self.assertEqual([s["authorized"] for s in streams], [True, False])


if __name__ == "__main__":
    unittest.main()
