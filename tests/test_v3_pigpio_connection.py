import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from unittest.mock import patch
from types import ModuleType
from runtime_paths import PI_DIR

sys.path.insert(0, str(PI_DIR.parent / "v3"))
from pigpio_connection import connect_local_pigpio


class LoopbackConnectionTest(unittest.TestCase):
    def test_real_module_does_not_call_client_on_unreachable_address_family(self):
        module = ModuleType('test_pigpio')
        module.pi = MagicMock(return_value=MagicMock(connected=True))
        module.show_errors = True
        with patch('pigpio_connection.socket.create_connection',
                   side_effect=[ConnectionRefusedError(),MagicMock()]) as probe:
            _,host = connect_local_pigpio(module)
        self.assertEqual(host,'::1')
        module.pi.assert_called_once_with('::1',8888)
        self.assertEqual(probe.call_count,2)

    def test_reexported_client_uses_implementation_show_errors_and_restores_it(self):
        namespace = {'show_errors':True}
        exec('class Client:\n'
             ' def __init__(self,host,port):\n'
             '  self.banner_enabled = show_errors\n'
             '  self.connected = host == "::1"\n'
             ' def stop(self): pass\n',namespace)
        module = SimpleNamespace(pi=namespace['Client'],show_errors=True)
        connection,host = connect_local_pigpio(module)
        self.assertEqual(host,'::1')
        self.assertFalse(connection.banner_enabled)
        self.assertTrue(namespace['show_errors'])
        self.assertTrue(module.show_errors)

    def test_ipv6_only_daemon_falls_back_and_closes_failed_ipv4(self):
        ipv4, ipv6 = MagicMock(connected=False), MagicMock(connected=True)
        module = SimpleNamespace(pi=MagicMock(side_effect=[ipv4, ipv6]), show_errors=True)
        connection, host = connect_local_pigpio(module)
        self.assertIs(connection, ipv6)
        self.assertEqual(host, "::1")
        self.assertEqual(module.pi.call_args_list[0].args, ("127.0.0.1", 8888))
        self.assertEqual(module.pi.call_args_list[1].args, ("::1", 8888))
        ipv4.stop.assert_called_once()
        ipv6.stop.assert_not_called()
        self.assertTrue(module.show_errors)

    def test_ipv4_daemon_does_not_open_an_extra_client(self):
        ipv4 = MagicMock(connected=True)
        module = SimpleNamespace(pi=MagicMock(return_value=ipv4), show_errors=False)
        self.assertEqual(connect_local_pigpio(module), (ipv4, "127.0.0.1"))
        module.pi.assert_called_once_with("127.0.0.1", 8888)
        self.assertFalse(module.show_errors)

    def test_no_daemon_reports_both_addresses_and_releases_failed_clients(self):
        clients = [MagicMock(connected=False), MagicMock(connected=False)]
        module = SimpleNamespace(pi=MagicMock(side_effect=clients), show_errors=True)
        with self.assertRaisesRegex(RuntimeError, "127.0.0.1 or ::1 port 8888"):
            connect_local_pigpio(module)
        for client in clients:
            client.stop.assert_called_once()
        self.assertTrue(module.show_errors)

    def test_unsupported_ipv4_socket_can_still_connect_over_ipv6(self):
        ipv6 = MagicMock(connected=True)
        module = SimpleNamespace(pi=MagicMock(side_effect=[OSError("no IPv4"), ipv6]))
        self.assertEqual(connect_local_pigpio(module), (ipv6, "::1"))

    def test_unexpected_error_is_not_hidden_and_restores_error_reporting(self):
        module = SimpleNamespace(pi=MagicMock(side_effect=ValueError("bad client")), show_errors=True)
        with self.assertRaisesRegex(ValueError, "bad client"):
            connect_local_pigpio(module)
        self.assertTrue(module.show_errors)


if __name__ == "__main__":
    unittest.main()
