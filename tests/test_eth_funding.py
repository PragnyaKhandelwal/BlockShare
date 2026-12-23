"""Wallet top-ups from the operator account (issue #17). No chain is needed: w3 is mocked."""
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings
from web3 import Web3

from blockshare.settings import eth_amount_settings
from coordination.base import CoordinationError
from coordination.blockchain import _wallet
from coordination.eth import FUND_GAS_LIMIT, ChainClient, OperatorFundsError

USER = "0x00000000000000000000000000000000000000aa"
GAS_PRICE = Web3.to_wei(1, "gwei")


def eth(amount: str) -> int:
    return Web3.to_wei(Decimal(amount), "ether")


class FundTests(SimpleTestCase):
    def chain(self, user_eth: str, operator_eth: str) -> ChainClient:
        client = ChainClient("http://127.0.0.1:1")  # never contacted: w3 is replaced below
        balances = {Web3.to_checksum_address(USER): eth(user_eth), client.operator.address: eth(operator_eth)}
        w3 = MagicMock()
        w3.eth.get_balance.side_effect = lambda addr: balances[addr]
        w3.eth.gas_price = GAS_PRICE
        w3.eth.chain_id = 31337
        w3.eth.get_transaction_count.return_value = 0
        w3.eth.wait_for_transaction_receipt.return_value = MagicMock(status=1)
        client.w3 = w3
        return client

    @override_settings(WALLET_FUNDING_ETH=Decimal("1"), WALLET_MIN_ETH=Decimal("0.5"))
    def test_insufficient_operator_balance_raises_without_sending(self):
        client = self.chain(user_eth="0", operator_eth="0.05")
        with self.assertRaises(OperatorFundsError) as ctx:
            client.fund(USER)
        message = str(ctx.exception)
        self.assertIn("Operator wallet has 0.05 ETH, cannot fund 1 ETH", message)
        self.assertIn("lower WALLET_FUNDING_ETH or top up the operator", message)
        client.w3.eth.send_raw_transaction.assert_not_called()

    @override_settings(WALLET_FUNDING_ETH=Decimal("1"), WALLET_MIN_ETH=Decimal("0.5"))
    def test_operator_must_also_cover_gas(self):
        # Exactly the funding amount, but nothing left for the 21000 * gasPrice fee.
        client = self.chain(user_eth="0", operator_eth="1")
        with self.assertRaises(OperatorFundsError):
            client.fund(USER)
        client.w3.eth.send_raw_transaction.assert_not_called()

    @override_settings(WALLET_FUNDING_ETH=Decimal("0.005"), WALLET_MIN_ETH=Decimal("0.002"))
    def test_wallet_above_minimum_is_not_topped_up(self):
        client = self.chain(user_eth="0.003", operator_eth="0")  # an empty operator must not matter
        self.assertFalse(client.fund(USER))
        client.w3.eth.send_raw_transaction.assert_not_called()

    @override_settings(WALLET_FUNDING_ETH=Decimal("0.005"), WALLET_MIN_ETH=Decimal("0.002"))
    def test_normal_top_up_sends_funding_amount(self):
        client = self.chain(user_eth="0.001", operator_eth="10")
        with patch.object(client.operator, "sign_transaction", wraps=client.operator.sign_transaction) as sign:
            self.assertTrue(client.fund(USER))
        tx = sign.call_args.args[0]
        self.assertEqual(tx["value"], eth("0.005"))
        self.assertEqual(tx["to"], Web3.to_checksum_address(USER))
        self.assertEqual((tx["gas"], tx["gasPrice"]), (FUND_GAS_LIMIT, GAS_PRICE))
        client.w3.eth.send_raw_transaction.assert_called_once()

    @override_settings(WALLET_FUNDING_ETH=Decimal("1"), WALLET_MIN_ETH=Decimal("0.5"))
    def test_wallet_helper_turns_funding_failure_into_coordination_error(self):
        """Views catch CoordinationError: the operator message reaches the user instead of a 500."""
        client = self.chain(user_eth="0", operator_eth="0.05")
        with patch("coordination.blockchain.account_for", return_value=MagicMock(address=USER)):
            with self.assertRaisesMessage(CoordinationError, "Operator wallet has 0.05 ETH"):
                _wallet(client, user=None)
        client.w3.eth.send_raw_transaction.assert_not_called()


class FundingSettingsTests(SimpleTestCase):
    def test_minimum_defaults_to_half_of_funding(self):
        self.assertEqual(eth_amount_settings({"WALLET_FUNDING_ETH": "0.005"}), (Decimal("0.005"), Decimal("0.0025")))
        self.assertEqual(eth_amount_settings({}), (Decimal("1"), Decimal("0.5")))

    def test_explicit_values_are_parsed_as_decimal(self):
        funding, minimum = eth_amount_settings({"WALLET_FUNDING_ETH": "0.005", "WALLET_MIN_ETH": "0.002"})
        self.assertEqual((funding, minimum), (Decimal("0.005"), Decimal("0.002")))
        self.assertIsInstance(minimum, Decimal)

    def test_invalid_or_negative_values_fail_clearly(self):
        for env in ({"WALLET_FUNDING_ETH": "lots"}, {"WALLET_FUNDING_ETH": "-1"},
                    {"WALLET_MIN_ETH": "-0.1"}, {"WALLET_MIN_ETH": "NaN"}, {"WALLET_FUNDING_ETH": "inf"}):
            with self.subTest(env=env), self.assertRaises(ImproperlyConfigured) as ctx:
                eth_amount_settings(env)
            self.assertIn(next(iter(env)), str(ctx.exception))
