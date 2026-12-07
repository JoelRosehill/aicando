<h1 align="center">AICanDo</h1>

<p align="center">
  <em>A phone-controlled desktop assistant that looks at your screen, asks DeepSeek what to do and runs the approved action.</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/client-python-3776ab?style=flat-square&labelColor=0a0a0a&logo=python&logoColor=white">
  <img src="https://img.shields.io/badge/ai-deepseek-4d6bfe?style=flat-square&labelColor=0a0a0a">
  <img src="https://img.shields.io/badge/target-windows-0078d4?style=flat-square&labelColor=0a0a0a">
  <img src="https://img.shields.io/badge/control-phone-c89b6a?style=flat-square&labelColor=0a0a0a">
</p>

---

A phone-controlled assistant for visible Windows tasks. The computer client captures the connected displays, the local or remote server sends the image to DeepSeek, and the client can enter text or click visible choices. The phone also displays answers for manual use.

## What is running here

The server runs at `http://127.0.0.1:8765` and listens on port 8765. On the same local network, open `http://192.168.1.96:8765` on the phone (the computer's LAN address may change). The Windows client is running with the local server already configured. Its eight-digit pairing code appears in the client window; enter that code on the phone. The server is local HTTP for this first test, so use it only on a trusted private network. The phone cannot reach it from cellular or the public internet until you deploy the server with HTTPS.

The server process, client process, and phone must be running together. If the server restarts, reopen or reconnect the client and pair the phone again. Pairings and jobs currently live in server memory.

## Use

1. Put the target task on the computer screen and bring its window to the front.
2. Open the phone page and pair using the code shown in AICanDo.
3. Select **Auto-fill** or **Assist** and tap **Capture screen**.
4. Review the answers on the phone. Auto-fill enters supported visible text and choices when the model returns coordinates and the window remains in place. If it cannot locate a field, click that field yourself and tap **Type into focused field** on the phone. For uncertain choices, use the shown labels to select them yourself.
5. Review the computer screen before submitting. AICanDo does not press final Submit buttons.

Use **Stop actions** on the phone or in the client window to interrupt input. A new Capture starts a fresh job. The client captures the entire virtual desktop across all connected monitors. Very wide screenshots may make small text hard for the vision model to read; split-screen analysis and UI Automation are not implemented yet. Blank frames stop with a clear error. Windows may block simulated input into elevated applications or prevent capture of protected content. The target desktop must be unlocked.

## Portable client

The current runnable client is `dist/AICanDo/AICanDo.exe`. Copy the entire `dist/AICanDo` folder together, including `_internal`; no Python installation, administrator rights, service, or driver is required on the target Windows 11 x64 computer. `config.json` in that folder is configured for this local server and contains a local enrollment credential, so keep it private.

`releases/AICanDo-win-x64.zip` is a shareable package with **blank** server configuration. Extract it, set `server_url` and `enrollment_key` in `config.json`, and launch `AICanDo.exe`. Use HTTPS for a public server. The client stores its assigned device credential in the same config file after first connection. For a public deployment, issue a fresh enrollment secret and distribute it only to the intended computer.

Rebuild after source changes on Windows:

```powershell
python -m pip install -r client/requirements.txt
python -m PyInstaller --noconfirm --onedir --windowed --name AICanDo client/agent.py
python scripts/package_client.py
```

## Run the local server

The existing `.env` contains the supplied DeepSeek API key and a generated enrollment secret. It is excluded by `.gitignore`; do not share it or put it in the client bundle. To restart the server from this folder:

```powershell
python -m pip install -r server/requirements.txt
python -m uvicorn server.app:app --host 0.0.0.0 --port 8765
```

Check `http://127.0.0.1:8765/health`. If another device cannot connect to the LAN address, Windows Firewall or network isolation may be blocking port 8765. The public deployment below avoids the local network limitation.

## Move the server to a public host

1. Point a domain at the server's public IP. A domain makes HTTPS setup straightforward. Copy this repository to the server **without** the local `.env` and client `config.json`.
2. Create `.env` from `.env.example` with a new DeepSeek key, a long random enrollment secret, `AICANDO_COOKIE_SECURE=true`, and `AICANDO_DOMAIN=your-domain`.
3. Run `docker compose up -d --build`. Caddy obtains TLS certificates and forwards the phone and computer traffic to the app.
4. Edit the portable client's `config.json` to use `https://your-domain` and the new enrollment secret. Start it and pair the phone at that same HTTPS URL.

The current server is a single-process prototype: pairing and jobs reset after a restart and there is no account management or long-term persistence. Complete persistence, per-device enrollment, and external security review before offering a public multi-user service. For a private deployment, restrict who receives the enrollment secret and pairing code.

## Checks completed

- DeepSeek returned `2` and a field coordinate from a synthetic screenshot asking `1 + 1`.
- Automated server tests cover pairing, capture, screenshot transfer, answer delivery, typing command, and Stop.
- Windows input was exercised in a local test field; it entered `2`.
- The packaged EXE launched, registered with the local server, and stayed running.

Run tests with `python -m pytest -q tests`.
