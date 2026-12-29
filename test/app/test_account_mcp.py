import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication

from app.AccountInterface import AccountCard
from app.utils.account import Account

TEST_DOMAIN = "qt-ui"
APP = QApplication.instance() or QApplication([])


class AccountMcpTest(unittest.TestCase):
    def test_copy_uses_selected_card_uuid_without_other_account_fields(self):
        account = Account("student", "private", "测试账户")
        card = AccountCard(account, account.nickname, account.username, account.type, None)
        self.addCleanup(card.close)
        card.setCurrent(False)
        with (patch("app.AccountInterface.QApplication.clipboard") as clipboard,
              patch("app.AccountInterface.InfoBar.success") as success):
            card.copyUuidAction.trigger()
        clipboard.return_value.setText.assert_called_once_with(account.uuid)
        success.assert_called_once()
