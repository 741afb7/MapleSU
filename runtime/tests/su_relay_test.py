"""Exercise the production relay with real socket/PTY backpressure and short writes."""
import argparse
import errno
import os
import pty
import re
import socket
import struct
import subprocess
import threading
import tty

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--probe', required=True)
args = parser.parse_args()

control, child_control = socket.socketpair()
producer, child_master = socket.socketpair()
terminal, output = pty.openpty()
tty.setraw(output)
payload = bytes(range(256)) * 4096
process = subprocess.Popen([args.probe, str(child_control.fileno()), str(child_master.fileno())],
    stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.PIPE,
    pass_fds=(child_control.fileno(), child_master.fileno()))
child_control.close()
child_master.close()
os.close(output)
failures = []

def send():
    try:
        producer.sendall(payload)
        producer.shutdown(socket.SHUT_WR)
        control.sendall(b'E' + struct.pack('>I', 23))
    except Exception as error:
        failures.append(repr(error))
    finally:
        producer.close()
        control.close()

sender = threading.Thread(target=send, daemon=True)
sender.start()
received = bytearray()
try:
    while True:
        try:
            data = os.read(terminal, 8192)
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            break
        if not data:
            break
        received.extend(data)
    _, error = process.communicate(timeout=10)
    sender.join(timeout=5)
    assert not sender.is_alive() and not failures, failures
    assert process.returncode == 23, (process.returncode, error)
    assert received == payload, (len(received), len(payload))
    match = re.search(rb'relay-moved-bytes=(\d+)', error)
    assert match, error
    moved = int(match[1])
    assert 0 < moved <= 3 * len(payload), (moved, len(payload), 'queued bytes were repeatedly shifted or the probe was inactive')
    print(f'PASS production relay: {len(payload)} exact PTY bytes, short writes, exit=23, memmove={moved}')
finally:
    os.close(terminal)
    if process.poll() is None:
        process.kill()
        process.wait()
