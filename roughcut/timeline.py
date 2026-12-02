"""Final Cut Pro 7 XML v5, supported by Premiere Pro and DaVinci Resolve."""
from pathlib import Path
from xml.etree import ElementTree as ET

from .types import FPS, SAMPLE_RATE, Cut, Source


def fields(parent, **values):
    for name, value in values.items():
        ET.SubElement(parent, name).text = str(value)


def rate(parent):
    fields(ET.SubElement(parent, "rate"), timebase=FPS, ntsc="FALSE")


def picture_format(parent):
    spec = ET.SubElement(parent, "samplecharacteristics")
    rate(spec)
    fields(spec, width=1920, height=1080, anamorphic="FALSE", pixelaspectratio="square",
           fielddominance="none")


def pcm_format(parent):
    fields(ET.SubElement(parent, "samplecharacteristics"), depth=16, samplerate=SAMPLE_RATE)


def timecode(parent):
    tc = ET.SubElement(parent, "timecode")
    rate(tc)
    fields(tc, string="00:00:00:00", frame=0, displayformat="NDF")


def write_timeline(path: Path, final_media: Path, sources: list[Source], cuts: list[Cut]):
    root = ET.Element("xmeml", version="5")
    seq = ET.SubElement(root, "sequence", id="roughcut")
    fields(seq, name="Local Roughcut", duration=sum(c.frames for c in cuts))
    rate(seq)
    timecode(seq)
    media = ET.SubElement(seq, "media")
    video = ET.SubElement(media, "video")
    picture_format(ET.SubElement(video, "format"))
    audio = ET.SubElement(media, "audio")
    fields(audio, numOutputChannels=2)
    pcm_format(ET.SubElement(audio, "format"))
    outputs = ET.SubElement(audio, "outputs")
    for channel in (1, 2):
        group = ET.SubElement(outputs, "group")
        fields(group, index=channel, numchannels=1, downmix=0)
        fields(ET.SubElement(group, "channel"), index=channel)
    tracks = [ET.SubElement(video, "track"), ET.SubElement(audio, "track"), ET.SubElement(audio, "track")]
    seen_files = set()
    cursor = 0
    for n, cut in enumerate(cuts, 1):
        source = sources[cut.source]
        ids = [f"v-{n}", f"left-{n}", f"right-{n}"]
        for channel, track in enumerate(tracks):
            item = ET.SubElement(track, "clipitem", id=ids[channel])
            fields(item, name=source.original.name, enabled="TRUE", duration=source.frames)
            rate(item)
            fields(item, start=cursor, end=cursor + cut.frames)
            fields(item, **{"in": cut.start, "out": cut.end})
            file = ET.SubElement(item, "file", id=f"file-{cut.source + 1}")
            if cut.source not in seen_files:
                seen_files.add(cut.source)
                fields(file, name=source.media_name, pathurl=(final_media / source.media_name).as_uri())
                rate(file)
                fields(file, duration=source.frames)
                timecode(file)
                fm = ET.SubElement(file, "media")
                picture_format(ET.SubElement(fm, "video"))
                fa = ET.SubElement(fm, "audio")
                pcm_format(fa)
                fields(fa, channelcount=2)
            if channel:
                fields(ET.SubElement(item, "sourcetrack"), mediatype="audio", trackindex=channel)
            for target, clip_id in enumerate(ids):
                link = ET.SubElement(item, "link")
                fields(link, linkclipref=clip_id, mediatype="audio" if target else "video",
                       trackindex=target or 1, clipindex=n)
                if target:
                    fields(link, groupindex=1)
        cursor += cut.frames
    for i, track in enumerate(tracks):
        fields(track, enabled="TRUE", locked="FALSE")
        if i:
            fields(track, outputchannelindex=i)
    ET.indent(root, "  ")
    path.write_bytes(b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' +
                     ET.tostring(root, encoding="utf-8") + b"\n")
