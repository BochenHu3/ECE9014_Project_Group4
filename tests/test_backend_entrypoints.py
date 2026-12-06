import unittest
from unittest.mock import patch

from backend import app as legacy_entrypoint
from backend import extended_api


class BackendEntrypoints(unittest.TestCase):
    def test_legacy_and_documented_entrypoints_share_the_application(self):
        self.assertIs(legacy_entrypoint.app, extended_api.app)
        rules = [rule.rule for rule in extended_api.app.url_map.iter_rules()]
        self.assertIn('/api/login', rules)
        self.assertEqual(rules.count('/api/reservations/<int:reservation_id>/cancellation-risk'), 1)

    def test_cancellation_risk_requires_an_administrator(self):
        path = '/api/reservations/1/cancellation-risk'
        client = legacy_entrypoint.app.test_client()
        with patch.object(extended_api, 'cancellation_risk') as predict:
            self.assertEqual(client.get(path).status_code, 401)
            with patch.object(extended_api, 'current_user', return_value={'role': 'Student'}):
                self.assertEqual(client.get(path).status_code, 403)
            predict.assert_not_called()

            predict.return_value = {'reservationId': 1, 'cancelProb': 0.2, 'riskLevel': 'Medium'}
            with patch.object(extended_api, 'current_user', return_value={'role': 'Admin'}):
                response = client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json(), predict.return_value)
            predict.assert_called_once_with(1)
