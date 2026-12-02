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
