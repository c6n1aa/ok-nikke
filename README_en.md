<div align="center">
  <h1 align="center">
    <img src="icons/icon.png" width="120" alt="ok-nikke logo"/>
    <br/>
    ok-nikke
  </h1>

  <p>
    一个基于图像识别的《胜利女神：NIKKE》自动化程序，基于 <a href="https://ok-script.com">ok-script</a> 开发。
    <br />
    An image-recognition-based automation tool for Goddess of Victory: NIKKE, developed with <a href="https://ok-script.com">ok-script</a>.
  </p>

  <p><i>Simulates user input via Windows interfaces; no memory reads, no file modification</i></p>

  <p>Focuses on daily automation, freeing your hands</p>
</div>

### English | [中文说明](README.md)

---

**Development is based on an early-game account at the latest game progress; some features may not be fully adapted.**

## ⚠️ Disclaimer

This software is an external helper tool that automates parts of the Windows client of Goddess of Victory: NIKKE. It interacts with the game entirely by simulating normal user-interface input, complies with applicable laws and regulations, and never modifies any game files or data.

This software is open-source and free, licensed under GPL-3.0 (see [LICENSE](LICENSE)). Any problems arising from using this software (including, without limitation, account restrictions or bans) are unrelated to the project and its developers.

### The Official Stance on Automation

The official notice dated 2026/09/16:

> **3-2. Macros and Gameplay Automation Programs**
>
> In NIKKE, it is not permitted to use external programs or devices instead of officially provided functions to automate, repeat, or substitute or repeat actions that players must perform themselves.
>
> This includes mouse macros, auto clickers, automation scripts, automated gameplay systems, or other external methods to perform actions on behalf of the player.
>
> Such behavior uses external tools to replace actions that players must perform themselves. This can negatively affect battle results and, in competitive content, rankings and rewards.
>
> We cannot provide detailed information about specific program types or lists of detection targets, as this could be used to evade detection or for malicious purposes. However, we will continue to review and refine the list of detection targets and related programs we check. We will also examine input and gameplay records more closely. These improvements will help our automated checks determine more accurately whether these methods were actually used.
>
> **Updated sanction: Account ban for up to 10 years**
>
> We will apply sanctions at different levels by comprehensively considering the frequency and the duration of the violations, whether the behavior was repeated, whether detection or restriction measures were bypassed, the impact on the competitive environment, any unfair benefits obtained, and other relevant factors.
>
> In particular, repeated circumvention of relevant restrictions or continuing the same behavior will be considered aggravating circumstances.

**By using this software, you acknowledge that you have read, understood, and agreed to the above, and voluntarily assume all potential risks.**

## 🚀 Quick Start

1. Download the portable package `ok-nikke-win32-portable.zip` from [GitHub Releases](https://github.com/c6n1aa/ok-nikke/releases) and extract it to an English path.
2. Run `ok-nikke.exe` (administrator privileges are required; it elevates automatically).
3. Open the game and select **Connect** on **Home**. On the global server, you can also choose a launcher under **Settings → Startup and connection** and select **Launch and connect**.

   ![Home after connecting, with sample version, progress and events](docs/en/images/app.png)

4. In **Daily setup**, use the **Daily** switches to include tasks. Select a task name to edit its shopping list, squads or other options.

   ![Anomaly Interception mode and squads in Daily setup](docs/en/images/daily_config.png)

5. Select **Run dailies**. For a single task, select **Run once** on **Tasks**, even if the task is excluded from dailies.

   ![Tasks with daily and individual run controls](docs/en/images/task.png)

To connect and run dailies when the app opens, enable both switches under **Settings → Startup and connection**. See [Automatic startup](docs/en/getting-started.md#automatic-startup).

### Requirements

- System requirement: Windows 10 1809 or later (the synthetic pointer APIs were introduced in that version).
- The game must run at a 16:9 resolution of at least 1600×900.
- Input method: `SyntheticTouch` uses a synthetic touch pointer (WM_POINTER) to bypass the game's input filtering and requires the game window in the foreground.
- While a task runs, the app pauses automatically when the game window loses focus or is not in the foreground, and resumes when it comes back.
- See the documentation [Quick start](docs/en/getting-started.md) for more usage details and common issues.

## 🔒 Privacy and network access

This project collects no usage statistics and leaves the upstream framework’s analytics disabled. Image recognition and OCR run locally. Settings, task records, logs, and screenshots stay on your device by default. **Export logs** includes local crash reports. The app never uploads them automatically.

- The app checks GitHub or CNB for updates at startup or on request. Opening **About** can fetch missing release notes for the selected version from the update source.
- It fetches the official event calendar and images as needed at startup or during event tasks.
- It downloads the selected version and required dependencies after you confirm an upgrade or downgrade.

## 🗑️ Uninstall

Delete the entire application folder.

## 🌐 Interface language

Under **Settings → Appearance and language**, choose Simplified Chinese, Traditional Chinese, English, Japanese or the system language. Restart the app to apply the change. Task settings and completion records are preserved. See the [localization checklist](i18n/TODO.md) for in-game text recognition coverage.

## ✨ Features

| Task | Description |
| --- | --- |
| Dailies | Run the groups selected in Daily setup and claim mission rewards |
| Collect | Collect Social Points, Mail and PASS rewards |
| Wipe Out | Use the free Outpost Wipe Out and optionally spend Gems on extra attempts |
| Cash Shop | Claim free STEP UP, daily, weekly and monthly packs |
| Shop | Buy items in the General Shop, Arena Shop and Recycling Shop |
| Recruit | Free event recruit, Social Point Recruit and Discounted Ordinary Recruit |
| Outpost | Dispatch, Advise and Brief Encounters |
| Ark | Manufacturer Towers, Simulation Room, Interception and Arena |
| Raids | Coordinated Operation and Solo Raid |
| Events | Check-in, story progress (beta), Quick Battle, challenges, event missions and minigames |

Daily and individual runs share settings and completion records. See [Quick Start](docs/en/getting-started.md) for queues, completion records, log exports and updates.

## 🔧 Troubleshooting

If you run into problems, check the following steps one by one before asking:

1. **Install path**: make sure the app is installed under a path with English characters only; avoid folders containing Chinese characters.
2. **Antivirus**: add the app's install folder to your antivirus (including Windows Defender) trust list or whitelist, to prevent files from being mistakenly deleted or blocked.
3. **Display settings**:
   - Turn off Windows Auto HDR.
   - Graphics quality: the higher the better.
   - Close other software that adds overlay layers to the game (e.g. MSI Afterburner, GamePP).
4. **Game language**: Simplified Chinese is preferred.
5. **App version**: make sure you are using the latest version.
6. **Ask for help**: if none of the above solves your problem, submit a detailed bug report via a GitHub ISSUE or community channels.

## 💻 Developers

Run from source; requires Python 3.12 (other versions untested):

```powershell
git clone https://github.com/c6n1aa/ok-nikke.git
cd ok-nikke
uv sync

# Debug mode (with screenshot/annotation dev tools)
.\.venv\Scripts\python.exe main_debug.py

# Release mode
.\.venv\Scripts\python.exe main.py
```

> Dependencies are managed by `uv`: `uv sync` builds `.venv` from `uv.lock`; `uv export --no-dev` produces the shipped lock `requirements.txt` (`exclude-dependencies` already drops the `pyside6` meta-package/addons, keeping only `pyside6-essentials`; in-app updates in `update.py` still use `pip install --no-deps`).

Run tests:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.TestMain
# Full suite: run each test file in its own process
.\run_tests.ps1
```

More developer docs: [Development setup](docs/en/development.md) · [App configuration](docs/en/configuration.md) · [Task development](docs/en/tasks.md) · [Screen recognition & failure recovery](docs/en/screen-and-recovery.md) · [Packaging and release](docs/en/release.md)

This project is built on the [ok-script](https://ok-script.com) framework. Feel free to use [ok-script](https://ok-script.com) to build your own automation projects.

## ❤️ Credits

- [ok-script](https://github.com/ok-oldking/ok-script)
- [MaaFramework](https://github.com/MaaXYZ/MaaFramework) — the synthetic touch pointer (WM_POINTER) interaction method is adapted from this framework

## 📄 License

This project is licensed under the **GNU General Public License v3.0** (`GPL-3.0-only`); see [LICENSE](LICENSE) for the full text.
Why GPL-3.0, third-party component licenses, and the **game image assets excluded from this project's license** are documented in [NOTICE](NOTICE).
