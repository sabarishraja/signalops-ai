"""Test a Resend key with a real email, and save it for the server once the email arrived.

    python tools/email_setup.py you@example.com                    # sends one test email, saves nothing
    python tools/email_setup.py you@example.com --save signalops   # then saves the settings on that Fly app

Run it in your own terminal. It asks for the key without showing it, so the key is not in a chat, a file or the shell's
history. Saved settings are staged: the running server does not restart, and reads them at the next release.
"""

import argparse
import getpass
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from signalops.mailer import Mailer  # noqa: E402

HOST, PORT, USER = "smtp.resend.com", 587, "resend"
SENDER = "SignalOps <hello@signalops.sabarishraja.com>"


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Test Resend, and save its settings.")
    parser.add_argument("to", help="your own address, which gets the test email")
    parser.add_argument("--sender", default=SENDER, help="must use the domain that Resend verified")
    parser.add_argument("--save", metavar="APP", help="the Fly app to save the settings on")
    options = parser.parse_args(arguments)

    key = getpass.getpass("Resend API key (nothing shows while you paste): ").strip()
    if not key.startswith("re_") or len(key.split()) != 1:
        print("That is not a Resend key. They start with re_.")
        return 1
    mailer = Mailer(host=HOST, port=PORT, user=USER, sender=options.sender, password=key)
    if not mailer.send(options.to, "SignalOps test email", "Email from SignalOps works. Check that this did not land in spam.\n"):
        print("Resend refused it. Check that the domain says Verified, that the key may send from it, and that the key is complete.")
        return 1
    print(f"Resend accepted a test email to {options.to}.")
    if not options.save:
        return 0
    if input("Did it arrive, outside spam? Then save the settings [y/N]: ").strip().casefold() not in ("y", "yes"):
        print("Nothing was saved.")
        return 1
    values = {"HOST": HOST, "PORT": PORT, "USER": USER, "PASSWORD": key, "FROM": options.sender}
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
