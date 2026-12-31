"""Read-only cross-check of host writes, final SRAM and time-ordered IRQ records."""
from argparse import ArgumentParser
import binascii
import hashlib
import json
from pathlib import Path
import re
import struct

from ..stream.check import CLOCK, CONFIG, HEAD, _log, _unique_fields, require
from .vectors import MATRIX, vector

DATA = Path(__file__).resolve().parent/"data"
IMAGE = "e39a29b373866e2eae50699aa25b72039cf4ebfb0029515398c12a54935b39c4"
RECORD = struct.Struct("<5I")
FILES = {"wire.bin","config.bin","firmware.bin","readback.bin","report.bin",
         "trace.bin","run.log","host.json"}


def _fnv(data):
    h = 2166136261
    for b in data:
        h = ((h ^ b)*16777619) & 0xffffffff
    return h


def _host(v, path):
    host=json.loads(path.read_bytes(),object_pairs_hook=_unique_fields)
    require(isinstance(host,dict) and host.get("host_complete") is True
            and host.get("board_verified") is False and host.get("backend")=="powershell"
            and isinstance(host.get("port"),str) and host["port"]!="COM1"
            and re.fullmatch(r"COM[1-9][0-9]{0,3}",host["port"]), "invalid host receipt")
    require(all(type(host.get(k)) is int for k in ("written","baud","pause_ms"))
            and host["written"]==len(v.wire) and host["baud"]==v.baud
            and host["pause_ms"]==v.pause_ms
            and host.get("sha256")==hashlib.sha256(v.wire).hexdigest(), "unexpected host stream")
    writes=host.get("writes")
    require(isinstance(writes,list) and len(writes)==len(v.chunks), "write count")
    prior=-1
    for n, pair in zip(v.chunks,writes):
        require(isinstance(pair,list) and len(pair)==2 and all(type(x) is int for x in pair)
                and pair[0]==n and 0<=pair[1]<30000, "host write or timestamp")
        if prior>=0:
            require(pair[1]-prior>=v.pause_ms-3, "host pause not observed")
        prior=pair[1]
    return host["port"]


def _decode(packet):
    """COBS by walking code offsets, then independently classify the block."""
    raw=bytearray()
    i=0
    while i<len(packet):
        count=packet[i]
        if count==0 or i+count>len(packet):
            return 4,0,0
        raw.extend(packet[i+1:i+count])
        i+=count
        if i<len(packet):
            raw.append(0)
    if len(raw)<6 or len(raw)!=6+raw[3]:
        return 4,0,0
    if raw[0]!=0xa5 or raw[3]>48:
        return 3,0,0
    if binascii.crc_hqx(raw[:-2],65535)!=int.from_bytes(raw[-2:],"little"):
        return 2,0,0
    seq=int.from_bytes(raw[1:3],"little")
    require(raw[4:-2]==bytes((seq*19+73*j)%11 for j in range(raw[3])), "wire payload")
    return 1,seq,raw[3]


def decisions(v):
    """Expected (tag, code, position, count) at one-based admitted byte offsets."""
    result=[]
    valid=[]
    offset=rejected=0
    if v.mode==2:
        result.append((5,1,1,1))
    for index,packet in enumerate(v.admitted.split(b"\x00")[:-1]):
        offset+=len(packet)+1
        if v.mode==2 and not index:
            continue  # deliberate resynchronization through first delimiter
        code, seq, n=_decode(packet)
        if code==1:
            valid.append((seq,n))
            result.append((3,seq|(n<<16),offset,len(valid)))
        else:
            rejected+=1
            result.append((4,code,offset,rejected))
    require(tuple(valid)==v.valid and offset==len(v.admitted), "reference frame sequence")
    return result


def _report(v, cfg, raw):
    require(len(raw)==384, "report size")
    h=HEAD.unpack_from(raw)
    require(h[:8]==(0x50415353,0,0x411fc231,0x20036410,64,CLOCK,0x38840a,2)
            and h[8:16]==CONFIG.unpack(cfg), "target status, clock or config")
    require(h[16:24]==(4,1,h[12],0x2004 if v.mode==4 else 0x2014,0x41,0xaf,0x40013804,128),
            "GPIO, USART or DMA setup")
    valid=b"".join(struct.pack("<HB",seq,n) for seq,n in v.valid)
    require(1<=h[24]<=256 and h[25]==0 and h[26:28]==(_fnv(v.admitted),_fnv(valid)),
            "trace overflow, raw or frame fingerprint")
    n, delivered = len(v.wire),len(v.admitted)
    lost, damaged=int(v.mode==2),int(v.mode==3)
    require(h[29:32]==(0,0,128-n%128), "hardware errors or final NDTR")
    require(h[33:48]==((n+64)//128,n//128,lost,delivered,delivered,len(v.valid),
                       lost,lost,0,damaged,0,damaged,0,0,0), "counts, gaps or parser errors")
    first,last=(v.valid[0][0],v.valid[-1][0]) if v.valid else (0,0)
    require(h[49:54]==(len(v.valid),first,last,0,0), "delivery sequence or payload")
    ring=bytearray(128)
    for i,byte in enumerate(v.wire):
        ring[i%128]=byte
    require(raw[256:]==ring, "final DMA ring")
    return h


def _events(v,h,trace):
    """Independently replay admission, queue occupancy and byte-level decisions."""
    require(len(trace)==5120 and not any(trace[20*h[24]:]), "unused trace bytes")
    events=[]
    expected=decisions(v)
    outcomes=[]
    irqs=[]
    accepted=taken=cursor=peak=noops=freezes=0
    batch_start=0
    end=last_tick=h[63]
    irq_counts=[0,0,0,0]
    special={2:[6,7],4:[10]}.get(v.mode,[])
    for i,(tick,tag,a,b,c) in enumerate(RECORD.iter_unpack(trace[:20*h[24]])):
        require(0 < ((tick-last_tick)&0xffffffff) <= CLOCK*26, "unordered trace")
        last_tick=tick
        events.append(dict(tick=tick,tag=tag,a=a,b=b,c=c))
        if tag==1:
            require(not freezes and not special and v.mode!=4, "unexpected interrupt")
            f,left,sr=a&255,a>>8&255,a>>16
            action,depth,vector_id=c>>16&255,c&65535,c>>24
            require(0<f<=7 and left<=128 and sr<1024 and not sr&15 and
                    bool(sr&16)==bool(f&4) and vector_id in (31,53), "invalid IRQ snapshot")
            for k,mask in enumerate((1,2,4,3)):
                irq_counts[k]+=int((f&mask)==mask)
            pos=(128-left)%128
            delta=(pos-cursor)%128
            if (f&3)==3:
                require(v.mode==2 and not irqs and pos==0 and action==2, "unplanned DMA discard")
            elif delta:
                next_boundary=64-(cursor%64)
                want=(1 if cursor<64 else 2) if delta>=next_boundary else 0
                require((f&3)==want and delta<next_boundary+64 and action==1,
                        "inconsistent cursor or boundary")
                accepted+=delta
            else:
                require(f==4 and action==0, "duplicate boundary")
                noops+=1
            require(accepted==b and 0<=accepted-taken==depth<=512, "IRQ admission or depth")
            # Enforce a conservative 8N1 lower bound from receiver arm.
            # Allow clock skew and one byte of timestamp uncertainty.
            received = b + (128 if v.mode==2 else 0)
            require(((tick-h[63]) & 0xffffffff) >= (received-1)*10*h[12]*94//100,
                    "IRQ before bytes could arrive")
            peak=max(peak,depth)
            cursor=pos
            irqs.append(tick)
        elif tag==2:
            batch_start=taken
            require(0<a==min(64,accepted-taken) and b==taken+a and 0<=c==accepted-b,
                    "task took nonexistent data")
            taken=b
        elif tag in (3,4,5):
            require(batch_start<b<=taken, "decision outside batch")
            outcomes.append((tag,a,b,c))
        elif tag in (6,7,10):
            require(special and special.pop(0)==tag and not irqs and c==0, "fault setup")
            if tag==6:
                require(0<a<128 and b==0 and tick==h[56], "first observed byte")
            if tag==7:
                require(a in (0,128) and a==h[58] and tick==h[57] and b==0x60000
                        and (tick-h[56])&0xffffffff > 120*10*h[12], "both flags before release")
            if tag==10:
                require(((tick-h[63]) & 0xffffffff) >= (len(v.wire)-1)*10*h[12]*94//100,
                        "held control before bytes could arrive")
                require(a==h[31] and b==0 and (h[54]-tick)&0xffffffff>=CLOCK//50,
                        "no-IDLE control too short")
        elif tag==8:
            require(not special and not freezes and a==h[31] and tick==h[54] and b==accepted
                    and c==h[59]==(2 if v.mode==4 else 1), "freeze event")
            if v.mode!=4:
                require(i>0 and events[-2]["tag"]==1 and events[-2]["a"]&4, "missing terminal IDLE")
            freezes+=1
        else:
            require(tag==9 and i==h[24]-1 and freezes==1 and (a,b,c)==(h[38],h[37],0),
                    "missing or early END")
            end=tick
    require(end==last_tick and events[-1]["tag"]==9 and accepted==taken==h[36]
            and outcomes==expected, "end state or byte decisions")
    require(irq_counts==[h[33],h[34],h[60],h[35]] and h[32]==len(irqs) and h[48]==peak
            and noops==h[28] and (irqs[0] if irqs else 0)==h[62]
            and (irqs[-1] if irqs else 0)==h[61], "event totals")
    require((v.mode==4 and h[55]==0) or (v.mode!=4 and 0<h[55]<64*10*h[12]),
            "invalid IRQ time")
    require(v.mode==2 or not any(h[56:59]), "unexpected interrupt mask")
    if len(v.chunks)>1:
        # A host write call alone is not proof that a split reached the pin.
        points=set()
        for e in events:
            if e["tag"]==1 and e["a"]&4:
                points.add(e["b"] + (128 if v.mode==2 else 0))
        total=0
        for size in v.chunks:
            total+=size
            require(total in points, "missing IDLE at intended split")
    return events


def check_case(folder):
    folder=Path(folder)
    try:
        m=re.fullmatch(r"([a-z0-9]+)-(\d+)-r([1-9])",folder.name)
        require(m, "bad session name")
        v=vector(m[1],int(m[2]),int(m[3]))
        require(v.case==folder.name and {p.name for p in folder.iterdir()}==FILES, "session files")
        image=(folder/"firmware.bin").read_bytes()
        require(hashlib.sha256(image).hexdigest()==IMAGE and
                image==(folder/"readback.bin").read_bytes(), "unexpected IDLE image")
        cfg=(folder/"config.bin").read_bytes()
        require(cfg==v.config and (folder/"wire.bin").read_bytes()==v.wire, "reference bytes or config")
        port=_host(v,folder/"host.json")
        raw=(folder/"report.bin").read_bytes()
        h=_report(v,cfg,raw)
        trace=(folder/"trace.bin").read_bytes()
        events=_events(v,h,trace)
        _log((folder/"run.log").read_bytes(),v.case,cfg,raw,True,trace=trace[:20*h[24]])
        return dict(case=v.case, baud=v.baud, mode=v.mode, port=port, events=events, wire_hex=v.wire.hex(),
                    frames=h[38],accepted=h[36],gaps=h[40],crc_errors=h[42],header_errors=h[43],
                    format_errors=h[44],peak=h[48],idle=h[60],noops=h[28],irq_count=h[32],
                    ht=h[33],tc=h[34],both=h[35],max_irq=h[55],trace_start=h[63],first=h[50],
                    mask_ticks=(h[57]-h[56])&0xffffffff,wire_size=len(v.wire),chunks=list(v.chunks))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{folder.name}: {exc}") from exc


def check_archive(path=DATA):
    root=Path(path)
    require({d.name for d in root.iterdir()}==set(MATRIX), "missing or extra IDLE case")
    rows=[check_case(root/name) for name in MATRIX]
    require(len({r["port"] for r in rows})==1, "host port changed")
    require(len({(r["trace_start"],r["events"][-1]["tick"]) for r in rows})==len(rows),
            "duplicate timing records")
    return rows


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("path",type=Path,nargs="?",default=DATA)
    p.add_argument("--case",action="store_true")
    args=p.parse_args()
    for row in ([check_case(args.path)] if args.case else check_archive(args.path)):
        print(f"{row['case']}  {row['accepted']}/{row['wire_size']} B  {row['frames']} frames  "
              f"{row['idle']} IDLE  {row['gaps']} gaps  {row['crc_errors']+row['format_errors']} rejects")
