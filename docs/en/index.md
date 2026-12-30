# ok-nikke

[中文](../index.md)

ok-nikke is an automation app for the Windows client of Goddess of Victory: NIKKE, built on [ok-script](https://github.com/ok-oldking/ok-script). It plays in-game flows through Windows graphics capture and input simulation; it never reads memory or modifies game files.

## Features

- **Home** shows the connection, daily progress and events. [Quick Start](getting-started.md) covers automatic startup and task settings.
- **Interface languages** include Simplified Chinese, Traditional Chinese, English and Japanese. Change the language in **Settings → Appearance and language** and restart.
- **Input method**: `SyntheticTouch` uses a synthetic touch pointer (WM_POINTER) to bypass the game's input filtering and requires the game window in the foreground. Screenshots prefer WGC background capture. While a task runs, the app pauses automatically when the game window loses focus and resumes when it comes back.
- **Image recognition**: OpenCV template matching (COCO-managed assets) combined with onnxocr (PaddleOCR v5 + onnxruntime) to read text and locate buttons.
- **Resolution adaptive**: supports 16:9 (minimum 1600×900); assets are based on 2560×1440 and scaled to the current resolution automatically.
- **Completion state**: daily, weekly, or monthly completion tracking to avoid repeating finished tasks.

## Privacy and network access

This project collects no usage statistics and leaves the upstream framework’s analytics disabled. Image recognition and OCR run locally. Settings, task records, logs, and screenshots stay on your device by default. **Export logs** includes local crash reports. The app never uploads them automatically.

- The app checks GitHub or CNB for updates at startup or on request. Opening **About** can fetch missing release notes for the selected version from the update source.
- It fetches the official event calendar and images as needed at startup or during event tasks.
- It downloads the selected version and required dependencies after you confirm an upgrade or downgrade.

## Implemented tasks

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

Daily and individual runs share settings and completion records. See [Quick Start](getting-started.md) for queues, completion records, log exports and updates.

## Start Here

- Just want to use it: follow [Quick start](getting-started.md) to download and run the portable package; see its "Common issues" first when something goes wrong.
- Want to develop: start from [Development setup](development.md) (running from source and tests), then read [App configuration](configuration.md), [Task development](tasks.md), [Screen recognition & failure recovery](screen-and-recovery.md), [Task brief template](task_brief_template.md), and [Packaging and release](release.md) as needed.
