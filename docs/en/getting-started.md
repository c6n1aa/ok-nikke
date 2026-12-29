# Quick Start

## Download and run

The screenshots use sample versions, events and completion records. Both startup switches are off by default.

1. Download `ok-nikke-win32-portable.zip` from [GitHub Releases](https://github.com/c6n1aa/ok-nikke/releases) and extract it to a folder with an ASCII path.
2. Run `ok-nikke.exe` and accept the administrator prompt.
3. Open the game and select **Connect** on **Home**. On the global server, you can also choose the launcher or a shortcut under **Settings → Startup and connection**, then select **Launch and connect**. The app opens **Tasks** once connected. **Cancel connection** stops the attempt and leaves the game open.

   ![Home after connecting, with capture settings, daily progress and active events](images/app.png)

4. Open **Daily setup**. Use the **Daily** switches to include tasks. Select a task name to edit its options. In a narrow window, use the dropdown at the top.

   ![Ark settings with Anomaly Interception and squads for each boss](images/daily_config.png)

5. Select **Run dailies**. To run one task, select **Run once** on **Tasks**. While a task is running, you can queue others or remove them from the queue.

   ![Tasks with daily status, individual run controls and completion records](images/task.png)

## Automatic startup

Under **Settings → Startup and connection**, browse for the global server launcher or paste the path to its `.exe` or `.lnk` file and press Enter. The two switches work independently.

| What you want | Auto Start Game When App Starts | Run dailies on game launch |
| --- | --- | --- |
| Connect and choose tasks manually | Off | Off |
| Connect on startup, then choose tasks manually | On | Off |
| Connect manually, then run dailies automatically | Off | On |
| Connect and run dailies on startup | On | On |

Automatic dailies run once on the first connection to a new game process. Resuming a paused task or queue and starting an individual task do not trigger an extra daily run.

![Settings with startup options, global shortcut, appearance, language and notifications](images/settings.png)

## Daily setup and completion records

Home shows how many included groups have finished in the current period. Select a group, an event or the gear on **Tasks** to edit the same settings. Daily and individual runs share options and records. Turning off a parent option preserves its child settings. If a run ends with incomplete items, the next run replaces the result automatically.

- Dailies finish by claiming mission rewards, then PASS rewards if enabled. With all groups off, **Claim missions only** still works. Extra Wipe Outs and Discounted Ordinary Recruit can spend Gems.
- Use **Manage all records** in **Daily setup** or **Records** under a group to clear selected daily, weekly or monthly records. Clearing a record may repeat the task. It preserves the number of Wipe Outs already purchased with Gems.
- **Reset group** preserves daily membership and completion records. **Reset app settings** preserves task settings, records, capture method and update source.

## Appearance and language

Under **Settings → Appearance and language**, choose Simplified Chinese, Traditional Chinese, English, Japanese or the system language. Theme changes apply immediately. Restart the app to change language. Shopping lists and squad selections are preserved. See the [localization checklist](../../i18n/TODO.md) for in-game text recognition coverage.

## Running tasks

- The default global shortcut is **F9**. It starts, pauses or resumes automation. Connecting alone does not bring the game to the foreground.
- If the game exits, the current task stops. While the app stays open, queued tasks remain available. **Queue** adds a task without reconnecting. **Resume queue** reconnects and continues.
- Windows 10 version 1809 or later is required. The game must run at 16:9 and at least 1600 × 900.
- Keep the game in the foreground and unobstructed. Losing focus pauses automation. Returning to the game resumes it unless you paused manually. Synthetic touch stops if another window covers the target.
- **Export logs** on **Home** saves a local archive in Downloads. Screenshots are optional. Check the archive for personal information before sharing.

## In-app updates

Open **About → Release notes** to read the installed version’s notes offline. New portable packages include only that version’s notes. When an update is available or you select another version, the app fetches missing notes from the corresponding tag on the selected update source. Viewing another version’s notes for the first time usually requires an internet connection.

![About with the selected and installed versions in the release notes card](images/about.png)

Both Chinese interfaces display Simplified Chinese release notes. English and Japanese interfaces display English notes. Older entries keep their original language. Version switching is unavailable while connecting, running tasks or holding queued tasks.

Under **About → App update**, select **Check for updates** or change the update source and pip mirror. **Auto** uses CNB and the Tsinghua mirror on Chinese systems, and GitHub and PyPI elsewhere. Alibaba Cloud and Tencent Cloud mirrors are also available.

After you confirm a version change, a console shows progress. The updater downloads the code, reinstalls dependencies if needed and restarts the app. Check `logs/update.log` or **About → App update** for errors.

## Common issues

- **Black screenshots or missing recognition** — Check that the game also runs as administrator and turn off HDR. Try a different capture method on **Home**.
- **Overlays** — Close apps that draw over the game or cover the target.
- **Resolution mismatch** — Check the game window’s aspect ratio and resolution.
- **Update check failed** — Check connectivity or switch the update source under **About → App update**.
- **App won't start after updating** — Check `logs/update.log` and `logs/ok-script.log`. To test with fresh settings, close the app, back up `configs/`, rename the original folder and restart. If needed, extract a new portable package to a separate directory to preserve your settings and records.
