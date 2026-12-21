"""Check binder mappings before Android can start inserting pages."""
import mmap
from pathlib import Path
import re

for device in ('binder', 'hwbinder', 'vndbinder'):
    with open('/dev/' + device, 'r+b', buffering=0) as handle:
        with mmap.mmap(handle.fileno(), 1048576, flags=mmap.MAP_PRIVATE, prot=mmap.PROT_READ):
            blocks = re.split(r'(?m)(?=^[0-9a-f]+-[0-9a-f]+ )', Path('/proc/self/smaps').read_text())
            regions = [r for r in blocks if r.partition('\n')[0].endswith('/' + device)]
            match = len(regions) == 1 and re.search('VmFlags: (.*)', regions[0])
            flags = set(match[1].split()) if match else set()
            if not {'mm', 'dc', 'rd'} <= flags or flags.intersection({'mw', 'wr', 'pf'}):
                raise SystemExit('不安全的 Binder 内存映射，拒绝启动 Android。' + device)
            print(device, 'VmFlags', *sorted(flags))
