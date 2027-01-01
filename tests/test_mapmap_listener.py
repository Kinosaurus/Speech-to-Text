"""Readiness checks use local Windows listener metadata, never an OSC packet."""

from struct import pack
import unittest
from unittest.mock import patch

from books_to_life.runtime import mapmap_listener as listener


class MapMapListenerTests(unittest.TestCase):
    def test_windows_ipv4_table_filters_only_the_local_destination(self):
        def row(ip, port, pid):
            return bytes(ip) + pack('>H', port) + pack('<HI', 0xdead, pid)

        table = pack('<I', 5) + b''.join((
            row((127, 0, 0, 1), 12346, 72),
            row((0, 0, 0, 0), 12346, 91),
            row((10, 0, 0, 1), 12346, 99),
            row((127, 0, 0, 1), 12345, 102),
            row((127, 0, 0, 1), 12346, 72),
        ))
        self.assertEqual(listener._local_owners(table, 12346), {72, 91})
        self.assertEqual(listener._local_owners(table, 12345), {102})
        self.assertEqual(listener._local_owners(table, 12347), set())
        with self.assertRaises(OSError):
            listener._local_owners(table[:-1], 12346)

    def check(self, owners, executable=None):
        with patch.object(listener.sys, 'platform', 'win32'), \
                patch.object(listener, '_owners', side_effect=[owners]) as lookup, \
                patch.object(listener, '_executable', side_effect=[executable]) as image:
            result = listener.check_mapmap_listener(12346)
            lookup.assert_called_once_with(12346)
            if isinstance(owners, set) and len(owners) == 1:
                image.assert_called_once_with(next(iter(owners)))
            else:
                image.assert_not_called()
            return result

    def test_ready_requires_a_single_confirmed_mapmap_process(self):
        result = self.check({531}, 'MapMap.EXE')
        self.assertEqual(result['state'], 'ready')
        self.assertEqual(result['pid'], 531)
        self.assertIn('UDP 12346', result['detail'])

    def test_missing_listener_can_be_launched_but_wrong_and_shared_owners_cannot(self):
        absent = self.check(set())
        self.assertEqual(absent['state'], 'error')
        self.assertNotIn('reason', absent)
        self.assertIn('Open MapMap', absent['detail'])
        other = self.check({531}, 'OtherMapMap.exe')
        self.assertIn('OtherMapMap.exe', other['detail'])
        for occupied in (other, self.check({531, 532})):
            self.assertEqual(occupied['state'], 'error')
            self.assertEqual(occupied['reason'], 'port_in_use')
            self.assertNotIn('pid', occupied)

    def test_unreadable_table_and_process_are_never_treated_as_offline(self):
        for error in (PermissionError(), OSError('Owner exited')):
            unavailable = self.check(error)
            self.assertEqual(unavailable['state'], 'unknown')
            self.assertIn('UDP 12346', unavailable['detail'])
            busy = self.check({531}, error)
            self.assertEqual(busy['state'], 'unknown')
            self.assertEqual(busy['reason'], 'port_in_use')
            self.assertIn('PID 531', busy['detail'])
        self.assertIn('denied permission', self.check(PermissionError())['detail'])

    def test_unsupported_host_and_invalid_port_do_not_guess(self):
        with patch.object(listener, '_owners') as lookup:
            with patch.object(listener.sys, 'platform', 'linux'):
                self.assertEqual(listener.check_mapmap_listener(12346)['state'], 'unknown')
            with patch.object(listener.sys, 'platform', 'win32'):
                for port in (0, 65536, '12346', True):
                    self.assertEqual(listener.check_mapmap_listener(port)['state'], 'error')
            lookup.assert_not_called()


if __name__ == '__main__':
    unittest.main()
