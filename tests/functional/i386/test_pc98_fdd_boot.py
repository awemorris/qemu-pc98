#!/usr/bin/env python3
#
# SPDX-License-Identifier: GPL-2.0-or-later
#
"""PC-98 floppy IPL boot tests."""

import socket
import subprocess
import time

from qemu_test import QemuSystemTest


class PC98FddBootTest(QemuSystemTest):
    # Exit through isa-debug-exit with value 0x2a.  In particular, bytes
    # 510-511 remain zero: PC-98 firmware does not require the IBM PC 55AA
    # marker.
    IPL = bytes.fromhex('ba0105b82a00effaf4ebfc')
    # INT 18h AH=0Ah (25 rows, 80 columns, vertical-line attributes), then
    # write 'S' to the status-row page (A000:1F14 / A200:1F14) and a space
    # to the page-0 last row (A000:0F14 / A200:0F14).  With the 24+1
    # partition the bottom screen row comes from 1F00h; without it the
    # same row comes from 0F00h and stays blank.  The two-page text VRAM
    # layout and the 1F00h status row are documented in the PC-9801
    # Programmer's Bible; np21w's maketext.c renders the same mapping.
    STATUS_IPL = bytes.fromhex(
        'b40a30c0cd18'
        'b800a08ec0bf141fb85300ab'
        'b800a28ec0bf141fb0e1aa'
        'b800a08ec0bf140fb82000ab'
        'b800a28ec0bf140fb0e1aa'
        'fbf4ebfc')
    DEBUG_EXIT_STATUS = (0x2a << 1) | 1

    def boot_floppy(self, name, size, ipl=None):
        image = self.scratch_file(name)
        with open(image, 'wb') as floppy:
            floppy.truncate(size)
            floppy.write(ipl or self.IPL)

        proc = subprocess.run(
            [self.qemu_bin,
             '-M', 'pc9821',
             '-accel', 'tcg',
             '-display', 'none',
             '-monitor', 'none',
             '-serial', 'none',
             '-boot', 'a',
             '-device', 'isa-debug-exit,iobase=0x501,iosize=0x2',
             '-drive', f'if=floppy,format=raw,readonly=on,file={image}'],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=10,
            check=False)

        self.assertEqual(proc.returncode, self.DEBUG_EXIT_STATUS,
                         'PC-98 IPL did not report success:\n' + proc.stdout)

    def test_1200k_ipl_without_ibmpc_signature(self):
        self.boot_floppy('pc98-1200k.img', 2 * 80 * 15 * 512)

    def test_1232k_native_ipl_without_ibmpc_signature(self):
        self.boot_floppy('pc98-1232k.img', 2 * 77 * 8 * 1024)

    def test_1440k_ipl_without_ibmpc_signature(self):
        self.boot_floppy('pc98-1440k.img', 2 * 80 * 18 * 512)

    @staticmethod
    def _free_port():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(('127.0.0.1', 0))
            return sock.getsockname()[1]

    @staticmethod
    def _hmp_read(sock):
        buf = b''
        while not buf.rstrip().endswith(b'(qemu)'):
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError('HMP connection closed')
            buf += chunk
        return buf

    @classmethod
    def _hmp_connect(cls, port):
        sock = socket.create_connection(('127.0.0.1', port), timeout=5)
        sock.settimeout(5)
        cls._hmp_read(sock)
        return sock

    @staticmethod
    def _hmp_command(sock, command):
        sock.sendall(command.encode() + b'\n')
        return PC98FddBootTest._hmp_read(sock)

    @staticmethod
    def _read_ppm(path):
        with open(path, 'rb') as ppm:
            if ppm.readline().strip() != b'P6':
                raise AssertionError('unexpected screendump format')
            line = ppm.readline()
            while line.startswith(b'#'):
                line = ppm.readline()
            width, height = map(int, line.split())
            if int(ppm.readline()) != 255:
                raise AssertionError('unexpected screendump depth')
            return width, height, ppm.read(width * height * 3)

    def test_compat_bios_24plus1_status_row(self):
        # No guest operating system is needed.  The IPL puts 'S' in the
        # status-row page (1F00h) and a space in the page-0 last row
        # (0F00h); the bottom row of the screendump shows which one the
        # 24+1 display partition selected.
        image = self.scratch_file('pc98-status.img')
        with open(image, 'wb') as floppy:
            floppy.truncate(2 * 80 * 15 * 512)
            floppy.write(self.STATUS_IPL)
        ppm = self.scratch_file('pc98-status.ppm')
        port = self._free_port()
        proc = subprocess.Popen(
            [self.qemu_bin,
             '-M', 'pc9821',
             '-accel', 'tcg',
             '-display', 'none',
             '-serial', 'none',
             '-boot', 'a',
             '-monitor', f'tcp:127.0.0.1:{port},server=on,wait=off',
             '-drive', f'if=floppy,format=raw,readonly=on,file={image}'],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            deadline = time.time() + 10
            while True:
                try:
                    sock = self._hmp_connect(port)
                    break
                except OSError:
                    if time.time() > deadline:
                        proc.kill()
                        out = proc.communicate()[0].decode(errors='replace')
                        self.fail('HMP did not start:\n' + out)
                    time.sleep(0.25)
            try:
                time.sleep(2)
                self._hmp_command(sock,
                                  'screendump ' + ppm.replace('\\', '/'))
            finally:
                sock.close()
            width, _height, pixels = self._read_ppm(ppm)
            lit = 0
            for y in range(_height - 16, _height):
                for x in range(80, 88):
                    i = (y * width + x) * 3
                    if pixels[i] + pixels[i + 1] + pixels[i + 2] > 300:
                        lit += 1
            self.assertGreater(lit, 10,
                               'status row did not come from 1F00h')
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == '__main__':
    QemuSystemTest.main()
