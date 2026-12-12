[Русский](README.md) · English

# Sitecta Desktop

A Windows desktop workspace for reviewing company websites and organizing sales opportunities. The client combines campaign management, website analysis, local previews, draft outreach and CRM notes. The interface is in Russian.

**This repository contains the desktop client.** The licensing service, signing keys, customer records and commercial deployment infrastructure are excluded. The desktop UI requires activation, including in demo mode. You can run the core tests without an account.

## Before you begin

On GitHub choose **Code → Download ZIP**. Extract the entire archive. On Windows open the folder containing `DESKTOP.py`, type `powershell` in the File Explorer address bar and press Enter. Check that `Get-ChildItem` lists that file. If you see only a folder, open it and repeat.

Run the commands in order. If a command fails, stop and check the troubleshooting section below. Use PowerShell on Windows and Bash on Linux.

Install [Python for Windows](https://www.python.org/downloads/windows/), reopen PowerShell and check your interpreter version.

```powershell
py -3.13 --version
```

Expect Python 3.13.x. The `.venv` directory isolates project dependencies. The commands below work without activating it.

## Install on Windows

Use 64-bit Python 3.13 and PowerShell. Open the folder containing `DESKTOP.py` and run these commands in a fresh checkout.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

If you already have a local `.env`, keep it and compare it with the [configuration template](.env.example). For browser-based rendering and screenshots, install Chromium as well.

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
```

## Verify the installation without activation

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests
```

The [core tests](tests/test_core.py) exercise contact extraction, scoring and CRM storage with sample inputs and temporary databases. They do not activate the client or verify live services.

## Configure and start the desktop client

1. Ask the operator of your licensing service for the server URL, verification public key and an activation code.
2. Set `LICENSE_SERVER_URL` in `.env`. Place the public key at `app/license_public.pem` or update `LICENSE_PUBLIC_KEY_FILE` to its project-relative path.
3. Start the client and enter the activation code in the activation window.

```powershell
.\.venv\Scripts\python.exe DESKTOP.py
```

For a separate sample workspace, start with `DESKTOP.py --investor-demo` after activation. Demo data is generated under `investor_demo/`. Normal operation stores local state in `data/`. Both directories are private.

## Optional services

| Feature | Configuration |
| --- | --- |
| Company search | Set the matching 2GIS or Yandex key and enable its provider |
| Performance checks | Set `PAGESPEED_API_KEY` and enable PageSpeed |
| AI analysis | Set `OPENAI_API_KEY` and enable only the desired analysis features |
| Notifications | Set the Telegram bot token, destination chat and allowed user IDs |
| CRM export | Set the webhook or amoCRM credentials for your installation |

Restart after editing the configuration. Keep tokens, activation codes, webhook URLs and private keys out of Git. For startup diagnostics, review `data/ui_boot.log` locally. It can contain local file paths.

## Remote installation

Install the desktop client in a Windows VM with a graphical session using the same steps. Launch it inside the remote desktop session. No inbound web listener is needed for this client. The license service must be provided separately. This package does not include a server image or a browser UI.

## Ubuntu 24.04 LTS

Start with a clean machine and a user with `sudo` access. Open a terminal or connect over SSH. Copy the HTTPS URL from **Code → HTTPS** on GitHub. Paste it when prompted by `read`. For private repositories use authenticated Git or transfer the extracted folder and skip cloning.

```bash
cat /etc/os-release
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip
cd ~
read -rp "GitHub HTTPS URL: " REPO_URL
git clone "$REPO_URL" sitecta
cd sitecta
ls -a
```

Confirm that `README.md` and `.env.example` appear in the listing. Skip cloning on subsequent runs.

### Headless checks

The Linux steps cover code checks only. Use Windows for the desktop UI.

```bash
python3 --version
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q tests
```

A successful run ends with `15 passed`. Tests use temporary databases and do not open the activation dialog. These instructions have not been validated on a separate Linux machine.

## First run and maintenance

Once activated, close the regular window and start the demo workspace from PowerShell.

```powershell
.\.venv\Scripts\python.exe DESKTOP.py --investor-demo
```

Open a sample company record and confirm that the demo uses its own workspace. To return to normal mode, close the app and relaunch without the flag.

Before updating, close the app and back up `data/` and `.env` privately. For Git installations run `git pull --ff-only`, reinstall dependencies and repeat the tests. Extract ZIP updates into a separate directory. Do not copy the previous `.venv`.

## Troubleshooting

| Symptom | Action |
| --- | --- |
| `py` not found | Reopen the terminal after installing Python and check `py -3.13 --version` |
| PySide6 missing | Reinstall requirements using the same .venv |
| Chromium missing | Repeat the browser installation command above |
| Activation window | This is expected. Confirm the server URL and public key with the operator |
| Window closes immediately | Start from PowerShell and review `Get-Content data\ui_boot.log -Tail 20` |
