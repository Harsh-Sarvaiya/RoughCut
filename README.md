# RoughCut

Drop talking-head clips into RoughCut to get a volume-matched 1080p video and an editable timeline. This branch checks the picture and sound before shortening a pause. Everything runs on your computer, and your original clips stay untouched.

## Set up on Windows

1. Install **64-bit Python 3.12** on your x64 Windows PC. Keep the Python launcher and Tcl/Tk selected in the installer. [Python for Windows](https://www.python.org/downloads/release/python-31210/#files)
2. Download this branch, right-click the ZIP, choose **Extract All**, and open the folder containing `RoughCut.cmd`. [Download the audiovisual branch](https://github.com/Harsh-Sarvaiya/RoughCut/archive/refs/heads/feature/audiovisual-review.zip)

If you already cloned RoughCut, open PowerShell in your existing folder and run these commands.

```powershell
git fetch origin
git switch feature/audiovisual-review
git pull --ff-only
```

Stay online for setup and the first review. RoughCut downloads FFmpeg and the local models as needed. Picture and sound review adds about **3.4 GB** of weights and an **18 MB** runtime. Once cached, they work offline. Processing uses the CPU and needs no account, paid API, or GPU. Leave room for full-length 1080p editing copies and temporary video files.

## Make a video

1. Double-click **`RoughCut.cmd`**.
2. Drag **MP4 or MOV files** onto **Drop clips here**. You can use different folders, or click the drop area to browse. A 10-minute clip is fine.
3. Click **Go**. The window shows which clip and time it is checking.
4. When you see **Video ready**, click **Open video**.

For the folder workflow, put your clips directly in `input` and run one command in PowerShell.

```powershell
.\edit.cmd
```

## Open or adjust the result

Each edit gets its own folder inside `output`.

| File | What it contains |
| --- | --- |
| `finished.mp4` | The video to play or share, with H.264 picture and AAC sound at 1080p and 30 frames per second. |
| `timeline.xml` | Editable cuts. Use **Import Timeline** in DaVinci Resolve or **File → Import** in Adobe Premiere Pro. |
| `media/` | Full-length, volume-matched editing copies. Keep them with the XML. If your editor asks to relink footage, choose this folder. Drag a cut edge in the timeline to bring footage back. |
| `edit.json` | The transcript, timestamps, planned cuts, and what the reviewer saw or heard. Under `audiovisual_review.candidates`, each proposed trim has a final decision and reason. The model’s own observation is included so you can compare it with the footage. |

## How RoughCut chooses a cut

Whisper writes down the words and when they were spoken. RoughCut compares those times with the actual sound level. A long, quiet gap or a clearly spoken restart cue can become a proposed cut. A clip with no timed words stays in full.

For each proposed cut, a local model called **Gemma 4 E2B** gets four pictures in time order and the sound from the same stretch. It reports what happened and whether anything needs to stay. Long gaps are checked in pieces of up to six seconds. RoughCut checks the audio samples too. If the model calls a word or beep quiet while the waveform crosses the silence threshold, the sound stays. It also compares every frame in each piece and looks just across its edges. A clear change, meaningful sound, or an uncertain answer keeps the whole interval. If the reviewer cannot run, RoughCut keeps the affected footage and tells you in the window or terminal. [Gemma model card](https://huggingface.co/google/gemma-4-E2B-it) · [llama.cpp](https://github.com/ggml-org/llama.cpp)

For example, two test clips had identical words and the same six-second pause. In one, the monitor stayed red. RoughCut trimmed 5.43 seconds. In the other, the monitor briefly turned green and then red again. The green result survived in the exported MP4.

RoughCut compares whole takes that have the same confidently transcribed words. It removes a take automatically when the full editing copies match. Different performances of the same script can both remain. English cues such as “welcome,” “step two,” and “thanks for watching” help order the clips. A small text model can match the ending of one clip to the start of another. When the evidence is weak, RoughCut keeps natural filename order. Subtle gestures, reading time, and repeated lines inside one recording can still need a human edit.

```mermaid
flowchart TD
    A["Full-length editing copies"] --> B["Whisper words and measured gaps"]
    B --> C["Proposed pause or restart cut"]
    A --> D["Check frames and listen to the same interval"]
    C --> D
    D -->|Important or unclear| E["Keep interval"]
    D -->|Safe to shorten| F["Trim interval"]
    E --> G["Order the retained footage"]
    F --> G
    G --> H["Finished MP4"]
    G --> I["Editable XML timeline"]
```

## Run the tests

After setup, run the small checks with `.\.venv\Scripts\python.exe -m unittest discover -v`. To also make a real edit with Whisper and Gemma, run the following in PowerShell. The test creates its own clips, checks the green frame in the finished MP4, matches the timeline to the edit, and verifies the original files by checksum. On a desktop it also drops a clip into the window and presses **Go**.

```powershell
$env:ROUGHCUT_TEST_MODELS = "1"
.\.venv\Scripts\python.exe -m unittest discover -v
```
