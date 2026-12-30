"""Try SignalOps as a customer on this computer: register a company, set it up and start research.

    python tools/company_trial.py              # free: reads public pages, uses no paid provider
    python tools/company_trial.py --with-keys  # also uses the search and AI keys in .env, which costs money

It runs the same service mode a hosted SignalOps would, with its own database (data/company-trial.sqlite3). Emails are not
sent: they appear in this window, sign-in link included. Stop it with Ctrl+C. Run it again to carry on where you left off.
"""

import argparse
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OPERATOR = "operator@signalops.example"
# Blank, not unset: a missing value would be filled in from .env.
PAID = ("TAVILY_API_KEY", "OPENAI_API_KEY", "OPENAI_MODEL", "HUNTER_API_KEY")
OFF = ("SIGNALOPS_PUBLIC", "SIGNALOPS_SMTP_HOST", "SIGNALOPS_WEBHOOK_URL", "SIGNALOPS_API_KEY", "SIGNALOPS_TRUST_PROXY", "HUBSPOT_TOKEN",
       "BUCKET_NAME", "AWS_ENDPOINT_URL_S3", "AWS_REGION", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "SIGNALOPS_BACKUP_KEY", "SIGNALOPS_ALERT_WEBHOOK")


def settings(port: int, with_keys: bool) -> dict[str, str]:
    return {
        **dict.fromkeys(OFF if with_keys else (*OFF, *PAID), ""),
        "SIGNALOPS_DB": os.getenv("SIGNALOPS_TRIAL_DB") or str(ROOT / "data" / "company-trial.sqlite3"),
        "SIGNALOPS_ACCOUNTS": "1", "SIGNALOPS_SIGNUPS": "company", "SIGNALOPS_EMAIL_CONSOLE": "1",
        "SIGNALOPS_BASE_URL": f"http://127.0.0.1:{port}", "SIGNALOPS_OWNER_EMAIL": OPERATOR,
        "SIGNALOPS_ALLOWED_HOSTS": "localhost,127.0.0.1",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Try SignalOps as a customer on this computer.")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--with-keys", action="store_true", help="use the paid search and AI keys in .env")
    parser.add_argument("--no-browser", action="store_true")
    options = parser.parse_args()
    os.environ.update(settings(options.port, options.with_keys))
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    (ROOT / "data").mkdir(exist_ok=True)
    address = f"http://127.0.0.1:{options.port}"
    print(f"\n  Register your company:  {address}/register"
          f"\n  Sign in again later:    {address}/signin"
          f"\n  The operator's side:    sign in as {OPERATOR}"
          "\n\n  Emails appear below. Copy the link from there into your browser.\n"
          + ("  Paid search and AI keys are ON.\n" if options.with_keys else "  Paid services are off, so research is free.\n"), flush=True)
    if not options.no_browser:
        def show() -> None:
            time.sleep(3)
            webbrowser.open(address + "/register")
        threading.Thread(target=show, daemon=True).start()
    import uvicorn

    uvicorn.run("signalops.main:app", host="127.0.0.1", port=options.port, log_level="warning")


if __name__ == "__main__":
    main()
