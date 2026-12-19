from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
import array, math, time
from dataclasses import asdict, dataclass
from typing import Any

VERSION="A1.7.5-live-dsp-timing-engine"

def clamp(v,lo,hi): return max(float(lo),min(float(hi),float(v)))
def ewma(prev,v,a=0.2):
    if prev is None: return float(v)
    a=clamp(a,0.001,1.0)
    return a*float(v)+(1-a)*float(prev)

@dataclass(slots=True)
class ReservoirMetrics:
    updates:int=0
    buffer_error_ms_ewma:float|None=None
    ratio_ewma:float|None=None
    integral_ms_seconds:float=0.0

class LatencyReservoirPID:
    def __init__(self,target_ms=2200.0,kp=0.000055,ki=0.0000025,kd=0.000010,min_ratio=0.94,max_ratio=1.06):
        self.target_ms=float(target_ms); self.kp=float(kp); self.ki=float(ki); self.kd=float(kd)
        self.min_ratio=float(min_ratio); self.max_ratio=float(max_ratio)
        self.metrics=ReservoirMetrics(); self._last_error=None; self._last_t=None
    def update(self,buffered_ms,now_monotonic=None):
        now=time.monotonic() if now_monotonic is None else float(now_monotonic)
        error=float(buffered_ms)-self.target_ms
        dt=0.0 if self._last_t is None else max(1e-6,now-self._last_t)
        if dt:
            self.metrics.integral_ms_seconds=clamp(self.metrics.integral_ms_seconds+error*dt,-15000,15000)
        derivative=0.0 if self._last_error is None or not dt else (error-self._last_error)/dt
        ratio=clamp(1+self.kp*error+self.ki*self.metrics.integral_ms_seconds+self.kd*derivative,self.min_ratio,self.max_ratio)
        self.metrics.updates+=1
        self.metrics.buffer_error_ms_ewma=ewma(self.metrics.buffer_error_ms_ewma,error,0.18)
        self.metrics.ratio_ewma=ewma(self.metrics.ratio_ewma,ratio,0.18)
        self._last_error=error; self._last_t=now
        return ratio

@dataclass(slots=True)
class PLLMetrics:
    updates:int=0
    drift_ms_ewma:float|None=None
    frequency_correction_ewma:float|None=None
    integral_ms_seconds:float=0.0

class DriftPLL:
    def __init__(self,kp=0.000018,ki=0.00000045,min_ratio=0.985,max_ratio=1.015):
        self.kp=float(kp); self.ki=float(ki); self.min_ratio=float(min_ratio); self.max_ratio=float(max_ratio)
        self.metrics=PLLMetrics(); self._last_t=None
    def update(self,drift_ms,now_monotonic=None):
        now=time.monotonic() if now_monotonic is None else float(now_monotonic)
        dt=0.0 if self._last_t is None else max(1e-6,now-self._last_t)
        drift=float(drift_ms)
        if dt:
            self.metrics.integral_ms_seconds=clamp(self.metrics.integral_ms_seconds+drift*dt,-25000,25000)
        ratio=clamp(1+self.kp*drift+self.ki*self.metrics.integral_ms_seconds,self.min_ratio,self.max_ratio)
        self.metrics.updates+=1
        self.metrics.drift_ms_ewma=ewma(self.metrics.drift_ms_ewma,drift,0.12)
        self.metrics.frequency_correction_ewma=ewma(self.metrics.frequency_correction_ewma,ratio-1,0.12)
        self._last_t=now
        return ratio

@dataclass(slots=True)
class SilenceElasticityDecision:
    action:str
    delta_ms:float
    reason:str

class SilenceElasticityController:
    def __init__(self,deadband_ms=90,max_remove_ms=120,max_insert_ms=90,minimum_pause_ms=75,gain=0.32):
        self.deadband_ms=float(deadband_ms); self.max_remove_ms=float(max_remove_ms); self.max_insert_ms=float(max_insert_ms)
        self.minimum_pause_ms=float(minimum_pause_ms); self.gain=clamp(gain,0.01,1)
    def decide(self,latency_error_ms,available_pause_ms,speech_active):
        e=float(latency_error_ms); p=max(0.0,float(available_pause_ms))
        if speech_active: return SilenceElasticityDecision("none",0.0,"speech_active")
        if abs(e)<=self.deadband_ms: return SilenceElasticityDecision("none",0.0,"within_deadband")
        if e>0:
            removable=max(0.0,p-self.minimum_pause_ms)
            remove=min(self.max_remove_ms,removable,e*self.gain)
            if remove<=0: return SilenceElasticityDecision("none",0.0,"pause_too_short")
            return SilenceElasticityDecision("remove_silence",-remove,"latency_above_target")
        insert=min(self.max_insert_ms,abs(e)*self.gain)
        return SilenceElasticityDecision("insert_silence",insert,"reservoir_below_target")

@dataclass(slots=True)
class TimingDecision:
    reservoir_ratio:float
    pll_ratio:float
    combined_ratio:float
    silence_action:str
    silence_delta_ms:float
    hard_resync:bool
    latency_error_ms:float
    drift_ms:float
    reason:str

class LiveTimingController:
    def __init__(self,target_buffer_ms=2200,min_ratio=0.94,max_ratio=1.06,hard_resync_threshold_ms=500.0):
        self.target_buffer_ms=float(target_buffer_ms); self.min_ratio=float(min_ratio); self.max_ratio=float(max_ratio)
        self.hard_resync_threshold_ms=policy_dynamic_value('dyn_0da919af653943b3b303f7e6', float(hard_resync_threshold_ms))
        self.reservoir=LatencyReservoirPID(target_ms=self.target_buffer_ms,min_ratio=self.min_ratio,max_ratio=self.max_ratio)
        self.pll=DriftPLL(); self.silence=SilenceElasticityController(); self.decisions=0
    def update(self,buffered_ms,drift_ms,available_pause_ms=0,speech_active=True,now_monotonic=None):
        now=time.monotonic() if now_monotonic is None else float(now_monotonic)
        rr=self.reservoir.update(buffered_ms,now); pr=self.pll.update(drift_ms,now)
        error=float(buffered_ms)-self.target_buffer_ms
        sd=self.silence.decide(error,available_pause_ms,speech_active)
        relief=0.0 if error==0 else min(0.70,abs(sd.delta_ms)/max(1.0,abs(error)))
        combined=clamp((1+(rr-1)*(1-relief))*pr,self.min_ratio,self.max_ratio)
        hard=abs(error)>=self.hard_resync_threshold_ms or abs(float(drift_ms))>=self.hard_resync_threshold_ms
        self.decisions+=1
        return TimingDecision(rr,pr,combined,sd.action,sd.delta_ms,hard,error,float(drift_ms),f"buffer_error={error:.1f}|drift={float(drift_ms):.1f}|silence={sd.action}:{sd.delta_ms:.1f}")
    def snapshot(self):
        return {"version":VERSION,"target_buffer_ms":self.target_buffer_ms,"min_ratio":self.min_ratio,"max_ratio":self.max_ratio,"decisions":self.decisions,"reservoir_metrics":asdict(self.reservoir.metrics),"pll_metrics":asdict(self.pll.metrics)}

@dataclass(slots=True)
class WSOLAConfig:
    sample_rate:int=24000
    frame_ms:float=20.0
    overlap_ms:float=10.0
    search_ms:float=6.0
    correlation_stride:int=4
    min_ratio:float=0.94
    max_ratio:float=1.06

def _pcm16_samples(pcm):
    raw=bytes(pcm)
    if len(raw)%2: raw=raw[:-1]
    s=array.array("h"); s.frombytes(raw); return s

def _to_pcm(samples):
    out=array.array("h",(max(-32768,min(32767,int(round(x)))) for x in samples))
    return out.tobytes()

def _best_offset(samples,reference,predicted,overlap,search,stride):
    low=max(0,predicted-search); high=min(max(0,len(samples)-overlap),predicted+search)
    if high<=low: return low
    stride=max(1,int(stride)); idx=range(0,overlap,stride)
    ref_energy=sum(reference[i]*reference[i] for i in idx)+1e-9
    best=low; best_score=float("-inf")
    for candidate in range(low,high+1,stride):
        dot=0.0; energy=1e-9
        for i in idx:
            v=float(samples[candidate+i]); dot+=reference[i]*v; energy+=v*v
        score=dot/math.sqrt(ref_energy*energy)
        if score>best_score: best_score=score; best=candidate
    return best

def wsola_time_stretch_pcm16_mono(pcm,playback_ratio,config=None):
    cfg=config or WSOLAConfig()
    ratio=clamp(playback_ratio,cfg.min_ratio,cfg.max_ratio)
    samples=_pcm16_samples(pcm)
    if len(samples)<32 or abs(ratio-1.0)<0.0005: return bytes(pcm)
    sr=max(8000,int(cfg.sample_rate))
    frame=policy_dynamic_value('dyn_08a4d209c9fd9759a354fb9e', max(64,int(round(sr*cfg.frame_ms/1000)))); overlap=max(16,int(round(sr*cfg.overlap_ms/1000)))
    overlap=min(overlap,frame//2); synth_hop=frame-overlap; analysis_hop=max(1,int(round(synth_hop*ratio)))
    search=max(0,int(round(sr*cfg.search_ms/1000)))
    if len(samples)<=frame: return bytes(pcm)
    output=[float(x) for x in samples[:frame]]
    nominal=analysis_hop
    while nominal+frame<len(samples):
        reference=output[-overlap:]
        candidate=_best_offset(samples,reference,nominal,overlap,search,cfg.correlation_stride)
        for i in range(overlap):
            x=i/max(1,overlap-1); a=math.cos(math.pi*x/2); b=math.sin(math.pi*x/2)
            output[-overlap+i]=output[-overlap+i]*a+float(samples[candidate+i])*b
        output.extend(float(samples[i]) for i in range(candidate+overlap,min(candidate+frame,len(samples))))
        nominal+=analysis_hop
    return _to_pcm(output)

def pcm_duration_seconds(pcm,sample_rate=24000,channels=1):
    return len(pcm)/max(1,int(sample_rate)*max(1,int(channels))*2)

def zero_crossing_hz(pcm,sample_rate=24000):
    s=_pcm16_samples(pcm)
    if len(s)<2: return 0.0
    crossings=0; prev=s[0]>=0
    for x in s[1:]:
        cur=x>=0
        if cur!=prev: crossings+=1
        prev=cur
    dur=len(s)/sample_rate
    return crossings/(2*dur) if dur>0 else 0.0

def synthetic_sine_pcm16(seconds=1.2,sample_rate=24000,frequency=220.0):
    count=max(1,int(round(seconds*sample_rate))); out=array.array("h")
    for i in range(count):
        env=min(1.0,i/max(1,int(sample_rate*0.02)),(count-i)/max(1,int(sample_rate*0.02)))
        v=0.25*env*math.sin(2*math.pi*frequency*i/sample_rate)
        out.append(max(-32768,min(32767,int(round(v*32767)))))
    return out.tobytes()

def synthetic_selftest():
    pid=LatencyReservoirPID(target_ms=2000)
    assert pid.update(700,now_monotonic=1.0)<1.0
    assert pid.update(3300,now_monotonic=2.0)>1.0
    pll=DriftPLL()
    assert pll.update(500,now_monotonic=1.0)>1.0
    assert pll.update(-500,now_monotonic=2.0)<1.0
    sil=SilenceElasticityController()
    a=sil.decide(500,400,False); b=sil.decide(-500,0,False)
    assert a.action=="remove_silence" and a.delta_ms<0
    assert b.action=="insert_silence" and b.delta_ms>0
    engine=LiveTimingController(target_buffer_ms=2200)
    normal=engine.update(2200,0,0,True,1.0); assert 0.98<=normal.combined_ratio<=1.02
    high=engine.update(3200,350,300,False,2.0); assert high.combined_ratio>=1.0 and high.silence_action=="remove_silence"
    low=engine.update(900,-250,0,False,3.0); assert low.combined_ratio<=1.0 and low.silence_action=="insert_silence"
    pcm=synthetic_sine_pcm16()
    original=pcm_duration_seconds(pcm); base_hz=zero_crossing_hz(pcm)
    fast=wsola_time_stretch_pcm16_mono(pcm,1.04); slow=wsola_time_stretch_pcm16_mono(pcm,0.96)
    fd=pcm_duration_seconds(fast); sd=pcm_duration_seconds(slow)
    assert fd<original and sd>original
    assert 0.85<fd/original<1.0 and 1.0<sd/original<1.15
    assert abs(zero_crossing_hz(fast)-base_hz)<5.0
    assert abs(zero_crossing_hz(slow)-base_hz)<5.0
    bounded=pcm_duration_seconds(wsola_time_stretch_pcm16_mono(pcm,2.0))
    assert bounded>original*0.85
    return {"version":VERSION,"latency_reservoir_pid":True,"drift_pll":True,"silence_elasticity":True,"combined_timing_controller":True,"wsola_pitch_preserving_path":True,"bounded_ratio":True,"original_seconds":original,"fast_seconds":fd,"slow_seconds":sd,"base_hz":base_hz,"fast_hz":zero_crossing_hz(fast),"slow_hz":zero_crossing_hz(slow),"snapshot":engine.snapshot()}
