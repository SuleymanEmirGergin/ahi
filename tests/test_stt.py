import io
import math

import av
import numpy as np
from faster_whisper.audio import decode_audio


def test_whatsapp_voice_note_decodes():
    # PyAV 19 dropped an argument faster-whisper passes, so every voice note failed on stage
    buf = io.BytesIO()
    with av.open(buf, "w", format="ogg") as out:
        stream = out.add_stream("libopus", rate=48000)
        t = np.arange(48000) / 48000
        frame = av.AudioFrame.from_ndarray(
            (0.3 * np.sin(2 * math.pi * 440 * t)).astype("float32").reshape(1, -1),
            format="flt", layout="mono")
        frame.rate = 48000
        for packet in [*stream.encode(frame), *stream.encode(None)]:
            out.mux(packet)
    buf.seek(0)
    assert len(decode_audio(buf, sampling_rate=16000)) > 15000
