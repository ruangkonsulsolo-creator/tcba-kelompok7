#!/usr/bin/env bash
# Buat video simulasi v4 bersuara lalu unggah ke $web/video/. Jalankan di Azure Cloud Shell.
set -e
mkdir -p ~/v4 && cd ~/v4
[ -d ~/tcba-kelompok7 ] || git clone -q https://github.com/ruangkonsulsolo-creator/tcba-kelompok7 ~/tcba-kelompok7
git -C ~/tcba-kelompok7 fetch -q origin video-v4
git -C ~/tcba-kelompok7 show FETCH_HEAD:video_tmp/tts.py > tts.py
git -C ~/tcba-kelompok7 show FETCH_HEAD:video_tmp/tts.json > tts.json
sed -i 's/"Ocp-Apim-Subscription-Key": key/"Authorization": "Bearer " + key/' tts.py
if [ ! -f narasi/s13.mp3 ]; then
  K=$(az cognitiveservices account keys list -n spch-tcba7-5abf1 -g rg-tcba7-dev --query key1 -o tsv)
  TK=$(curl -s -X POST -H "Ocp-Apim-Subscription-Key: $K" -H 'Content-Length: 0' https://australiaeast.api.cognitive.microsoft.com/sts/v1.0/issueToken)
  python3 tts.py "$TK" australiaeast id-ID-GadisNeural tts.json | tail -1
fi
git -C ~/tcba-kelompok7 fetch -q origin video-v4 && for i in 00 01; do git -C ~/tcba-kelompok7 show FETCH_HEAD:video_tmp/vid.part$i > p$i; done; cat p00 p01 > v.mp4; FF=$(command -v ffmpeg || (pip install -q --user imageio-ffmpeg >/dev/null 2>&1; python3 -c 'import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())')); $FF -y -v error -i v.mp4 -i narasi/s00.mp3 -i narasi/s01.mp3 -i narasi/s02.mp3 -i narasi/s03.mp3 -i narasi/s04.mp3 -i narasi/s05.mp3 -i narasi/s06.mp3 -i narasi/s07.mp3 -i narasi/s08.mp3 -i narasi/s09.mp3 -i narasi/s10.mp3 -i narasi/s11.mp3 -i narasi/s12.mp3 -i narasi/s13.mp3 -filter_complex "[1:a]aresample=48000,apad,atrim=0:26.500000[a0];[2:a]aresample=48000,apad,atrim=0:47.566667[a1];[3:a]aresample=48000,apad,atrim=0:50.166667[a2];[4:a]aresample=48000,apad,atrim=0:29.633333[a3];[5:a]aresample=48000,apad,atrim=0:43.100000[a4];[6:a]aresample=48000,apad,atrim=0:20.633333[a5];[7:a]aresample=48000,apad,atrim=0:30.700000[a6];[8:a]aresample=48000,apad,atrim=0:41.200000[a7];[9:a]aresample=48000,apad,atrim=0:35.933333[a8];[10:a]aresample=48000,apad,atrim=0:45.900000[a9];[11:a]aresample=48000,apad,atrim=0:26.400000[a10];[12:a]aresample=48000,apad,atrim=0:50.766667[a11];[13:a]aresample=48000,apad,atrim=0:26.133333[a12];[14:a]aresample=48000,apad,atrim=0:43.766667[a13];[a0][a1][a2][a3][a4][a5][a6][a7][a8][a9][a10][a11][a12][a13]concat=n=14:v=0:a=1[a]" -map 0:v -map "[a]" -c:v copy -c:a aac -b:a 160k -movflags +faststart TCBA_Kelompok7_Simulasi_Pipeline.mp4 && ls -la TCBA_Kelompok7_Simulasi_Pipeline.mp4 && az storage blob upload -f TCBA_Kelompok7_Simulasi_Pipeline.mp4 -c '$web' -n video/TCBA_Kelompok7_Simulasi_Pipeline.mp4 --account-name sttcba7web5abf1 --auth-mode login --overwrite --content-type video/mp4 -o none && echo UP_OK
echo "https://sttcba7web5abf1.z8.web.core.windows.net/video/TCBA_Kelompok7_Simulasi_Pipeline.mp4"
