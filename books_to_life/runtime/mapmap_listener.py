"""Verify the local MapMap OSC destination without sending a test cue."""

import ctypes
from ctypes import wintypes as win
from pathlib import PureWindowsPath
import socket
from struct import Struct
import sys


# IPv4 MIB_UDPROW_OWNER_PID has three DWORDs. Only the address and
# low 16 bits of the port are in network byte order.
_ROW = Struct('<4sII')
_COUNT = Struct('<I')
_UDP_TABLE_OWNER_PID = 1
_INSUFFICIENT_BUFFER = 122
_QUERY_LIMITED_INFORMATION = 0x1000


def _local_owners(table, port):
    count, = _COUNT.unpack_from(table)
    end = _COUNT.size + count * _ROW.size
    if end > len(table):
        raise OSError('Windows returned an incomplete UDP table.')
    rows = _ROW.iter_unpack(memoryview(table).cast('B')[_COUNT.size:end])
    return {pid for address, raw_port, pid in rows
            if (raw_port & 0xffff) == socket.htons(port)
            and address in (b'\x7f\0\0\x01', b'\0\0\0\0')}


def _owners(port):
    get_table = ctypes.WinDLL('iphlpapi').GetExtendedUdpTable
    get_table.restype = win.DWORD
    get_table.argtypes = [win.LPVOID, win.LPDWORD, win.BOOL, win.ULONG, win.INT, win.ULONG]
    size = win.DWORD(4096)
    # The table may change between sizing and retrieval. Bound retries on a busy PC.
    for _ in range(3):
        table = ctypes.create_string_buffer(size.value)
        status = get_table(table, ctypes.byref(size), False, socket.AF_INET, _UDP_TABLE_OWNER_PID, 0)
        if not status:
            return _local_owners(table, port)
        if status != _INSUFFICIENT_BUFFER:
            raise ctypes.WinError(status)
    raise OSError('The UDP table changed during the check.')


def _executable(pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [win.DWORD, win.BOOL, win.DWORD]
    kernel.OpenProcess.restype = win.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [win.HANDLE, win.DWORD, win.LPWSTR, win.LPDWORD]
    kernel.QueryFullProcessImageNameW.restype = win.BOOL
    kernel.CloseHandle.argtypes = [win.HANDLE]
    kernel.CloseHandle.restype = win.BOOL
    handle = kernel.OpenProcess(_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        path = ctypes.create_unicode_buffer(32768)
        size = win.DWORD(len(path))
        if not kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return PureWindowsPath(path.value).name
    finally:
        kernel.CloseHandle(handle)


def check_mapmap_listener(port):
    """Report socket ownership only. Story confirmation is a separate check."""
    endpoint = f'UDP {port}'
    if sys.platform != 'win32':
        return {'state': 'unknown', 'detail': f'Checking the owner of {endpoint} requires the Windows pod PC.'}
    if type(port) is not int or not 1 <= port <= 65535:
        return {'state': 'error', 'detail': 'Set the MapMap OSC port to a number between 1 and 65535.'}
    try:
        owners = _owners(port)
    except PermissionError:
        return {'state': 'unknown', 'detail': f'Windows denied permission to check {endpoint}. '
                'Run Check setup from the panel on the pod PC.'}
    except (OSError, AttributeError) as error:
        return {'state': 'unknown', 'detail': f'Windows could not check {endpoint}. {error} Retry Check setup.'}
    if not owners:
        return {'state': 'error', 'detail': f'No listener on {endpoint} for 127.0.0.1. Open MapMap and verify its OSC port.'}
    if len(owners) > 1:
        return {'state': 'error', 'reason': 'port_in_use',
                'detail': f'Multiple processes share {endpoint}. Use this port for one MapMap window only.'}
    pid, = owners
    try:
        name = _executable(pid)
    except (OSError, AttributeError) as error:
        reason = 'Windows denied access to the owner.' if isinstance(error, PermissionError) else str(error)
        return {'state': 'unknown', 'reason': 'port_in_use',
                'detail': f'{endpoint} is in use by PID {pid}. {reason} Verify MapMap is open and retry Check setup.'}
    if name.casefold() != 'mapmap.exe':
        return {'state': 'error', 'reason': 'port_in_use',
                'detail': f'{name} (PID {pid}) owns {endpoint}. Check the MapMap OSC port for a conflict.'}
    return {'state': 'ready', 'pid': pid,
            'detail': f'MapMap (PID {pid}) is listening on {endpoint}. Use a test scene to confirm playback.'}
