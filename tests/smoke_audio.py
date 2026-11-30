"""Verify real server-side speech in a running SonicAI demo."""

import base64
import json
import sys
import wave
from hashlib import sha256
from io import BytesIO
from urllib.request import Request, urlopen


BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:3000"


def request(path, method, token=None, body=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(BASE + path, method=method, headers=headers,
                      data=json.dumps(body).encode("utf-8") if body is not None else None)
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def main():
    token = request("/preview/session/worker", "POST")["token"]
    variants = set()
    for language, text in (
        ("en-IN", "Attendance recorded."), ("hi-IN", "उपस्थिति दर्ज की गई।"),
        ("kn-IN", "ಹಾಜರಾತಿ ದಾಖಲಾಗಿದೆ."), ("ta-IN", "வருகை பதிவு செய்யப்பட்டது."),
        ("te-IN", "హాజరు నమోదు అయింది."),
    ):
        request("/me", "PATCH", token, {"language": language})
        reply = request("/voice/speech", "POST", token, {"text": text, "allow_cloud": False})
        assert reply["media_type"] == "audio/wav"
        audio = base64.b64decode(reply["audio_base64"], validate=True)
        with wave.open(BytesIO(audio)) as pcm:
            assert pcm.getnframes() > pcm.getframerate() // 4
            assert any(pcm.readframes(pcm.getnframes()))
        variants.add(sha256(audio).digest())
        print(f"PASS {language} plays a nonempty WAV reply")
    assert len(variants) == 5


if __name__ == "__main__":
    main()
