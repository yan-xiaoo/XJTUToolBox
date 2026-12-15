import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from auth import ServerError
from app.sessions.ss_session import SsSession
from ss import SsActivity, SsError
from ss.activity import APP_BASE, APP_INDEX, APP_NAME, PUB_BASE

TEST_DOMAIN = "auth-session"
TEST_REGRESSION = True


def response(url, *, code=0, status=200, html=None):
    payload = {"code": code}
    return SimpleNamespace(
        url=url, status_code=status,
        headers={"Content-Type": "text/html" if html else "application/json"},
        json=Mock(side_effect=ValueError) if html else Mock(return_value=payload),
        text=html or json.dumps(payload),
    )


class SsSessionTest(unittest.TestCase):
    def setUp(self):
        self.session = SsSession()
        self.addCleanup(self.session.close)
        self.session.perform_cas_login = Mock()
        self.request = self.session.backend.session.request = Mock()
        self.index = response(APP_INDEX, html='<script>WIS_CONFIG = {APPID: "123"}</script>')
        self.role = f"{PUB_BASE}/MobileCommon/getSelRoleConfig.do"
        self.menu = f"{PUB_BASE}/MobileCommon/getMenuInfo.do"
        self.mine = f"{APP_BASE}/myInfoController/getWdbmInfo.do"

    def test_login_sets_role_then_probes_protected_endpoint(self):
        self.request.side_effect = [self.index, response(self.role), response(self.menu), response(self.mine)]
        self.assertTrue(self.session.ensure_login("fixture", ""))
        self.assertTrue(self.session.has_login)
        self.assertFalse(self.session.ensure_login("fixture", ""))
        self.session.perform_cas_login.assert_called_once()
        calls = self.request.call_args_list
        self.assertEqual([c.args for c in calls], [
            ("GET", APP_INDEX), ("POST", self.role), ("POST", self.menu), ("POST", self.mine),
        ])
        for call in calls[1:3]:
            self.assertEqual(json.loads(call.kwargs["data"]["data"]), {"APPID": "123", "APPNAME": APP_NAME})

    def test_role_failure_does_not_set_logged_in(self):
        self.request.side_effect = [self.index, response(self.role, code=1), response(self.menu)]
        with self.assertRaises(ServerError):
            self.session.ensure_login("fixture", "")
        self.assertFalse(self.session.has_login)
        self.assertEqual(self.request.call_count, 2)

    def test_failed_index_does_not_attempt_to_assign_a_role(self):
        self.request.return_value = response(APP_INDEX, status=503)
        with self.assertRaises(ServerError):
            self.session.ensure_login("fixture", "")
        self.request.assert_called_once()
        self.assertFalse(self.session.has_login)

    def test_expired_session_does_not_replay_writes(self):
        self.session.ensure_login = Mock()
        self.session._remember_login_context("fixture", "", {}, True)
        api = SsActivity(self.session)
        for submit, path in (
            (lambda: api.apply("A1"), "hdController/saveActivityApply.do"),
            (lambda: api.cancel("A1"), "ykHdController/cancelBm.do"),
            (lambda: api.sign_in("A1", "ABC123"), "ykHdController/saveCcQdqt.do"),
        ):
            with self.subTest(path=path):
                url = f"{APP_BASE}/{path}"
                self.request.reset_mock()
                self.request.side_effect = lambda method, target, **kw: (
                    response(url, html="<html>expired</html>") if target == url else response(target)
                )
                with self.assertRaises(SsError):
                    submit()
                self.assertEqual(sum(c.args[1] == url for c in self.request.call_args_list), 1)
                self.session.ensure_login.assert_not_called()
