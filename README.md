# RoughCut

RoughCut turns talking-head clips into one 1080p MP4 on your Windows PC. It adjusts the volume, trims long pauses, and looks for repeated takes. Your original files stay untouched.

## Set up once on Windows

1. Install [64-bit Python 3.12 for Windows](https://www.python.org/downloads/release/python-31210/#files). Choose **Windows installer (64-bit)** and leave the **Python launcher** and **Tcl/Tk** options enabled.
2. On the [RoughCut repository page](https://github.com/Harsh-Sarvaiya/RoughCut), choose **Code → Download ZIP**. In File Explorer, right-click the ZIP, choose **Extract All**, and open the extracted folder containing `RoughCut.cmd`. If you already cloned RoughCut with Git, run `git pull` in your existing folder instead.

Stay online for setup and the first edit. The launcher installs the tools, including FFmpeg, and downloads the free models when first needed. Once those models are on your PC, they work offline. Your footage stays on your computer.

## Make your first video

1. Double-click **`RoughCut.cmd`**. On the first launch, let the setup window finish.
2. Drag your **MP4 or MOV files** from File Explorer onto **Drop clips here**. You can add clips from different folders or click the drop area to browse. A whole 10-minute recording is fine.
3. Check the filenames, then click **Go**. The window shows when RoughCut is preparing, transcribing, and exporting.
4. When you see **Video ready**, click **Open video** to play it. The window also shows the saved file path.

## Find or adjust your edit

Open `output` inside the RoughCut folder. Each run gets its own `edit-...` folder.

| Item | What to do with it |
| --- | --- |
| `finished.mp4` | Play or share this file. It contains the finished video and audio. |
| `timeline.xml` | To change a cut, use **Import Timeline** in DaVinci Resolve or **File → Import** in Adobe Premiere Pro and select this file. |
| `media/` | Keep this folder with the XML. It holds full-length, volume-matched copies so you can extend a cut. If your editor asks to relink footage, point it here. |
| `edit.json` | Check the transcript, timestamps, and reasons for cuts. |

## Run from PowerShell (optional)

Put the clips directly in `input`, open PowerShell in the RoughCut folder, and run this command.

```powershell
.\edit.cmd
```

## How the edit works

The editor uses English cues such as “welcome” and “step two” to arrange clips. When the order is unclear, it starts with the filenames in natural order (`2` before `10`). It keeps clips without timed speech in full. Repeated lines inside one long take can remain. Leave room on disk for the editing copies and temporary video files.

```mermaid
flowchart TD
    A["Clips from the window or input folder"] --> B["FFmpeg makes full-length 1080p copies and matches volume"]
    B --> C["Local Whisper timestamps and measured silence"]
    C --> D["Choose takes and arrange clips"]
    D --> E["One list of cuts in whole frames"]
    E --> F["Finished MP4"]
    E --> G["Editable timeline XML"]
    B --> G
```
