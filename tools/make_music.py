"""Generates original, royalty-free ambient background beds (no copyright issues)."""
import numpy as np, subprocess, sys
SR = 44100
rng = np.random.default_rng(7)
def note(m): return 440 * 2 ** ((m - 69) / 12)
def env(n, a, r):
    e = np.ones(n); a=int(a*SR); r=int(r*SR)
    e[:a] = np.linspace(0,1,a); e[-r:] *= np.linspace(1,0,r); return e
def pad(freqs, dur):
    n=int(dur*SR); t=np.arange(n)/SR; out=np.zeros(n)
    for f in freqs:
        for det in (-0.12, 0.0, 0.12):
            ff=f*2**(det/12/8)
            out += np.sin(2*np.pi*ff*t) + 0.25*np.sin(2*np.pi*2*ff*t) + 0.08*np.sin(2*np.pi*3*ff*t)
    return out*env(n, dur*0.35, dur*0.4)/len(freqs)
def pluck(f, dur=1.2):
    n=int(dur*SR); t=np.arange(n)/SR
    return (np.sin(2*np.pi*f*t)+0.3*np.sin(2*np.pi*2*f*t))*np.exp(-t*3.2)
def lowpass(x, k=0.06):
    y=np.zeros_like(x); acc=0.0
    for i in range(0,len(x),1): pass
    from numpy.fft import rfft, irfft, rfftfreq
    X=rfft(x); fr=rfftfreq(len(x),1/SR); X*=1/(1+(fr/2200)**4); return irfft(X,len(x))
def reverb(x, secs=2.5, mix=0.35):
    n=int(secs*SR); ir=rng.standard_normal(n)*np.exp(-np.arange(n)/SR*2.6)
    from numpy.fft import rfft, irfft
    L=len(x)+n; wet=irfft(rfft(x,L)*rfft(ir,L),L)[:len(x)]
    wet/=np.max(np.abs(wet))+1e-9; return x*(1-mix)+wet*mix*np.max(np.abs(x))
def track(root, prog, bar, bars, arp, name):
    total=int(bar*bars*SR)+SR*3; out=np.zeros(total)
    for b in range(bars):
        ch=[root+i for i in prog[b%len(prog)]]
        p=pad([note(m) for m in ch]+[note(ch[0]-12)], bar*1.25)
        s=int(b*bar*SR); out[s:s+len(p)]+=p[:total-s]
        if arp:
            step=bar/8
            for k in range(8):
                if rng.random()<0.7:
                    m=ch[[0,1,2,1,0,2,1,2][k]]+12
                    pl=pluck(note(m))*0.18; s2=int((b*bar+k*step)*SR)
                    out[s2:s2+len(pl)]+=pl[:total-s2]
    out=lowpass(out); out=reverb(out)
    out=out[:int(bar*bars*SR)]
    fade=int(2*SR); out[:fade]*=np.linspace(0,1,fade); out[-fade:]*=np.linspace(1,0,fade)
    out=out/np.max(np.abs(out))*0.8
    st=np.stack([out, np.roll(out, int(0.012*SR))],1)
    raw=(st*32767).astype(np.int16).tobytes()
    subprocess.run(["ffmpeg","-y","-v","error","-f","s16le","-ar",str(SR),"-ac","2","-i","-","-c:a","libmp3lame","-b:a","160k",name],input=raw,check=True)
MIN=[0,3,7]; MAJ=[0,4,7]
# vi-IV-I-V style progressions, calm tempo
track(57, [[0,3,7],[-4,0,3],[-9,-5,-2],[-2,2,5]], 4.0, 32, True,  "assets/music/amc_bed_1.mp3")  # A minor, pluck
track(53, [[0,4,7],[-3,0,4],[-8,-5,-1],[-5,-1,2]], 4.5, 28, False, "assets/music/amc_bed_2.mp3")  # F major pad
track(55, [[0,3,7],[3,7,10],[-2,2,5],[-4,0,3]], 3.6, 34, True, "assets/music/amc_bed_3.mp3")    # G minor
