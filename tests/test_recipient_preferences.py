import unittest
import test_notifications as fixtures
from app import notifications as nt

class RecipientPreferencesTest(unittest.TestCase):
    setUp = fixtures.NotificationsTest.setUp
    tearDown = fixtures.NotificationsTest.tearDown
    settings = fixtures.NotificationsTest.settings
    event = fixtures.NotificationsTest.event
    jobs = fixtures.NotificationsTest.jobs

    def test_only_enabled_alert_recipients_queued_and_tested(self):
        entries = [dict(address='on@example.com', enabled=True, alerts=True),
                   dict(address='off@example.com', enabled=False, alerts=True),
                   dict(address='noalert@example.com', enabled=True, alerts=False)]
        self.settings('email', recipient_entries=entries)
        self.event()
        self.assertEqual([j['recipient'] for j in self.jobs()], ['on@example.com'])
        nt.enqueue_test(1, 'email')
        self.assertEqual([j['recipient'] for j in self.jobs()], ['on@example.com']*2)
        self.assertEqual(nt.public_settings(1,'email')['recipient_entries'], [{**r,'language':'zh-Hant'} for r in entries])

    def test_legacy_settings_keep_disabled_preferences(self):
        self.settings('telegram', recipient_entries=[dict(address='-100123', enabled=False, alerts=True)])
        self.settings('telegram')
        self.event()
        self.assertEqual(len(self.jobs()), 0)
        with self.assertRaises(ValueError): nt.enqueue_test(1,'telegram')

    def test_bad_rows_rejected(self):
        for entries in ([dict(address='bad',enabled=True)],
                        [dict(address='a@example.com',enabled='false')],
                        [dict(address='a@example.com'),dict(address='A@example.com')]):
            with self.assertRaises(ValueError): self.settings('email',recipient_entries=entries)

    def test_disabled_recipient_remains_saved_and_can_reenable(self):
        self.settings('telegram',recipient_entries=[dict(address='-123',enabled=False,alerts=True)])
        self.event('disabled')
        self.assertEqual(len(self.jobs()),0)
        self.settings('telegram',recipient_entries=[dict(address='-123',enabled=True,alerts=True)])
        self.event('enabled')
        self.assertEqual([j['recipient'] for j in self.jobs()],['-123'])
