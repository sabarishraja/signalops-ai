"""Test Gmail or Resend with a real email, and save the settings for the server once the email arrived.

    python tools/email_setup.py you@example.com --gmail new.account@gmail.com                    # sends one test email
    python tools/email_setup.py you@example.com --gmail new.account@gmail.com --save signalops   # then saves on that Fly app
    python tools/email_setup.py you@example.com --save signalops                                 # the same with Resend

Run it in your own terminal. It asks for the key or app password without showing it, so it is not in a chat, a file or the shell's
history. Saved settings are staged: the running server does not restart, and reads them at the next release.
"""

import argparse
import getpass
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from signalops.mailer import Mailer  # noqa: E402

HOST, PORT, USER = "smtp.resend.com", 587, "resend"
GMAIL = "smtp.gmail.com"
SENDER = "SignalOps <hello@signalops.sabarishraja.com>"


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Test Gmail or Resend, and save the settings.")
    parser.add_argument("to", help="your own address, which gets the test email")
    parser.add_argument("--sender", default=SENDER, help="for Resend: must use the domain it verified")
    parser.add_argument("--gmail", metavar="ADDRESS", help="send from this Gmail account instead of Resend")
    parser.add_argument("--save", metavar="APP", help="the Fly app to save the settings on")
    options = parser.parse_args(arguments)

    if options.gmail:
        host, user, sender = GMAIL, options.gmail, f"SignalOps <{options.gmail}>"
        key = "".join(getpass.getpass("Gmail app password, 16 letters (nothing shows while you paste): ").split())  # Google shows it with spaces.
        if not re.fullmatch(r"[a-z]{16}", key):
            print("That is not an app password. Google makes them at https://myaccount.google.com/apppasswords. Never use your normal password here.")
            return 1
    else:
        host, user, sender = HOST, USER, options.sender
        key = getpass.getpass("Resend API key (nothing shows while you paste): ").strip()
        if not key.startswith("re_") or len(key.split()) != 1:
            print("That is not a Resend key. They start with re_.")
            return 1
    mailer = Mailer(host=host, port=PORT, user=user, sender=sender, password=key)
    if not mailer.send(options.to, "SignalOps test email", "Email from SignalOps works. Check that this did not land in spam.\n"):
        print("Gmail refused it. Check the address, and make a new app password." if options.gmail else
              "Resend refused it. Check that the domain says Verified, that the key may send from it, and that the key is complete.")
        return 1
    print(f"{host} accepted a test email to {options.to}.")
    if not options.save:
        return 0
    if input("Did it arrive, outside spam? Then save the settings [y/N]: ").strip().casefold() not in ("y", "yes"):
        print("Nothing was saved.")
        return 1
    values = {"HOST": host, "PORT": PORT, "USER": user, "PASSWORD": key, "FROM": sender}
    lines = "".join(f"SIGNALOPS_SMTP_{name}={value}\n" for name, value in values.items())
    try:
        done = subprocess.run(["flyctl", "secrets", "import", "--stage", "--app", options.save], input=lines, text=True, encoding="utf-8")
    except FileNotFoundError:
        print("flyctl was not found, so the settings were not saved.")
        return 1
    print(f"Saved on {options.save}, for its next release." if done.returncode == 0 else "Fly refused them, so they were not saved.")
    return 1 if done.returncode else 0


if __name__ == "__main__":
    sys.exit(main())
