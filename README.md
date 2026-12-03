# JARVIS

JARVIS is a Python desktop assistant with a voice and text HUD. It runs from this project folder with `jarvis.py`.

## Features

- Talk or type questions and commands; use Gemini Live or configure a supported local/provider engine.
- Search the web, check news, and work through longer research or background tasks.
- Ask JARVIS to summarize, inspect, or convert supported documents and media in your approved folders.
- Use desktop, screen, camera, and app-control tools when the relevant operating-system permissions are available.
- Keep local conversation memory and use the built-in cards, reviews, quizzes, and media display.
- Optionally pair an Android phone for approved screen, notification, and device actions.
- Use installed plugins for additional integrations. JARVIS asks for approval for actions that require it.
- Open **MASTER** in the desktop header to switch into the full-window Reactor Core workspace. It reuses JARVIS's existing PC-control tools, shows an in-memory live screen preview, supports app/window exclusions, selectable session scopes, and pause, resume, exit, and emergency-stop controls. Returning to the normal dashboard pauses an active session. Starting a session always needs explicit approval; individual sensitive actions keep their normal approval prompts.
- Built-in modes and specialist task profiles are included in Python, so they work without Markdown profile files.

## Setup

### Requirements

- Python 3.10 or newer
- Internet access to install dependencies and use cloud providers
- A Gemini API key for Gemini, or a separately installed and configured local/provider engine

### Install and start

From the project folder, create and activate a virtual environment, then install dependencies and start JARVIS:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python setup.py
python jarvis.py
```

On macOS or Linux, activate the environment with `source .venv/bin/activate`, then run the same `python setup.py` and `python jarvis.py` commands.

On first launch, select your operating system and enter a Gemini API key. To use a local engine instead, choose **NO KEY — USE A LOCAL MODEL**, then configure a provider in the Providers panel. Keep API keys in JARVIS settings; do not put them in chat or commit them to the project.

For browser-control features, install Playwright Chromium after setup:

```sh
python -m playwright install chromium
```

### Optional Android companion

Install the JARVIS Phone companion on Android. In JARVIS, ask **“Pair my phone”**, scan the pairing QR code with the companion, and grant the Android permissions needed for the features you want to use. Android device actions require an active paired connection or an authorized ADB connection.

## How to use JARVIS

- **Type:** Enter a question or command in the field at the bottom of the HUD and press **Enter**.
- **Speak:** Use the microphone controls in the HUD. Open the controls drawer to enable push-to-talk or wake word.
- **Search and research:** Ask a direct question, request a web search, or ask JARVIS to work on a longer research task.
- **Work with files:** Give JARVIS a file path in your approved folders and say what to do, such as “summarize this PDF” or “convert this image to PNG.”
- **Use the computer:** Ask for a specific screen, app, or desktop action. Grant requested operating-system permissions and approve gated actions when prompted.
- **Master Control (Windows):** Click **MASTER** to switch the dashboard, then select the access scopes and choose **REQUEST PC ACCESS**. Review and explicitly approve the session. Ask JARVIS to perform a PC task in the command bar. Pause or exit the session at any time; use **EMERGENCY STOP** to revoke it and stop observation. Add app or window-name fragments to exclude private windows from screen observation. **PAUSE & RETURN TO JARVIS** pauses the session before switching back.
- **Control playback:** Press **F4** to mute or unmute the microphone, **F11** for fullscreen, and **Escape** to interrupt.

JARVIS stores settings and credentials locally. Keep your API keys private and review approval prompts before allowing sensitive actions.
