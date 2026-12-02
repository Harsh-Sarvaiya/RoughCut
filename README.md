# Local Roughcut

A Windows command-line editor for talking-head footage. Drop MP4 or MOV files in `input/` and run `.\edit.cmd`. The aim is a reviewable first cut. Every cut refers to real footage.

## Architecture

```mermaid
flowchart TD
    A["Original MP4 and MOV files"] --> B["FFmpeg: full-length, level-matched 1080p media"]
    B --> C["Local Whisper words and measured silence"]
    C --> D["Conservative take selection and clip ordering"]
    D --> E["One edit list in whole frames"]
    E --> F["1080p MP4"]
    E --> G["Editable timeline XML"]
    B --> G
```

All working files belong outside the input folder. Making full-length editing copies gives both exports the same clock and keeps the removed footage available for later edits.

## Run on Windows

Install 64-bit Python 3.12 with the Python launcher. Extract or clone this project into a writable folder. Put clips in the input folder, open PowerShell in the project folder and run:

```powershell
.\edit.cmd
```

The launcher creates a private Python environment and installs FFmpeg and the Python packages. Public model weights download on their first use. Cached models run on CPU offline. Each completed run has its own folder under output. Open finished.mp4 to watch it. Import timeline.xml with File > Import in Premiere or File > Import Timeline in Resolve. Keep the media folder alongside the XML. If you move the project, point the editor's relink dialog at media.

The JSON report lists original filenames, timestamped words, source frame ranges and editing decisions. Opening and closing cues, spoken step numbers and topic similarity guide English clip ordering. Ambiguous clips start in natural filename order. Confident matching full takes and isolated restart cues can be removed. Different wording, unclear speech and clips without timed words are kept conservatively. Repeated sentences inside a longer take can remain. Allow extra disk space for full-length masters and temporary render parts.
