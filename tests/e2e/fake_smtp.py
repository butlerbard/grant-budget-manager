"""Local fake SMTP server: stores messages as .eml; rejects recipients containing 'fail'. Usage: fake_smtp.py <outdir> <port>"""
import sys, time, pathlib, itertools
from aiosmtpd.controller import Controller
out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True); port = int(sys.argv[2])
counter = itertools.count(1)
class H:
    async def handle_RCPT(self, server, session, envelope, address, rcpt_options):
        if 'fail' in address: return '550 mailbox unavailable (test)'
        envelope.rcpt_tos.append(address); return '250 OK'
    async def handle_DATA(self, server, session, envelope):
        (out / f"{next(counter):03d}_{envelope.rcpt_tos[0]}.eml").write_bytes(envelope.content); return '250 OK'
c = Controller(H(), hostname='127.0.0.1', port=port); c.start(); print('smtp up', flush=True)
while True: time.sleep(3600)
