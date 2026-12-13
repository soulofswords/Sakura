"""Fail closed on missing/ambiguous GPU counters; never terminate another app."""
import math


def critical_adapter(gpus, name=''):
    if not isinstance(gpus,list):return None
    rows=[gpu for gpu in gpus if isinstance(gpu,dict) and isinstance(gpu.get('name'),str)]
    rows=[gpu for gpu in rows if all(type(gpu.get(key)) in (int,float) and math.isfinite(gpu[key]) for key in ('vram_total_bytes','vram_used_bytes','vram_percent'))
          and gpu['vram_total_bytes']>0 and 0<=gpu['vram_used_bytes']<=gpu['vram_total_bytes'] and 0<=gpu['vram_percent']<=100]
    if name:rows=[gpu for gpu in rows if gpu['name']==name]
    if len(rows)!=1:return None
    gpu=rows[0]
    return gpu if gpu['vram_percent']>=97 and gpu['vram_total_bytes']-gpu['vram_used_bytes']<256*1024**2 else None
