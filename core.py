import subprocess, json, os, tempfile
import sys, shutil
if getattr(sys,"frozen",False): os.environ["PATH"]=sys._MEIPASS+os.pathsep+os.environ["PATH"]
NOWIN = 0x08000000 if os.name == "nt" else 0

import threading, time
PROG=threading.local()
GATE=threading.Event(); GATE.set()
def freeze(p,on):
    """Tam dung / chay tiep 1 tien trinh ffmpeg."""
    if not p or p.poll() is not None: return
    if os.name=="nt":
        import ctypes; n=ctypes.windll.ntdll; (n.NtSuspendProcess if on else n.NtResumeProcess)(int(p._handle))
    else:
        import signal; p.send_signal(signal.SIGSTOP if on else signal.SIGCONT)
def check(job):
    while not GATE.is_set() and not job.get("cancel"): time.sleep(0.2)
    if job.get("cancel"): raise RuntimeError("Đã hủy")
def run(a, cwd=None):
    job=getattr(PROG,"job",None)
    if job and a[0]=="ffmpeg" and str(a[-1]).endswith(".mp4"):
        check(job)
        with tempfile.TemporaryFile("w+",errors="ignore") as err:
            p=subprocess.Popen([a[0],"-progress","pipe:1","-nostats",*a[1:]],stdout=subprocess.PIPE,stderr=err,text=True,creationflags=NOWIN,cwd=cwd); sec=0
            job["proc"]=p
            if not GATE.is_set(): freeze(p,True)
            if job.get("cancel"): p.kill()
            for line in p.stdout:
                if line.startswith("out_time_us=") and line[12:].strip().isdigit():
                    sec=int(line[12:])/1e6; job["pct"]=min(99,int(100*(job["done"]+sec)/job["total"]))
            if p.wait()==0: job["done"]+=sec; return ""
            check(job)
    r = subprocess.run(a, capture_output=True, text=True, errors="ignore", creationflags=NOWIN, cwd=cwd)
    if r.returncode and "h264_nvenc" in a or r.returncode and "h264_amf" in a or r.returncode and "h264_qsv" in a:
        k=a.index("-c:v"); return run(a[:k]+["-c:v","libx264","-preset","medium","-crf",str(CQ)]+a[k+6 if a[k+1]!="h264_amf" and a[k+1]!="h264_qsv" else k+4:],cwd)
    if r.returncode: raise RuntimeError(r.stderr[-600:])
    return r.stdout

def info(p):
    j = json.loads(run(["ffprobe","-v","error","-show_streams","-show_format","-of","json",p]))
    v = next(s for s in j["streams"] if s["codec_type"]=="video")
    return dict(w=v["width"], h=v["height"], fps=v["r_frame_rate"], dur=float(j["format"]["duration"]),
                audio=any(s["codec_type"]=="audio" for s in j["streams"]))

ENC="auto"; CQ=20
def encoder():
    if ENC=="libx264": return ["-c:v","libx264","-preset","medium","-crf",str(CQ)]
    if ENC in ("h264_amf","h264_qsv"): return ["-c:v",ENC,"-b:v","10M" if CQ<20 else "6M"]
    try:
        run(["ffmpeg","-v","error","-f","lavfi","-i","color=s=640x640:d=0.2","-c:v","h264_nvenc","-f","null","-"])
        return ["-c:v","h264_nvenc","-preset","p5","-cq",str(CQ)]
    except Exception:
        return ["-c:v","libx264","-preset","medium","-crf",str(CQ)]

def size(i, width):
    w = (width or i["w"])//2*2
    return w, round(w*16/9/2)*2

def vf(w,h,fps):
    return f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p"

def concat(parts, out, tmp):
    lst = os.path.join(tmp,"list.txt")
    with open(lst,"w",encoding="utf-8") as f:
        for p in parts: f.write("file '%s'\n" % p.replace("\\","/").replace("'","'\\''"))
    run(["ffmpeg","-y","-v","error","-f","concat","-safe","0","-i",lst,"-c","copy",out])

def free_name(p):
    base, ext = os.path.splitext(p); n = 1
    while os.path.exists(p): p = f"{base}_{n}{ext}"; n += 1
    return p

def join(files, out, o):
    files=[x for x in [o.get("intro"),*files,o.get("outro")] if x]
    meta=[info(f) for f in files]
    plain=not (o.get("target") or any(o.get("trans") or []) or o.get("mute") or o.get("width") or o.get("fps") or o["speed"]!=1 or o.get("logo") or o.get("music") or o.get("texts") or o.get("icons") or any(f in o.get("cuts",{}) for f in files))
    if o.get("fast") and plain and len({(m["w"],m["h"],m["fps"],m["audio"]) for m in meta})==1 and abs(meta[0]["w"]*16/9-meta[0]["h"])<3:
        with tempfile.TemporaryDirectory() as t: concat([os.path.abspath(f) for f in files],out,t)
        return
    first = info(files[0]); w,h = size(first, o["width"]); s = o["speed"]; enc = encoder()
    with tempfile.TemporaryDirectory() as t:
        parts = []
        for n,f in enumerate(files):
            i = info(f); c0,c1 = o.get("cuts",{}).get(f,(0,i["dur"])); d = (c1-c0)/s; part = os.path.join(t,f"{n}.mp4")
            a = ["ffmpeg","-y","-v","error","-ss",str(c0),"-i",f]
            if not i["audio"]: a += ["-f","lavfi","-i","anullsrc=r=48000:cl=stereo"]
            af = f"atempo={s},loudnorm=I={o['lufs']}:TP=-1.5,afade=d=0.03,afade=t=out:st={max(0,d-0.03)}:d=0.03" if i["audio"] else "anull"
            if not o.get("norm",True): af=af.replace(f",loudnorm=I={o['lufs']}:TP=-1.5","")
            a += ["-map","0:v:0","-map","0:a:0" if i["audio"] else "1:a",
                  "-vf",f"setpts=PTS/{s},"+vf(w,h,o.get("fps") or first["fps"])+(f",fade=d=0.2,fade=t=out:st={max(0,d-0.2)}:d=0.2" if o.get("fade") else ""),"-af",af,"-t",str(d),
                  *enc,"-c:a","aac","-ar","48000","-ac","2",part]
            run(a); parts.append(part)
        T=o.get("target")
        if T:
            tail=[parts.pop()] if o.get("outro") else []
            left=T-sum(info(p)["dur"] for p in tail); keep=[]
            for p in parts:
                d=info(p)["dur"]
                if left<=0.05: break
                if d>left+0.05:
                    c=p+".cut.mp4"; run(["ffmpeg","-y","-v","error","-i",p,"-t",str(left),*enc,"-c:a","aac",c]); p=c
                keep.append(p); left-=d
            parts=keep+tail
        finish(parts,out,o,t)

AUDIO=(".mp3",".wav",".m4a",".aac")
def voice_for(src,path):
    """Mot file dung chung, hoac thu muc: lay file am thanh trung ten voi video."""
    if not path: return None
    if not os.path.isdir(path): return path if os.path.exists(path) else None
    base=os.path.splitext(os.path.basename(src))[0]
    return next((os.path.join(path,base+e) for e in AUDIO if os.path.exists(os.path.join(path,base+e))),None)
def seconds(f): return float(json.loads(run(["ffprobe","-v","error","-show_format","-of","json",f]))["format"]["duration"])

def scenes(src, out, start, flags, o):
    """Canh 1 = video goc; flags: moi canh them, True = dao nguoc hinh (tieng goc van chay xuoi)."""
    i=info(src); w,h=size(i,o.get("width")); s=o["speed"]; enc=encoder(); fps=o.get("fps") or i["fps"]
    end,end1=o.get("ends",{}).get(src) or (i["dur"],None); end=min(end,i["dur"]); end1=min(end1 or end,i["dur"])
    if start>end-0.5: start=max(0,end/2)
    with tempfile.TemporaryDirectory() as t:
        def cut(name,ss,d,k=1):
            p=os.path.join(t,name); sp=s*k
            a=["ffmpeg","-y","-v","error","-ss",str(ss),"-t",str(d),"-i",src]
            if not i["audio"]: a+=["-f","lavfi","-i","anullsrc=r=48000:cl=stereo"]
            af=f"atempo={sp}"+(f",loudnorm=I={o['lufs']}:TP=-1.5" if o.get("norm",True) else "") if i["audio"] else "anull"
            run(a+["-map","0:v:0","-map","0:a:0" if i["audio"] else "1:a","-vf",f"setpts=PTS/{sp},"+vf(w,h,fps),"-af",af,"-t",str(d/sp),*enc,"-c:a","aac","-ar","48000","-ac","2",p])
            return p
        k=o.get("lspeed",1); parts=[cut("full.mp4",0,end1)]; fwd=cut("fwd.mp4",start,end-start,k)
        if any(flags):
            x=end; chunks=[]
            while x>start+0.05:
                a=max(start,x-2); p=os.path.join(t,f"r{len(chunks)}.mp4")
                run(["ffmpeg","-y","-v","error","-ss",str(a),"-t",str(x-a),"-i",src,"-an","-vf",f"reverse,setpts=PTS/{s*k},"+vf(w,h,fps),*enc,p]); chunks.append(p); x=a
            concat(chunks,os.path.join(t,"revv.mp4"),t)
            run(["ffmpeg","-y","-v","error","-i",os.path.join(t,"revv.mp4"),"-i",fwd,"-map","0:v","-map","1:a","-c","copy","-shortest",os.path.join(t,"rev.mp4")])
        parts+=[os.path.join(t,"rev.mp4") if r else fwd for r in flags]
        T=o.get("target"); kinds=list(o.get("trans") or [])
        if T:  # lap cac canh loop cho du so giay
            pat=list(flags)
            if pat and all(pat): pat=[True,False]  # xen ke nguoc / xuoi de khong giat
            if any(pat) and not os.path.exists(os.path.join(t,"rev.mp4")): pat=[False]
            seg={True:os.path.join(t,"rev.mp4"),False:fwd}; parts=parts[:1]; total=info(parts[0])["dur"]; n=0
            while total<T and pat:
                parts.append(seg[pat[n%len(pat)]]); total+=info(parts[-1])["dur"]; n+=1
            if kinds: kinds=[kinds[k%len(kinds)] for k in range(len(parts)-1)]
        own=voice_for(src,o.get("voice"))
        finish(parts,out,dict(o,trans=kinds),t,own or (src if i["audio"] else None),bool(own))

def finish(parts,out,o,t,voice=None,own=False):
    mid=os.path.join(t,"all.mp4")
    if any(o.get("trans") or []) and len(parts)>1:
        import fx; fx.merge(parts,mid,o["trans"],o.get("tdur",0.5))
    else: concat(parts,mid,t)
    T=o.get("target") if voice else None
    if voice:  # tao canh: loi goc phat dung 1 lan, canh loop khong co loi
        af=f"atempo={o['speed']}"+(f",loudnorm=I={o['lufs']}:TP=-1.5" if o.get("norm",True) else "")+",apad"
        v2=os.path.join(t,"voice.mp4")
        run(["ffmpeg","-y","-v","error","-i",mid,"-i",voice,"-map","0:v","-map","1:a",*(encoder() if T else ["-c:v","copy"]),"-af",af,"-c:a","aac","-ar","48000","-ac","2","-t",str(min(T or 1e9,info(mid)["dur"])),v2]); mid=v2
    decorate(mid,out,o,t)
    if o.get("mute"):
        run(["ffmpeg","-y","-v","error","-i",out,"-c","copy","-an",out+".tmp.mp4"]); os.replace(out+".tmp.mp4",out)

def decorate(src, out, o, t):
    texts=[x for x in o.get("texts",[]) if x["text"].strip()]; logo=o.get("logo"); music=o.get("music")
    if music and os.path.isdir(music):
        m=sorted(x for x in os.listdir(music) if x.lower().endswith((".mp3",".wav",".m4a")))
        music=os.path.join(music,m[sum(map(ord,os.path.basename(out)))%len(m)]) if m else ""
    marks=o.get("icons",[])
    if not (texts or logo or music or marks): shutil.move(src,out); return
    i=info(src); a=["ffmpeg","-y","-v","error","-i",src]; fc=[]; v="0:v"; au="0:a?"; n=1
    if logo:
        a+=["-i",os.path.abspath(logo)]
        x,y=[("20","20"),("W-w-20","20"),("20","H-h-20"),("W-w-20","H-h-20")][o["logo_pos"]]
        p=o.get("xy",{}).get("logo")
        if p: x,y=f"W*{p[0]}",f"H*{p[1]}"
        fc+=[f"[1:v]scale={int(i['w']*o['logo_size']/100)}:-1,format=rgba,colorchannelmixer=aa={o['logo_alpha']/100}[lg]",f"[{v}][lg]overlay={x}:{y}[v0]"]; v="v0"; n=2
    for k,x in enumerate(texts):
        import dlg
        img,px,py=dlg.text_layer(x,i["w"],i["h"],o.get("xy",{}).get(str(x.get("k",k))))
        img.save(os.path.join(t,f"t{k}.png")); a+=["-i",os.path.join(t,f"t{k}.png")]
        en="" if x["full"] else f":enable='between(t,{x['from']},{x['from']+x['dur']})'"
        fc.append(f"[{v}][{n}:v]overlay={px}:{py}{en}[x{k}]"); v=f"x{k}"; n+=1
    for k,x in enumerate(marks):
        import icons
        img,pre,X,Y,en=icons.overlay(x,i["w"],i["h"],o.get("xy",{}).get("i"+str(x.get("k",k))) or (.1+.25*k,.55))
        img.save(os.path.join(t,f"m{k}.png")); a+=["-loop","1","-framerate","30","-t",str(i["dur"]),"-i",os.path.join(t,f"m{k}.png")]
        fc+=[f"[{n}:v]{pre}[mi{k}]",f"[{v}][mi{k}]overlay=x='{X}':y='{Y}':eval=frame{en}[m{k}]"]; v=f"m{k}"; n+=1
    if music:
        a+=(["-stream_loop","-1"] if o["music_loop"] else [])+["-i",os.path.abspath(music)]
        if i["audio"]:
            fc+=["[0:a]asplit[s1][s2]",f"[{n}:a]volume={o.get('mvol',35)/100}[m]",("[m][s1]sidechaincompress=threshold=0.03:ratio=8[d]" if o.get("duck",True) else "[s1]anullsink;[m]anull[d]"),"[s2][d]amix=duration=first:normalize=0,alimiter[au]"]
        else: fc.append(f"[{n}:a]volume=0.8,apad[au]")
        au="[au]"
    a+=(["-filter_complex",";".join(fc)] if fc else [])+["-map",v if v=="0:v" else f"[{v}]","-map",au,*encoder(),"-c:a","aac","-t",str(i["dur"]),os.path.abspath(out)]
    run(a,cwd=t)

def speech(f):
    import numpy as np
    from faster_whisper.vad import get_speech_timestamps
    raw=subprocess.run(["ffmpeg","-v","error","-i",f,"-ac","1","-ar","16000","-f","f32le","-"],capture_output=True,creationflags=NOWIN).stdout
    return [(x["start"]/16000,x["end"]/16000) for x in get_speech_timestamps(np.frombuffer(raw,np.float32).copy())]

def speech_ends(f): return [e+0.1 for _,e in speech(f)]

PAD,MINSIL=0.15,0.4
def speech_cut(f):
    i=info(f); sp=speech(f) if i["audio"] else []
    if not sp: return (0,i["dur"]), False
    a=max(0,sp[0][0]-PAD); b=min(i["dur"],sp[-1][1]+PAD)
    if a<MINSIL: a=0
    if i["dur"]-b<MINSIL: b=i["dur"]
    return (min(a,1.5), max(b,i["dur"]-1.5)), a>1.5 or i["dur"]-b>1.5

def loop_point(f): return loop_points(f)[0]

def loop_points(f):
    """Diem trong 2-8s co khung hinh giong khung cuoi nhat."""
    import numpy as np
    r=subprocess.run(["ffmpeg","-v","error","-i",f,"-vf","fps=10,scale=36:64,format=gray","-f","rawvideo","-"],capture_output=True,creationflags=NOWIN)
    x=np.frombuffer(r.stdout,np.uint8).reshape(-1,2304).astype(float)
    part=x[20:121]
    found=[]
    for k in np.abs(part-x[-1]).mean(1).argsort() if len(part) else []:
        v=(20+int(k))/10
        if all(abs(v-u)>=0.7 for u in found): found.append(v)
        if len(found)==3: break
    return found or [0]
