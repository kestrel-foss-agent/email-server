"""Retrieve an attachment with stock Thunderbird in a fresh, disposable NSS profile."""
import json
from pathlib import Path
import subprocess
import sys
import time
import zipfile

from marionette_driver.addons import Addons
from marionette_driver.marionette import Marionette

from enrollment import ROOT

name, = sys.argv[1:]
home = Path.home()
profile = home / 'profile'
profile.mkdir(mode=0o700)
downloads = home / 'downloads'
downloads.mkdir(mode=0o700)
prefs = {
    'mail.accountmanager.accounts': 'account1', 'mail.accountmanager.defaultaccount': 'account1',
    'mail.account.account1.server': 'server1', 'mail.account.account1.identities': 'id1',
    'mail.identity.id1.useremail': name + '@reference.invalid', 'mail.identity.id1.fullName': name,
    'mail.server.server1.type': 'imap', 'mail.server.server1.hostname': 'localhost',
    'mail.server.server1.port': 19993, 'mail.server.server1.userName': name,
    'mail.server.server1.socketType': 3, 'mail.server.server1.authMethod': 7,
    'mail.server.server1.using_subscription': False, 'mail.server.server1.login_at_startup': True,
    'security.default_personal_cert': 'Select Automatically',
    'mail.shell.checkDefaultClient': False, 'mailnews.start_page.enabled': False,
    'datareporting.policy.dataSubmissionEnabled': False, 'mail.provider.enabled': False,
    'browser.download.folderList': 2, 'browser.download.dir': str(downloads),
    'browser.download.useDownloadDir': True, 'marionette.port': 2828,
}
(profile / 'user.js').write_text(''.join(f'user_pref({json.dumps(k)}, {json.dumps(v)});\n' for k,v in prefs.items()))


def run(*args):
    subprocess.run(args, check=True, capture_output=True, timeout=12)


db = 'sql:' + str(profile)
run('certutil', '-N', '--empty-password', '-d', db)
run('certutil', '-A', '-d', db, '-n', 'Lab server CA', '-t', 'C,,', '-i', ROOT / 'server-ca.crt')
run('certutil', '-A', '-d', db, '-n', 'Lab client CA', '-t', 'T,,', '-i', ROOT / 'client-ca.crt')
bundle = home / 'identity.p12'
run('openssl', 'pkcs12', '-export', '-inkey', home / 'credentials/client.key', '-in', home / 'credentials/client.crt',
    '-certfile', ROOT / 'client-ca.crt', '-out', bundle, '-passout', 'pass:')
run('pk12util', '-i', bundle, '-d', db, '-W', '', '-K', '')
bundle.unlink()
manifest = {'manifest_version': 2, 'name': 'IMAP attachment test', 'version': '1.0',
            'browser_specific_settings': {'gecko': {'id': 'readback@overnet.invalid'}},
            'permissions': ['accountsRead', 'messagesRead', 'downloads'], 'background': {'scripts': ['test.js']}}
addon = home / 'readback.xpi'
with zipfile.ZipFile(addon, 'w') as z:
    z.writestr('manifest.json', json.dumps(manifest))
    z.writestr('test.js', 'const accountName = ' + json.dumps(name) + ';\n' +
               Path(__file__).with_name('read-attachment.js').read_text())

with (home / 'thunderbird.log').open('wb') as log:
    tb = subprocess.Popen(['thunderbird', '-no-remote', '-profile', profile, '--marionette',
                           '--remote-allow-system-access'], stdout=log, stderr=log)
    try:
        session = Marionette(host='127.0.0.1', port=2828)
        session.raise_for_port(timeout=30)
        session.start_session()
        session.set_context('chrome')
        session.execute_script("""
          const {MailServices} = ChromeUtils.importESModule("resource:///modules/MailServices.sys.mjs");
          const server = MailServices.accounts.getIncomingServer("server1");
          server.rootFolder.getFolderWithFlags(Ci.nsMsgFolderFlags.Inbox).updateFolder(null);
        """)
        Addons(session).install(str(addon), temp=True)
        deadline = time.monotonic() + 50
        target = downloads / (name + '.bin')
        complete = downloads / 'attachment-complete.txt'
        while not complete.exists() and time.monotonic() < deadline:
            error = downloads / 'failure.txt'
            if error.exists():
                raise AssertionError(error.read_text())
            time.sleep(.25)
        assert complete.exists(), 'Thunderbird did not confirm the attachment download'
        expected = bytes(range(256))
        actual = target.read_bytes()
        assert actual == (expected if name == 'alice' else expected[::-1]), (
            f'Thunderbird saved {len(actual)} bytes but attachment content did not match')
        print('PASS Thunderbird saved ' + name + '.bin with all 256 original bytes', flush=True)
    finally:
        tb.terminate()
        try:
            tb.wait(timeout=8)
        except subprocess.TimeoutExpired:
            tb.kill()
            tb.wait()
