"""Configure Gmail SMTP for the existing Vercel API project. Never print secrets."""
import getpass
import glob
import os
import re
import shutil
import smtplib
import ssl
import subprocess
import sys

PROJECT = "prj_bXrypxrAQ9EyuIMWfrx0jAbMIgO3"
SCOPE = "campus-marketplace2"


def main():
    cli = shutil.which("vercel") or next(iter(glob.glob(os.path.expanduser(
        "~/.npm/_npx/*/node_modules/.bin/vercel"
    ))), None)
    if not cli:
        sys.exit("Vercel CLI not found. Install or log in to the Vercel CLI first.")
    address = input("Gmail sender address: ").strip().lower()
    password = getpass.getpass("Google App Password (hidden): ").replace(" ", "")
    if not re.fullmatch(r"[^\s@]+@gmail\.com", address) or len(password) != 16:
        sys.exit("Enter a Gmail address and a 16-character Google App Password.")
    print("This will configure the production API to send email from this Gmail account.")
    if input("Type CONNECT GMAIL to continue: ").strip() != "CONNECT GMAIL":
        sys.exit("Cancelled.")
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as client:
            client.ehlo()
            client.starttls(context=ssl.create_default_context())
            client.ehlo()
            client.login(address, password)
    except Exception:
        sys.exit("Gmail authentication failed. No Vercel settings were changed.")

    values = {
        "SMTP_HOST": "smtp.gmail.com",
        "SMTP_PORT": "587",
        "SMTP_STARTTLS": "true",
        "SMTP_USERNAME": address,
        "SMTP_PASSWORD": password,
        "EMAIL_FROM": address,
    }
    for name, value in values.items():
        command = [cli, "env", "add", name, "production", "--project", PROJECT,
                   "--scope", SCOPE, "--force", "--sensitive", "--yes"]
        result = subprocess.run(command, input=value + "\n", text=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode:
            sys.exit(f"Could not set {name}. Some settings may already be updated. Check Vercel and rerun.")
        print(f"Configured {name}.")
    print("Redeploying the existing API with the new settings.")
    result = subprocess.run([cli, "redeploy", "https://project-studio-api.vercel.app",
                             "--environment", "production", "--scope", SCOPE],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        sys.exit("Settings saved. Redeploy project-studio-api from Vercel to apply them.")
    print("Gmail configured and API redeployed. Test a new invitation in Project Studio.")


if __name__ == "__main__":
    main()
