"""Narasi: Azure AI Speech (id-ID) -> narasi/<id>.mp3 + durasi.json. python3 tts.py <key> <region> <voice> tts.json"""
import json, subprocess, sys, urllib.request, os
from xml.sax.saxutils import escape
key, region, voice, src = sys.argv[1:5]
os.makedirs("narasi", exist_ok=True); dur = {}
for sid, text in json.load(open(src, encoding="utf-8")).items():
    ssml = (f"<speak version='1.0' xml:lang='id-ID'><voice name='{voice}'><prosody rate='+4%'>{escape(text)}</prosody></voice></speak>")
    req = urllib.request.Request(f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1", data=ssml.encode("utf-8"),
        headers={"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/ssml+xml",
                 "X-Microsoft-OutputFormat": "audio-24khz-96kbitrate-mono-mp3", "User-Agent": "tcba7"})
    data = urllib.request.urlopen(req, timeout=120).read()
    open(f"narasi/{sid}.mp3", "wb").write(data)
    dur[sid] = round(len(data) * 8 / 96000, 3)   # CBR 96 kbps
    print(sid, len(data), dur[sid])
json.dump(dur, open("durasi.json", "w"))
print("DURASI", json.dumps(dur))
