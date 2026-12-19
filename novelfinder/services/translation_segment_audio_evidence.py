"""Durable read-only audio alignment evidence: no retiming, no approval."""
from __future__ import annotations
import hashlib,json,subprocess
from datetime import datetime,timezone
from pathlib import Path
import numpy as np
from novelfinder.services.safe_io import atomic_write_json

def produce(root:Path):
    folder=root/"data/learning"
    q=json.loads((folder/"translation_repair_queue_E522fT8qqkM.json").read_text(encoding="utf-8"))
    source=Path(q["source_translation"])
    digest=q["source_sha256"]
    if hashlib.sha256(source.read_bytes()).hexdigest()!=digest:
        raise ValueError("SOURCE_CHANGED")
    rows={x["id"]:x for x in json.loads(source.read_text(encoding="utf-8"))["segments"]}
    media=root/"data/analyses/E522fT8qqkM/source.mp4"
    ffmpeg=root/"tools/ffmpeg/bin/ffmpeg.exe"
    begin,length,sample_rate=1003.5,4.5,16000
    args=[str(ffmpeg),"-v","error","-ss",str(begin),"-i",str(media),
      "-t",str(length),"-vn","-ac","1","-ar",str(sample_rate),"-f","f32le","-"]
    raw=subprocess.run(args,capture_output=True,check=True,timeout=45).stdout
    wave=np.frombuffer(raw,dtype="<f4")
    if len(wave)<16000:
        raise ValueError("AUDIO_MISSING")
    frames=[]
    step=1600
    for index in range(0,len(wave)-step+1,step):
        data=wave[index:index+step]
        rms=float(np.sqrt(np.mean(data*data)))
        frames.append({"time_seconds":round(begin+index/sample_rate,3),"rms":round(rms,6)})
    focus=[{"id":sid,"start":rows[sid]["start"],"end":rows[sid]["end"],
            "source":rows[sid]["text"],"current_translation":rows[sid]["translated_text"]}
            for sid in range(455,460)]
    report={"protocol":"translation_segment_audio_alignment_evidence_v1",
      "created_at_utc":datetime.now(timezone.utc).isoformat(),
      "source_sha256":digest,"media_path":str(media),"media_size_bytes":media.stat().st_size,
      "audio_window_start":begin,"audio_window_end":begin+length,
      "sample_rate":sample_rate,"analysis_window_ms":100,"rms_frames":frames,
      "neighbor_segments":focus,
      "overlap_457_458":rows[457]["start"]<rows[458]["end"] and rows[458]["start"]<rows[457]["end"],
      "speech_words_aligned":False,"speaker_separation_confirmed":False,
      "time_change_recommended":False,"human_listening_required":True,
      "source_modified":False,"production_modified":False,"dubbing_authorized":False}
    if hashlib.sha256(source.read_bytes()).hexdigest()!=digest:
        raise ValueError("SOURCE_CHANGED_AFTER_AUDIO")
    output=folder/"translation_segment_457_audio_evidence_E522fT8qqkM.json"
    atomic_write_json(output,report,indent=2)
    return output,report

if __name__=="__main__":
    p,x=produce(Path(__file__).resolve().parents[2])
    print("REPORT",p)
    print("OVERLAP",x["overlap_457_458"],"FRAMES",len(x["rms_frames"]))
    print("AUDIO_ALIGNMENT_CONFIRMED",x["speech_words_aligned"])
