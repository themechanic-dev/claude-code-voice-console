import ssl
import sys
import types
import unittest
from unittest import mock

from voice_console import tls


class ClientContext(unittest.TestCase):
    def test_the_systems_verifier_when_truststore_is_there(self):
        made = []
        truststore = types.SimpleNamespace(SSLContext=lambda protocol: made.append(protocol) or "truststore's")
        with mock.patch.dict(sys.modules, {"truststore": truststore}):
            self.assertEqual(tls.client_context(), "truststore's")
        self.assertEqual(made, [ssl.PROTOCOL_TLS_CLIENT])

    def test_pythons_own_without_it(self):
        with mock.patch.dict(sys.modules, {"truststore": None}):
            context = tls.client_context()
        self.assertIsInstance(context, ssl.SSLContext)
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)


if __name__ == "__main__":
    unittest.main()
